"""
OmniForm AI: Real-Time WebSocket Orchestrator & Human-in-the-Loop (HITL) Engine
Coordinates real-time bi-directional telemetry over WebSockets, non-blocking
pause/resume state machines for missing profile attributes, and abort lifecycle guards.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any, Dict, List, Optional, Set

from fastapi import WebSocket, WebSocketDisconnect

from app.config import get_settings, logger
from app.database import db_upsert_profile


# ==============================================================================
# WebSocket Connection Manager
# ==============================================================================

class WebSocketManager:
    """Manages active WebSocket connections from web dashboards and extensions."""

    def __init__(self) -> None:
        self._active_connections: Set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket) -> None:
        """Accepts and registers a new WebSocket client."""
        await websocket.accept()
        async with self._lock:
            self._active_connections.add(websocket)
        logger.info("WebSocket client connected. Total active: %d", len(self._active_connections))

    async def disconnect(self, websocket: WebSocket) -> None:
        """Removes a disconnected WebSocket client."""
        async with self._lock:
            self._active_connections.discard(websocket)
        logger.info("WebSocket client disconnected. Total active: %d", len(self._active_connections))

    async def broadcast(self, event_type: str, payload: Dict[str, Any]) -> None:
        """Broadcasts a structured JSON event to all connected clients."""
        message = json.dumps(
            {
                "event": event_type,
                "timestamp": time.time(),
                "data": payload,
            }
        )

        async with self._lock:
            stale_connections: List[WebSocket] = []
            for connection in list(self._active_connections):
                try:
                    await connection.send_text(message)
                except Exception as exc:
                    logger.debug("Failed to send to client; marking stale: %s", exc)
                    stale_connections.append(connection)

            for stale in stale_connections:
                self._active_connections.discard(stale)


# ==============================================================================
# Active Automation Session State
# ==============================================================================

class AutomationSession:
    """Encapsulates the live runtime state of an automation run."""

    def __init__(self, form_url: str, auto_submit: bool = False, headless: bool = False) -> None:
        self.session_id: str = f"sess_{uuid.uuid4().hex[:12]}"
        self.form_url: str = form_url
        self.form_title: str = "Initializing..."
        self.auto_submit: bool = auto_submit
        self.headless: bool = headless
        self.status: str = "IDLE"  # IDLE, RUNNING, PAUSED_FOR_HUMAN, COMPLETED, ABORTED, FAILED
        self.start_time: float = time.perf_counter()

        # Telemetry metrics
        self.total_questions: int = 0
        self.profile_matched: int = 0
        self.ai_solved: int = 0
        self.user_prompted: int = 0
        self.current_page: int = 1
        self.current_question_index: int = 0
        self.current_question_title: str = ""

        # Human-in-the-Loop State Machine
        self.human_input_future: Optional[asyncio.Future[Any]] = None
        self.pending_human_question: Optional[Dict[str, Any]] = None

        # Submission Approval State Machine (Preview & Permission Gate)
        self.submission_approval_future: Optional[asyncio.Future[bool]] = None
        self.pending_submission_preview: Optional[Dict[str, Any]] = None

        # Asynchronous Execution Task & Active Browser Context Handles
        self.task: Optional[asyncio.Task[Any]] = None
        self.active_bot: Optional[Any] = None
        self.active_page: Optional[Any] = None

    def to_dict(self) -> Dict[str, Any]:
        """Serializes session state for REST / WebSocket diagnostics."""
        duration_ms = int((time.perf_counter() - self.start_time) * 1000)
        return {
            "session_id": self.session_id,
            "status": self.status,
            "form_url": self.form_url,
            "form_title": self.form_title,
            "current_page": self.current_page,
            "current_question_index": self.current_question_index,
            "current_question_title": self.current_question_title,
            "pending_human_question": self.pending_human_question,
            "pending_submission_preview": self.pending_submission_preview,
            "metrics": {
                "total_questions": self.total_questions,
                "profile_matched": self.profile_matched,
                "ai_solved": self.ai_solved,
                "user_prompted": self.user_prompted,
                "duration_ms": duration_ms,
            },
        }


# ==============================================================================
# Automation Orchestrator Core
# ==============================================================================

class AutomationOrchestrator:
    """
    Central Coordinator managing Playwright execution, WebSocket events,
    and non-blocking Human-in-the-Loop pause/resume workflows.
    """

    def __init__(self) -> None:
        self.ws_manager = WebSocketManager()
        self._current_session: Optional[AutomationSession] = None
        self._lock = asyncio.Lock()

    @property
    def current_session(self) -> Optional[AutomationSession]:
        return self._current_session

    def get_status(self) -> Dict[str, Any]:
        """Returns the current orchestrator status dictionary."""
        if not self._current_session:
            return {
                "session_id": None,
                "status": "IDLE",
                "form_url": None,
                "form_title": None,
                "current_question_index": 0,
                "current_question_title": None,
                "pending_human_question": None,
                "pending_submission_preview": None,
                "metrics": {},
            }
        return self._current_session.to_dict()

    # ==========================================================================
    # Session Lifecycle Methods
    # ==========================================================================

    async def start_session(
        self,
        form_url: str,
        auto_submit: bool = False,
        headless: bool = False,
    ) -> AutomationSession:
        """Initializes and kicks off a new automated Google Form completion run."""
        async with self._lock:
            # If a session is already active, abort it first
            if self._current_session and self._current_session.status in (
                "RUNNING",
                "PAUSED_FOR_HUMAN",
                "PAUSED_FOR_SUBMISSION_APPROVAL",
            ):
                await self.abort_run(reason="Superceded by new run request")

            session = AutomationSession(form_url=form_url, auto_submit=auto_submit, headless=headless)
            session.status = "RUNNING"
            self._current_session = session

        # Launch the bot runner task in the background
        session.task = asyncio.create_task(self._run_automation_task(session))
        return session

    async def _run_automation_task(self, session: AutomationSession) -> None:
        """Background coroutine driving the Playwright bot."""
        from app.form_bot import GoogleFormsBot, close_login_session

        await close_login_session()
        bot = GoogleFormsBot(headless=session.headless)
        try:
            logger.info("Automation session %s started for %s", session.session_id, session.form_url)
            summary = await bot.process_form(
                form_url=session.form_url,
                auto_submit=session.auto_submit,
                orchestrator=self,
            )
            session.status = "COMPLETED"
            session.total_questions = summary.get("total_questions", 0)
            session.profile_matched = summary.get("profile_matched", 0)
            session.ai_solved = summary.get("ai_solved", 0)
            session.user_prompted = summary.get("user_prompted", 0)

            await self.notify_session_completed(summary)

        except asyncio.CancelledError:
            logger.info("Automation session %s was cancelled by user.", session.session_id)
            session.status = "ABORTED"
            await self.notify_session_aborted("Execution cancelled by user.")

        except Exception as exc:
            logger.error("Automation session %s failed: %s", session.session_id, exc, exc_info=True)
            session.status = "FAILED"
            await self.notify_session_error(str(exc))

        finally:
            await bot.close()

    async def abort_run(self, reason: str = "User requested abort") -> bool:
        """Safely stops the active automation run and cancels any pending HITL futures."""
        if not self._current_session or self._current_session.status not in (
            "RUNNING",
            "PAUSED_FOR_HUMAN",
            "PAUSED_FOR_SUBMISSION_APPROVAL",
        ):
            return False

        session = self._current_session
        logger.info("Aborting automation session %s: %s", session.session_id, reason)

        # Cancel human input future if currently waiting
        if session.human_input_future and not session.human_input_future.done():
            session.human_input_future.cancel()

        # Cancel submission approval future if waiting
        if session.submission_approval_future and not session.submission_approval_future.done():
            session.submission_approval_future.cancel()

        # Cancel Playwright task
        if session.task and not session.task.done():
            session.task.cancel()

        session.status = "ABORTED"
        await self.notify_session_aborted(reason)
        return True

    # ==========================================================================
    # Human-in-the-Loop (HITL) State Machine
    # ==========================================================================

    async def wait_for_human_input(
        self,
        index: int,
        question_text: str,
        suggested_key: str,
        input_type: str,
        options: List[str],
        timeout: float = 300.0,
    ) -> Any:
        """
        Pauses Playwright execution on a PROFILE_MISSING question.
        Emits HUMAN_INPUT_REQUIRED over WebSockets and non-blockingly awaits
        the user's response for up to 300 seconds.
        """
        session = self._current_session
        if not session:
            return ""

        loop = asyncio.get_running_loop()
        future: asyncio.Future[Any] = loop.create_future()

        session.human_input_future = future
        session.status = "PAUSED_FOR_HUMAN"
        session.pending_human_question = {
            "index": index,
            "question_text": question_text,
            "suggested_key": suggested_key,
            "input_type": input_type,
            "options": options,
        }

        # Broadcast event to web dashboard & extension
        await self.ws_manager.broadcast(
            "HUMAN_INPUT_REQUIRED",
            {
                "session_id": session.session_id,
                "index": index,
                "question_text": question_text,
                "suggested_key": suggested_key,
                "input_type": input_type,
                "options": options,
                "timeout_seconds": timeout,
            },
        )

        logger.info(
            "HITL: Paused at Q%d ('%s'). Waiting up to %.0fs for human input...",
            index + 1,
            question_text,
            timeout,
        )

        try:
            user_value = await asyncio.wait_for(future, timeout=timeout)
            logger.info("HITL: Received human input for Q%d: '%s'", index + 1, user_value)
            return user_value
        except asyncio.TimeoutError:
            logger.warning("HITL: Human input timed out after %.0fs. Proceeding with empty value.", timeout)
            return ""
        finally:
            session.human_input_future = None
            session.pending_human_question = None
            session.status = "RUNNING"

    async def submit_human_input(
        self,
        field_key: str,
        value: str,
        aliases: Optional[List[str]] = None,
        save_permanent: bool = True,
    ) -> bool:
        """
        Resolves the pending HITL future with the human-provided answer,
        persists it into SQLite user_profile if requested, and immediately
        resumes the Playwright execution loop.
        """
        session = self._current_session
        if not session or not session.human_input_future or session.human_input_future.done():
            logger.warning("No active session awaiting human input.")
            return False

        # Persist into SQLite user_profile
        if save_permanent and field_key and value:
            clean_aliases = aliases or [field_key.replace("_", " ")]
            try:
                await db_upsert_profile(
                    field_key=field_key,
                    display_name=field_key.replace("_", " ").title(),
                    aliases=clean_aliases,
                    field_value=value,
                    category="custom",
                )
                logger.info("Permanently saved new profile field '%s' to SQLite.", field_key)
            except Exception as e:
                logger.warning("Could not persist human field to SQLite: %s", e)

        # Resume Playwright loop
        session.human_input_future.set_result(value)
        return True

    # ==========================================================================
    # Submission Approval & Verification State Machine
    # ==========================================================================

    async def wait_for_submission_approval(
        self,
        preview_data: Dict[str, Any],
        timeout: float = 600.0,
    ) -> bool:
        """
        Pauses the automation loop after all form questions have been filled and verified.
        Emits SUBMISSION_APPROVAL_REQUIRED over WebSockets with visual preview and audit table.
        Awaits user confirmation (APPROVE_SUBMISSION) before clicking the final Submit button.
        """
        session = self._current_session
        if not session:
            logger.warning("No active session to request submission approval.")
            return False

        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        session.submission_approval_future = future
        session.pending_submission_preview = preview_data
        session.status = "PAUSED_FOR_SUBMISSION_APPROVAL"

        await self.ws_manager.broadcast(
            "SUBMISSION_APPROVAL_REQUIRED",
            preview_data,
        )

        logger.info(
            "SUBMISSION GATE: Form verified (%d questions, all_valid=%s). Awaiting human permission to submit (timeout: %.0fs)...",
            preview_data.get("total_questions", 0),
            preview_data.get("all_valid", False),
            timeout,
        )

        try:
            approved = await asyncio.wait_for(future, timeout=timeout)
            logger.info("SUBMISSION GATE: Decision received from user: approved=%s", approved)
            return bool(approved)
        except asyncio.TimeoutError:
            logger.warning("SUBMISSION GATE: Approval timed out after %.0fs. Keeping form unsubmitted.", timeout)
            return False
        finally:
            session.submission_approval_future = None
            session.last_submission_preview = session.pending_submission_preview
            session.status = "RUNNING"

    async def submit_approval(self, approved: bool, reason: str = "") -> bool:
        """
        Resolves the pending submission approval future, allowing the Playwright bot
        to proceed with physical submission or cleanly hold.
        """
        session = self._current_session
        if not session or not session.submission_approval_future or session.submission_approval_future.done():
            logger.warning("No active session awaiting submission approval.")
            return False

        logger.info("Resolving submission approval future: approved=%s, reason='%s'", approved, reason)
        session.submission_approval_future.set_result(approved)
        return True

    async def update_question_answer(
        self,
        index: int,
        answer_value: Any,
        selected_options: Optional[List[str]] = None,
        save_permanent: bool = True,
    ) -> Dict[str, Any]:
        """
        Allows human user to manually edit or re-select an answer in the Submission Preview Gate.
        Re-fills the answer into the active Google Form DOM, re-captures the preview screenshot,
        re-validates correctness, and optionally updates SQLite qa_memory_cache.
        """
        session = self._current_session
        preview = session.pending_submission_preview or getattr(session, "last_submission_preview", None)
        if not session or not preview:
            raise ValueError("No active automation session in submission approval stage.")

        questions = preview.get("questions", [])

        # Find question by index
        target_q = next((q for q in questions if q.get("index") == index), None)
        if not target_q and 0 <= index < len(questions):
            target_q = questions[index]

        if not target_q:
            raise ValueError(f"Question with index {index} not found in submission preview.")

        # Re-fill answer on the live Playwright browser page if active
        refill_result = {"success": False, "preview_image_url": preview.get("preview_image_url")}
        if session.active_bot and session.active_page:
            try:
                refill_result = await session.active_bot.update_and_refill_question(
                    page=session.active_page,
                    question=target_q,
                    new_value=answer_value,
                    selected_options=selected_options,
                    session_id=session.session_id,
                )
                if refill_result.get("preview_image_url"):
                    preview["preview_image_url"] = refill_result["preview_image_url"]
            except Exception as refill_err:
                logger.warning("Error re-filling question #%d on live page: %s", index + 1, refill_err)

        # Re-run answer correctness verification
        from app.form_bot import verify_question_answer
        is_valid, val_badge, val_notes = verify_question_answer(
            question=target_q,
            answer_value=answer_value,
            selected_options=selected_options or [],
            tier_used="HUMAN_OVERRIDE",
            confidence=1.0,
        )

        # Update target question dictionary
        target_q["answer_value"] = answer_value
        target_q["selected_options"] = selected_options or ([str(answer_value)] if answer_value else [])
        target_q["tier_used"] = "HUMAN_OVERRIDE"
        target_q["confidence"] = 1.0
        target_q["is_valid"] = is_valid
        target_q["validation_badge"] = "Verified (User)"
        target_q["validation_notes"] = f"Manually verified/edited by user. {val_notes}"

        # Recompute totals
        verified_count = sum(1 for q in questions if q.get("is_valid", False))
        all_valid = all(q.get("is_valid", False) for q in questions)
        preview["verified_count"] = verified_count
        preview["all_valid"] = all_valid

        # Optionally persist to SQLite cache
        if save_permanent:
            try:
                from app.ai_engine import compute_qa_hash
                from app.database import db_upsert_qa_cache
                q_hash = compute_qa_hash(target_q["title"], target_q.get("options"))
                await db_upsert_qa_cache(
                    question_hash=q_hash,
                    question_text=target_q["title"],
                    options=target_q.get("options", []),
                    correct_answer=answer_value,
                    reasoning="Manually verified and confirmed by user during pre-submission review.",
                    source_model="user_override",
                    confidence=1.0,
                )
                logger.info("Persisted manual answer correction to QA memory cache: '%s'", target_q["title"])
            except Exception as cache_err:
                logger.warning("Could not persist corrected answer to QA cache: %s", cache_err)

        # Broadcast update over WebSockets to all connected dashboard clients
        await self.ws_manager.broadcast(
            "SUBMISSION_PREVIEW_UPDATED",
            {
                "session_id": session.session_id,
                "updated_index": index,
                "preview": preview,
            },
        )

        return {
            "success": True,
            "session_id": session.session_id,
            "updated_index": index,
            "refilled_live_dom": refill_result.get("success", False),
            "preview": preview,
        }

    # ==========================================================================
    # Event Broadcasting Helpers
    # ==========================================================================

    async def notify_session_started(self, form_title: str, form_url: str, active_model: str) -> None:
        if self._current_session:
            self._current_session.form_title = form_title
        await self.ws_manager.broadcast(
            "SESSION_STARTED",
            {
                "session_id": self._current_session.session_id if self._current_session else None,
                "form_title": form_title,
                "form_url": form_url,
                "active_model": active_model,
            },
        )

    async def notify_question_processing(self, index: int, title: str, input_type: str) -> None:
        if self._current_session:
            self._current_session.current_question_index = index
            self._current_session.current_question_title = title
        await self.ws_manager.broadcast(
            "QUESTION_PROCESSING",
            {
                "index": index,
                "title": title,
                "input_type": input_type,
            },
        )

    async def notify_question_filled(
        self,
        index: int,
        title: str,
        tier_used: str,
        answer_value: Any,
        reasoning: Optional[str],
        confidence: float,
        latency_ms: int,
    ) -> None:
        await self.ws_manager.broadcast(
            "QUESTION_FILLED",
            {
                "index": index,
                "title": title,
                "tier_used": tier_used,
                "answer_value": answer_value,
                "reasoning": reasoning,
                "confidence": confidence,
                "latency_ms": latency_ms,
            },
        )

    async def notify_page_navigation(self, from_page: int, to_page: int) -> None:
        if self._current_session:
            self._current_session.current_page = to_page
        await self.ws_manager.broadcast(
            "PAGE_NAVIGATION",
            {
                "from_page": from_page,
                "to_page": to_page,
            },
        )

    async def notify_session_completed(self, summary: Dict[str, Any]) -> None:
        await self.ws_manager.broadcast(
            "SESSION_COMPLETED",
            summary,
        )

    async def notify_form_submitted(self, form_title: str, confirmation_text: str) -> None:
        """Broadcasts confirmed submission to clients."""
        await self.ws_manager.broadcast(
            "FORM_SUBMITTED_SUCCESS",
            {
                "session_id": self._current_session.session_id if self._current_session else None,
                "form_title": form_title,
                "confirmation_text": confirmation_text,
                "timestamp": time.time(),
            },
        )

    async def notify_submission_rejected(self, reason: str) -> None:
        """Broadcasts rejection/hold to clients."""
        await self.ws_manager.broadcast(
            "FORM_SUBMISSION_REJECTED",
            {
                "session_id": self._current_session.session_id if self._current_session else None,
                "reason": reason,
                "timestamp": time.time(),
            },
        )

    async def notify_session_aborted(self, reason: str) -> None:
        await self.ws_manager.broadcast(
            "SESSION_ABORTED",
            {
                "reason": reason,
            },
        )

    async def notify_session_error(self, error_message: str) -> None:
        await self.ws_manager.broadcast(
            "SESSION_ERROR",
            {
                "error": error_message,
            },
        )


# Global Singleton Orchestrator Instance
orchestrator = AutomationOrchestrator()

