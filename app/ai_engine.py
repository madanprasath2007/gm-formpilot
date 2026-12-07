"""
OmniForm AI: 3-Tier Hybrid AI Routing & MCQ Solver Engine
Tier 0: Sub-2ms Deterministic & Fuzzy Matcher + QA Memory Cache
Tier 1: Local Ollama 3B Engine (qwen2.5:3b / llama3.2:3b) with Post-Processing Reconciler
Tier 2: Multi-Modal Vision (moondream) & Cloud High-Parameter Fallback (Groq / Gemini)
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple, Union

import httpx
from rapidfuzz import fuzz, process

from app.config import get_settings, logger
from app.database import (
    db_get_all_profiles,
    db_get_qa_by_hash,
    db_upsert_qa_cache,
)
from app.models import QuestionEvaluationResponse


# ==============================================================================
# Text Normalization & Hashing Utilities
# ==============================================================================

CONVERSATIONAL_PREFIX_REGEX = re.compile(
    r"^(?:(?:enter|please\s+enter|provide|fill|type|select|choose|what\s+is|give)\s+(?:your\s+)?|your\s+)",
    re.IGNORECASE,
)


def strip_conversational_filler(text: str) -> str:
    """Removes conversational prompt prefixes like 'Enter your', 'Please select', etc."""
    cleaned = CONVERSATIONAL_PREFIX_REGEX.sub("", text).strip()
    return cleaned if cleaned else text


def normalize_text(text: Optional[str]) -> str:
    """
    Standardizes scraped question labels:
    - Lowercases & strips leading/trailing whitespace
    - Strips markdown formatting (*, _)
    - Strips leading question indices (e.g. '1.', 'Q2)', 'Question 4:', '•')
    - Strips trailing punctuation, asterisks (* indicates required in Google Forms)
    """
    if not text:
        return ""

    t = text.lower().strip()
    # Strip markdown emphasis
    t = re.sub(r"[\*\_]+", "", t)
    # Strip leading numbering like '1.', '1)', 'q1.', 'question 1:', 'a.', '(a)'
    t = re.sub(
        r"^(?:(?:q|question)\s*(?:no\.?|uestion)?\s*\d+[\.\:\)\-]?|\(?\d+\)[\.\:\-]?|\d+[\.\)\-]|(?:\([a-z]\)|[a-z]\))\s*|[\u2022\*\-])\s*",
        "",
        t,
    )
    # Strip trailing punctuation, colons, question marks, asterisks, whitespace
    t = re.sub(r"[\s\*\:\?\!\.]+$", "", t).strip()
    # Collapse multiple spaces
    t = re.sub(r"\s+", " ", t)
    return t


def compute_qa_hash(question_text: str, options: Optional[List[str]] = None) -> str:
    """Computes a deterministic SHA-256 hash for 0ms QA memory cache lookup."""
    norm_q = normalize_text(question_text)
    if options:
        norm_opts = sorted([normalize_text(o) for o in options if o is not None])
        combined = f"{norm_q}||{'|'.join(norm_opts)}"
    else:
        combined = norm_q
    return hashlib.sha256(combined.encode("utf-8")).hexdigest()


# ==============================================================================
# Post-Processing Verification Guardrail
# ==============================================================================

def extract_letter_or_number_index(text: str, max_options: int) -> Optional[int]:
    """
    Extracts zero-based option index from references like:
    'B', 'b', 'Option B', 'Choice B', 'Answer: B', 'B)', '(B)', 'B.', 'Option 2', '2'
    """
    if not text:
        return None
    clean = text.strip()

    # Match 'Option B', 'Choice B', 'Answer: B', '(B)', 'B)', 'B.', '^B$'
    m_letter = re.match(
        r"^(?:(?:option|choice|answer)\s*[:\-]?)?\s*\(?([a-z])[\.\)\:]?$",
        clean,
        re.IGNORECASE,
    )
    if m_letter:
        idx = ord(m_letter.group(1).lower()) - ord("a")
        if 0 <= idx < max_options:
            return idx

    # Match 'Option 2', 'Choice 1', 'Answer: 3'
    m_num = re.match(
        r"^(?:(?:option|choice|answer)\s*[:\-]?)?\s*\(?(\d+)[\.\)\:]?$",
        clean,
        re.IGNORECASE,
    )
    if m_num:
        num = int(m_num.group(1))
        # 1-based index (Option 1 -> 0)
        idx = num - 1
        if 0 <= idx < max_options:
            return idx

    return None


def strip_option_prefix(text: str) -> str:
    """Strips leading option numbering/lettering like 'A)', '1.', '(b)', 'B.'."""
    if not text:
        return ""
    # Strip markdown
    t = re.sub(r"[\*\_]+", "", text).strip()
    # Strip leading A) / B. / (c) / 1. / 1) / Option A:
    t = re.sub(
        r"^(?:(?:option|choice|answer)\s*[a-z0-9]?[\:\.\-]?\s*)?(?:\([a-z0-9]+\)|[a-z0-9]+[\.\)\:\-])\s*",
        "",
        t,
        flags=re.IGNORECASE,
    ).strip()
    return re.sub(r"\s+", " ", t).lower()


def extract_letter_from_reasoning(reasoning: Optional[str], num_options: int) -> Optional[int]:
    """
    Extracts explicit option letter declaration from chain-of-thought reasoning, e.g.:
    'Option C is correct because...', 'Therefore, option (C)...', 'Correct answer is C)'
    """
    if not reasoning:
        return None
    patterns = [
        r"\b(?:option|choice)\s+([A-D])\s+is\s+(?:the\s+)?correct\b",
        r"\b(?:correct\s+(?:answer|option|choice)\s+is\s+[:\-]?\s*\(?([A-D])\)?)\b",
        r"\b(?:therefore|hence|thus)[,\s]+(?:option|choice)?\s*\(?([A-D])\)?\s+is\s+(?:the\s+)?correct\b",
        r"\b(?:option|choice)\s+([A-D])\b",
    ]
    for p in patterns:
        m = re.search(p, reasoning, re.IGNORECASE)
        if m:
            letter = m.group(1).upper()
            idx = ord(letter) - ord('A')
            if 0 <= idx < num_options:
                return idx
    return None


def reconcile_options_exact(
    selected_indices: Optional[Union[List[int], int]],
    selected_options_exact: Optional[Union[List[str], str]],
    original_options: Optional[List[str]],
    reasoning: Optional[str] = None,
) -> Tuple[List[int], List[str]]:
    """
    Deterministic reconciler that cross-verifies LLM output against the original
    scraped Google Forms options. Handles:
    1. Exact matching (case-insensitive)
    2. Stripped prefix matching (ignores 'A)', 'B.', '(c)', etc.)
    3. Letter / Index reference matching ('Option B', 'B', 'Choice 2')
    4. Substring containment matching (min 5 chars)
    5. High-precision fuzzy matching (token sort ratio >= 65)
    6. Safe fallback to validated selected_indices
    7. Cross-verification with chain-of-thought reasoning
    """
    if not original_options:
        raw_idx = [selected_indices] if isinstance(selected_indices, int) else (selected_indices or [])
        raw_opts = [selected_options_exact] if isinstance(selected_options_exact, str) else (selected_options_exact or [])
        return raw_idx, raw_opts

    # Normalize inputs into clean lists (prevents iterating over characters if LLM returned a string)
    opts_to_check: List[str] = []
    if isinstance(selected_options_exact, list):
        opts_to_check = [str(x).strip() for x in selected_options_exact if x is not None and str(x).strip()]
    elif isinstance(selected_options_exact, str):
        if selected_options_exact.strip():
            opts_to_check = [selected_options_exact.strip()]
    elif selected_options_exact is not None:
        opts_to_check = [str(selected_options_exact).strip()]

    indices_to_check: List[int] = []
    if isinstance(selected_indices, list):
        indices_to_check = [x for x in selected_indices if isinstance(x, int)]
    elif isinstance(selected_indices, int):
        indices_to_check = [selected_indices]

    reconciled_options: List[str] = []
    reconciled_indices: List[int] = []

    # Pre-calculate normalized and stripped representations of original options
    norm_original = [strip_option_prefix(o) for o in original_options]

    # 1. Match from opts_to_check
    if opts_to_check:
        for opt in opts_to_check:
            if not opt or not str(opt).strip():
                continue
            cleaned = str(opt).strip()
            cleaned_lower = cleaned.lower()
            cleaned_stripped = strip_option_prefix(cleaned)

            # Step 1A: Exact case-insensitive match
            exact_match_idx = next(
                (i for i, o in enumerate(original_options) if o.strip().lower() == cleaned_lower),
                None,
            )
            if exact_match_idx is not None:
                matched_str = original_options[exact_match_idx]
                if matched_str not in reconciled_options:
                    reconciled_options.append(matched_str)
                    reconciled_indices.append(exact_match_idx)
                continue

            # Step 1B: Stripped prefix match (e.g. 'Testing systems...' vs 'B) Testing systems...')
            if cleaned_stripped:
                stripped_match_idx = next(
                    (i for i, s in enumerate(norm_original) if s and s == cleaned_stripped),
                    None,
                )
                if stripped_match_idx is not None:
                    matched_str = original_options[stripped_match_idx]
                    if matched_str not in reconciled_options:
                        reconciled_options.append(matched_str)
                        reconciled_indices.append(stripped_match_idx)
                    continue

            # Step 1C: Letter / Index reference (e.g. 'Option B', 'B', 'Choice 2', '(B)')
            letter_idx = extract_letter_or_number_index(cleaned, len(original_options))
            if letter_idx is not None:
                matched_str = original_options[letter_idx]
                if matched_str not in reconciled_options:
                    reconciled_options.append(matched_str)
                    reconciled_indices.append(letter_idx)
                continue

            # Step 1D: Substring match (min 5 chars to avoid short noise)
            if len(cleaned_stripped) >= 5:
                sub_idx = next(
                    (
                        i for i, s in enumerate(norm_original)
                        if s and len(s) >= 5 and (cleaned_stripped in s or s in cleaned_stripped)
                    ),
                    None,
                )
                if sub_idx is not None:
                    matched_str = original_options[sub_idx]
                    if matched_str not in reconciled_options:
                        reconciled_options.append(matched_str)
                        reconciled_indices.append(sub_idx)
                    continue

            # Step 1E: Fuzzy match against original options and stripped options
            extracted = process.extractOne(
                cleaned,
                original_options,
                scorer=fuzz.token_sort_ratio,
            )
            if extracted and extracted[1] >= 65:
                matched_str = extracted[0]
                idx = extracted[2]
                if matched_str not in reconciled_options:
                    reconciled_options.append(matched_str)
                    reconciled_indices.append(idx)
                continue

            if cleaned_stripped:
                extracted_stripped = process.extractOne(
                    cleaned_stripped,
                    norm_original,
                    scorer=fuzz.token_sort_ratio,
                )
                if extracted_stripped and extracted_stripped[1] >= 65:
                    idx = extracted_stripped[2]
                    matched_str = original_options[idx]
                    if matched_str not in reconciled_options:
                        reconciled_options.append(matched_str)
                        reconciled_indices.append(idx)
                    continue

    # 2. If options still empty, fallback to indices_to_check
    if not reconciled_options and indices_to_check:
        for idx in indices_to_check:
            if isinstance(idx, int) and 0 <= idx < len(original_options):
                matched_str = original_options[idx]
                if matched_str not in reconciled_options:
                    reconciled_options.append(matched_str)
                    reconciled_indices.append(idx)

    # 3. Synchronize indices with reconciled options
    if not reconciled_indices and reconciled_options:
        for opt in reconciled_options:
            if opt in original_options:
                reconciled_indices.append(original_options.index(opt))

    # 4. Cross-Verification with Chain-of-Thought Reasoning
    if reasoning and original_options:
        reasoning_idx = extract_letter_from_reasoning(reasoning, len(original_options))
        if reasoning_idx is not None:
            # If the reasoning explicitly proves a choice that matches the LLM's selected_indices,
            # or if the LLM's selected_options_exact hallucinated a different string,
            # prioritize the reasoning alignment:
            if reasoning_idx in indices_to_check or not reconciled_indices:
                reconciled_indices = [reasoning_idx]
                reconciled_options = [original_options[reasoning_idx]]

    return reconciled_indices, reconciled_options


# ==============================================================================
# Tier 0: Sub-2ms Deterministic & Fuzzy Matcher
# ==============================================================================

async def tier_0_fuzzy_match(
    question_text: str,
    input_type: Optional[str],
    options: Optional[List[str]],
    profiles: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """
    Tier 0 Matcher:
    - Normalizes question label
    - Strips conversational filler phrases
    - Supports slash-separated alternatives (e.g. 'Branch / Stream', 'Hosteller / Day Scholar')
    - Fuzzy matches against user_profile field_keys and aliases
    - If score >= 88:
        - Text fields return stored field_value immediately
        - Option fields (Radio/Dropdown) match profile value to the exact matching option
    """
    norm_q = normalize_text(question_text)
    if not norm_q:
        return None

    # Build collection of query representations (full, stripped filler, and slash-separated tokens)
    query_variants = [norm_q, strip_conversational_filler(norm_q)]
    if "/" in question_text:
        for part in question_text.split("/"):
            p_norm = normalize_text(part)
            if p_norm and len(p_norm) >= 2:
                query_variants.append(p_norm)
                query_variants.append(strip_conversational_filler(p_norm))

    def get_max_score(target: str) -> float:
        if not target:
            return 0.0
        return max(fuzz.token_sort_ratio(qv, target) for qv in query_variants)

    best_match_profile: Optional[Dict[str, Any]] = None
    best_score: float = 0.0
    best_matched_term: str = ""

    for prof in profiles:
        # 1. Compare field_key (e.g. 'register_number' -> 'register number')
        key_as_phrase = prof["field_key"].replace("_", " ")
        score_key = get_max_score(key_as_phrase)
        if score_key > best_score:
            best_score = score_key
            best_match_profile = prof
            best_matched_term = key_as_phrase

        # 2. Compare display_name
        disp_norm = normalize_text(prof["display_name"])
        score_disp = get_max_score(disp_norm)
        if score_disp > best_score:
            best_score = score_disp
            best_match_profile = prof
            best_matched_term = prof["display_name"]

        # 3. Compare all aliases
        for alias in prof.get("aliases", []):
            norm_alias = normalize_text(alias)
            score_alias = get_max_score(norm_alias)
            if score_alias > best_score:
                best_score = score_alias
                best_match_profile = prof
                best_matched_term = alias

    # Evaluate match threshold
    if best_match_profile and best_score >= 88.0:
        field_value = str(best_match_profile.get("field_value", ""))

        # Case A: Text input field (No options)
        clean_input_type = (input_type or "text").lower().strip()
        is_text_field = clean_input_type in (
            "text", "email", "tel", "date", "number", "paragraph", "time"
        ) or not options

        if is_text_field:
            return {
                "tier_used": "TIER_0_FUZZY",
                "category": "PROFILE_KNOWN",
                "answer_value": field_value,
                "selected_options_exact": [],
                "selected_indices": [],
                "confidence": min(round(best_score / 100.0, 4), 0.99),
                "reasoning": f"Exact fuzzy match against profile '{best_match_profile['display_name']}' (matched: '{best_matched_term}', score: {best_score:.1f}%)",
                "source_model": "deterministic_fuzzy_matcher",
                "suggested_key": None,
                "cached": False,
            }

        # Case B: Multiple choice / dropdown options present for a profile field
        if options:
            matched_option, opt_idx, opt_score = match_profile_value_to_options(
                field_value=field_value,
                aliases=best_match_profile.get("aliases", []),
                options=options,
            )
            if matched_option and opt_score >= 80.0:
                return {
                    "tier_used": "TIER_0_FUZZY",
                    "category": "PROFILE_KNOWN",
                    "answer_value": matched_option,
                    "selected_options_exact": [matched_option],
                    "selected_indices": [opt_idx],
                    "confidence": min(round(opt_score / 100.0, 4), 0.98),
                    "reasoning": (
                        f"Mapped profile field '{best_match_profile['display_name']}' ({field_value}) "
                        f"to option '{matched_option}' (score: {opt_score:.1f}%)"
                    ),
                    "source_model": "deterministic_fuzzy_matcher",
                    "suggested_key": None,
                    "cached": False,
                }

    return None


def match_profile_value_to_options(
    field_value: str,
    aliases: List[str],
    options: List[str],
) -> Tuple[Optional[str], int, float]:
    """Matches a user's stored profile value or alias against a list of options."""
    val_norm = normalize_text(field_value)
    best_option: Optional[str] = None
    best_idx: int = -1
    best_score: float = 0.0

    for idx, opt in enumerate(options):
        opt_norm = normalize_text(opt)

        # 1. Exact equality
        if val_norm and opt_norm and val_norm == opt_norm:
            return opt, idx, 100.0

        # 2. Substring matching (e.g., 'CSE' in 'Computer Science and Engineering (CSE)')
        if (len(val_norm) >= 2 and val_norm in opt_norm) or (len(opt_norm) >= 3 and opt_norm in val_norm):
            score = 95.0
            if score > best_score:
                best_score = score
                best_option = opt
                best_idx = idx

        # 3. Fuzzy ratio with field value
        score_val = fuzz.token_set_ratio(val_norm, opt_norm)
        if score_val > best_score:
            best_score = score_val
            best_option = opt
            best_idx = idx

        # 4. Check against profile aliases
        for alias in aliases:
            a_norm = normalize_text(alias)
            if a_norm and ((a_norm in opt_norm) or (opt_norm in a_norm)):
                score_alias = 92.0
                if score_alias > best_score:
                    best_score = score_alias
                    best_option = opt
                    best_idx = idx

    return best_option, best_idx, best_score


