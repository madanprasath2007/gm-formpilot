@echo off
setlocal enabledelayedexpansion

:: ==============================================================================
:: OmniForm AI: Autonomous Google Forms Auto-Filler & Hybrid MCQ Solver
:: Windows Production Launcher Script
:: ==============================================================================

cd /d "%~dp0"
title OmniForm AI - Autonomous Form Bot & MCQ Solver

echo ==============================================================================
echo        ___                   _  __                     _    ___ 
echo       / _ \ _ __ ___  _ __  (_)/ _| ___  _ __ _ __ ___   / \  |_ _|
echo      ^| ^| ^| ^| '_ ` _ \^| '_ \ ^| ^| ^|_ / _ \^| '__^| '_ ` _ \ / _ \  ^| ^| 
echo      ^| ^|_^| ^| ^| ^| ^| ^| ^| ^| ^| ^| ^| ^|  _^| (_) ^| ^|  ^| ^| ^| ^| ^| / ___ \ ^| ^| 
echo       \___/^|_^| ^|_^| ^|_^|_^| ^|_^|_^|_^|  \___/^|_^|  ^|_^| ^|_^| ^|/_/   \_\___^|
echo.
echo     Autonomous Google Forms Auto-Filler & Hybrid MCQ Solver (Enterprise)
echo ==============================================================================
echo.

:: 1. Detect Python 3.11+ Installation
set "PYTHON_CMD="

python --version >nul 2>&1
if !errorlevel! equ 0 (
    set "PYTHON_CMD=python"
) else (
    py -3.11 --version >nul 2>&1
    if !errorlevel! equ 0 (
        set "PYTHON_CMD=py -3.11"
    ) else (
        py -3 --version >nul 2>&1
        if !errorlevel! equ 0 (
            set "PYTHON_CMD=py -3"
        )
    )
)

if "%PYTHON_CMD%"=="" (
    echo [ERROR] Python 3.11+ was not detected on your PATH or via Python Launcher.
    echo         Please install Python 3.11 or later from https://www.python.org/
    echo         Ensure "Add Python to PATH" is checked during installation.
    pause
    exit /b 1
)

echo [*] Python runtime detected:
%PYTHON_CMD% --version
echo.

:: 2. Setup / Activate Virtual Environment (.venv)
if not exist ".venv\Scripts\python.exe" (
    echo [*] Creating virtual environment (.venv)...
    %PYTHON_CMD% -m venv .venv
    if !errorlevel! neq 0 (
        echo [ERROR] Failed to create virtual environment (.venv).
        pause
        exit /b 1
    )
    echo [OK] Virtual environment created.
) else (
    echo [OK] Existing virtual environment found (.venv).
)

call .venv\Scripts\activate.bat
if !errorlevel! neq 0 (
    echo [ERROR] Failed to activate virtual environment.
    pause
    exit /b 1
)

:: 3. Install / Verify Dependencies
echo [*] Verifying and installing dependencies from requirements.txt...
python -m pip install --upgrade pip --quiet
python -m pip install -r requirements.txt --quiet
if !errorlevel! neq 0 (
    echo [ERROR] Failed to install requirements from requirements.txt.
    pause
    exit /b 1
)
echo [OK] Dependencies verified.

:: 4. Verify Playwright Chromium Browser
echo [*] Ensuring Playwright Chromium browser is installed...
playwright install chromium
if !errorlevel! neq 0 (
    echo [WARNING] Playwright install chromium reported an issue. Continuing...
)

:: 5. Health Check: Local Ollama AI Engine
echo [*] Checking local Ollama AI engine connection (http://localhost:11434)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $res = Invoke-WebRequest -Uri 'http://localhost:11434/api/tags' -TimeoutSec 2 -UseBasicParsing; if ($res.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
if !errorlevel! equ 0 (
    echo [OK] Ollama service detected and active at http://localhost:11434.
) else (
    echo [NOTE] Ollama was not detected at http://localhost:11434.
    echo        Local LLM solving will be paused until Ollama is launched.
    echo        To enable local AI, open another terminal and run:
    echo            ollama run llama3.2:3b   or   ollama run qwen2.5:3b
    echo        (OmniForm will continue running using Tier 0 Profile/Cache & Cloud Fallback).
)

:: 6. Launch Command Center Web UI and FastAPI Backend Server
echo.
echo ==============================================================================
echo [READY] OmniForm AI Backend starting on http://127.0.0.1:8000
echo         Web Command Center: http://127.0.0.1:8000
echo         API Documentation:  http://127.0.0.1:8000/docs
echo ==============================================================================
echo.

:: Open Default Web Browser after 1.5 second delay in background
start "" powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Sleep -Milliseconds 1500; Start-Process 'http://127.0.0.1:8000'"

:: Start Uvicorn Server
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

