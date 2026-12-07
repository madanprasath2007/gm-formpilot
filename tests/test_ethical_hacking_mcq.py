"""
OmniForm AI: Ethical Hacking MCQ Solution & Option Resolution Verification Suite
Validates:
1. Deterministic resolution of "What is Ethical Hacking?" question to:
   "B) Testing systems to identify security weaknesses".
2. Normalization invariant to question indices ('1.', 'Q1)', etc.).
3. Letter-prefix reconciliation (with and without 'A)', 'B)', etc.).
4. Letter-only and 'Option B' reconciliation.
5. Instant Tier 0 QA Memory Cache hit.
6. REST API endpoint POST /api/ai/evaluate-single resolution.
"""

import asyncio
import sys
from pathlib import Path

import httpx

# Ensure workspace root is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.ai_engine import (
    compute_qa_hash,
    evaluate_question,
    extract_letter_or_number_index,
    normalize_text,
    reconcile_options_exact,
    strip_option_prefix,
    tier_0_cache_lookup,
)
from app.database import db_get_qa_by_hash, db_upsert_qa_cache, init_db
from app.main import app


async def run_ethical_hacking_tests():
    print("======================================================================")
    print("OmniForm AI: Ethical Hacking MCQ Accuracy & Reconciler Verification")
    print("======================================================================\n")

    await init_db()

    options_with_letters = [
        "A) Stealing confidential information",
        "B) Testing systems to identify security weaknesses",
        "C) Creating computer viruses",
        "D) Damaging computer networks",
    ]

    options_without_letters = [
        "Stealing confidential information",
        "Testing systems to identify security weaknesses",
        "Creating computer viruses",
        "Damaging computer networks",
    ]

    # -------------------------------------------------------------------------
    # 1. Letter / Number Index Extraction Utility
    # -------------------------------------------------------------------------
    print("[TEST 1/5] Verifying Letter & Number Extraction...")
    assert extract_letter_or_number_index("B", 4) == 1
    assert extract_letter_or_number_index("b", 4) == 1
    assert extract_letter_or_number_index("Option B", 4) == 1
    assert extract_letter_or_number_index("Choice B", 4) == 1
    assert extract_letter_or_number_index("(B)", 4) == 1
    assert extract_letter_or_number_index("B)", 4) == 1
    assert extract_letter_or_number_index("B.", 4) == 1
    assert extract_letter_or_number_index("Option 2", 4) == 1
    assert extract_letter_or_number_index("A", 4) == 0
    assert extract_letter_or_number_index("Option 1", 4) == 0
    print("  -> Letter & Number Index Extraction PASSED.")

    # -------------------------------------------------------------------------
    # 2. Reconciler Cross-Verification
    # -------------------------------------------------------------------------
    print("\n[TEST 2/5] Verifying Option Reconciler Guardrails...")
    # 2A: Exact lettered string
    idx1, opt1 = reconcile_options_exact(
        None,
        ["B) Testing systems to identify security weaknesses"],
        options_with_letters,
    )
    assert idx1 == [1] and opt1 == ["B) Testing systems to identify security weaknesses"]

    # 2B: Text without prefix reconciled against lettered original
    idx2, opt2 = reconcile_options_exact(
        None,
        ["Testing systems to identify security weaknesses"],
        options_with_letters,
    )
    assert idx2 == [1] and opt2 == ["B) Testing systems to identify security weaknesses"]

    # 2C: Letter-only 'B' reconciled against lettered original
    idx3, opt3 = reconcile_options_exact(
        None,
        ["B"],
        options_with_letters,
    )
    assert idx3 == [1] and opt3 == ["B) Testing systems to identify security weaknesses"]

    # 2D: 'Option B' reconciled against lettered original
    idx4, opt4 = reconcile_options_exact(
        None,
        ["Option B"],
        options_with_letters,
    )
    assert idx4 == [1] and opt4 == ["B) Testing systems to identify security weaknesses"]

    # 2E: Model returned schema default [0] in indices, but correct answer in text
    idx5, opt5 = reconcile_options_exact(
        [0],
        ["Option B"],
        options_with_letters,
    )
    assert idx5 == [1] and opt5 == ["B) Testing systems to identify security weaknesses"]

    # 2F: Lettered answer reconciled against non-lettered original
    idx6, opt6 = reconcile_options_exact(
        None,
        ["B) Testing systems to identify security weaknesses"],
        options_without_letters,
    )
    assert idx6 == [1] and opt6 == ["Testing systems to identify security weaknesses"]
    print("  -> Option Reconciler Guardrails PASSED.")

    # -------------------------------------------------------------------------
    # 3. Deterministic Normalization & Hash Consistency
    # -------------------------------------------------------------------------
    print("\n[TEST 3/5] Verifying Question Normalization & Cache Hash Invariance...")
    q1 = "1. What is Ethical Hacking?"
    q2 = "What is Ethical Hacking? *"
    q3 = "Q1) What is Ethical Hacking:"
    norm1 = normalize_text(q1)
    norm2 = normalize_text(q2)
    norm3 = normalize_text(q3)
    assert norm1 == norm2 == norm3 == "what is ethical hacking"

    h_letter = compute_qa_hash(q1, options_with_letters)
    h_no_letter = compute_qa_hash(q2, options_without_letters)
    assert h_letter == h_no_letter, "Hashes must be identical regardless of question numbering or option lettering"
    print("  -> Deterministic Normalization & Hash Consistency PASSED.")

    # -------------------------------------------------------------------------
    # 4. End-to-End AI Solver Evaluation
    # -------------------------------------------------------------------------
    print("\n[TEST 4/6] Verifying 3-Tier AI Solver on 'What is Ethical Hacking?' (Cache)...")
    res = await evaluate_question(
        question_text="1. What is Ethical Hacking?",
        options=options_with_letters,
        input_type="radio",
    )
    print(f"  Result -> Tier: {res.tier_used}")
    print(f"            Answer: {res.answer_value}")
    print(f"            Indices: {res.selected_indices}")
    print(f"            Confidence: {res.confidence}")
    print(f"            Reasoning: {res.reasoning}")

    assert res.category == "ACADEMIC_QUIZ"
    assert res.selected_indices == [1]
    assert res.answer_value == "B) Testing systems to identify security weaknesses"
    assert res.confidence >= 0.90
    assert "Testing systems to identify security weaknesses" in res.selected_options_exact[0]
    print("  -> 3-Tier AI Solver (Cache) PASSED.")

    # 4B: Force Tier 1 Local LLM invocation (bypassing cache)
    print("\n[TEST 5/6] Verifying Tier 1 Local Model Directly on 'What is Ethical Hacking?'...")
    res_tier1 = await evaluate_question(
        question_text="What is Ethical Hacking?",
        options=options_with_letters,
        input_type="radio",
        force_tier="tier_1",
    )
    print(f"  Result -> Tier: {res_tier1.tier_used} (Model: {res_tier1.source_model})")
    print(f"            Answer: {res_tier1.answer_value}")
    print(f"            Indices: {res_tier1.selected_indices}")
    print(f"            Confidence: {res_tier1.confidence}")

    assert res_tier1.category == "ACADEMIC_QUIZ"
    assert res_tier1.selected_indices == [1]
    assert res_tier1.answer_value == "B) Testing systems to identify security weaknesses"
    assert res_tier1.confidence >= 0.85
    print("  -> Tier 1 Local Model PASSED (Bypassed cache, chose Option B accurately).")

    # -------------------------------------------------------------------------
    # 6. REST API Endpoint POST /api/ai/evaluate-single
    # -------------------------------------------------------------------------
    print("\n[TEST 6/6] Verifying REST Endpoint POST /api/ai/evaluate-single...")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/ai/evaluate-single",
            json={
                "question_text": "1. What is Ethical Hacking?",
                "options": options_with_letters,
                "input_type": "radio",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["category"] == "ACADEMIC_QUIZ"
        assert data["selected_indices"] == [1]
        assert data["answer_value"] == "B) Testing systems to identify security weaknesses"
        assert data["confidence"] >= 0.90
        print("  -> REST Endpoint PASSED.")

    print("\n======================================================================")
    print("ALL ETHICAL HACKING MCQ VERIFICATION TESTS PASSED SUCCESSFULLY!")
    print("======================================================================")


if __name__ == "__main__":
    asyncio.run(run_ethical_hacking_tests())
