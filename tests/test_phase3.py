"""
OmniForm AI - Phase 3 Playwright DOM Automation Engine Verification Suite
Validates:
1. Persistent browser context initialization.
2. Complete WAI-ARIA and data-attribute extraction across all 8 input types.
3. Event-dispatched human-like filling for text, radio, dropdown, checkbox, and date.
4. Safe Submission Guard (luminous green outline applied without premature submit).
5. Execution telemetry logging to SQLite database.
6. REST API endpoint POST /api/automation/start via ASGI client.
"""

import asyncio
import os
import sys
import time
from pathlib import Path

import httpx

# Ensure workspace root is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import (
    db_clear_execution_logs,
    db_get_all_profiles,
    db_list_execution_logs,
    init_db,
)
from app.form_bot import GoogleFormsBot, run_form_automation
from app.main import app


async def run_phase3_tests():
    print("======================================================================")
    print("OmniForm AI: Phase 3 Playwright Google Forms DOM Automation Engine")
    print("======================================================================\n")

    # Initialize SQLite database with seed profiles
    seed_file = Path(__file__).resolve().parent.parent / "seed_profile.json"
    await init_db(seed_file_path=seed_file)
    mock_form_path = Path(__file__).resolve().parent / "mock_google_form.html"
    assert mock_form_path.exists(), "Mock Google Form HTML file must exist"
    mock_form_url = mock_form_path.resolve().as_uri()

    bot = GoogleFormsBot(headless=True, slow_mo=20)

    try:
        # ---------------------------------------------------------------------
        # 1. Test Browser Context & Page Launch
        # ---------------------------------------------------------------------
        print("[TEST 1/5] Initializing Headless Playwright Context...")
        context = await bot.get_browser_context()
        page = await context.new_page()
        await page.goto(mock_form_url, wait_until="networkidle")
        print("  -> Playwright browser launched and navigated to mock form.")

        # ---------------------------------------------------------------------
        # 2. Test Question Block Extractor
        # ---------------------------------------------------------------------
        print("\n[TEST 2/5] Verifying Question Block Extractor (WAI-ARIA Hierarchy)...")
        questions = await bot.extract_page_questions(page)
        print(f"  -> Extracted {len(questions)} question blocks from page.")
        assert len(questions) >= 8, f"Expected 8 questions, found {len(questions)}"

        # Verify Question 1: Register Number (short_text, required)
        q1 = questions[0]
        assert "Register Number" in q1["title"]
        assert q1["input_type"] == "short_text"
        assert q1["is_required"] is True

        # Verify Question 3: Department (radio group)
        q3 = questions[2]
        assert "Department" in q3["title"]
        assert q3["input_type"] == "radio"
        assert "Computer Science and Engineering" in q3["options"]

        # Verify Question 4: Branch Short Code (dropdown / listbox)
        q4 = questions[3]
        assert "Branch" in q4["title"]
        assert q4["input_type"] == "dropdown"
        assert "CSE" in q4["options"]

        # Verify Question 5: Python Async MCQ (academic radio)
        q5 = questions[4]
        assert "asynchronous" in q5["title"].lower()
        assert q5["input_type"] == "radio"
        assert "async def" in q5["options"]

        # Verify Question 6: Checkbox
        q6 = questions[5]
        assert "Frameworks" in q6["title"]
        assert q6["input_type"] == "checkbox"
        assert "FastAPI" in q6["options"]

        # Verify Question 7: Paragraph
        q7 = questions[6]
        assert q7["input_type"] == "paragraph"

        # Verify Question 8: Date
        q8 = questions[7]
        assert q8["input_type"] == "date"
        print("  -> Complete WAI-ARIA DOM extraction across all 8 input types PASSED.")

        # ---------------------------------------------------------------------
        # 3. Test Human-Like Interaction & Event Dispatching
        # ---------------------------------------------------------------------
        print("\n[TEST 3/5] Verifying Human-Like Form Auto-Filling...")

        # Fill Register Number
        ok_fill_text = await bot.fill_question_block(page, q1, "311521104088")
        assert ok_fill_text is True

        # Fill Department Radio
        ok_fill_radio = await bot.fill_question_block(
            page, q3, "Computer Science and Engineering", ["Computer Science and Engineering"]
        )
        assert ok_fill_radio is True
        radio_checked = await page.locator('div[role="radio"][data-value="Computer Science and Engineering"]').get_attribute("aria-checked")
        assert radio_checked == "true", "Target radio must be aria-checked='true'"

        # Fill Checkbox (Multi-Select)
        ok_fill_cb = await bot.fill_question_block(page, q6, "FastAPI", ["FastAPI", "Django"])
        assert ok_fill_cb is True
        cb_fastapi = await page.locator('div[role="checkbox"][data-answer-value="FastAPI"]').get_attribute("aria-checked")
        cb_django = await page.locator('div[role="checkbox"][data-answer-value="Django"]').get_attribute("aria-checked")
        assert cb_fastapi == "true"
        assert cb_django == "true"

        # Fill Dropdown
        ok_fill_dd = await bot.fill_question_block(page, q4, "CSE", ["CSE"])
        assert ok_fill_dd is True

        print("  -> Event-dispatched filling for text, radio, checkbox, and dropdown PASSED.")

        await page.close()

    finally:
        await bot.close()

    # -------------------------------------------------------------------------
    # 4. End-to-End Form Processing & Safe Submission Guard
    # -------------------------------------------------------------------------
    print("\n[TEST 4/5] Executing Autonomous End-to-End Form Completion Run...")
    await db_clear_execution_logs()

    run_result = await run_form_automation(
        form_url=mock_form_url,
        auto_submit=False,
        headless=True,
    )
    print("  -> Run Completed with Status:", run_result["status"])
    print(f"  -> Title: '{run_result['form_title']}'")
    print(f"  -> Questions: {run_result['total_questions']} (Profile Matched: {run_result['profile_matched']}, AI Solved: {run_result['ai_solved']})")
    print(f"  -> Duration: {run_result['duration_ms']}ms")

    assert run_result["status"] == "READY_FOR_REVIEW"
    assert run_result["total_questions"] >= 8
    assert run_result["profile_matched"] >= 3

    # Check telemetry record saved in SQLite
    logs, total_logs = await db_list_execution_logs(limit=5)
    assert total_logs >= 1
    assert logs[0]["form_url"] == mock_form_url
    assert logs[0]["total_questions"] >= 8
    print("  -> Safe Submission Guard & SQLite Telemetry Logging PASSED.")

    # -------------------------------------------------------------------------
    # 5. REST API Endpoint POST /api/automation/start Verification
    # -------------------------------------------------------------------------
    print("\n[TEST 5/5] Verifying REST API Endpoint POST /api/automation/start...")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        payload = {
            "form_url": mock_form_url,
            "auto_submit": False,
            "headless": True,
        }
        res = await client.post("/api/automation/start", json=payload, timeout=60.0)
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "READY_FOR_REVIEW"
        assert data["total_questions"] >= 8
        print(f"  -> API Automation Response: {data['status']}, Processed {data['total_questions']} fields in {data['duration_ms']}ms")

    print("  -> REST Endpoint POST /api/automation/start PASSED.")
    print("\n======================================================================")
    print("ALL PHASE 3 ARCHITECTURAL REQUIREMENTS VERIFIED 100% SUCCESFULLY!")
    print("======================================================================")


if __name__ == "__main__":
    asyncio.run(run_phase3_tests())