async def tier_0_cache_lookup(
    question_text: str,
    options: Optional[List[str]],
) -> Optional[Dict[str, Any]]:
    """Instant 0ms lookup in SQLite qa_memory_cache table."""
    q_hash = compute_qa_hash(question_text, options)
    cached = await db_get_qa_by_hash(q_hash)
    if not cached:
        return None

    correct_answer = cached["correct_answer"]
    raw_options = options or []

    # Reconcile with current options
    if isinstance(correct_answer, list):
        indices, exact_opts = reconcile_options_exact(None, correct_answer, raw_options)
        ans_val = exact_opts if exact_opts else correct_answer
    elif isinstance(correct_answer, str):
        indices, exact_opts = reconcile_options_exact(None, [correct_answer], raw_options)
        ans_val = exact_opts[0] if exact_opts else correct_answer
    else:
        indices, exact_opts = [], []
        ans_val = correct_answer

    return {
        "tier_used": "TIER_0_CACHE",
        "category": "ACADEMIC_QUIZ",
        "answer_value": ans_val,
        "selected_options_exact": exact_opts,
        "selected_indices": indices,
        "confidence": cached["confidence"],
        "reasoning": f"[0ms Cache Hit] {cached.get('reasoning') or 'Verified previous solution.'}",
        "source_model": cached["source_model"],
        "suggested_key": None,
        "cached": True,
    }


