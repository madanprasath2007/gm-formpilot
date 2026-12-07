"""
GM FormPilot: Enterprise FastAPI Backend Application
Exposes REST APIs for User Profile CRUD, QA Memory Cache, Automation Logs,
Dynamic Runtime Settings, and System Health Diagnostics.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Dict, List, Optional

import httpx
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.ai_engine import evaluate_question
from app.config import BASE_DIR, get_settings, logger, mask_api_key, settings_manager
from app.form_bot import open_login_session, run_form_automation
from app.orchestrator import orchestrator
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
from app.models import (
    CloudAPIHealth,
    DatabaseHealth,
    ExecutionLogCreate,
    ExecutionLogListResponse,
    ExecutionLogResponse,
    ExtensionBatchSolveRequest,
    ExtensionBatchSolveResponse,
    ExtensionQuestionItem,
    ExtensionSingleSolveResponse,
    FormAutomationRequest,
    FormAutomationResponse,
    GenericApiResponse,
    HealthCheckResponse,
    HealthStatus,
    HumanInputSubmission,
    OllamaHealth,
    OrchestratorSessionStatus,
    ProfileCategory,
    QACacheCreate,
    QACacheListResponse,
    QACacheResponse,
    QuestionEvaluationRequest,
    QuestionEvaluationResponse,
    QuestionAnswerUpdateRequest,
    SettingsResponse,
    SettingsUpdateRequest,
    SubmissionApprovalRequest,
    SubmissionPreviewData,
    TableStat,
    UserProfileCreate,
    UserProfileListResponse,
    UserProfileResponse,
    UserProfileUpdate,
    VerifiedQuestionItem,
)


# ==============================================================================
# Application Lifespan (Startup & Shutdown)
# ==============================================================================

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manages backend startup initialization and graceful shutdown."""
    settings = get_settings()
    logger.info("Initializing %s v%s in %s mode...", settings.APP_NAME, __version__, settings.APP_ENV)

    # Initialize SQLite database and seed initial profile if empty
    seed_file = BASE_DIR / "seed_profile.json"
    await init_db(seed_file_path=seed_file)

    logger.info("Enterprise SQLite engine online. WAL mode verified.")
    logger.info("Listening on %s:%d", settings.HOST, settings.PORT)

    yield

    logger.info("Graceful shutdown sequence initiated for %s...", settings.APP_NAME)


# ==============================================================================
# FastAPI Application Configuration & CORS Setup
# ==============================================================================

app = FastAPI(
    title="GM FormPilot Backend",
    version=__version__,
    description=(
        "Autonomous Google Forms Auto-Filler & Hybrid MCQ Solver - "
        "Enterprise Backend Core with 3-Table SQLite Engine and Dynamic Config Manager"
    ),
    lifespan=lifespan,
)

# Robust Cross-Origin Resource Sharing (CORS) Configuration
# Permits unrestricted communication with Web Dashboard & Manifest V3 Chrome Extension
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Permits all localhost ports and chrome-extension:// origins
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)


@app.middleware("http")
async def add_no_cache_headers(request: Request, call_next):
    """Enforces no-cache headers for static dashboard assets to prevent stale browser caching."""
    response = await call_next(request)
    if request.url.path.startswith("/static") or request.url.path == "/":
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


# Mount Static UI Dashboard Assets
static_dir = BASE_DIR / "static"
static_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


# ==============================================================================
# Root & Information Endpoints
# ==============================================================================

