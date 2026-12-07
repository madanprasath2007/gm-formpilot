# OmniForm AI: Autonomous Google Forms Auto-Filler & Hybrid MCQ Solver

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg)](https://fastapi.tiangolo.com)
[![Playwright](https://img.shields.io/badge/Playwright-Async%20Python-45ba4b.svg)](https://playwright.dev/python/)
[![Ollama](https://img.shields.io/badge/Ollama-Local%203B%20AI-black.svg)](https://ollama.ai)
[![Manifest V3](https://img.shields.io/badge/Chrome%20Extension-Manifest%20V3-yellow.svg)](https://developer.chrome.com/docs/extensions/mv3/intro/)
[![License: MIT](https://img.shields.io/badge/License-MIT-purple.svg)](LICENSE)

**OmniForm AI** is an enterprise-grade, fault-tolerant autonomous system designed to eliminate repetitive student and workforce form filling. It intelligently navigates, parses, evaluates, and auto-fills arbitrary Google Forms with 100% zero manual data re-entry.

By combining an **instant deterministic fuzzy matcher (< 2ms)**, a **local 3B parameter LLM router (Ollama)**, **multimodal diagram solvers**, a **resilient Playwright DOM automation engine**, and a **Manifest V3 Chrome Extension**, OmniForm AI solves personal profile matching and technical/academic 1-mark multiple choice questions (MCQs) with high speed and privacy.

---

## High-Level Architecture

```mermaid
flowchart TD
    subgraph Browser Layer
        Ext[Chrome Extension MV3\nContent Script & Floating HUD]
        PlaywrightBot[Playwright Async Bot\nPersistent SSO Session]
        GForm[(Google Form Webpage\nWAI-ARIA Obfuscated DOM)]
    end

    subgraph Backend Core [FastAPI & Async Orchestrator]
        WS[WebSocket Orchestrator\n/ws/automation]
        REST[REST API Endpoints\nCRUD & Solve Gateways]
        StateMachine[HITL State Machine\nNon-Blocking asyncio.Future]
    end

    subgraph 3-Tier AI Router [app/ai_engine.py]
        T0[Tier 0: Fuzzy Matcher & QA Cache\nRapidFuzz + SHA-256 Lookup <2ms]
        T1[Tier 1: Local Ollama 3B\nqwen2.5:3b / llama3.2:3b JSON CoT]
        T2[Tier 2: Multimodal & Cloud Fallback\nmoondream:1.8b + Gemini/Groq]
    end

    subgraph Storage Layer [SQLite WAL Mode]
        DB_Profile[(user_profile\n18 Seed Fields + Aliases)]
        DB_Cache[(qa_memory_cache\nNormalized Question Hashes)]
        DB_Logs[(execution_logs\nAuditing & Telemetry)]
    end

    subgraph Frontend Command Center
        Dashboard[Tailwind CSS Dark-Mode UI\nReal-time Telemetry & Audio Chimes]
    end

    Ext <--> REST
    Ext <--> GForm
    PlaywrightBot <--> GForm
    PlaywrightBot <--> StateMachine
    StateMachine <--> WS
    WS <--> Dashboard
    REST <--> 3-Tier AI Router
    StateMachine <--> 3-Tier AI Router
    3-Tier AI Router --> T0
    T0 -->|Miss / Complex MCQ| T1
    T1 -->|Vision Diagram / Low Conf| T2
    T0 <--> DB_Profile
    T0 <--> DB_Cache
    T1 -.->|Auto-Cache| DB_Cache
    T2 -.->|Auto-Cache| DB_Cache
    StateMachine --> DB_Logs
```

---

## Key Features & Capabilities

### 1. 3-Tier Hybrid AI Routing Engine (`app/ai_engine.py`)
- **Tier 0 (Deterministic & Fuzzy Matcher — `< 2ms`, 0 LLM Cost):**
  - Instant lookup using normalized Levenshtein token sorting (`rapidfuzz.fuzz.token_sort_ratio >= 88`).
  - Supports compound slash variants (e.g. `Branch / Stream / Department`).
  - Instant SHA-256 hash lookup in the `qa_memory_cache` table for previously solved MCQs.
- **Tier 1 (Local Lightweight 3B Ollama Engine):**
  - Uses `qwen2.5:3b` or `llama3.2:3b` locally on CPU/GPU without cloud data leakage.
  - Strict JSON schema enforcement requiring Chain-of-Thought reasoning, confidence scores (0.00–1.00), and selected answer string.
  - Exact-Option Reconciler: Validates and anchors the selected option against the exact DOM option choices.
- **Tier 2 (Multimodal Vision & Cloud Fallback):**
  - Automatically identifies questions with embedded diagram/equation images.
  - Dispatches to `moondream:1.8b` for diagram visual reasoning.
  - Optional cloud fallback to **Google Gemini 1.5 Flash** or **Groq Llama 3.3 70B** when local confidence is below threshold.
  - Automatically caches verified answers back into SQLite for instant replay.

### 2. Bulletproof Playwright DOM Automation Engine (`app/form_bot.py`)
- **Persistent Authenticated Browser Context (`browser_session/`):**
  - Stores institutional Google Workspace cookies and sessions across runs—sign in once, stay authenticated forever.
- **WAI-ARIA Structural Fallback Selectors:**
  - Circumvents Google Forms obfuscated class names (`.Qr7Oae`, `.freebirdFormviewerViewNumberedItemContainer`).
  - Robust handlers for all 8 Google Form input types:
    1. Short Text & Paragraph (`input[type="text"]`, `textarea`)
    2. Single-Choice Radio Buttons (`div[role="radio"]`)
    3. Multi-Select Checkboxes (`div[role="checkbox"]`)
    4. Google Forms Custom Dropdowns (`div[role="listbox"]`)
    5. Linear Likert Scale (`div[role="radiogroup"]`)
    6. Date Selectors (`input[type="date"]`)
    7. Time Pickers (`input[type="time"]`)
    8. Matrix Grid Radios (`table[role="grid"]` or `div[role="group"]`)
- **Human-Like Action Dispatcher:**
  - Simulates randomized human typing delays (25ms–65ms) and fires synthetic `input`, `change`, and `blur` events so Google Closure internal validation registers the inputs without errors.
- **Safe Submission Guard:**
  - Prevents accidental form submissions. If `auto_submit=False`, the bot navigates to the final page, validates all fields, scrolls the Submit button into view, and halts safely.

### 3. Manifest V3 Chrome Extension (`chrome_extension/`)
- Direct in-browser auto-filling on live institutional forms requiring specialized SSO or firewall access.
- **Floating Glassmorphic HUD Widget:** Sleek pill badge in the bottom-right corner of Google Forms displaying real-time filled counters and active AI model.
- **Visual AI Telemetry Badges:** Injects color-coded pill tags directly above each question container:
  - 🟦 `Profile Matched (Fuzzy 94%)`
  - 🟩 `MCQ Solved (Ollama 3B - 98%)`
  - 🟨 `Cloud Fallback (Gemini - 95%)`
- **In-Tab Human-in-the-Loop Modal:** If an unknown personal profile question appears, a modal slides into the Google Form page allowing instant answering and permanent database syncing without leaving the tab.

### 4. Real-Time WebSocket Orchestrator & HITL State Machine (`app/orchestrator.py`)
- Real-time bi-directional streaming over `/ws/automation`.
- **Non-Blocking `asyncio.Future` Pause & Resume:**
  - When a profile question cannot be resolved (`PROFILE_MISSING`), the automation loop pauses in place without blocking the server event loop.
  - Emits a `HUMAN_INPUT_REQUIRED` event to the web dashboard and Chrome Extension.
  - User answers via UI; the answer is dynamically resolved into the paused Playwright task and permanently persisted into SQLite `user_profile`.

### 5. Dark-Mode Command Center UI (`static/index.html` & `static/app.js`)
- **4 Intuitive Tabs:**
  1. **Live Automation Console:** Form URL launcher, live question cards stream, split-screen stats, and audio chime alerts (synthesized via Web Audio API).
  2. **Profile Database:** View, search, add, edit, delete, and import/export the student profile data.
  3. **MCQ Memory Bank:** Inspect and manage learned questions and cached answers.
  4. **AI Settings & Chrome Extension Guide:** Dynamic model switching, API key updates, and 1-click extension loading guide.
- **Top Telemetry Header:** Live status indicators for Ollama, Cloud Fallback, and Google Login session launcher.

---

## Prerequisites

1. **Python 3.11+** (Windows, macOS, or Linux)
2. **Local Ollama** (Optional but strongly recommended for local offline execution):
   - Download from [ollama.ai](https://ollama.ai)
   - Pull recommended lightweight 3B models:
     ```bash
     ollama pull llama3.2:3b
     ollama pull qwen2.5:3b
     ollama pull moondream:1.8b
     ```
3. **Google Chrome** (For using the native Chrome Extension).

---

## Quickstart Guide

### Option A: Windows One-Click Launcher
Double-click `run_windows.bat` or run:
```cmd
run_windows.bat
```
*The script automatically detects Python, creates and activates `.venv`, installs requirements, verifies Playwright Chromium, checks Ollama connectivity, opens `http://127.0.0.1:8000` in your default browser, and starts the server.*

### Option B: Linux / macOS One-Click Launcher
Make the script executable and run:
```bash
chmod +x run_unix.sh
./run_unix.sh
```

### Option C: Manual Setup
```bash
# 1. Create and activate a virtual environment
python -m venv .venv

# Windows
.venv\Scripts\activate
# Unix/macOS
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Install Playwright browser
playwright install chromium

# 4. Copy environment configuration
cp .env.example .env

# 5. Launch backend server
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```
Open **[http://127.0.0.1:8000](http://127.0.0.1:8000)** in your browser.

---

## Installing the Chrome Extension

1. Open Google Chrome and navigate to `chrome://extensions/`.
2. Toggle the **"Developer mode"** switch in the top-right corner.
3. Click the **"Load unpacked"** button in the top-left corner.
4. Select the `chrome_extension` folder located inside the project directory:
   `c:\Users\ASUS\AUTO GOOGLE FORM WRITER\chrome_extension`
5. The **OmniForm AI Auto-Filler** extension icon will appear in your Chrome toolbar.
6. Open any Google Form (`https://docs.google.com/forms/...`). The floating AI HUD will appear automatically in the bottom-right corner!

---

## Configuration & Environment Variables (`.env`)

| Variable | Default Value | Description |
| :--- | :--- | :--- |
| `APP_NAME` | `OmniForm AI` | Application title |
| `APP_ENV` | `development` | Runtime environment (`development` / `production`) |
| `DEBUG` | `true` | Debug logging toggle |
| `HOST` | `127.0.0.1` | Server binding address |
| `PORT` | `8000` | Server binding port |
| `DATABASE_PATH` | `./omniform.db` | SQLite database file location (WAL mode) |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Endpoint for local Ollama instance |
| `DEFAULT_OLLAMA_MODEL` | `qwen2.5:3b` | Primary local text/MCQ model |
| `VISION_OLLAMA_MODEL` | `moondream:1.8b` | Local multimodal vision model |
| `GROQ_API_KEY` | `""` | Optional Groq Cloud API key for high-speed fallback |
| `GROQ_MODEL` | `llama-3.3-70b-versatile` | Cloud model for Groq fallback |
| `GEMINI_API_KEY` | `""` | Optional Google Gemini Cloud API key |
| `GEMINI_MODEL` | `gemini-1.5-flash` | Cloud model for Gemini fallback |
| `BROWSER_PROFILE_DIR` | `./browser_session` | Path to persistent Chromium user profile |
| `BROWSER_HEADLESS` | `false` | Run Playwright bot headless (`true`) or visible (`false`) |
| `CONFIDENCE_THRESHOLD` | `0.75` | Minimum AI confidence score before triggering cloud fallback |

---

## REST API & WebSocket Documentation

Interactive Swagger documentation is available at **[http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)**.

### Core Endpoints

#### User Profile
- `GET /api/profile`: Retrieve all profile fields (optional filter by `category`).
- `POST /api/profile`: Upsert an individual profile field.
- `PUT /api/profile/{field_key}`: Update existing profile item.
- `DELETE /api/profile/{field_key}`: Remove profile item.
- `GET /api/profile/export`: Download all profile fields as JSON.
- `POST /api/profile/import`: Bulk import profile fields from JSON.
- `POST /api/profile/seed/reset`: Reset profile table to the original 18 seed entries.

#### AI Evaluation & Memory Cache
- `POST /api/evaluate-question`: Direct 3-Tier AI router endpoint for a single question item.
- `GET /api/cache`: List all cached question-answer entries.
- `DELETE /api/cache/{question_hash}`: Remove a cached question entry.
- `POST /api/cache/clear`: Clear all QA memory entries.

#### Playwright Bot & Orchestrator
- `POST /api/form/login-session`: Launch persistent Chromium to `accounts.google.com` for 1-time login.
- `POST /api/form/run`: Launch Playwright autonomous form bot with given form URL.
- `POST /api/form/abort`: Cancel active form automation run.
- `GET /api/form/status`: Get current status of the automation orchestrator.
- `POST /api/form/human-input`: Submit response to a pending `PROFILE_MISSING` question.
- `WebSocket /ws/automation`: Bi-directional real-time telemetry and HITL event stream.

#### Chrome Extension Bridge
- `POST /api/extension/solve-batch`: Solves a batch of scraped questions from Chrome content script.
- `POST /api/extension/solve-single`: Solves a single scraped question item.

---

## Testing & Verification

OmniForm AI comes with an automated test suite across all 6 modular phases:

```bash
# Run the complete test suite
pytest -v

# Run individual phase test suites
pytest tests/test_phase1.py -v   # SQLite Database & Config Manager
pytest tests/test_phase2.py -v   # 3-Tier Hybrid AI Router & Fuzzy Matcher
pytest tests/test_phase3.py -v   # Playwright WAI-ARIA DOM Auto-Filler
pytest tests/test_phase4.py -v   # Manifest V3 Extension & Batch Bridge
pytest tests/test_phase5.py -v   # WebSocket Orchestrator & HITL State Machine
pytest tests/test_phase6.py -v   # Web Command Center UI & Launcher Verification
```

---

## Project Structure

```
AUTO GOOGLE FORM WRITER/
├── app/
│   ├── __init__.py           # Application package & version
│   ├── ai_engine.py          # 3-Tier Hybrid AI Router (Fuzzy + Ollama 3B + Vision/Cloud)
│   ├── config.py             # Pydantic v2 Config Manager & Dynamic Settings
│   ├── database.py           # SQLite WAL 3-table storage engine
│   ├── form_bot.py           # Playwright DOM scraper & multi-selector auto-filler
│   ├── main.py               # Enterprise FastAPI application & REST/WS routes
│   ├── models.py             # Pydantic v2 Domain schemas & Enums
│   └── orchestrator.py       # WebSocket manager & non-blocking HITL state machine
├── browser_session/          # Persistent Google Workspace Chromium profile
├── chrome_extension/         # Manifest V3 Chrome Extension
│   ├── background.js         # Service worker & context menus
│   ├── content.css           # Glassmorphic HUD styles & telemetry badge styling
│   ├── content.js            # DOM extractor, inline telemetry badges, in-tab modal
│   ├── manifest.json         # Manifest V3 declaration
│   ├── popup.html            # Extension action popup UI
│   ├── popup.js              # Extension popup controller
│   └── icons/                # Extension icon assets (16x16, 48x48, 128x128)
├── static/                   # Dark-Mode Command Center Web UI
│   ├── app.js                # Vanilla JS dashboard controller & Web Audio chime
│   └── index.html            # Tailwind CSS responsive 4-tab dashboard
├── tests/                    # Comprehensive unit and integration test suite
│   ├── mock_google_form.html # Synthetic 8-input-type Google Form DOM fixture
│   ├── test_phase1.py        # Database & Config tests
│   ├── test_phase2.py        # 3-Tier AI Router tests
│   ├── test_phase3.py        # Playwright scraper & filler tests
│   ├── test_phase4.py        # Chrome extension endpoint tests
│   ├── test_phase5.py        # WebSocket orchestrator & HITL tests
│   └── test_phase6.py        # Dashboard, endpoints & launcher tests
├── .env.example              # Sample environment template
├── omniform.db               # SQLite database file (WAL mode)
├── requirements.txt          # Production Python dependencies
├── run_unix.sh               # One-click launcher for Linux/macOS
├── run_windows.bat           # One-click launcher for Windows
├── seed_profile.json         # 18 rich default student profile fields & aliases
└── README.md                 # Complete system documentation
```

---

## License

OmniForm AI is open-source software licensed under the **MIT License**.