# ==============================================================================
# Tier 1: Local Ollama 3B Engine Invocation
# ==============================================================================

async def _resolve_ollama_model(preferred_model: str) -> str:
    """
    Resolves requested model name against actual installed tags in Ollama.
    Handles tag variations like 'llama3.2:3b' -> 'llama3.2:latest' or 'moondream' -> 'moondream:latest'.
    """
    if not preferred_model:
        return preferred_model

    settings = get_settings()
    tags_url = f"{settings.OLLAMA_BASE_URL.rstrip('/')}/api/tags"
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(tags_url)
            if resp.status_code == 200:
                installed_models = [
                    m.get("name") for m in resp.json().get("models", []) if m.get("name")
                ]
                # 1. Exact match
                if preferred_model in installed_models:
                    return preferred_model

                # 2. Tag with :latest (e.g. 'llama3.2:3b' or 'llama3.2' -> 'llama3.2:latest')
                base_pref = preferred_model.split(":")[0].strip().lower()
                latest_tag = f"{base_pref}:latest"
                if latest_tag in installed_models:
                    return latest_tag

                # 3. Direct match without tag
                for inst in installed_models:
                    if inst.lower() == base_pref or inst.lower() == latest_tag:
                        return inst
    except Exception as exc:
        logger.debug("Failed to resolve Ollama model tag: %s", exc)

    return preferred_model