@app.get("/", tags=["General"])
async def root_dashboard():
    """Serves the Dark-Mode Command Center dashboard or API discovery JSON."""
    index_file = static_dir / "index.html"
    if index_file.exists():
        return FileResponse(
            str(index_file),
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )

    settings = get_settings()
    return {
        "app": settings.APP_NAME,
        "version": __version__,
        "status": "online",
        "docs_url": "/docs",
        "health_url": "/api/health",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/manifest.json", include_in_schema=False)
async def get_manifest():
    manifest_path = static_dir / "manifest.json"
    return FileResponse(str(manifest_path), media_type="application/manifest+json")


@app.get("/sw.js", include_in_schema=False)
async def get_service_worker():
    sw_path = static_dir / "sw.js"
    return FileResponse(
        str(sw_path),
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


@app.get("/api/network/info", tags=["General"], summary="Get local LAN IP and mobile connect URLs")
async def get_network_info():
    """Detects primary LAN IP address and generates direct mobile connection URL."""
    import socket
    settings = get_settings()
    lan_ip = "127.0.0.1"
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        lan_ip = s.getsockname()[0]
        s.close()
    except Exception:
        pass

    mobile_url = f"http://{lan_ip}:{settings.PORT}"
    return {
        "status": "online",
        "lan_ip": lan_ip,
        "port": settings.PORT,
        "mobile_url": mobile_url,
        "pwa_ready": True,
        "manifest_url": "/manifest.json",
    }


# ==============================================================================
# User Profile Endpoints (/api/profile)
# ==============================================================================

@app.get(
    "/api/profile",
    response_model=UserProfileListResponse,
    tags=["User Profile"],
    summary="List all user profile fields",
)
async def list_profiles(
    category: Optional[ProfileCategory] = Query(None, description="Filter fields by category"),
) -> UserProfileListResponse:
    """Retrieve all stored user profile items, optionally filtered by category."""
    cat_val = category.value if category else None
    items = await db_get_all_profiles(category=cat_val)
    return UserProfileListResponse(
        total=len(items),
        items=[UserProfileResponse(**item) for item in items],
    )


@app.get(
    "/api/profile/export",
    tags=["User Profile"],
    summary="Export all user profile entries as downloadable JSON list",
)
async def export_profiles() -> List[Dict[str, Any]]:
    """Retrieves all user profile entries formatted for direct JSON export/backup."""
    items = await db_get_all_profiles()
    return items


@app.get(
    "/api/profile/{field_key}",
    response_model=UserProfileResponse,
    tags=["User Profile"],
    summary="Retrieve a specific profile field",
)
async def get_profile(field_key: str) -> UserProfileResponse:
    """Fetch a profile field by its unique key."""
    profile = await db_get_profile_by_key(field_key)
    if not profile:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Profile field '{field_key}' not found",
        )
    return UserProfileResponse(**profile)


@app.post(
    "/api/profile",
    response_model=UserProfileResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["User Profile"],
    summary="Create or upsert a user profile field",
)
async def create_profile(payload: UserProfileCreate) -> UserProfileResponse:
    """Creates a new user profile field or updates it if field_key already exists."""
    record = await db_upsert_profile(
        field_key=payload.field_key,
        display_name=payload.display_name,
        aliases=payload.aliases,
        field_value=payload.field_value,
        category=payload.category.value,
    )
    return UserProfileResponse(**record)


@app.put(
    "/api/profile/{field_key}",
    response_model=UserProfileResponse,
    tags=["User Profile"],
    summary="Update an existing profile field",
)
async def update_profile(field_key: str, payload: UserProfileUpdate) -> UserProfileResponse:
    """Updates attributes of an existing profile field."""
    existing = await db_get_profile_by_key(field_key)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Cannot update non-existent profile field '{field_key}'",
        )

    category_str = payload.category.value if payload.category else None
    updated = await db_update_profile(
        field_key=field_key,
        display_name=payload.display_name,
        aliases=payload.aliases,
        field_value=payload.field_value,
        category=category_str,
    )
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update profile field '{field_key}'",
        )
    return UserProfileResponse(**updated)


@app.delete(
    "/api/profile/{field_key}",
    response_model=GenericApiResponse,
    tags=["User Profile"],
    summary="Delete a profile field",
)
async def delete_profile(field_key: str) -> GenericApiResponse:
    """Deletes a profile field by its key."""
    success = await db_delete_profile(field_key)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Profile field '{field_key}' not found",
        )
    return GenericApiResponse(
        success=True,
        message=f"Profile field '{field_key}' successfully deleted",
    )


@app.post(
    "/api/profile/seed/reset",
    response_model=GenericApiResponse,
    tags=["User Profile"],
    summary="Reset user profile to original seed defaults",
)
async def reset_profiles_to_seed() -> GenericApiResponse:
    """Restores the user profile table from seed_profile.json."""
    seed_file = BASE_DIR / "seed_profile.json"
    count = await db_reset_profile_from_seed(seed_file)
    return GenericApiResponse(
        success=True,
        message=f"Profile table reset to seed data. {count} records loaded.",
        data={"seeded_count": count},
    )


