"""
OmniForm AI - Phase 1 Test & Verification Suite
Validates:
1. Configuration loading, dynamic overrides, and key masking.
2. 3-Table SQLite architecture, auto-seeding, and WAL mode.
3. Full REST API endpoints via asynchronous ASGI client.
"""

import asyncio
import os
import sys
from pathlib import Path

import httpx


# Ensure workspace root is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings, mask_api_key, settings_manager
from app.database import (
    db_check_health,
    db_clear_all_qa,
    db_clear_execution_logs,
    db_create_execution_log,
    db_delete_profile,
    db_delete_qa_by_hash,
    db_get_all_profiles,
    db_get_execution_log_by_id,
    db_get_profile_by_key,
    db_get_qa_by_hash,
    db_list_execution_logs,
    db_list_qa_cache,
    db_reset_profile_from_seed,
    db_update_profile,
    db_upsert_profile,
    db_upsert_qa_cache,
    init_db,
)
from app.main import app


async def run_all_tests():
    print("======================================================================")
    print("OmniForm AI: Phase 1 Enterprise Backend & SQLite Engine Verification")
    print("======================================================================\n")

    # -------------------------------------------------------------------------
    # 1. Config Manager Tests
    # -------------------------------------------------------------------------
    print("[TEST 1/4] Verifying Configuration & API Keys Manager...")
    settings = get_settings()
    assert settings.APP_NAME == "OmniForm AI"
    assert settings.PRIMARY_LOCAL_MODEL == "qwen2.5:3b"
    assert settings.FALLBACK_LOCAL_MODEL == "llama3.2:3b"
    assert settings.VISION_LOCAL_MODEL == "moondream"
    assert settings.CONFIDENCE_THRESHOLD == 0.75

    # Test Masking
    assert mask_api_key("AIzaSyD1234567890abcdef") == "AIza...cdef"
    assert mask_api_key("") == ""
    assert mask_api_key(None) == ""

    # Test Dynamic Runtime Overrides
    settings_manager.update_settings({"PRIMARY_LOCAL_MODEL": "llama3.2:3b", "CONFIDENCE_THRESHOLD": 0.85})
    updated_settings = get_settings()
    assert updated_settings.PRIMARY_LOCAL_MODEL == "llama3.2:3b"
    assert updated_settings.CONFIDENCE_THRESHOLD == 0.85

    public_view = settings_manager.get_public_view()
    assert "PRIMARY_LOCAL_MODEL" in public_view["RUNTIME_OVERRIDES"]
    assert "CONFIDENCE_THRESHOLD" in public_view["RUNTIME_OVERRIDES"]

    # Reset Overrides
    settings_manager.reset_settings()
    reset_settings = get_settings()
    assert reset_settings.PRIMARY_LOCAL_MODEL == "qwen2.5:3b"
    assert reset_settings.CONFIDENCE_THRESHOLD == 0.75
    print("  -> Configuration & Dynamic Override Manager PASSED.")

    # -------------------------------------------------------------------------
    # 2. Database Engine & Seeding Tests
    # -------------------------------------------------------------------------
    print("\n[TEST 2/4] Initializing Database & Verifying 3-Table SQLite Architecture...")
    test_seed_path = Path(__file__).resolve().parent.parent / "seed_profile.json"
    assert test_seed_path.exists(), "seed_profile.json must exist!"

    await init_db(seed_file_path=test_seed_path)

    # Health check
    db_health = await db_check_health()
    assert db_health["status"] == "healthy"
    assert db_health["journal_mode"] == "wal"
    table_names = [t["table_name"] for t in db_health["tables"]]
    assert "user_profile" in table_names
    assert "qa_memory_cache" in table_names
    assert "execution_logs" in table_names

    # Check 18 seeded profiles
    profiles = await db_get_all_profiles()
    print(f"  -> user_profile count: {len(profiles)} (Expected >= 18)")
    assert len(profiles) >= 18, f"Expected 18 seeded profiles, got {len(profiles)}"

    # Check specific fields
    full_name_entry = await db_get_profile_by_key("full_name")
    assert full_name_entry is not None
    assert full_name_entry["display_name"] in ("Full Name", "MADAN PRASATH G")
    assert "candidate name" in full_name_entry["aliases"]
    assert full_name_entry["category"] == "personal"

    reg_no_entry = await db_get_profile_by_key("register_number")
    assert reg_no_entry is not None
    assert "reg no" in reg_no_entry["aliases"]
    assert reg_no_entry["category"] == "academic"

    # Profile Upsert and Update
    await db_upsert_profile(
        field_key="test_field",
        display_name="Test Field Display",
        aliases=["tf1", "test alias"],
        field_value="Test Value 123",
        category="custom",
    )
    test_field = await db_get_profile_by_key("test_field")
    assert test_field is not None
    assert test_field["field_value"] == "Test Value 123"

    await db_update_profile("test_field", field_value="Updated Value 456")
    updated_field = await db_get_profile_by_key("test_field")
    assert updated_field["field_value"] == "Updated Value 456"

    # Profile Delete
    deleted = await db_delete_profile("test_field")
    assert deleted is True
    assert (await db_get_profile_by_key("test_field")) is None
    print("  -> User Profile 18-Field Seeding & CRUD Operations PASSED.")

    # -------------------------------------------------------------------------
    # 3. QA Memory Cache Operations
    # -------------------------------------------------------------------------
    print("\n[TEST 3/4] Verifying QA Memory Cache & Execution Logs...")
    test_hash = "sha256_mock_hash_for_mcq_test_1"
    await db_upsert_qa_cache(
        question_hash=test_hash,
        question_text="What is the default port for HTTP?",
        options=["80", "443", "8080", "22"],
        correct_answer="80",
        reasoning="Standard IANA assignment for HTTP is TCP port 80.",
        source_model="qwen2.5:3b",
        confidence=0.99,
    )

    cached_item = await db_get_qa_by_hash(test_hash)
    assert cached_item is not None
    assert cached_item["correct_answer"] == "80"
    assert cached_item["options_json"] == ["80", "443", "8080", "22"]
    assert cached_item["confidence"] == 0.99

    items, total = await db_list_qa_cache(limit=10, offset=0, search="default port")
    assert total >= 1
    assert any(i["question_hash"] == test_hash for i in items)

    del_qa = await db_delete_qa_by_hash(test_hash)
    assert del_qa is True
    assert (await db_get_qa_by_hash(test_hash)) is None

    # Execution Logs Operations
    created_log = await db_create_execution_log(
        form_url="https://docs.google.com/forms/d/e/1FAIpQLSc_mock/viewform",
        form_title="Mid-Term Database Systems Assessment",
        total_questions=25,
        profile_matched=5,
        ai_solved=19,
        user_prompted=1,
        duration_ms=4250,
    )
    assert created_log["id"] is not None
    assert created_log["total_questions"] == 25
    assert created_log["ai_solved"] == 19

    fetched_log = await db_get_execution_log_by_id(created_log["id"])
    assert fetched_log is not None
    assert fetched_log["form_title"] == "Mid-Term Database Systems Assessment"

    log_items, log_total = await db_list_execution_logs(limit=10, offset=0)
    assert log_total >= 1
    print("  -> QA Memory Cache & Execution Telemetry PASSED.")

    # -------------------------------------------------------------------------
    # 4. REST API Endpoints Verification via ASGI Client
    # -------------------------------------------------------------------------
    print("\n[TEST 4/4] Verifying Full REST API Endpoints via ASGI...")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Root
        res_root = await client.get("/")
        assert res_root.status_code == 200
        if "text/html" in res_root.headers.get("content-type", ""):
            assert "OmniForm AI" in res_root.text
        else:
            assert res_root.json()["app"] == "OmniForm AI"

        # GET /api/profile
        res_profiles = await client.get("/api/profile")
        assert res_profiles.status_code == 200
        p_data = res_profiles.json()
        assert p_data["total"] >= 18

        # GET /api/profile/{field_key}
        res_single = await client.get("/api/profile/college_name")
        assert res_single.status_code == 200
        assert "college name" in res_single.json()["aliases"]

        # POST /api/profile (create new)
        new_prof = {
            "field_key": "github_username",
            "display_name": "GitHub Username",
            "aliases": ["github", "github profile", "git handle"],
            "field_value": "octocat",
            "category": "contact",
        }
        res_create_p = await client.post("/api/profile", json=new_prof)
        assert res_create_p.status_code == 201
        assert res_create_p.json()["field_key"] == "github_username"

        # PUT /api/profile/{field_key}
        res_put_p = await client.put(
            "/api/profile/github_username",
            json={"field_value": "alexchen-dev"},
        )
        assert res_put_p.status_code == 200
        assert res_put_p.json()["field_value"] == "alexchen-dev"

        # DELETE /api/profile/{field_key}
        res_del_p = await client.delete("/api/profile/github_username")
        assert res_del_p.status_code == 200
        assert res_del_p.json()["success"] is True

        # POST /api/cache
        new_qa = {
            "question_hash": "sha256_fastapi_rest_test_q1",
            "question_text": "Which HTTP status code signifies Created?",
            "options_json": ["200", "201", "204", "301"],
            "correct_answer": "201",
            "reasoning": "HTTP 201 Created is the standard REST status code for resource creation.",
            "source_model": "qwen2.5:3b",
            "confidence": 0.98,
        }
        res_create_qa = await client.post("/api/cache", json=new_qa)
        assert res_create_qa.status_code == 201
        assert res_create_qa.json()["question_hash"] == new_qa["question_hash"]

        # GET /api/cache/{question_hash}
        res_get_qa = await client.get("/api/cache/sha256_fastapi_rest_test_q1")
        assert res_get_qa.status_code == 200
        assert res_get_qa.json()["correct_answer"] == "201"

        # GET /api/cache
        res_list_qa = await client.get("/api/cache?limit=10&offset=0")
        assert res_list_qa.status_code == 200
        assert res_list_qa.json()["total"] >= 1

        # DELETE /api/cache/{question_hash}
        res_del_qa = await client.delete("/api/cache/sha256_fastapi_rest_test_q1")
        assert res_del_qa.status_code == 200
        assert res_del_qa.json()["success"] is True

        # POST /api/logs
        new_log = {
            "form_url": "https://forms.gle/mock123xyz",
            "form_title": "Campus Placement Aptitude Test",
            "total_questions": 40,
            "profile_matched": 10,
            "ai_solved": 30,
            "user_prompted": 0,
            "duration_ms": 6120,
        }
        res_create_log = await client.post("/api/logs", json=new_log)
        assert res_create_log.status_code == 201
        log_id = res_create_log.json()["id"]

        # GET /api/logs/{log_id}
        res_get_log = await client.get(f"/api/logs/{log_id}")
        assert res_get_log.status_code == 200
        assert res_get_log.json()["form_title"] == "Campus Placement Aptitude Test"

        # GET /api/logs
        res_list_logs = await client.get("/api/logs?limit=5")
        assert res_list_logs.status_code == 200
        assert res_list_logs.json()["total"] >= 1

        # GET /api/settings
        res_settings = await client.get("/api/settings")
        assert res_settings.status_code == 200
        s_data = res_settings.json()
        assert "PRIMARY_LOCAL_MODEL" in s_data
        assert "GEMINI_API_KEY_MASKED" in s_data
        assert "GROQ_API_KEY_MASKED" in s_data

        # POST /api/settings (update runtime)
        res_update_s = await client.post(
            "/api/settings",
            json={"CONFIDENCE_THRESHOLD": 0.82},
        )
        assert res_update_s.status_code == 200
        assert res_update_s.json()["CONFIDENCE_THRESHOLD"] == 0.82

        # POST /api/settings/reset
        res_reset_s = await client.post("/api/settings/reset")
        assert res_reset_s.status_code == 200
        assert res_reset_s.json()["CONFIDENCE_THRESHOLD"] == 0.75

        # GET /api/health
        res_health = await client.get("/api/health")
        assert res_health.status_code == 200
        h_data = res_health.json()
        assert "database" in h_data
        assert "ollama" in h_data
        assert "cloud_providers" in h_data
        assert h_data["database"]["status"] == "healthy"
        print(f"  -> Health Endpoint Status: Overall={h_data['status']}, Database={h_data['database']['status']}, Ollama={h_data['ollama']['status']}")

    print("  -> Full REST API Endpoints Verification PASSED.")
    print("\n======================================================================")
    print("ALL PHASE 1 ARCHITECTURAL REQUIREMENTS VERIFIED 100% SUCCESFULLY!")
    print("======================================================================")


if __name__ == "__main__":
    asyncio.run(run_all_tests())