async def _call_ollama_chat(
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout: float = 30.0,
) -> Optional[Dict[str, Any]]:
    """
    Calls local Ollama chat API with strict JSON format enforcement.
    Safely strips potential markdown code fences from response body.
    """
    settings = get_settings()
    endpoint = f"{settings.OLLAMA_BASE_URL.rstrip('/')}/api/chat"

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "format": "json",
        "stream": False,
        "options": {
            "temperature": 0.1,
            "num_ctx": 4096,
        },
    }

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(endpoint, json=payload)
            if resp.status_code != 200:
                logger.warning(
                    "Ollama model '%s' returned HTTP %d: %s",
                    model,
                    resp.status_code,
                    resp.text[:120],
                )
                return None

            data = resp.json()
            content = data.get("message", {}).get("content", "").strip()

            # Clean markdown code blocks if model wrapped JSON
            if content.startswith("```"):
                content = re.sub(r"^```(?:json)?\s*", "", content)
                content = re.sub(r"\s*```$", "", content).strip()

            return json.loads(content)

    except json.JSONDecodeError as jde:
        logger.warning("Ollama model '%s' output was not valid JSON: %s", model, jde)
        return None
    except Exception as exc:
        logger.warning("Ollama chat invocation error on model '%s': %s", model, exc)
        return None


async def call_local_ollama_with_fallback(
    system_prompt: str,
    user_prompt: str,
) -> Tuple[Optional[Dict[str, Any]], str]:
    """
    Attempts PRIMARY_LOCAL_MODEL (qwen2.5:3b), then FALLBACK_LOCAL_MODEL (llama3.2:3b),
    resolving tags against Ollama and falling back gracefully.
    """
    settings = get_settings()
    if not settings.OLLAMA_BASE_URL or not settings.OLLAMA_BASE_URL.strip():
        return None, ""

    # Fast-fail connectivity check so cloud deployments escalate to Groq/Gemini immediately
    installed_models: List[str] = []
    try:
        tags_url = f"{settings.OLLAMA_BASE_URL.rstrip('/')}/api/tags"
        async with httpx.AsyncClient(timeout=1.5) as client:
            r = await client.get(tags_url)
            if r.status_code == 200:
                installed_models = [m.get("name") for m in r.json().get("models", []) if m.get("name")]
            else:
                return None, ""
    except Exception as tag_err:
        logger.debug("Ollama unavailable (%s); escalating directly to Cloud AI.", tag_err)
        return None, ""

    raw_candidates = [settings.PRIMARY_LOCAL_MODEL, settings.FALLBACK_LOCAL_MODEL]
    candidates: List[str] = []

    for rc in raw_candidates:
        if rc:
            resolved = await _resolve_ollama_model(rc)
            if resolved and resolved not in candidates:
                candidates.append(resolved)

    for model_name in candidates:
        if not model_name:
            continue
        result = await _call_ollama_chat(model_name, system_prompt, user_prompt)
        if result is not None:
            return result, model_name

    # Check installed models dynamically if primary/fallback failed
    for installed in installed_models:
        if installed not in candidates:
            logger.info("Attempting discovered local Ollama fallback model: %s", installed)
            res = await _call_ollama_chat(installed, system_prompt, user_prompt)
            if res is not None:
                return res, installed

    return None, ""