@app.post(
    "/api/profile/import",
    response_model=GenericApiResponse,
    tags=["User Profile"],
    summary="Bulk import user profile entries from JSON",
)
async def import_profiles(payload: List[UserProfileCreate]) -> GenericApiResponse:
    """Imports or updates multiple profile entries from a JSON array."""
    imported = 0
    for item in payload:
        await db_upsert_profile(
            field_key=item.field_key,
            display_name=item.display_name,
            aliases=item.aliases,
            field_value=item.field_value,
            category=item.category.value,
        )
        imported += 1
    return GenericApiResponse(
        success=True,
        message=f"Successfully imported {imported} profile entries into SQLite.",
        data={"count": imported},
    )


# ==============================================================================
# QA Memory Cache Endpoints (/api/cache)
# ==============================================================================

@app.get(
    "/api/cache",
    response_model=QACacheListResponse,
    tags=["QA Memory Cache"],
    summary="List cached MCQ solutions",
)
async def list_qa_cache(
    limit: int = Query(50, ge=1, le=500, description="Page limit"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
    search: Optional[str] = Query(None, description="Search question text"),
) -> QACacheListResponse:
    """Lists cached question-answer pairs with optional search and pagination."""
    items, total = await db_list_qa_cache(limit=limit, offset=offset, search=search)
    return QACacheListResponse(
        total=total,
        limit=limit,
        offset=offset,
        items=[QACacheResponse(**item) for item in items],
    )


@app.get(
    "/api/cache/{question_hash}",
    response_model=QACacheResponse,
    tags=["QA Memory Cache"],
    summary="Get 0ms cached answer by question hash",
)
async def get_qa_cache_by_hash(question_hash: str) -> QACacheResponse:
    """Zero-latency lookup for a cached MCQ solution."""
    cached = await db_get_qa_by_hash(question_hash)
    if not cached:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No cached solution found for question hash '{question_hash}'",
        )
    return QACacheResponse(**cached)


@app.post(
    "/api/cache",
    response_model=QACacheResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["QA Memory Cache"],
    summary="Store or update a solved MCQ question in cache",
)
async def save_qa_cache_entry(payload: QACacheCreate) -> QACacheResponse:
    """Inserts or updates a solved MCQ in the high-speed cache."""
    saved = await db_upsert_qa_cache(
        question_hash=payload.question_hash,
        question_text=payload.question_text,
        options=payload.options_json,
        correct_answer=payload.correct_answer,
        reasoning=payload.reasoning,
        source_model=payload.source_model,
        confidence=payload.confidence,
    )
    return QACacheResponse(**saved)


@app.delete(
    "/api/cache/{question_hash}",
    response_model=GenericApiResponse,
    tags=["QA Memory Cache"],
    summary="Delete a cached question entry",
)
async def delete_qa_cache_entry(question_hash: str) -> GenericApiResponse:
    """Deletes a specific cached question entry."""
    success = await db_delete_qa_by_hash(question_hash)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Question hash '{question_hash}' not found in cache",
        )
    return GenericApiResponse(
        success=True,
        message=f"Cache entry '{question_hash}' successfully deleted",
    )


@app.delete(
    "/api/cache",
    response_model=GenericApiResponse,
    tags=["QA Memory Cache"],
    summary="Clear all cached questions",
)
async def clear_entire_qa_cache() -> GenericApiResponse:
    """Purges all entries from the QA memory cache."""
    deleted_count = await db_clear_all_qa()
    return GenericApiResponse(
        success=True,
        message=f"QA memory cache completely cleared. {deleted_count} entries removed.",
        data={"deleted_count": deleted_count},
    )


# ==============================================================================
# 3-Tier AI Engine Endpoints (/api/ai)
# ==============================================================================

@app.post(
    "/api/ai/evaluate-single",
    response_model=QuestionEvaluationResponse,
    tags=["AI Engine"],
    summary="Evaluate single field or solve MCQ with 3-Tier AI router",
)
async def evaluate_single_question(payload: QuestionEvaluationRequest) -> QuestionEvaluationResponse:
    """
    Evaluates a single question through the 3-Tier Hybrid AI Router:
    - Tier 0: <2ms deterministic & fuzzy matcher against user_profile + 0ms QA memory cache
    - Tier 1: Local Ollama 3B engine (qwen2.5:3b / llama3.2:3b) with post-processing guardrail
    - Tier 2: Multimodal vision (moondream) & cloud fallback (Groq / Gemini)
    """
    return await evaluate_question(
        question_text=payload.question_text,
        options=payload.options,
        input_type=payload.input_type,
        image_urls=payload.image_urls,
        force_tier=payload.force_tier,
    )


# ==============================================================================
# Chrome Extension Integration Endpoints (/api/extension)
# ==============================================================================

