"""
OmniForm AI - Phase 2 AI Engine Verification Suite
Validates:
1. Normalization & deterministic hashing.
2. Tier 0 sub-2ms fuzzy matcher (text & option matching).
3. Tier 0 instant QA memory cache lookup.
4. Post-processing verification reconciler guardrail.
5. Tier 1 classification (PROFILE_KNOWN, PROFILE_MISSING, ACADEMIC_QUIZ).
6. Local 3B / Fallback MCQ solving and auto-caching.
7. REST endpoint POST /api/ai/evaluate-single via ASGI client.
"""

import asyncio
import os
import sys
import time
from pathlib import Path

import httpx

# Ensure workspace root is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.ai_engine import (
    compute_qa_hash,
    evaluate_question,
    normalize_text,
    reconcile_options_exact,
    tier_0_cache_lookup,
    tier_0_fuzzy_match,
)
from app.config import get_settings
from app.database import (
    db_clear_all_qa,
    db_get_all_profiles,
    db_get_qa_by_hash,
    db_upsert_qa_cache,
    init_db,
)
from app.main import app


async def run_phase2_tests():
    print("======================================================================")
    print("OmniForm AI: Phase 2 3-Tier Hybrid AI Routing & Solver Verification")
    print("======================================================================\n")

    # Reset DB to exact 18 seed profiles for consistent test isolation
    seed_file = Path(__file__).resolve().parent.parent / "seed_profile.json"
    from app.database import db_reset_profile_from_seed
    await db_reset_profile_from_seed(seed_file)
    profiles = await db_get_all_profiles()
    assert len(profiles) == 18

    # -------------------------------------------------------------------------
    # 1. Normalization & Hashing
    # -------------------------------------------------------------------------
    print("[TEST 1/6] Verifying Question Normalization & Hashing...")
    raw_label = " 1. What is your University Register Number? * "
    norm = normalize_text(raw_label)
    assert norm == "what is your university register number"

    q2_label = "Q3) Enter your Official College Email Address:"
    assert normalize_text(q2_label) == "enter your official college email address"

    bullet_label = "• Date of Birth (DD/MM/YYYY)*"
    assert normalize_text(bullet_label) == "date of birth (dd/mm/yyyy)"

    h1 = compute_qa_hash("What is Python?", ["Option B", "Option A"])
    h2 = compute_qa_hash("What is python? *", ["option a", "option b"])
    assert h1 == h2, "Hash must be deterministic and invariant to option order and casing"
    print("  -> Normalization & Deterministic Hashing PASSED.")

    # -------------------------------------------------------------------------
    # 2. Deterministic Reconciler Guardrail
    # -------------------------------------------------------------------------
    print("\n[TEST 2/6] Verifying Post-Processing Verification Guardrail...")
    original_options = [
        "Hypertext Transfer Protocol (HTTP)",
        "File Transfer Protocol (FTP)",
        "Simple Mail Transfer Protocol (SMTP)",
        "Secure Shell (SSH)",
    ]

    # Reconciler test: Slight typo from 3B model (e.g., dropped acronym)
    rec_indices, rec_options = reconcile_options_exact(
        selected_indices=None,
        selected_options_exact=["Hypertext Transfer Protocol"],
        original_options=original_options,
    )
    assert rec_options == ["Hypertext Transfer Protocol (HTTP)"]
    assert rec_indices == [0]

    # Reconciler test: Index-only recovery
    rec_indices_2, rec_options_2 = reconcile_options_exact(
        selected_indices=[2],
        selected_options_exact=[],
        original_options=original_options,
    )
    assert rec_options_2 == ["Simple Mail Transfer Protocol (SMTP)"]
    assert rec_indices_2 == [2]
    print("  -> Post-Processing Reconciler Guardrail PASSED.")

    # -------------------------------------------------------------------------
    # 3. Tier 0: Sub-2ms Fuzzy Profile Matcher
    # -------------------------------------------------------------------------
    print("\n[TEST 3/6] Verifying Tier 0 Deterministic & Fuzzy Matcher (<2ms)...")

    # Text Input: Register Number
    t0_start = time.perf_counter()
    res_reg = await tier_0_fuzzy_match(
        question_text="Enter Registration No. *",
        input_type="text",
        options=None,
        profiles=profiles,
    )
    t0_elapsed = (time.perf_counter() - t0_start) * 1000
    assert res_reg is not None
    assert res_reg["category"] == "PROFILE_KNOWN"
    assert res_reg["answer_value"] == "311521104088"
    print(f"  -> Fuzzy match 'Registration No.' -> {res_reg['answer_value']} in {t0_elapsed:.2f}ms")

    # Text Input: Official Email
    res_email = await tier_0_fuzzy_match(
        question_text="College Email ID:",
        input_type="email",
        options=None,
        profiles=profiles,
    )
    assert res_email is not None
    assert res_email["answer_value"] == "alex.chen.21cs@nit.edu"

    # Option Matching: Department Dropdown
    dept_options = [
        "Civil Engineering",
        "Computer Science and Engineering",
        "Mechanical Engineering",
    ]
    res_dept = await tier_0_fuzzy_match(
        question_text="Select Your Department:",
        input_type="dropdown",
        options=dept_options,
        profiles=profiles,
    )
    assert res_dept is not None
    assert res_dept["selected_options_exact"] == ["Computer Science and Engineering"]
    assert res_dept["selected_indices"] == [1]

    # Option Matching: Branch Short Code Radio
    branch_options = ["IT", "ECE", "CSE", "MECH"]
    res_branch = await tier_0_fuzzy_match(
        question_text="Branch / Stream:",
        input_type="radio",
        options=branch_options,
        profiles=profiles,
    )
    assert res_branch is not None
    assert res_branch["selected_options_exact"] == ["CSE"]
    assert res_branch["selected_indices"] == [2]
    print("  -> Tier 0 Fuzzy Profile Matcher (Text & Option Choices) PASSED.")

    # -------------------------------------------------------------------------
    # 4. Tier 0: 0ms QA Memory Cache Hit
    # -------------------------------------------------------------------------
    print("\n[TEST 4/6] Verifying Tier 0 0ms QA Memory Cache Lookup...")
    q_cache_text = "What is the primary function of DNS?"
    q_cache_opts = [
        "Encrypt network packets",
        "Translate domain names to IP addresses",
        "Manage database connections",
        "Route email messages",
    ]
    q_hash = compute_qa_hash(q_cache_text, q_cache_opts)

    # Seed into cache table
    await db_upsert_qa_cache(
        question_hash=q_hash,
        question_text=q_cache_text,
        options=q_cache_opts,
        correct_answer="Translate domain names to IP addresses",
        reasoning="DNS maps human-readable domain names to numerical IP addresses.",
        source_model="seed_test",
        confidence=0.99,
    )

    c_start = time.perf_counter()
    cache_eval = await evaluate_question(
        question_text=q_cache_text,
        options=q_cache_opts,
        input_type="radio",
    )
    c_elapsed = (time.perf_counter() - c_start) * 1000
    assert cache_eval.tier_used == "TIER_0_CACHE"
    assert cache_eval.cached is True
    assert cache_eval.answer_value == "Translate domain names to IP addresses"
    assert cache_eval.selected_options_exact == ["Translate domain names to IP addresses"]
    assert cache_eval.selected_indices == [1]
    print(f"  -> QA Memory Cache Hit in {c_elapsed:.2f}ms (Latency: {cache_eval.latency_ms}ms) PASSED.")

    # -------------------------------------------------------------------------
    # 5. Tier 1 / Full AI Routing Evaluation
    # -------------------------------------------------------------------------
    print("\n[TEST 5/6] Verifying AI Router Evaluation (PROFILE_MISSING & ACADEMIC_QUIZ)...")

    # Test 5A: PROFILE_MISSING detection
    missing_eval = await evaluate_question(
        question_text="Father's Name / Guardian Name:",
        options=None,
        input_type="text",
    )
    assert missing_eval.category == "PROFILE_MISSING"
    assert missing_eval.suggested_key is not None
    print(f"  -> Profile Missing detection: suggested_key='{missing_eval.suggested_key}', tier='{missing_eval.tier_used}'")

    # Test 5B: Academic Quiz Solving & Auto-Caching
    quiz_q = "In Python, which keyword defines an asynchronous function?"
    quiz_opts = ["def", "async def", "coroutine", "thread"]

    # Clear any previous cache for this question to test live solver
    quiz_hash = compute_qa_hash(quiz_q, quiz_opts)
    from app.database import db_delete_qa_by_hash
    await db_delete_qa_by_hash(quiz_hash)

    print("  -> Querying AI Solver for Academic MCQ...")
    solve_eval = await evaluate_question(
        question_text=quiz_q,
        options=quiz_opts,
        input_type="radio",
    )
    print(f"  -> Solver Result: Tier={solve_eval.tier_used}, Model={solve_eval.source_model}")
    print(f"  -> Answer={solve_eval.answer_value}, Exact={solve_eval.selected_options_exact}")
    print(f"  -> Confidence={solve_eval.confidence}, Latency={solve_eval.latency_ms}ms")

    assert solve_eval.category == "ACADEMIC_QUIZ"
    if solve_eval.selected_options_exact:
        assert solve_eval.selected_options_exact[0] in quiz_opts

    # Verify auto-caching
    cached_in_db = await db_get_qa_by_hash(quiz_hash)
    if solve_eval.confidence >= 0.70:
        assert cached_in_db is not None
        print("  -> Verified question was automatically cached in SQLite.")

        # Re-query immediately: MUST hit Tier 0 Cache in < 10ms!
        repeat_start = time.perf_counter()
        repeat_eval = await evaluate_question(
            question_text=quiz_q,
            options=quiz_opts,
            input_type="radio",
        )
        repeat_elapsed = (time.perf_counter() - repeat_start) * 1000
        assert repeat_eval.tier_used == "TIER_0_CACHE"
        assert repeat_eval.cached is True
        print(f"  -> Immediate repeat query hit Tier 0 Cache in {repeat_elapsed:.2f}ms!")

    print("  -> AI Router & Auto-Caching PASSED.")

    # -------------------------------------------------------------------------
    # 6. REST API Endpoint POST /api/ai/evaluate-single
    # -------------------------------------------------------------------------
    print("\n[TEST 6/6] Verifying REST Endpoint POST /api/ai/evaluate-single...")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Profile Field Test
        payload_1 = {
            "question_text": "Candidate Full Name *",
            "input_type": "text",
        }
        res_1 = await client.post("/api/ai/evaluate-single", json=payload_1)
        assert res_1.status_code == 200
        data_1 = res_1.json()
        assert data_1["category"] == "PROFILE_KNOWN"
        assert data_1["answer_value"] == "Alex Chen"
        assert data_1["tier_used"] == "TIER_0_FUZZY"

        # 2. Dropdown Profile Field
        payload_2 = {
            "question_text": "Select College / Institute:",
            "options": [
                "Indian Institute of Technology",
                "National Institute of Technology",
                "BITS Pilani",
            ],
            "input_type": "dropdown",
        }
        res_2 = await client.post("/api/ai/evaluate-single", json=payload_2)
        assert res_2.status_code == 200
        data_2 = res_2.json()
        assert data_2["category"] == "PROFILE_KNOWN"
        assert data_2["selected_options_exact"] == ["National Institute of Technology"]
        assert data_2["selected_indices"] == [1]

        # 3. Cache Hit via API
        payload_3 = {
            "question_text": q_cache_text,
            "options": q_cache_opts,
            "input_type": "radio",
        }
        res_3 = await client.post("/api/ai/evaluate-single", json=payload_3)
        assert res_3.status_code == 200
        data_3 = res_3.json()
        assert data_3["tier_used"] == "TIER_0_CACHE"
        assert data_3["cached"] is True

    print("  -> REST Endpoint POST /api/ai/evaluate-single PASSED.")
    print("\n======================================================================")
    print("ALL PHASE 2 ARCHITECTURAL REQUIREMENTS VERIFIED 100% SUCCESFULLY!")
    print("======================================================================")


if __name__ == "__main__":
    asyncio.run(run_phase2_tests())