# ==============================================================================
# Tier 1 Method A: Analyze & Route Question
# ==============================================================================

CLASSIFIER_SYSTEM_PROMPT = """You are an ultra-fast enterprise form field classifier.
Classify the given question into one of three strict categories:
1. "PROFILE_KNOWN": Personal, academic, contact, or student identity question whose answer can be derived from the user's provided profile dictionary. If options exist, map to the EXACT option string.
2. "PROFILE_MISSING": An identity, demographic, or personal question (e.g., Aadhaar Number, Father's Name, GitHub Link, T-Shirt Size, Parent Contact) that belongs to the user's profile but is NOT present in the provided profile dictionary. Provide a snake_case key in "suggested_key".
3. "ACADEMIC_QUIZ": Any 1-mark subject question, computer science problem, math/aptitude test, grammar question, or general knowledge MCQ.

You must reply with ONLY a single valid JSON object following this exact schema:
{
  "classification": "PROFILE_KNOWN" | "PROFILE_MISSING" | "ACADEMIC_QUIZ",
  "matched_profile_key": "key_from_profile_or_null",
  "suggested_key": "suggested_snake_case_key_or_null",
  "selected_option": "Exact option string if options exist and PROFILE_KNOWN else null",
  "selected_index": 0,
  "confidence": 0.95,
  "reasoning": "Short 1-sentence explanation"
}"""


IDENTITY_MISSING_KEYWORDS = [
    "father", "mother", "guardian", "parent", "aadhaar", "pan card", "voter id",
    "passport", "github", "linkedin", "portfolio", "shirt size", "t-shirt", "size",
    "pin code", "pincode", "postal code", "zip code", "permanent address",
    "communication address", "residential address", "nationality", "caste", "community",
    "religion", "cgpa", "10th", "12th", "hsc", "sslc", "percentage", "mark sheet",
]


def any_option_matches_profile(options: List[str], profile_dict: Dict[str, Any]) -> bool:
    """Checks whether any MCQ choice corresponds to a known user profile field."""
    for opt in options:
        opt_norm = normalize_text(opt)
        if len(opt_norm) < 2:
            continue
        for prof in profile_dict.values():
            val_norm = normalize_text(prof.get("field_value", ""))
            if val_norm and (val_norm == opt_norm or (len(val_norm) >= 3 and re.search(rf"\b{re.escape(val_norm)}\b", opt_norm))):
                return True
            for alias in prof.get("aliases", []):
                a_norm = normalize_text(alias)
                if a_norm and len(a_norm) >= 2 and (a_norm == opt_norm or re.search(rf"\b{re.escape(a_norm)}\b", opt_norm)):
                    return True
    return False