@app.post(
    "/api/extension/solve-question",
    response_model=ExtensionSingleSolveResponse,
    tags=["Chrome Extension"],
    summary="Solve individual question for Chrome Extension streaming",
)
async def extension_solve_single(payload: ExtensionQuestionItem) -> ExtensionSingleSolveResponse:
    """Evaluates a single question sent from the Chrome Extension content script."""
    eval_res = await evaluate_question(
        question_text=payload.title,
        options=payload.options,
        input_type=payload.input_type,
        image_urls=payload.image_urls,
    )
    return ExtensionSingleSolveResponse(
        id=payload.id,
        index=payload.index,
        title=payload.title,
        tier_used=eval_res.tier_used,
        category=eval_res.category,
        answer_value=eval_res.answer_value,
        selected_options_exact=eval_res.selected_options_exact,
        selected_indices=eval_res.selected_indices,
        confidence=eval_res.confidence,
        reasoning=eval_res.reasoning,
        source_model=eval_res.source_model,
        suggested_key=eval_res.suggested_key,
        cached=eval_res.cached,
        latency_ms=eval_res.latency_ms,
    )


@app.post(
    "/api/extension/solve-batch",
    response_model=ExtensionBatchSolveResponse,
    tags=["Chrome Extension"],
    summary="Solve batch of questions scraped directly from Google Forms tab",
)
async def extension_solve_batch(payload: ExtensionBatchSolveRequest) -> ExtensionBatchSolveResponse:
    """
    High-performance batch evaluator called by the Chrome Extension's 'AI Auto-Fill' button.
    Processes all scraped questions on the active page and returns exact DOM values.
    """
    import time
    from app.database import db_create_execution_log

    start_time = time.perf_counter()
    settings = get_settings()

    results: List[ExtensionSingleSolveResponse] = []
    profile_matched = 0
    ai_solved = 0
    user_prompted = 0

    for q in payload.questions:
        eval_res = await evaluate_question(
            question_text=q.title,
            options=q.options,
            input_type=q.input_type,
            image_urls=q.image_urls,
        )

        if eval_res.category == "PROFILE_KNOWN":
            profile_matched += 1
        elif eval_res.category == "ACADEMIC_QUIZ":
            ai_solved += 1
        elif eval_res.category == "PROFILE_MISSING" or eval_res.tier_used == "MANUAL_FALLBACK":
            user_prompted += 1

        results.append(
            ExtensionSingleSolveResponse(
                id=q.id,
                index=q.index,
                title=q.title,
                tier_used=eval_res.tier_used,
                category=eval_res.category,
                answer_value=eval_res.answer_value,
                selected_options_exact=eval_res.selected_options_exact,
                selected_indices=eval_res.selected_indices,
                confidence=eval_res.confidence,
                reasoning=eval_res.reasoning,
                source_model=eval_res.source_model,
                suggested_key=eval_res.suggested_key,
                cached=eval_res.cached,
                latency_ms=eval_res.latency_ms,
            )
        )

    total_duration_ms = int((time.perf_counter() - start_time) * 1000)

    # Telemetry logging to SQLite
    if payload.questions:
        try:
            await db_create_execution_log(
                form_url=payload.form_url or "chrome-extension://in-tab",
                form_title=payload.form_title or "Native Chrome Tab Form",
                total_questions=len(payload.questions),
                profile_matched=profile_matched,
                ai_solved=ai_solved,
                user_prompted=user_prompted,
                duration_ms=total_duration_ms,
            )
        except Exception as log_err:
            logger.warning("Extension batch telemetry logging error: %s", log_err)

    return ExtensionBatchSolveResponse(
        success=True,
        form_title=payload.form_title or "Google Form",
        total_questions=len(payload.questions),
        profile_matched=profile_matched,
        ai_solved=ai_solved,
        user_prompted=user_prompted,
        active_model=settings.PRIMARY_LOCAL_MODEL,
        results=results,
        total_duration_ms=total_duration_ms,
    )


# ==============================================================================
# Playwright Browser Automation Endpoints (/api/automation)
# ==============================================================================

