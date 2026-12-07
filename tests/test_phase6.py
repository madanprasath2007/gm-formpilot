"""
OmniForm AI - Phase 6 Dark-Mode Command Center UI & Launcher Verification Suite
Validates:
1. Static Dashboard Mount and Root Route:
   - GET / returns HTTP 200 with HTML containing OmniForm AI and tab navigation.
   - GET /static/app.js returns HTTP 200 with valid frontend JavaScript logic.
   - GET /static/index.html returns HTTP 200 with Tailwind Dark Mode UI.
2. Profile Backup & Bulk Import API:
   - GET /api/profile/export returns list of stored profiles.
   - POST /api/profile/import correctly updates SQLite user_profile entries.
3. Production Launchers & Enterprise Documentation:
   - run_windows.bat exists and contains full launch sequence.
   - run_unix.sh exists, has executable header, and contains full launch sequence.
   - README.md exists and contains high-level architecture diagram and setup guide.
"""

import asyncio
import os
import sys
from pathlib import Path

from starlette.testclient import TestClient

# Ensure workspace root is in sys.path
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WORKSPACE_ROOT))

from app.database import db_get_profile_by_key, init_db
from app.main import app


def test_root_and_static_dashboard():
    """Verify that root / and static mounts serve the Dark-Mode Command Center."""
    print("[TEST 1/3] Verifying Root Route and Static Dashboard UI Assets...")
    client = TestClient(app)

    # 1. Root / should return index.html
    res_root = client.get("/")
    assert res_root.status_code == 200, f"Expected 200, got {res_root.status_code}"
    assert "text/html" in res_root.headers.get("content-type", "")
    assert "OmniForm AI" in res_root.text
    assert "Autonomous Google Forms Auto-Filler" in res_root.text
    assert "Live Automation Console" in res_root.text
    assert "Profile Database" in res_root.text
    assert "MCQ Memory Bank" in res_root.text
    assert "AI & Extension Settings" in res_root.text
    print("  -> Root endpoint (/) serves Dark Mode HTML Dashboard: PASSED")

    # 2. GET /static/index.html direct access
    res_static_html = client.get("/static/index.html")
    assert res_static_html.status_code == 200
    assert "OmniForm AI" in res_static_html.text
    print("  -> Static index.html direct mount: PASSED")

    # 3. GET /static/app.js access
    res_js = client.get("/static/app.js")
    assert res_js.status_code == 200
    assert "application/javascript" in res_js.headers.get("content-type", "")
    assert "initWebSocket" in res_js.text
    assert "loadProfiles" in res_js.text
    assert "playHitlChime" in res_js.text
    assert "btn-launch-bot" in res_js.text
    print("  -> Static app.js client controller: PASSED")


def test_profile_export_and_import_apis():
    """Verify profile bulk JSON export and import API endpoints."""
    print("[TEST 2/3] Verifying Profile Bulk Export & Import Endpoints...")
    client = TestClient(app)

    # 1. Test GET /api/profile/export
    res_export = client.get("/api/profile/export")
    assert res_export.status_code == 200
    profiles = res_export.json()
    assert isinstance(profiles, list)
    assert len(profiles) >= 18
    sample_key = profiles[0]["field_key"]
    assert sample_key is not None
    print(f"  -> Profile export API returned {len(profiles)} items: PASSED")

    # 2. Test POST /api/profile/import with new and updated fields
    import_payload = [
        {
            "field_key": "github_portfolio_url",
            "display_name": "GitHub Portfolio URL",
            "aliases": ["github link", "github profile", "github repo link"],
            "field_value": "https://github.com/alexchen-dev",
            "category": "contact",
        },
        {
            "field_key": "linkedin_profile_url",
            "display_name": "LinkedIn Profile URL",
            "aliases": ["linkedin url", "linkedin page"],
            "field_value": "https://linkedin.com/in/alexchen-eng",
            "category": "contact",
        },
    ]

    res_import = client.post("/api/profile/import", json=import_payload)
    assert res_import.status_code == 200
    data = res_import.json()
    assert data["success"] is True
    assert data["data"]["count"] == 2
    print("  -> Bulk profile import API (2 entries): PASSED")

    # Verify directly via GET /api/profile/{field_key}
    res_check = client.get("/api/profile/github_portfolio_url")
    assert res_check.status_code == 200
    assert res_check.json()["field_value"] == "https://github.com/alexchen-dev"
    assert "github link" in res_check.json()["aliases"]
    print("  -> Imported field verification in SQLite: PASSED")


def test_launcher_scripts_and_documentation():
    """Verify presence and validity of run_windows.bat, run_unix.sh, and README.md."""
    print("[TEST 3/3] Verifying One-Click Launchers and Enterprise Documentation...")

    # 1. Verify run_windows.bat
    bat_file = WORKSPACE_ROOT / "run_windows.bat"
    assert bat_file.exists(), "run_windows.bat must exist in project root"
    bat_content = bat_file.read_text(encoding="utf-8")
    assert "@echo off" in bat_content
    assert "python" in bat_content.lower()
    assert ".venv" in bat_content
    assert "requirements.txt" in bat_content
    assert "playwright install chromium" in bat_content
    assert "localhost:11434" in bat_content
    assert "uvicorn app.main:app" in bat_content
    assert "http://127.0.0.1:8000" in bat_content
    print("  -> run_windows.bat structure & dependencies: PASSED")

    # 2. Verify run_unix.sh
    sh_file = WORKSPACE_ROOT / "run_unix.sh"
    assert sh_file.exists(), "run_unix.sh must exist in project root"
    sh_content = sh_file.read_text(encoding="utf-8")
    assert sh_content.startswith("#!/usr/bin/env bash")
    assert ".venv" in sh_content
    assert "requirements.txt" in sh_content
    assert "playwright install chromium" in sh_content
    assert "localhost:11434" in sh_content
    assert "uvicorn app.main:app" in sh_content
    print("  -> run_unix.sh structure & dependencies: PASSED")

    # 3. Verify README.md
    readme_file = WORKSPACE_ROOT / "README.md"
    assert readme_file.exists(), "README.md must exist in project root"
    readme_content = readme_file.read_text(encoding="utf-8")
    assert "# OmniForm AI" in readme_content
    assert "```mermaid" in readme_content
    assert "3-Tier Hybrid AI" in readme_content
    assert "Chrome Extension" in readme_content
    assert "WebSocket" in readme_content
    assert "run_windows.bat" in readme_content
    assert "run_unix.sh" in readme_content
    print("  -> README.md architecture & documentation: PASSED")


def main():
    print("======================================================================")
    print("OmniForm AI: Phase 6 Dark-Mode Command Center UI & Launchers Verification")
    print("======================================================================\n")

    seed_file = WORKSPACE_ROOT / "seed_profile.json"
    asyncio.run(init_db(seed_file_path=seed_file))

    test_root_and_static_dashboard()
    test_profile_export_and_import_apis()
    test_launcher_scripts_and_documentation()

    print("\n======================================================================")
    print("ALL PHASE 6 ARCHITECTURAL REQUIREMENTS VERIFIED 100% SUCCESSFULLY!")
    print("======================================================================")


if __name__ == "__main__":
    main()