async def tier_1_analyze_and_route(
    question_text: str,
    options: Optional[List[str]],
    profile_dict: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Classifies question category and maps profile fields if applicable."""
    norm_q = normalize_text(question_text)

    # If options exist and none correspond to user profile fields, it's definitely an ACADEMIC_QUIZ
    if options and len(options) > 0:
        if not any_option_matches_profile(options, profile_dict):
            return {
                "category": "ACADEMIC_QUIZ",
                "confidence": 0.95,
                "reasoning": "Options do not correlate with any user profile identity fields.",
                "source_model": "deterministic_router",
            }

    # Fast deterministic heuristic for well-known identity fields missing from profile
    if not options:
        for kw in IDENTITY_MISSING_KEYWORDS:
            if kw in norm_q:
                clean_suggested = norm_q.replace("/", " ").replace("-", " ")
                clean_suggested = re.sub(r"[^a-z0-9\s]", "", clean_suggested)
                tokens = [t for t in clean_suggested.split() if t not in ("name", "of", "the", "your", "enter", "or")]
                key_name = "_".join(tokens[:3]) if tokens else kw.replace(" ", "_")
                if not key_name.endswith("name") and "name" in norm_q:
                    key_name = f"{key_name}_name"
                return {
                    "tier_used": "TIER_0_HEURISTIC",
                    "category": "PROFILE_MISSING",
                    "answer_value": "",
                    "selected_options_exact": [],
                    "selected_indices": [],
                    "confidence": 0.95,
                    "reasoning": f"Recognized missing identity/demographic field containing '{kw}'.",
                    "source_model": "identity_heuristic",
                    "suggested_key": key_name,
                    "cached": False,
                }

    profile_summary = {
        k: f"{v.get('display_name')}: {v.get('field_value')}"
        for k, v in profile_dict.items()
    }

    user_prompt = json.dumps(
        {
            "question_text": question_text,
            "options": options or [],
            "available_user_profile": profile_summary,
        },
        indent=2,
    )

    result, model_used = await call_local_ollama_with_fallback(
        CLASSIFIER_SYSTEM_PROMPT,
        user_prompt,
    )
    if not result:
        return None

    classification = result.get("classification", "ACADEMIC_QUIZ")
    confidence = float(result.get("confidence", 0.85))
    reasoning = result.get("reasoning", "")
    suggested_key = result.get("suggested_key")

    if classification == "PROFILE_KNOWN":
        matched_key = result.get("matched_profile_key")
        field_val = profile_dict.get(matched_key, {}).get("field_value", "")

        selected_opt = result.get("selected_option")
        sel_idx = result.get("selected_index")

        if options and (selected_opt or sel_idx is not None):
            indices, exact_opts = reconcile_options_exact(
                [sel_idx] if isinstance(sel_idx, int) else None,
                [selected_opt] if selected_opt else None,
                options,
            )
            ans_val = exact_opts[0] if exact_opts else field_val
        else:
            ans_val = field_val
            indices, exact_opts = [], []

        return {
            "tier_used": "TIER_1_LOCAL_3B",
            "category": "PROFILE_KNOWN",
            "answer_value": ans_val,
            "selected_options_exact": exact_opts,
            "selected_indices": indices,
            "confidence": confidence,
            "reasoning": reasoning or f"Classified as known profile field '{matched_key}'",
            "source_model": model_used,
            "suggested_key": None,
            "cached": False,
        }

    elif classification == "PROFILE_MISSING":
        return {
            "tier_used": "TIER_1_LOCAL_3B",
            "category": "PROFILE_MISSING",
            "answer_value": "",
            "selected_options_exact": [],
            "selected_indices": [],
            "confidence": confidence,
            "reasoning": reasoning or "Missing identity profile attribute.",
            "source_model": model_used,
            "suggested_key": suggested_key or normalize_text(question_text).replace(" ", "_"),
            "cached": False,
        }

    # ACADEMIC_QUIZ
    return {
        "category": "ACADEMIC_QUIZ",
        "confidence": confidence,
        "reasoning": reasoning,
        "source_model": model_used,
    }


# ==============================================================================
# Tier 1 Method B: Solve MCQ Question
# ==============================================================================

MCQ_SOLVER_SYSTEM_PROMPT = """You are an expert autonomous Google Forms MCQ and academic quiz solver with deep mastery across Computer Science, Cybersecurity, Networking, Software Engineering, and General Aptitude.

Strict Verification & Solving Rules:
1. Academic Truth: Identify the single factually, academically, and technically correct option based on standard textbooks and verified definitions.
2. Cybersecurity / Computer Science Core Rules:
   - "Ethical Hacking" (White Hat Hacking) is ALWAYS the legal, authorized testing of computer systems and networks to discover security weaknesses and vulnerabilities. It is NEVER stealing confidential data, creating computer viruses, or damaging networks.
   - Penetration Testing / Ethical Hacking / System Hardening always aims to identify, fix, and protect against security flaws.
3. Option Elimination: Methodically eliminate wrong, malicious, or distractor choices in your step_by_step_verification before picking the correct answer.
4. Verbatim Copy: You MUST copy the exact chosen option text verbatim from the provided options list into "selected_options_exact".
5. Index Matching: Set "selected_indices" to the zero-based index of the chosen option in the options array (0 for 1st option, 1 for 2nd option, 2 for 3rd option, 3 for 4th option).
6. High Confidence: Return a calibrated confidence score between 0.70 and 1.00 for verified answers.

Reply ONLY with a single valid JSON object following this exact schema:
{
  "step_by_step_verification": "Concise 1-2 sentence logical explanation proving why the chosen option is correct and eliminating distractor choices",
  "selected_indices": [1],
  "selected_options_exact": ["Exact Option Text Copied Verbatim From Options List"],
  "short_text_answer": "Exact answer text if question is fill-in-the-blank or short text",
  "confidence": 0.98
}"""


async def tier_1_solve_mcq(
    question_text: str,
    options: Optional[List[str]],
    input_type: Optional[str],
    visual_context: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Solves academic questions using local 3B model with Chain-of-Thought JSON schema."""
    user_payload: Dict[str, Any] = {
        "question": question_text,
        "options": options or [],
        "input_type": input_type or "radio",
    }
    if visual_context:
        user_payload["visual_diagram_context"] = visual_context

    user_prompt = json.dumps(user_payload, indent=2)

    result, model_used = await call_local_ollama_with_fallback(
        MCQ_SOLVER_SYSTEM_PROMPT,
        user_prompt,
    )
    if not result:
        return None

    raw_indices = result.get("selected_indices", [])
    raw_options = result.get("selected_options_exact", [])
    short_text = result.get("short_text_answer", "")
    confidence = float(result.get("confidence", 0.70))
    reasoning = result.get("step_by_step_verification", "")

    # Apply Post-Processing Verification Guardrail
    reconciled_indices, reconciled_options = reconcile_options_exact(
        raw_indices,
        raw_options,
        options,
        reasoning=reasoning,
    )

    if options:
        answer_val = reconciled_options if len(reconciled_options) > 1 else (reconciled_options[0] if reconciled_options else short_text)
    else:
        answer_val = short_text or (raw_options[0] if raw_options else "")

    return {
        "tier_used": "TIER_1_LOCAL_3B",
        "category": "ACADEMIC_QUIZ",
        "answer_value": answer_val,
        "selected_options_exact": reconciled_options,
        "selected_indices": reconciled_indices,
        "confidence": confidence,
        "reasoning": reasoning,
        "source_model": model_used,
        "suggested_key": None,
        "cached": False,
    }


# ==============================================================================
# Tier 2: Multi-Modal Vision & Cloud Fallback
# ==============================================================================

async def extract_visual_context_from_images(
    image_urls: List[str],
) -> Optional[str]:
    """
    Downloads or decodes attached question images and queries Ollama's moondream
    or Gemini Vision to extract diagram/code text before MCQ reasoning.
    """
    if not image_urls:
        return None

    settings = get_settings()
    b64_images: List[str] = []

    async with httpx.AsyncClient(timeout=10.0) as client:
        for url in image_urls:
            try:
                if url.startswith("data:image"):
                    # Extract base64 payload from data URI
                    parts = url.split(",", 1)
                    if len(parts) == 2:
                        b64_images.append(parts[1])
                elif url.startswith("http://") or url.startswith("https://"):
                    resp = await client.get(url)
                    if resp.status_code == 200:
                        b64_str = base64.b64encode(resp.content).decode("utf-8")
                        b64_images.append(b64_str)
            except Exception as img_err:
                logger.warning("Failed to download or decode question image: %s", img_err)

    if not b64_images:
        return None

    # Query Ollama Vision (moondream)
    try:
        vision_endpoint = f"{settings.OLLAMA_BASE_URL.rstrip('/')}/api/generate"
        payload = {
            "model": settings.VISION_LOCAL_MODEL,
            "prompt": "Carefully transcribe and describe all text, equations, code, diagrams, or question details visible in this image.",
            "images": [b64_images[0]],
            "stream": False,
        }
        async with httpx.AsyncClient(timeout=25.0) as client:
            res = await client.post(vision_endpoint, json=payload)
            if res.status_code == 200:
                visual_text = res.json().get("response", "").strip()
                logger.info("Visual context successfully extracted via %s", settings.VISION_LOCAL_MODEL)
                return visual_text
    except Exception as vision_err:
        logger.warning("Local vision extraction failed: %s", vision_err)

    return None


async def call_cloud_fallback(
    question_text: str,
    options: Optional[List[str]],
    input_type: Optional[str],
    visual_context: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Escalates low-confidence or failed local reasoning to Groq (Llama 3.3 70B)
    or Google Gemini 2.5 Flash via REST endpoints.
    """
    settings = get_settings()

    user_prompt_data: Dict[str, Any] = {
        "question": question_text,
        "options": options or [],
        "input_type": input_type or "radio",
    }
    if visual_context:
        user_prompt_data["visual_context"] = visual_context
    user_prompt_str = json.dumps(user_prompt_data, indent=2)

    # 1. Groq Cloud Fallback
    if settings.GROQ_API_KEY and settings.GROQ_API_KEY.strip():
        try:
            logger.info("Escalating question to Groq Cloud (llama-3.3-70b-versatile)...")
            headers = {
                "Authorization": f"Bearer {settings.GROQ_API_KEY.strip()}",
                "Content-Type": "application/json",
            }
            body = {
                "model": "llama-3.3-70b-versatile",
                "messages": [
                    {"role": "system", "content": MCQ_SOLVER_SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt_str},
                ],
                "response_format": {"type": "json_object"},
                "temperature": 0.1,
            }
            async with httpx.AsyncClient(timeout=15.0) as client:
                res = await client.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=body)
                if res.status_code == 200:
                    data = res.json()
                    content = data["choices"][0]["message"]["content"]
                    result = json.loads(content)
                    raw_indices = result.get("selected_indices", [])
                    raw_options = result.get("selected_options_exact", [])
                    reconciled_indices, reconciled_options = reconcile_options_exact(
                        raw_indices, raw_options, options
                    )
                    ans_val = (
                        reconciled_options if len(reconciled_options) > 1
                        else (reconciled_options[0] if reconciled_options else result.get("short_text_answer", ""))
                    )
                    return {
                        "tier_used": "TIER_2_CLOUD_GROQ",
                        "category": "ACADEMIC_QUIZ",
                        "answer_value": ans_val,
                        "selected_options_exact": reconciled_options,
                        "selected_indices": reconciled_indices,
                        "confidence": float(result.get("confidence", 0.98)),
                        "reasoning": result.get("step_by_step_verification", ""),
                        "source_model": "groq/llama-3.3-70b-versatile",
                        "suggested_key": None,
                        "cached": False,
                    }
                else:
                    logger.warning("Groq API error HTTP %d: %s", res.status_code, res.text[:120])
        except Exception as groq_err:
            logger.warning("Groq fallback exception: %s", groq_err)

    # 2. Google Gemini Cloud Fallback
    if settings.GEMINI_API_KEY and settings.GEMINI_API_KEY.strip():
        for gemini_model in ["gemini-2.5-flash", "gemini-1.5-flash"]:
            try:
                logger.info("Escalating question to Google Gemini Cloud (%s)...", gemini_model)
                gemini_url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{gemini_model}:generateContent?key={settings.GEMINI_API_KEY.strip()}"
                )
                headers = {"Content-Type": "application/json"}
                body = {
                    "contents": [
                        {
                            "role": "user",
                            "parts": [
                                {"text": f"{MCQ_SOLVER_SYSTEM_PROMPT}\n\nQuestion Input:\n{user_prompt_str}"}
                            ],
                        }
                    ],
                    "generationConfig": {
                        "response_mime_type": "application/json",
                        "temperature": 0.1,
                    },
                }
                async with httpx.AsyncClient(timeout=15.0) as client:
                    res = await client.post(gemini_url, headers=headers, json=body)
                    if res.status_code == 200:
                        data = res.json()
                        raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
                        result = json.loads(raw_text)
                        raw_indices = result.get("selected_indices", [])
                        raw_options = result.get("selected_options_exact", [])
                        reconciled_indices, reconciled_options = reconcile_options_exact(
                            raw_indices, raw_options, options
                        )
                        ans_val = (
                            reconciled_options if len(reconciled_options) > 1
                            else (reconciled_options[0] if reconciled_options else result.get("short_text_answer", ""))
                        )
                        return {
                            "tier_used": "TIER_2_CLOUD_GEMINI",
                            "category": "ACADEMIC_QUIZ",
                            "answer_value": ans_val,
                            "selected_options_exact": reconciled_options,
                            "selected_indices": reconciled_indices,
                            "confidence": float(result.get("confidence", 0.96)),
                            "reasoning": result.get("step_by_step_verification", ""),
                            "source_model": f"gemini/{gemini_model}",
                            "suggested_key": None,
                            "cached": False,
                        }
                    else:
                        logger.warning("Gemini API error HTTP %d: %s", res.status_code, res.text[:120])
            except Exception as gemini_err:
                logger.warning("Gemini fallback exception on %s: %s", gemini_model, gemini_err)

    return None


# ==============================================================================
# Unified 3-Tier AI Orchestrator
# ==============================================================================

async def evaluate_question(
    question_text: str,
    options: Optional[List[str]] = None,
    input_type: Optional[str] = "text",
    image_urls: Optional[List[str]] = None,
    force_tier: Optional[str] = None,
) -> QuestionEvaluationResponse:
    """
    Main entry point for evaluating and solving a Google Forms field or quiz question.
    Coordinates Tier 0 -> Tier 1 -> Tier 2 with zero hangs and strict output guarantees.
    """
    start_time = time.perf_counter()
    settings = get_settings()

    clean_question = question_text.strip()
    raw_options = [o.strip() for o in options] if options else None

    # -------------------------------------------------------------------------
    # TIER 0: Instant Deterministic & Fuzzy Matcher (< 2ms)
    # -------------------------------------------------------------------------
    if not force_tier or force_tier.lower() == "tier_0":
        # Check SQLite QA memory cache first for instant repeat-question hit
        cache_hit = await tier_0_cache_lookup(clean_question, raw_options)
        if cache_hit:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            return QuestionEvaluationResponse(
                latency_ms=elapsed_ms,
                **cache_hit,
            )

        # Check User Profile Fuzzy Matcher
        all_profiles = await db_get_all_profiles()
        profile_match = await tier_0_fuzzy_match(
            question_text=clean_question,
            input_type=input_type,
            options=raw_options,
            profiles=all_profiles,
        )
        if profile_match:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            return QuestionEvaluationResponse(
                latency_ms=elapsed_ms,
                **profile_match,
            )

        # If user explicitly requested only Tier 0
        if force_tier and force_tier.lower() == "tier_0":
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            return QuestionEvaluationResponse(
                tier_used="TIER_0_NO_MATCH",
                category="PROFILE_MISSING",
                answer_value="",
                selected_options_exact=[],
                selected_indices=[],
                confidence=0.0,
                reasoning="No deterministic or fuzzy profile match found in Tier 0.",
                source_model="fuzzy_matcher",
                suggested_key=normalize_text(clean_question).replace(" ", "_"),
                cached=False,
                latency_ms=elapsed_ms,
            )

    # -------------------------------------------------------------------------
    # TIER 2 Multi-Modal Vision Pre-processing (if images attached)
    # -------------------------------------------------------------------------
    visual_context: Optional[str] = None
    if image_urls and len(image_urls) > 0:
        visual_context = await extract_visual_context_from_images(image_urls)

    # -------------------------------------------------------------------------
    # TIER 1: Local Ollama 3B Classifier & MCQ Solver
    # -------------------------------------------------------------------------
    # Load profile dictionary for 3B classification
    all_profiles = await db_get_all_profiles()
    profile_dict = {p["field_key"]: p for p in all_profiles}

    # Step 1: Classify question type
    classified = await tier_1_analyze_and_route(clean_question, raw_options, profile_dict)

    if classified and classified.get("category") in ("PROFILE_KNOWN", "PROFILE_MISSING"):
        elapsed_ms = int((time.perf_counter() - start_time) * 1000)
        return QuestionEvaluationResponse(
            latency_ms=elapsed_ms,
            **classified,
        )

    # Step 2: Solve Academic Quiz / Subjective / Technical MCQ
    solution: Optional[Dict[str, Any]] = None

    if not force_tier or force_tier.lower() == "tier_1":
        solution = await tier_1_solve_mcq(
            question_text=clean_question,
            options=raw_options,
            input_type=input_type,
            visual_context=visual_context,
        )

    # -------------------------------------------------------------------------
    # TIER 2: Cloud Fallback (Groq / Gemini)
    # -------------------------------------------------------------------------
    needs_cloud_fallback = (
        solution is None
        or solution.get("confidence", 0.0) < settings.CONFIDENCE_THRESHOLD
        or (force_tier and force_tier.lower() == "tier_2")
    )

    if needs_cloud_fallback:
        cloud_solution = await call_cloud_fallback(
            question_text=clean_question,
            options=raw_options,
            input_type=input_type,
            visual_context=visual_context,
        )
        if cloud_solution:
            solution = cloud_solution

    # -------------------------------------------------------------------------
    # Final Result & Auto-Caching to SQLite
    # -------------------------------------------------------------------------
    if solution:
        # Cache solved academic questions with good confidence
        if solution.get("category") == "ACADEMIC_QUIZ" and solution.get("confidence", 0.0) >= 0.70:
            try:
                q_hash = compute_qa_hash(clean_question, raw_options)
                await db_upsert_qa_cache(
                    question_hash=q_hash,
                    question_text=clean_question,
                    options=raw_options or [],
                    correct_answer=solution["answer_value"],
                    reasoning=solution.get("reasoning"),
                    source_model=solution.get("source_model", "ai_engine"),
                    confidence=solution.get("confidence", 0.8),
                )
                solution["cached"] = True
            except Exception as cache_err:
                logger.warning("Could not auto-cache solved question: %s", cache_err)

        elapsed_ms = int((time.perf_counter() - start_time) * 1000)
        return QuestionEvaluationResponse(
            latency_ms=elapsed_ms,
            **solution,
        )

    # Manual fallback if all automated tiers are unable to reach a resolution
    elapsed_ms = int((time.perf_counter() - start_time) * 1000)
    return QuestionEvaluationResponse(
        tier_used="MANUAL_FALLBACK",
        category="ACADEMIC_QUIZ",
        answer_value="",
        selected_options_exact=[],
        selected_indices=[],
        confidence=0.0,
        reasoning="All AI tiers timed out or were unable to confidently resolve question.",
        source_model="none",
        suggested_key=None,
        cached=False,
        latency_ms=elapsed_ms,
    )