@app.post(
    "/api/automation/start",
    response_model=FormAutomationResponse,
    tags=["Browser Automation"],
    summary="Start autonomous Google Form completion run",
)
async def start_form_automation(payload: FormAutomationRequest) -> FormAutomationResponse:
    """
    Launches persistent Playwright browser, parses the target Google Form,
    evaluates all fields through the 3-Tier AI Engine, auto-fills inputs,
    navigates multi-page sections, and applies the Safe Submission Guard.
    """
    logger.info("Automation run requested for form: %s", payload.form_url)
    result = await run_form_automation(
        form_url=payload.form_url,
        auto_submit=payload.auto_submit,
        headless=payload.headless,
    )
    return FormAutomationResponse(**result)


@app.post(
    "/api/automation/login-session",
    response_model=GenericApiResponse,
    tags=["Browser Automation"],
    summary="Open interactive browser window for Google Workspace login",
)
async def launch_login_session() -> GenericApiResponse:
    """
    Launches a dedicated Chromium window so the user can log into their
    college/organization Google Account. Session cookies are permanently saved.
    """
    logger.info("Opening interactive Google Workspace login session...")
    result = await open_login_session()
    return GenericApiResponse(
        success=True,
        message="Interactive login session opened in browser. Complete sign-in and close when done.",
        data=result,
    )


# ==============================================================================
# WebSocket & Orchestrator HITL Endpoints (/ws/automation & /api/orchestrator)
# ==============================================================================

@app.websocket("/ws/automation")
async def websocket_automation_endpoint(websocket: WebSocket) -> None:
    """
    Real-Time bi-directional WebSocket channel for:
    - Streaming execution telemetry (SESSION_STARTED, QUESTION_FILLED, PAGE_NAVIGATION)
    - Non-blocking Human-in-the-Loop (HITL) prompt emission (HUMAN_INPUT_REQUIRED)
    - In-tab human answer submission (SUBMIT_HUMAN_INPUT)
    - Live cancellation and abort controls (ABORT_RUN)
    """
    import json
    import time

    await orchestrator.ws_manager.connect(websocket)
    try:
        # Send current orchestrator snapshot on connect
        await websocket.send_json({
            "event": "ORCHESTRATOR_STATE",
            "timestamp": time.time(),
            "data": orchestrator.get_status(),
        })

        while True:
            raw_text = await websocket.receive_text()
            try:
                msg = json.loads(raw_text)
                action = str(msg.get("action", "")).upper()

                if action == "PING":
                    await websocket.send_json({"event": "PONG", "timestamp": time.time()})

                elif action == "START_RUN":
                    form_url = msg.get("form_url")
                    auto_submit = bool(msg.get("auto_submit", False))
                    headless = bool(msg.get("headless", False))
                    if form_url:
                        session = await orchestrator.start_session(
                            form_url=form_url,
                            auto_submit=auto_submit,
                            headless=headless,
                        )
                        await websocket.send_json({
                            "event": "SESSION_INITIATED",
                            "session_id": session.session_id,
                        })

                elif action == "SUBMIT_HUMAN_INPUT":
                    field_key = msg.get("field_key", "")
                    val = msg.get("value", "")
                    aliases = msg.get("aliases")
                    save_perm = bool(msg.get("save_permanent", True))

                    resolved = await orchestrator.submit_human_input(
                        field_key=field_key,
                        value=val,
                        aliases=aliases,
                        save_permanent=save_perm,
                    )
                    await websocket.send_json({
                        "event": "HUMAN_INPUT_RESOLVED",
                        "success": resolved,
                    })

                elif action == "APPROVE_SUBMISSION":
                    approved = bool(msg.get("approved", True))
                    reason = msg.get("reason", "")
                    resolved = await orchestrator.submit_approval(
                        approved=approved,
                        reason=reason,
                    )
                    await websocket.send_json({
                        "event": "SUBMISSION_APPROVAL_ACK",
                        "success": resolved,
                        "approved": approved,
                    })

                elif action == "UPDATE_QUESTION_ANSWER":
                    idx = int(msg.get("index", 0))
                    val = msg.get("answer_value") or msg.get("value", "")
                    selected_opts = msg.get("selected_options")
                    save_perm = bool(msg.get("save_permanent", True))
                    try:
                        res = await orchestrator.update_question_answer(
                            index=idx,
                            answer_value=val,
                            selected_options=selected_opts,
                            save_permanent=save_perm,
                        )
                        await websocket.send_json({
                            "event": "QUESTION_ANSWER_UPDATED_ACK",
                            "success": True,
                            "index": idx,
                            "preview": res.get("preview"),
                        })
                    except Exception as err:
                        await websocket.send_json({
                            "event": "ERROR",
                            "message": f"Could not update question #{idx + 1}: {err}",
                        })

                elif action in ("ABORT_RUN", "STOP_RUN"):
                    reason = msg.get("reason", "User requested abort")
                    aborted = await orchestrator.abort_run(reason=reason)
                    await websocket.send_json({
                        "event": "RUN_ABORTED",
                        "success": aborted,
                    })

            except json.JSONDecodeError:
                await websocket.send_json({"event": "ERROR", "message": "Invalid JSON format"})

    except WebSocketDisconnect:
        await orchestrator.ws_manager.disconnect(websocket)
    except Exception as exc:
        logger.warning("WebSocket exception: %s", exc)
        await orchestrator.ws_manager.disconnect(websocket)


