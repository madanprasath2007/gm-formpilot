"""
OmniForm AI - Phase 5 WebSocket Orchestrator & HITL State Machine Test Suite
Validates:
1. Orchestrator status queries and session state transitions.
2. Non-blocking pause/resume state machine using asyncio.Future for PROFILE_MISSING.
3. Automatic persistence of human-provided values into SQLite user_profile table.
4. Clean abort/stop lifecycle handling.
5. Bi-directional WebSocket communication (/ws/automation) with FastAPI TestClient:
   - State broadcast on connect
   - PING -> PONG
   - Real-time Human Input resolution via WebSocket action
"""

import asyncio
import json
import os
import sys
from pathlib import Path

from starlette.testclient import TestClient

# Ensure workspace root is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import db_get_profile_by_key, init_db
from app.main import app
from app.orchestrator import AutomationSession, orchestrator


async def test_hitl_future_pause_resume():
    """Validates the core non-blocking asyncio.Future pause/resume mechanism."""
    print("[TEST 1/3] Testing Non-Blocking HITL Pause/Resume State Machine...")

    # Initialize a mock session
    session = AutomationSession(
        form_url="https://docs.google.com/forms/mock_hitl",
        auto_submit=False,
        headless=True,
    )
    session.status = "RUNNING"
    orchestrator._current_session = session

    # Background task simulating user responding 200ms after pause
    async def delayed_human_response():
        await asyncio.sleep(0.2)
        # Check orchestrator status while paused
        status_info = orchestrator.get_status()
        assert status_info["status"] == "PAUSED_FOR_HUMAN"
        assert status_info["pending_human_question"]["suggested_key"] == "father_name"

        # Submit human input
        success = await orchestrator.submit_human_input(
            field_key="father_name",
            value="Robert Chen",
            aliases=["father's name", "dad name"],
            save_permanent=True,
        )
        assert success is True

    # Start human response task
    asyncio.create_task(delayed_human_response())

    # Wait for human input (simulates Playwright bot loop)
    resolved_value = await orchestrator.wait_for_human_input(
        index=3,
        question_text="Father's Name / Guardian Name:",
        suggested_key="father_name",
        input_type="short_text",
        options=[],
        timeout=10.0,
    )

    assert resolved_value == "Robert Chen"
    assert orchestrator.current_session.status == "RUNNING"

    # Verify value was permanently persisted into SQLite user_profile table!
    saved_profile = await db_get_profile_by_key("father_name")
    assert saved_profile is not None
    assert saved_profile["field_value"] == "Robert Chen"
    assert "father's name" in saved_profile["aliases"]
    print("  -> HITL Pause/Resume & SQLite auto-persistence PASSED.")


async def test_abort_lifecycle():
    """Validates clean cancellation and abort state transition."""
    print("\n[TEST 2/3] Testing Abort & Task Cancellation Lifecycle...")

    session = AutomationSession(
        form_url="https://docs.google.com/forms/mock_abort",
        auto_submit=False,
        headless=True,
    )
    session.status = "RUNNING"
    orchestrator._current_session = session

    # Attach dummy running task
    async def long_running():
        try:
            await asyncio.sleep(60.0)
        except asyncio.CancelledError:
            pass

    session.task = asyncio.create_task(long_running())

    aborted = await orchestrator.abort_run(reason="Test abort")
    await asyncio.sleep(0.05)
    assert aborted is True
    assert orchestrator.current_session.status == "ABORTED"
    assert session.task.cancelled() or session.task.done()
    print("  -> Abort & Task Cancellation Lifecycle PASSED.")


def test_websocket_channel():
    """Validates real-time bi-directional WebSocket protocol using TestClient."""
    print("\n[TEST 3/3] Testing Bi-Directional WebSocket Protocol (/ws/automation)...")

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    client = TestClient(app)
    with client.websocket_connect("/ws/automation") as ws:
        # 1. First message on connect: ORCHESTRATOR_STATE snapshot
        data_connect = ws.receive_json()
        assert data_connect["event"] == "ORCHESTRATOR_STATE"
        assert "data" in data_connect
        print(f"  -> WebSocket Connect Snapshot: status={data_connect['data']['status']}")

        # 2. Test PING -> PONG
        ws.send_json({"action": "PING"})
        pong = ws.receive_json()
        assert pong["event"] == "PONG"
        print("  -> WebSocket PING/PONG Verified.")

        # 3. Test Human Input Resolution over WebSocket
        mock_sess = AutomationSession(form_url="https://forms.gle/ws_test", auto_submit=False)
        mock_sess.status = "PAUSED_FOR_HUMAN"
        mock_future = loop.create_future()
        mock_sess.human_input_future = mock_future
        orchestrator._current_session = mock_sess

        # Send SUBMIT_HUMAN_INPUT action over WebSocket
        ws.send_json({
            "action": "SUBMIT_HUMAN_INPUT",
            "field_key": "emergency_contact",
            "value": "+1-555-999-8888",
            "aliases": ["emergency phone"],
            "save_permanent": True,
        })

        res_msg = ws.receive_json()
        assert res_msg["event"] == "HUMAN_INPUT_RESOLVED"
        assert res_msg["success"] is True
        assert mock_future.result() == "+1-555-999-8888"
        print("  -> Real-Time WebSocket Human Input Resolution PASSED.")

    print("  -> WebSocket Bi-Directional Protocol PASSED.")


async def run_async_tests():
    seed_file = Path(__file__).resolve().parent.parent / "seed_profile.json"
    await init_db(seed_file_path=seed_file)

    await test_hitl_future_pause_resume()
    await test_abort_lifecycle()


def main():
    print("======================================================================")
    print("OmniForm AI: Phase 5 Real-Time WebSocket Orchestrator & HITL Engine")
    print("======================================================================\n")

    asyncio.run(run_async_tests())
    test_websocket_channel()

    print("\n======================================================================")
    print("ALL PHASE 5 ARCHITECTURAL REQUIREMENTS VERIFIED 100% SUCCESFULLY!")
    print("======================================================================")


if __name__ == "__main__":
    main()
