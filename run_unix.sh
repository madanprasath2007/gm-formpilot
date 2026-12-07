#!/usr/bin/env bash
# ==============================================================================
# OmniForm AI: Autonomous Google Forms Auto-Filler & Hybrid MCQ Solver
# Unix (Linux / macOS) Production Launcher Script
# ==============================================================================

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "=============================================================================="
echo "       ___                   _  __                     _    ___ "
echo "      / _ \ _ __ ___  _ __  (_)/ _| ___  _ __ _ __ ___   / \  |_ _|"
echo "     | | | | '_ \` _ \| '_ \ | | |_ / _ \| '__| '_ \` _ \ / _ \  | | "
echo "     | |_| | | | | | | |_) || |  _| (_) | |  | | | | | / ___ \ | | "
echo "      \___/|_| |_| |_| .__/ |_|_|  \___/|_|  |_| |_| |/_/   \_\___|"
echo "                     |_|                                            "
echo "    Autonomous Google Forms Auto-Filler & Hybrid MCQ Solver (Enterprise)"
echo "=============================================================================="
echo ""

# 1. Detect Python 3.11+ Installation
PYTHON_BIN=""

for cmd in python3.11 python3 python; do
    if command -v "$cmd" > /dev/null 2>&1; then
        PY_VER=$("$cmd" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
        MAJOR=$("$cmd" -c "import sys; print(sys.version_info.major)")
        MINOR=$("$cmd" -c "import sys; print(sys.version_info.minor)")
        if [ "$MAJOR" -ge 3 ] && [ "$MINOR" -ge 11 ]; then
            PYTHON_BIN="$cmd"
            break
        fi
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    echo "[ERROR] Python 3.11+ is required but was not found on your PATH."
    echo "        Please install Python 3.11 or later (e.g. brew install python@3.11 or apt install python3.11)."
    exit 1
fi

echo "[*] Detected Python runtime: $("$PYTHON_BIN" --version)"
echo ""

# 2. Setup / Activate Virtual Environment (.venv)
if [ ! -d ".venv" ]; then
    echo "[*] Creating virtual environment (.venv)..."
    "$PYTHON_BIN" -m venv .venv
    echo "[OK] Virtual environment created."
else
    echo "[OK] Existing virtual environment found (.venv)."
fi

# shellcheck source=/dev/null
source .venv/bin/activate

# 3. Install / Verify Dependencies
echo "[*] Verifying and installing dependencies from requirements.txt..."
python -m pip install --upgrade pip --quiet
python -m pip install -r requirements.txt --quiet
echo "[OK] Dependencies verified."

# 4. Ensure Playwright Chromium Browser is Available
echo "[*] Ensuring Playwright Chromium browser is installed..."
playwright install chromium || echo "[WARNING] Playwright install chromium reported a non-zero exit code. Continuing..."

# 5. Health Check: Local Ollama AI Engine
echo "[*] Checking local Ollama AI engine connection (http://localhost:11434)..."
if curl -s --connect-timeout 2 http://localhost:11434/api/tags > /dev/null 2>&1; then
    echo "[OK] Ollama service detected and active at http://localhost:11434."
else
    echo "[NOTE] Ollama was not detected at http://localhost:11434."
    echo "       Local LLM solving will be paused until Ollama is launched."
    echo "       To enable local AI, start Ollama and run:"
    echo "           ollama run llama3.2:3b   or   ollama run qwen2.5:3b"
    echo "       (OmniForm AI will continue running using Tier 0 Profile/Cache & Cloud Fallback)."
fi

# 6. Launch Web Browser
echo ""
echo "=============================================================================="
echo "[READY] OmniForm AI Backend starting on http://127.0.0.1:8000"
echo "        Web Command Center: http://127.0.0.1:8000"
echo "        API Documentation:  http://127.0.0.1:8000/docs"
echo "=============================================================================="
echo ""

(
    sleep 2
    if command -v open > /dev/null 2>&1; then
        open "http://127.0.0.1:8000"
    elif command -v xdg-open > /dev/null 2>&1; then
        xdg-open "http://127.0.0.1:8000" > /dev/null 2>&1 || true
    fi
) &

# 7. Start Uvicorn Server
exec uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