@app.get(
    "/api/orchestrator/status",
    response_model=OrchestratorSessionStatus,
    tags=["Orchestrator & HITL"],
    summary="Get active automation session status",
)
async def get_orchestrator_status() -> OrchestratorSessionStatus:
    """Returns the live state, progress, and any pending HITL questions."""
    return OrchestratorSessionStatus(**orchestrator.get_status())


@app.post(
    "/api/orchestrator/human-input",
    response_model=GenericApiResponse,
    tags=["Orchestrator & HITL"],
    summary="Resolve pending HITL question via REST",
)
async def submit_human_input_rest(payload: HumanInputSubmission) -> GenericApiResponse:
    """Resolves an active pause on a PROFILE_MISSING question via REST."""
    resolved = await orchestrator.submit_human_input(
        field_key=payload.field_key,
        value=payload.value,
        aliases=payload.aliases,
        save_permanent=payload.save_permanent,
    )
    if not resolved:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No automation session is currently awaiting human input.",
        )
    return GenericApiResponse(
        success=True,
        message=f"Human input for '{payload.field_key}' resolved and applied.",
    )


@app.post(
    "/api/orchestrator/abort",
    response_model=GenericApiResponse,
    tags=["Orchestrator & HITL"],
    summary="Abort active automation run",
)
async def abort_active_run() -> GenericApiResponse:
    """Aborts the currently executing automation task cleanly."""
    aborted = await orchestrator.abort_run(reason="User initiated abort via API")
    if not aborted:
        return GenericApiResponse(
            success=False,
            message="No active running session to abort.",
        )
    return GenericApiResponse(
        success=True,
        message="Active automation run successfully aborted.",
    )


@app.post(
    "/api/orchestrator/approve-submission",
    response_model=GenericApiResponse,
    tags=["Orchestrator & HITL"],
    summary="Approve or hold form submission permission",
)
async def submit_approval_rest(payload: SubmissionApprovalRequest) -> GenericApiResponse:
    """Grants or denies human permission to submit the filled Google Form."""
    resolved = await orchestrator.submit_approval(
        approved=payload.approved,
        reason=payload.reason or "",
    )
    if not resolved:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No automation session is currently awaiting submission approval.",
        )
    action_text = "approved and submitted" if payload.approved else "held / rejected"
    return GenericApiResponse(
        success=True,
        message=f"Form submission permission {action_text}.",
        data={"approved": payload.approved},
    )


@app.get(
    "/api/orchestrator/submission-preview",
    response_model=GenericApiResponse,
    tags=["Orchestrator & HITL"],
    summary="Get pending form submission preview and audit data",
)
async def get_submission_preview_rest() -> GenericApiResponse:
    """Retrieves the full form preview and validation audit if awaiting submission approval."""
    session = orchestrator.current_session
    preview = getattr(session, "pending_submission_preview", None) or getattr(session, "last_submission_preview", None)
    if not session or not preview:
        return GenericApiResponse(
            success=False,
            message="No pending form submission preview available.",
            data=None,
        )
    return GenericApiResponse(
        success=True,
        message="Pending submission preview retrieved.",
        data=preview,
    )


@app.post(
    "/api/orchestrator/update-question-answer",
    response_model=GenericApiResponse,
    tags=["Orchestrator & HITL"],
    summary="Edit or re-select answer for a question in submission preview",
)
async def update_question_answer_rest(payload: QuestionAnswerUpdateRequest) -> GenericApiResponse:
    """Updates a question's answer during pre-submission review and re-fills live DOM."""
    try:
        result = await orchestrator.update_question_answer(
            index=payload.index,
            answer_value=payload.answer_value,
            selected_options=payload.selected_options,
            save_permanent=payload.save_permanent,
        )
        return GenericApiResponse(
            success=True,
            message=f"Question #{payload.index + 1} successfully updated and re-filled on form.",
            data=result,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )


# ==============================================================================
# Execution Logs Endpoints (/api/logs)
# ==============================================================================

@app.get(
    "/api/logs",
    response_model=ExecutionLogListResponse,
    tags=["Execution Logs"],
    summary="Retrieve automated run logs",
)
async def list_execution_logs(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> ExecutionLogListResponse:
    """Lists historical execution logs with pagination."""
    items, total = await db_list_execution_logs(limit=limit, offset=offset)
    return ExecutionLogListResponse(
        total=total,
        limit=limit,
        offset=offset,
        items=[ExecutionLogResponse(**item) for item in items],
    )


@app.post(
    "/api/logs",
    response_model=ExecutionLogResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Execution Logs"],
    summary="Record execution telemetry",
)
async def record_execution_log(payload: ExecutionLogCreate) -> ExecutionLogResponse:
    """Persists a new execution telemetry log record."""
    created = await db_create_execution_log(
        form_url=payload.form_url,
        form_title=payload.form_title,
        total_questions=payload.total_questions,
        profile_matched=payload.profile_matched,
        ai_solved=payload.ai_solved,
        user_prompted=payload.user_prompted,
        duration_ms=payload.duration_ms,
    )
    return ExecutionLogResponse(**created)


@app.get(
    "/api/logs/{log_id}",
    response_model=ExecutionLogResponse,
    tags=["Execution Logs"],
    summary="Get execution log by id",
)
async def get_execution_log(log_id: int) -> ExecutionLogResponse:
    """Fetches a specific execution log entry."""
    entry = await db_get_execution_log_by_id(log_id)
    if not entry:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Execution log #{log_id} not found",
        )
    return ExecutionLogResponse(**entry)


@app.delete(
    "/api/logs",
    response_model=GenericApiResponse,
    tags=["Execution Logs"],
    summary="Clear execution logs history",
)
async def clear_execution_logs() -> GenericApiResponse:
    """Purges all execution telemetry logs."""
    count = await db_clear_execution_logs()
    return GenericApiResponse(
        success=True,
        message=f"Execution logs cleared. {count} records deleted.",
        data={"deleted_count": count},
    )


# ==============================================================================
# Settings Endpoints (/api/settings)
# ==============================================================================

@app.get(
    "/api/settings",
    response_model=SettingsResponse,
    tags=["Settings"],
    summary="Get active configuration with masked API keys",
)
async def get_active_settings() -> SettingsResponse:
    """Returns runtime settings with sensitive API keys safely masked."""
    public_dict = settings_manager.get_public_view()
    return SettingsResponse(**public_dict)


@app.post(
    "/api/settings",
    response_model=SettingsResponse,
    tags=["Settings"],
    summary="Dynamically update runtime configuration",
)
@app.patch(
    "/api/settings",
    response_model=SettingsResponse,
    tags=["Settings"],
    summary="Dynamically patch runtime configuration",
)
async def update_active_settings(payload: SettingsUpdateRequest) -> SettingsResponse:
    """
    Applies live configuration overrides (e.g. models, keys, thresholds)
    without requiring a backend process restart.
    """
    update_data = payload.model_dump(exclude_unset=True)
    try:
        settings_manager.update_settings(update_data)
        logger.info("Runtime settings updated: %s", list(update_data.keys()))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid settings update: {str(exc)}",
        )

    return SettingsResponse(**settings_manager.get_public_view())


@app.post(
    "/api/settings/reset",
    response_model=SettingsResponse,
    tags=["Settings"],
    summary="Reset runtime overrides to .env defaults",
)
async def reset_active_settings() -> SettingsResponse:
    """Discards all live runtime overrides and reverts to environment baseline."""
    settings_manager.reset_settings()
    logger.info("Runtime settings reverted to baseline configuration.")
    return SettingsResponse(**settings_manager.get_public_view())


# ==============================================================================
# Health Diagnostics Endpoint (/api/health)
# ==============================================================================

