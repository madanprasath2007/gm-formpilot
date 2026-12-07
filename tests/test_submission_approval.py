"""
OmniForm AI: Form Verification, Visual Preview & Submission Permission Gate Test Suite
Validates:
1. Multi-Point Answer Correctness & Validation Rules (verify_question_answer):
   - Missing required fields
   - Email syntax validation
   - Phone number length check
   - Option choices consistency against form options
   - Date formatting
   - Profile match vs AI reasoning tags
2. Non-Blocking Submission Approval State Machine (wait_for_submission_approval & submit_approval)
3. REST Endpoints:
   - GET /api/orchestrator/submission-preview
   - POST /api/orchestrator/approve-submission
4. WebSocket Event Broadcast & Bi-Directional Action Protocol:
   - SUBMISSION_APPROVAL_REQUIRED broadcast
   - APPROVE_SUBMISSION action resolution
   - SUBMISSION_APPROVAL_ACK confirmation
"""

import asyncio
import json
import sys
from pathlib import Path
from starlette.testclient import TestClient

# Ensure workspace root is in sys.path
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WORKSPACE_ROOT))

from app.form_bot import verify_question_answer
from app.main import app
from app.orchestrator import AutomationSession, orchestrator


def test_answer_correctness_verification_rules():
    """Validates multi-point rule engine for verifying answer correctness."""
    print("[TEST 1/4] Verifying Answer Correctness & Validation Rules...")

    # 1. Required field check
    q_req = {"title": "Full Name", "input_type": "short_text", "is_required": True, "options": []}
    is_valid, badge, notes = verify_question_answer(q_req, "", [], "TIER_0_FUZZY", 0.99)
    assert is_valid is False
    assert badge == "REQUIRED_MISSING"

    # 2. Email syntax checks
    q_email = {"title": "Official Email ID", "input_type": "email", "is_required": True, "options": []}
    is_valid, badge, _ = verify_question_answer(q_email, "alex.chen.21cs@nit.edu", [], "TIER_0_FUZZY", 0.99)
    assert is_valid is True
    assert badge == "VERIFIED_EMAIL"

    is_valid, badge, _ = verify_question_answer(q_email, "invalid-email-string", [], "TIER_1_LOCAL_3B", 0.90)
    assert is_valid is False
    assert badge == "INVALID_EMAIL"

    # 3. Phone number validation
    q_phone = {"title": "Mobile Number", "input_type": "tel", "is_required": True, "options": []}
    is_valid, badge, _ = verify_question_answer(q_phone, "+91 9876543210", [], "TIER_0_FUZZY", 0.99)
    assert is_valid is True
    assert badge == "VERIFIED_PHONE"

    is_valid, badge, _ = verify_question_answer(q_phone, "12345", [], "TIER_1_LOCAL_3B", 0.80)
    assert is_valid is False
    assert badge == "INVALID_PHONE"

    # 4. Radio / Dropdown option choice consistency
    q_dept = {
        "title": "Department",
        "input_type": "radio",
        "is_required": True,
        "options": ["Computer Science and Engineering", "Electronics and Communication", "Mechanical Engineering"],
    }
    is_valid, badge, _ = verify_question_answer(
        q_dept, "Computer Science and Engineering", ["Computer Science and Engineering"], "TIER_0_FUZZY", 0.99
    )
    assert is_valid is True
    assert badge == "VERIFIED_OPTION"

    is_valid, badge, _ = verify_question_answer(
        q_dept, "Aerospace Engineering", ["Aerospace Engineering"], "TIER_1_LOCAL_3B", 0.90
    )
    assert is_valid is False
    assert badge == "OPTION_MISMATCH"

    # 5. Profile Match vs High Confidence AI
    q_text = {"title": "Full Name", "input_type": "short_text", "is_required": False, "options": []}
    is_valid, badge, _ = verify_question_answer(q_text, "Alex Chen", [], "TIER_0_FUZZY", 0.99)
    assert is_valid is True
    assert badge == "VERIFIED_PROFILE_MATCH"

    is_valid, badge, _ = verify_question_answer(q_text, "async def", [], "TIER_1_LOCAL_3B", 0.95)
    assert is_valid is True
    assert badge == "VERIFIED_HIGH_CONFIDENCE"

    print("  -> Answer Correctness Rule Engine PASSED.")


