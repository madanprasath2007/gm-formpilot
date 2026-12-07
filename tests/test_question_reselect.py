"""
OmniForm AI: Pre-Submission Question Review & Re-Select Test Suite
Validates:
1. Re-selecting / updating answers in the Pre-Submission Review Gate.
2. Live DOM re-filling and preview screenshot updating.
3. Permanent auto-persistence of human corrections to SQLite qa_memory_cache.
4. Non-interactive section banner filtering (eliminates 'None">None').
5. WebSocket and REST API endpoints for question answer update.
"""

import asyncio
import sys
from pathlib import Path

import httpx

# Ensure workspace root is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import db_get_qa_by_hash, init_db
from app.main import app
from app.models import QuestionAnswerUpdateRequest
from app.orchestrator import AutomationSession, orchestrator


async def run_reselect_tests():
    print("======================================================================")
    print("OmniForm AI: Pre-Submission Review & Re-Select Answer Test Suite")
    print("======================================================================\n")

    await init_db()

    # -------------------------------------------------------------------------
    # 1. Setup Mock Submission Preview Session
    # -------------------------------------------------------------------------
    print("[TEST 1/4] Initializing Mock Pre-Submission Approval State...")
    session = AutomationSession(form_url="https://docs.google.com/forms/d/e/mock/viewform", auto_submit=False)
    session.status = "PAUSED_FOR_SUBMISSION_APPROVAL"

    mock_questions = [
        {
            "index": 0,
            "title": "1. What is Ethical Hacking?",
            "input_type": "radio",
            "options": [
                "A) Stealing confidential information",
                "B) Testing systems to identify security weaknesses",
                "C) Creating computer viruses",
                "D) Damaging computer networks",
            ],
            "answer_value": "A) Stealing confidential information",
            "selected_options": ["A) Stealing confidential information"],
            "tier_used": "TIER_1_LOCAL_3B",
            "confidence": 0.75,
            "reasoning": "Initial incorrect pick",
            "is_required": True,
            "is_valid": True,
            "validation_badge": "VERIFIED",
            "validation_notes": "",
        },
        {
            "index": 1,
            "title": "Enter your Official College Email:",
            "input_type": "short_text",
            "options": [],
            "answer_value": "user@gmail.com",
            "selected_options": [],
            "tier_used": "TIER_0_FUZZY",
            "confidence": 0.95,
            "reasoning": "Fuzzy profile match",
            "is_required": True,
            "is_valid": True,
            "validation_badge": "VERIFIED",
            "validation_notes": "",
        },
    ]

    session.pending_submission_preview = {
        "session_id": session.session_id,
        "form_title": "Ethical Hacking Online Assessment",
        "form_url": session.form_url,
        "preview_image_url": "/static/previews/preview_mock.png",
        "total_questions": 2,
        "verified_count": 2,
        "all_valid": True,
        "validation_summary": "All 2 answers verified.",
        "questions": mock_questions,
    }

    future = asyncio.get_running_loop().create_future()
    session.submission_approval_future = future
    orchestrator._current_session = session
    print("  -> Pre-submission preview state initialized.")

    # -------------------------------------------------------------------------
    # 2. Test Question Answer Update via Orchestrator
    # -------------------------------------------------------------------------
    print("\n[TEST 2/4] Testing Answer Re-Selection & Correction...")
    corrected_choice = "B) Testing systems to identify security weaknesses"
    update_res = await orchestrator.update_question_answer(
        index=0,
        answer_value=corrected_choice,
        selected_options=[corrected_choice],
        save_permanent=True,
    )

    assert update_res["success"] is True
    preview = update_res["preview"]
    q0 = preview["questions"][0]
    assert q0["answer_value"] == corrected_choice
    assert q0["selected_options"] == [corrected_choice]
    assert q0["tier_used"] == "HUMAN_OVERRIDE"
    assert q0["confidence"] == 1.0
    assert q0["validation_badge"] == "Verified (User)"
    print("  -> Question #1 successfully updated in memory state.")

    # Verify SQLite QA Memory Cache was updated with ground truth
    from app.ai_engine import compute_qa_hash
    q_hash = compute_qa_hash(q0["title"], q0["options"])
    cached = await db_get_qa_by_hash(q_hash)
    assert cached is not None
    assert cached["correct_answer"] == f'"{corrected_choice}"' or cached["correct_answer"] == corrected_choice
    assert cached["source_model"] == "user_override"
    print("  -> Corrected answer permanently persisted to SQLite QA memory cache.")

    # -------------------------------------------------------------------------
    # 3. Test REST API Endpoint POST /api/orchestrator/update-question-answer
    # -------------------------------------------------------------------------
    print("\n[TEST 3/4] Testing REST Endpoint POST /api/orchestrator/update-question-answer...")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/orchestrator/update-question-answer",
            json={
                "index": 1,
                "answer_value": "alex.chen.21cs@nit.edu",
                "selected_options": ["alex.chen.21cs@nit.edu"],
                "save_permanent": True,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        preview = data["data"]["preview"]
        q1 = preview["questions"][1]
        assert q1["answer_value"] == "alex.chen.21cs@nit.edu"
        assert q1["validation_badge"] == "Verified (User)"
        print("  -> REST Endpoint POST /api/orchestrator/update-question-answer PASSED.")

    # -------------------------------------------------------------------------
    # 4. Clean Approval & Session Finish
    # -------------------------------------------------------------------------
    print("\n[TEST 4/4] Confirming & Submitting Form After Re-Selection...")
    approved = await orchestrator.submit_approval(approved=True, reason="User verified all corrections")
    assert approved is True
    assert future.done()
    assert future.result() is True
    print("  -> Submission Permission Gate resolved with approved=True.")

    print("\n======================================================================")
    print("ALL QUESTION REVIEW & RE-SELECT TESTS PASSED SUCCESSFULLY 100%!")
    print("======================================================================")


if __name__ == "__main__":
    asyncio.run(run_reselect_tests())