@app.get(
    "/api/health",
    response_model=HealthCheckResponse,
    tags=["System Diagnostics"],
    summary="Comprehensive system health check",
)
async def check_system_health() -> HealthCheckResponse:
    """
    Verifies:
    1. SQLite database connectivity, journal mode, size, and table row counts.
    2. Local Ollama server connectivity (pinging /api/tags) and verifies if
       configured primary, fallback, and vision models are installed.
    3. Gemini and Groq API key configuration status.
    """
    settings = get_settings()

    # 1. Database Health Check
    raw_db_health = await db_check_health()
    db_health = DatabaseHealth(
        status=HealthStatus(raw_db_health["status"]),
        db_path=raw_db_health["db_path"],
        size_bytes=raw_db_health["size_bytes"],
        journal_mode=raw_db_health["journal_mode"],
        tables=[TableStat(**t) for t in raw_db_health["tables"]],
        error=raw_db_health["error"],
    )

    # 2. Local Ollama Server Health Check
    ollama_status = HealthStatus.OFFLINE
    available_models: List[str] = []
    has_primary = False
    has_fallback = False
    has_vision = False
    ollama_error: Optional[str] = None

    if not settings.OLLAMA_BASE_URL or not settings.OLLAMA_BASE_URL.strip():
        ollama_status = HealthStatus.OFFLINE
        ollama_error = "Local Ollama disabled (Cloud AI mode)"
    else:
        tags_url = f"{settings.OLLAMA_BASE_URL.rstrip('/')}/api/tags"
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                response = await client.get(tags_url)
                if response.status_code == 200:
                    ollama_status = HealthStatus.ONLINE
                    data = response.json()
                    raw_models = data.get("models", [])
                    available_models = [m.get("name", "") for m in raw_models if isinstance(m, dict)]

                    # Check model availability (partial tag matching for flexibility)
                    def model_matches(target: str, installed_list: List[str]) -> bool:
                        target_clean = target.strip().lower()
                        for inst in installed_list:
                            inst_clean = inst.strip().lower()
                            if target_clean == inst_clean or inst_clean.startswith(target_clean):
                                return True
                        return False

                    has_primary = model_matches(settings.PRIMARY_LOCAL_MODEL, available_models)
                    has_fallback = model_matches(settings.FALLBACK_LOCAL_MODEL, available_models)
                    has_vision = model_matches(settings.VISION_LOCAL_MODEL, available_models)
                else:
                    ollama_status = HealthStatus.DEGRADED
                    ollama_error = f"Ollama HTTP {response.status_code}: {response.text[:128]}"
        except httpx.ConnectError:
            ollama_status = HealthStatus.OFFLINE
            ollama_error = f"Cannot reach Ollama at {settings.OLLAMA_BASE_URL}. Ensure 'ollama serve' is running."
        except httpx.TimeoutException:
            ollama_status = HealthStatus.OFFLINE
            ollama_error = f"Connection timed out after 2.5s while contacting Ollama at {settings.OLLAMA_BASE_URL}"
        except Exception as exc:
            ollama_status = HealthStatus.UNHEALTHY
            ollama_error = f"Unexpected error contacting Ollama: {str(exc)}"

    ollama_health = OllamaHealth(
        status=ollama_status,
        base_url=settings.OLLAMA_BASE_URL,
        available_models=available_models,
        has_primary_model=has_primary,
        has_fallback_model=has_fallback,
        has_vision_model=has_vision,
        error=ollama_error,
    )

    # 3. Cloud Provider Diagnostics
    cloud_providers: List[CloudAPIHealth] = [
        CloudAPIHealth(
            provider="Google Gemini (Cloud Fallback)",
            configured=bool(settings.GEMINI_API_KEY and settings.GEMINI_API_KEY.strip()),
            key_preview=mask_api_key(settings.GEMINI_API_KEY),
        ),
        CloudAPIHealth(
            provider="Groq Cloud (Llama 3.3 70B Fallback)",
            configured=bool(settings.GROQ_API_KEY and settings.GROQ_API_KEY.strip()),
            key_preview=mask_api_key(settings.GROQ_API_KEY),
        ),
    ]

    # Calculate overall aggregate status (Healthy if DB is healthy and either Ollama OR a Cloud AI provider is ready)
    any_cloud_configured = any(cp.configured for cp in cloud_providers)
    if db_health.status != HealthStatus.HEALTHY:
        overall_status = HealthStatus.UNHEALTHY
    elif ollama_status != HealthStatus.ONLINE and not any_cloud_configured:
        overall_status = HealthStatus.DEGRADED
    else:
        overall_status = HealthStatus.HEALTHY

    return HealthCheckResponse(
        status=overall_status,
        app_version=__version__,
        timestamp=datetime.now(timezone.utc),
        database=db_health,
        ollama=ollama_health,
        cloud_providers=cloud_providers,
    )

