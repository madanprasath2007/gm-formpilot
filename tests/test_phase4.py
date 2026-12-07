"""
OmniForm AI - Phase 4 Chrome Extension Integration & Batch API Test Suite
Validates:
1. Manifest V3 syntax, required permissions, and host permissions.
2. Extension assets: content.js, content.css, popup.html, popup.js, background.js, and icons.
3. Backend endpoints:
   - POST /api/extension/solve-question
   - POST /api/extension/solve-batch
4. Verification of Profile Known, Academic Quiz, and Profile Missing categories in batch.
5. Telemetry recording to SQLite execution_logs.
"""

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx

# Ensure workspace root is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import db_list_execution_logs, init_db
from app.main import app


async def run_phase4_tests():
    print("======================================================================")
    print("OmniForm AI: Phase 4 Chrome Extension & Native In-Tab Integration")
    print("======================================================================\n")

    # Initialize SQLite database
    seed_file = Path(__file__).resolve().parent.parent / "seed_profile.json"
    await init_db(seed_file_path=seed_file)

    extension_dir = Path(__file__).resolve().parent.parent / "chrome_extension"
    assert extension_dir.exists(), "chrome_extension/ directory must exist"

    # -------------------------------------------------------------------------
    # 1. Manifest V3 Integrity Verification
    # -------------------------------------------------------------------------
    print("[TEST 1/4] Verifying Manifest V3 Compliance & Permissions...")
    manifest_path = extension_dir / "manifest.json"
    assert manifest_path.exists(), "manifest.json must exist"

    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest_data = json.load(f)

    assert manifest_data.get("manifest_version") == 3
    assert "activeTab" in manifest_data.get("permissions", [])
    assert "storage" in manifest_data.get("permissions", [])
    assert "scripting" in manifest_data.get("permissions", [])

    host_perms = manifest_data.get("host_permissions", [])
    assert any("docs.google.com/forms" in h for h in host_perms)
    assert any("localhost:8000" in h for h in host_perms)

    assert manifest_data.get("background", {}).get("service_worker") == "background.js"
    assert manifest_data.get("content_scripts", [])[0]["js"] == ["content.js"]
    assert manifest_data.get("content_scripts", [])[0]["css"] == ["content.css"]
    print("  -> Manifest V3 structural requirements & permissions PASSED.")

    # -------------------------------------------------------------------------
    # 2. Extension Files & Icon Assets Verification
    # -------------------------------------------------------------------------
    print("\n[TEST 2/4] Verifying Extension File Bundles & Assets...")
    expected_files = [
        "background.js",
        "content.js",
        "content.css",
        "popup.html",
        "popup.js",
        "icons/icon16.png",
        "icons/icon48.png",
        "icons/icon128.png",
    ]
    for rel_path in expected_files:
        file_path = extension_dir / rel_path
        assert file_path.exists(), f"Missing required extension asset: {rel_path}"
        assert file_path.stat().st_size > 0, f"File {rel_path} must not be empty"
        print(f"  -> Verified {rel_path} ({file_path.stat().st_size} bytes)")
    print("  -> Extension Assets Verification PASSED.")

    # -------------------------------------------------------------------------
    # 3. Backend Endpoint: POST /api/extension/solve-question
    # -------------------------------------------------------------------------
    print("\n[TEST 3/4] Testing POST /api/extension/solve-question...")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Test 3A: Profile Field
        single_payload = {
            "id": "q_test_1",
            "index": 0,
            "title": "University Register Number",
            "input_type": "short_text",
            "options": [],
            "image_urls": [],
            "is_required": True,
        }
        res_single = await client.post("/api/extension/solve-question", json=single_payload)
        assert res_single.status_code == 200
        data_single = res_single.json()
        assert data_single["category"] == "PROFILE_KNOWN"
        assert data_single["answer_value"] == "311521104088"
        print(f"  -> Single Question (Profile): {data_single['category']} -> {data_single['answer_value']} (Latency: {data_single['latency_ms']}ms)")

        # Test 3B: Missing Profile Field
        missing_payload = {
            "id": "q_test_2",
            "index": 1,
            "title": "Father's Name / Guardian Contact",
            "input_type": "short_text",
            "options": [],
            "image_urls": [],
            "is_required": False,
        }
        res_missing = await client.post("/api/extension/solve-question", json=missing_payload)
        assert res_missing.status_code == 200
        data_missing = res_missing.json()
        assert data_missing["category"] == "PROFILE_MISSING"
        assert data_missing["suggested_key"] is not None
        print(f"  -> Single Question (Missing): {data_missing['category']} -> suggested_key='{data_missing['suggested_key']}'")

    print("  -> POST /api/extension/solve-question PASSED.")

    # -------------------------------------------------------------------------
    # 4. Backend Endpoint: POST /api/extension/solve-batch
    # -------------------------------------------------------------------------
    print("\n[TEST 4/4] Testing POST /api/extension/solve-batch...")
    batch_payload = {
        "form_url": "https://docs.google.com/forms/d/e/1FAIpQLSc_mock/viewform",
        "form_title": "Campus Placement Drive",
        "questions": [
            {
                "id": "q0",
                "index": 0,
                "title": "Full Name *",
                "input_type": "short_text",
                "options": [],
            },
            {
                "id": "q1",
                "index": 1,
                "title": "Select Department",
                "input_type": "radio",
                "options": [
                    "Mechanical Engineering",
                    "Computer Science and Engineering",
                    "Civil Engineering",
                ],
            },
            {
                "id": "q2",
                "index": 2,
                "title": "In Python, which keyword defines an asynchronous function?",
                "input_type": "radio",
                "options": ["def", "async def", "coroutine", "thread"],
            },
            {
                "id": "q3",
                "index": 3,
                "title": "Father's Name / Guardian Name:",
                "input_type": "short_text",
                "options": [],
            },
        ],
    }

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        res_batch = await client.post("/api/extension/solve-batch", json=batch_payload, timeout=60.0)
        assert res_batch.status_code == 200
        batch_data = res_batch.json()

        assert batch_data["success"] is True
        assert batch_data["total_questions"] == 4
        assert batch_data["profile_matched"] >= 2
        assert batch_data["ai_solved"] >= 1
        assert batch_data["user_prompted"] >= 1

        print(f"  -> Batch Result: Total={batch_data['total_questions']}, Profile Matched={batch_data['profile_matched']}, AI Solved={batch_data['ai_solved']}, Action Needed={batch_data['user_prompted']}")
        print(f"  -> Total Batch Duration: {batch_data['total_duration_ms']}ms")

        # Verify telemetry log recorded in SQLite
        logs, total_logs = await db_list_execution_logs(limit=5)
        assert total_logs >= 1
        assert logs[0]["total_questions"] == 4

    print("  -> POST /api/extension/solve-batch & Telemetry PASSED.")
    print("\n======================================================================")
    print("ALL PHASE 4 ARCHITECTURAL REQUIREMENTS VERIFIED 100% SUCCESFULLY!")
    print("======================================================================")


if __name__ == "__main__":
    asyncio.run(run_phase4_tests())