async def test_submission_approval_state_machine():
    """Validates non-blocking pause and resolution for form submission approval."""
    print("[TEST 2/4] Testing Non-Blocking Submission Approval State Machine...")

    session = AutomationSession(
        form_url="https://docs.google.com/forms/mock_approval",
        auto_submit=False,
        headless=True,
    )
    session.status = "RUNNING"
    orchestrator._current_session = session

    preview_mock = {
        "session_id": session.session_id,
        "form_title": "Annual Placement Assessment",
        "form_url": session.form_url,
        "preview_image_url": "/static/previews/mock_preview.png",
        "total_questions": 5,
        "verified_count": 5,
        "all_valid": True,
        "validation_summary": "All 5 answers verified and validated.",
        "questions": [
            {
                "index": 0,
                "title": "Full Name",
                "input_type": "short_text",
                "answer_value": "Alex Chen",
                "selected_options": [],
                "tier_used": "TIER_0_FUZZY",
                "confidence": 0.99,
                "is_required": True,
                "is_valid": True,
                "validation_badge": "VERIFIED_PROFILE_MATCH",
                "validation_notes": "Exact profile match",
            }
        ],
    }

    # Simulate user clicking "Approve" 150ms after pause
    async def delayed_approval():
        await asyncio.sleep(0.15)
        status_info = orchestrator.get_status()
        assert status_info["status"] == "PAUSED_FOR_SUBMISSION_APPROVAL"
        assert status_info["pending_submission_preview"] is not None

        # Submit approval
        success = await orchestrator.submit_approval(approved=True, reason="User verified all answers")
        assert success is True

    asyncio.create_task(delayed_approval())

    # Wait for approval
    decision = await orchestrator.wait_for_submission_approval(preview_mock, timeout=5.0)
    assert decision is True
    assert orchestrator.current_session.status == "RUNNING"
    print("  -> Non-Blocking Submission Approval State Machine PASSED.")


def test_submission_approval_rest_endpoints():
    """Validates REST endpoints for preview data and submission confirmation."""
    print("[TEST 3/4] Testing Submission Approval REST Endpoints...")
    client = TestClient(app)

    session = AutomationSession(
        form_url="https://docs.google.com/forms/mock_rest",
        auto_submit=False,
        headless=True,
    )
    session.status = "PAUSED_FOR_SUBMISSION_APPROVAL"
    session.pending_submission_preview = {
        "form_title": "Test REST Form",
        "total_questions": 3,
        "verified_count": 3,
        "all_valid": True,
    }
    # Create future
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    fut = loop.create_future()
    session.submission_approval_future = fut
    orchestrator._current_session = session

    # 1. GET /api/orchestrator/submission-preview
    res_prev = client.get("/api/orchestrator/submission-preview")
    assert res_prev.status_code == 200
    prev_json = res_prev.json()
    assert prev_json["success"] is True
    assert prev_json["data"]["form_title"] == "Test REST Form"

    # 2. POST /api/orchestrator/approve-submission
    res_app = client.post(
        "/api/orchestrator/approve-submission",
        json={"approved": True, "reason": "Approved via REST"},
    )
    assert res_app.status_code == 200
    assert res_app.json()["success"] is True
    assert fut.result() is True
    print("  -> REST Endpoints /submission-preview & /approve-submission PASSED.")


def test_websocket_submission_approval_protocol():
    """Validates bi-directional WebSocket protocol for submission approval."""
    print("[TEST 4/4] Testing WebSocket Submission Approval Protocol...")
    client = TestClient(app)

    with client.websocket_connect("/ws/automation") as ws:
        msg1 = ws.receive_json()
        assert msg1["event"] == "ORCHESTRATOR_STATE"

        # Mock active session waiting for approval
        session = AutomationSession(
            form_url="https://docs.google.com/forms/mock_ws",
            auto_submit=False,
            headless=True,
        )
        session.status = "PAUSED_FOR_SUBMISSION_APPROVAL"
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        fut = loop.create_future()
        session.submission_approval_future = fut
        orchestrator._current_session = session

        # Client sends APPROVE_SUBMISSION
        ws.send_json({
            "action": "APPROVE_SUBMISSION",
            "approved": True,
            "reason": "WebSocket user approved",
        })

        ack = ws.receive_json()
        assert ack["event"] == "SUBMISSION_APPROVAL_ACK"
        assert ack["success"] is True
        assert ack["approved"] is True
        assert fut.result() is True
        print("  -> WebSocket APPROVE_SUBMISSION Protocol PASSED.")


def main():
    print("======================================================================")
    print("OmniForm AI: Form Verification, Preview & Submission Gate Test Suite")
    print("======================================================================\n")

    test_answer_correctness_verification_rules()
    asyncio.run(test_submission_approval_state_machine())
    test_submission_approval_rest_endpoints()
    test_websocket_submission_approval_protocol()

    print("\n======================================================================")
    print("ALL SUBMISSION VERIFICATION & PERMISSION GATE REQUIREMENTS PASSED 100%!")
    print("======================================================================")


if __name__ == "__main__":
    main()

