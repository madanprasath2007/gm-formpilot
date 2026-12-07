"""
OmniForm AI: Asynchronous SQLite Database Engine
Manages schema initialization, WAL mode connection lifecycles, transactions,
and async CRUD operations for User Profile, QA Memory Cache, and Execution Logs.
"""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

import aiosqlite

from app.config import BASE_DIR, get_settings, logger


def utc_now_iso() -> str:
    """Returns current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


@asynccontextmanager
async def get_db_connection() -> AsyncGenerator[aiosqlite.Connection, None]:
    """
    Asynchronous connection context manager configured with:
    - WAL journal mode for high concurrency
    - NORMAL synchronous mode for balanced durability & performance
    - Foreign key constraints enabled
    - Row factory enabled for dict-style row access
    """
    settings = get_settings()
    db_path = settings.resolved_db_path

    # Ensure parent directory exists
    db_path.parent.mkdir(parents=True, exist_ok=True)

    db = await aiosqlite.connect(str(db_path))
    db.row_factory = aiosqlite.Row

    try:
        # Enable high-concurrency WAL mode & safety pragmas
        await db.execute("PRAGMA journal_mode = WAL;")
        await db.execute("PRAGMA synchronous = NORMAL;")
        await db.execute("PRAGMA foreign_keys = ON;")
        await db.execute("PRAGMA busy_timeout = 5000;")
        yield db
    finally:
        await db.close()


# ==============================================================================
# Database Schema Initialization & Seeding
# ==============================================================================

CREATE_USER_PROFILE_TABLE = """
CREATE TABLE IF NOT EXISTS user_profile (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    field_key TEXT UNIQUE NOT NULL,
    display_name TEXT NOT NULL,
    aliases TEXT NOT NULL,
    field_value TEXT NOT NULL,
    category TEXT NOT NULL CHECK(category IN ('personal', 'academic', 'contact', 'custom')),
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_user_profile_field_key ON user_profile(field_key);
CREATE INDEX IF NOT EXISTS idx_user_profile_category ON user_profile(category);
"""

CREATE_QA_MEMORY_CACHE_TABLE = """
CREATE TABLE IF NOT EXISTS qa_memory_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question_hash TEXT UNIQUE NOT NULL,
    question_text TEXT NOT NULL,
    options_json TEXT NOT NULL,
    correct_answer TEXT NOT NULL,
    reasoning TEXT,
    source_model TEXT NOT NULL,
    confidence REAL NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_qa_cache_question_hash ON qa_memory_cache(question_hash);
CREATE INDEX IF NOT EXISTS idx_qa_cache_created_at ON qa_memory_cache(created_at);
"""

CREATE_EXECUTION_LOGS_TABLE = """
CREATE TABLE IF NOT EXISTS execution_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    form_url TEXT NOT NULL,
    form_title TEXT NOT NULL,
    total_questions INTEGER NOT NULL,
    profile_matched INTEGER NOT NULL,
    ai_solved INTEGER NOT NULL,
    user_prompted INTEGER NOT NULL,
    duration_ms INTEGER NOT NULL,
    timestamp TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_execution_logs_timestamp ON execution_logs(timestamp);
CREATE INDEX IF NOT EXISTS idx_execution_logs_form_url ON execution_logs(form_url);
"""


async def init_db(
    seed_file_path: Optional[Path] = None,
) -> None:
    """
    Initializes all 3 SQLite tables and indexes.
    Seeds the user_profile table from seed_profile.json if it is currently empty.
    """
    settings = get_settings()
    db_path = settings.resolved_db_path
    logger.info("Initializing SQLite database at: %s", db_path)

    async with get_db_connection() as db:
        await db.executescript(CREATE_USER_PROFILE_TABLE)
        await db.executescript(CREATE_QA_MEMORY_CACHE_TABLE)
        await db.executescript(CREATE_EXECUTION_LOGS_TABLE)
        await db.commit()

    # Determine seed file path
    if seed_file_path is None:
        seed_file_path = BASE_DIR / "seed_profile.json"

    # Seed profile if empty
    await seed_profiles_if_empty(seed_file_path)
    logger.info("Database schema initialized and ready.")


async def seed_profiles_if_empty(seed_file_path: Path) -> int:
    """
    Loads default profile entries from seed_profile.json if user_profile is empty.
    Returns the number of seeded records.
    """
    if not seed_file_path.exists():
        logger.warning("Seed profile file not found at: %s. Skipping initial seeding.", seed_file_path)
        return 0

    async with get_db_connection() as db:
        async with db.execute("SELECT COUNT(*) AS cnt FROM user_profile;") as cursor:
            row = await cursor.fetchone()
            count = row["cnt"] if row else 0

        if count > 0:
            logger.info("user_profile table already contains %d entries. Skipping seeding.", count)
            return 0

        try:
            with open(seed_file_path, "r", encoding="utf-8") as f:
                seed_data = json.load(f)

            if not isinstance(seed_data, list):
                logger.error("Seed profile JSON must be a list of objects.")
                return 0

            now = utc_now_iso()
            inserted = 0

            for entry in seed_data:
                field_key = entry.get("field_key")
                display_name = entry.get("display_name")
                aliases = json.dumps(entry.get("aliases", []))
                field_value = entry.get("field_value", "")
                category = entry.get("category", "custom")

                if field_key and display_name:
                    await db.execute(
                        """
                        INSERT INTO user_profile (field_key, display_name, aliases, field_value, category, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?);
                        """,
                        (field_key, display_name, aliases, field_value, category, now),
                    )
                    inserted += 1

            await db.commit()
            logger.info("Successfully seeded %d profile entries into SQLite.", inserted)
            return inserted

        except Exception as exc:
            logger.error("Failed to seed user_profile table: %s", exc, exc_info=True)
            return 0


# ==============================================================================
# User Profile Database Operations
# ==============================================================================

def _row_to_profile(row: aiosqlite.Row) -> Dict[str, Any]:
    """Helper to convert a SQLite row to a User Profile dictionary."""
    aliases_raw = row["aliases"]
    try:
        aliases_list = json.loads(aliases_raw) if aliases_raw else []
    except Exception:
        aliases_list = []

    return {
        "id": row["id"],
        "field_key": row["field_key"],
        "display_name": row["display_name"],
        "aliases": aliases_list,
        "field_value": row["field_value"],
        "category": row["category"],
        "updated_at": row["updated_at"],
    }


async def db_get_all_profiles(category: Optional[str] = None) -> List[Dict[str, Any]]:
    """Retrieve all user profile fields, optionally filtered by category."""
    async with get_db_connection() as db:
        if category:
            query = "SELECT * FROM user_profile WHERE category = ? ORDER BY id ASC;"
            params = (category,)
        else:
            query = "SELECT * FROM user_profile ORDER BY id ASC;"
            params = ()

        async with db.execute(query, params) as cursor:
            rows = await cursor.fetchall()
            return [_row_to_profile(row) for row in rows]


async def db_get_profile_by_key(field_key: str) -> Optional[Dict[str, Any]]:
    """Retrieve a single user profile entry by unique field_key."""
    async with get_db_connection() as db:
        async with db.execute(
            "SELECT * FROM user_profile WHERE field_key = ? LIMIT 1;",
            (field_key,),
        ) as cursor:
            row = await cursor.fetchone()
            return _row_to_profile(row) if row else None


async def db_upsert_profile(
    field_key: str,
    display_name: str,
    aliases: List[str],
    field_value: str,
    category: str,
) -> Dict[str, Any]:
    """Insert a new profile entry or update an existing one by field_key."""
    now = utc_now_iso()
    aliases_json = json.dumps(aliases)

    async with get_db_connection() as db:
        await db.execute(
            """
            INSERT INTO user_profile (field_key, display_name, aliases, field_value, category, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(field_key) DO UPDATE SET
                display_name = excluded.display_name,
                aliases = excluded.aliases,
                field_value = excluded.field_value,
                category = excluded.category,
                updated_at = excluded.updated_at;
            """,
            (field_key, display_name, aliases_json, field_value, category, now),
        )
        await db.commit()

    record = await db_get_profile_by_key(field_key)
    if not record:
        raise RuntimeError(f"Failed to retrieve upserted profile: {field_key}")
    return record


async def db_update_profile(
    field_key: str,
    display_name: Optional[str] = None,
    aliases: Optional[List[str]] = None,
    field_value: Optional[str] = None,
    category: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Partially update an existing profile entry."""
    existing = await db_get_profile_by_key(field_key)
    if not existing:
        return None

    new_display_name = display_name if display_name is not None else existing["display_name"]
    new_aliases = aliases if aliases is not None else existing["aliases"]
    new_field_value = field_value if field_value is not None else existing["field_value"]
    new_category = category if category is not None else existing["category"]
    now = utc_now_iso()

    async with get_db_connection() as db:
        await db.execute(
            """
            UPDATE user_profile
            SET display_name = ?, aliases = ?, field_value = ?, category = ?, updated_at = ?
            WHERE field_key = ?;
            """,
            (new_display_name, json.dumps(new_aliases), new_field_value, new_category, now, field_key),
        )
        await db.commit()

    return await db_get_profile_by_key(field_key)


async def db_delete_profile(field_key: str) -> bool:
    """Delete a profile field by its key. Returns True if a record was removed."""
    async with get_db_connection() as db:
        cursor = await db.execute("DELETE FROM user_profile WHERE field_key = ?;", (field_key,))
        await db.commit()
        return cursor.rowcount > 0


async def db_reset_profile_from_seed(seed_file_path: Path) -> int:
    """Completely resets user_profile table and re-seeds from seed_profile.json."""
    async with get_db_connection() as db:
        await db.execute("DELETE FROM user_profile;")
        await db.commit()

    return await seed_profiles_if_empty(seed_file_path)


# ==============================================================================
# QA Memory Cache Operations
# ==============================================================================

def _row_to_qa_cache(row: aiosqlite.Row) -> Dict[str, Any]:
    """Helper to convert a SQLite row to QA Cache dict."""
    options_raw = row["options_json"]
    try:
        options = json.loads(options_raw) if options_raw else []
    except Exception:
        options = options_raw

    correct_answer_raw = row["correct_answer"]
    try:
        correct_answer = json.loads(correct_answer_raw) if correct_answer_raw else ""
    except Exception:
        correct_answer = correct_answer_raw

    return {
        "id": row["id"],
        "question_hash": row["question_hash"],
        "question_text": row["question_text"],
        "options_json": options,
        "correct_answer": correct_answer,
        "reasoning": row["reasoning"],
        "source_model": row["source_model"],
        "confidence": row["confidence"],
        "created_at": row["created_at"],
    }


async def db_get_qa_by_hash(question_hash: str) -> Optional[Dict[str, Any]]:
    """Instant 0ms lookup for an already solved MCQ question by deterministic hash."""
    async with get_db_connection() as db:
        async with db.execute(
            "SELECT * FROM qa_memory_cache WHERE question_hash = ? LIMIT 1;",
            (question_hash,),
        ) as cursor:
            row = await cursor.fetchone()
            return _row_to_qa_cache(row) if row else None


async def db_upsert_qa_cache(
    question_hash: str,
    question_text: str,
    options: Any,
    correct_answer: Any,
    reasoning: Optional[str],
    source_model: str,
    confidence: float,
) -> Dict[str, Any]:
    """Upsert question solution and reasoning into QA memory cache."""
    now = utc_now_iso()
    # Always serialize through json.dumps to preserve exact datatypes
    options_json = json.dumps(options)
    correct_answer_json = json.dumps(correct_answer)

    async with get_db_connection() as db:
        await db.execute(
            """
            INSERT INTO qa_memory_cache (
                question_hash, question_text, options_json, correct_answer, reasoning, source_model, confidence, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(question_hash) DO UPDATE SET
                question_text = excluded.question_text,
                options_json = excluded.options_json,
                correct_answer = excluded.correct_answer,
                reasoning = excluded.reasoning,
                source_model = excluded.source_model,
                confidence = excluded.confidence,
                created_at = excluded.created_at;
            """,
            (
                question_hash,
                question_text,
                options_json,
                correct_answer_json,
                reasoning,
                source_model,
                confidence,
                now,
            ),
        )
        await db.commit()

    record = await db_get_qa_by_hash(question_hash)
    if not record:
        raise RuntimeError(f"Failed to load cached QA entry: {question_hash}")
    return record


async def db_list_qa_cache(
    limit: int = 50,
    offset: int = 0,
    search: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], int]:
    """List QA memory cache entries with pagination and optional text search."""
    async with get_db_connection() as db:
        if search:
            like_term = f"%{search}%"
            count_query = "SELECT COUNT(*) AS total FROM qa_memory_cache WHERE question_text LIKE ?;"
            async with db.execute(count_query, (like_term,)) as cursor:
                row = await cursor.fetchone()
                total = row["total"] if row else 0

            data_query = (
                "SELECT * FROM qa_memory_cache WHERE question_text LIKE ? "
                "ORDER BY id DESC LIMIT ? OFFSET ?;"
            )
            async with db.execute(data_query, (like_term, limit, offset)) as cursor:
                rows = await cursor.fetchall()
                items = [_row_to_qa_cache(row) for row in rows]
                return items, total
        else:
            async with db.execute("SELECT COUNT(*) AS total FROM qa_memory_cache;") as cursor:
                row = await cursor.fetchone()
                total = row["total"] if row else 0

            data_query = "SELECT * FROM qa_memory_cache ORDER BY id DESC LIMIT ? OFFSET ?;"
            async with db.execute(data_query, (limit, offset)) as cursor:
                rows = await cursor.fetchall()
                items = [_row_to_qa_cache(row) for row in rows]
                return items, total


async def db_delete_qa_by_hash(question_hash: str) -> bool:
    """Delete a single cached QA entry by hash."""
    async with get_db_connection() as db:
        cursor = await db.execute(
            "DELETE FROM qa_memory_cache WHERE question_hash = ?;",
            (question_hash,),
        )
        await db.commit()
        return cursor.rowcount > 0


async def db_clear_all_qa() -> int:
    """Clear all records from qa_memory_cache. Returns count of deleted entries."""
    async with get_db_connection() as db:
        cursor = await db.execute("DELETE FROM qa_memory_cache;")
        await db.commit()
        return cursor.rowcount


# ==============================================================================
# Execution Logs Operations
# ==============================================================================

def _row_to_execution_log(row: aiosqlite.Row) -> Dict[str, Any]:
    """Helper to convert execution log SQLite row to dict."""
    return {
        "id": row["id"],
        "form_url": row["form_url"],
        "form_title": row["form_title"],
        "total_questions": row["total_questions"],
        "profile_matched": row["profile_matched"],
        "ai_solved": row["ai_solved"],
        "user_prompted": row["user_prompted"],
        "duration_ms": row["duration_ms"],
        "timestamp": row["timestamp"],
    }


async def db_create_execution_log(
    form_url: str,
    form_title: str,
    total_questions: int,
    profile_matched: int,
    ai_solved: int,
    user_prompted: int,
    duration_ms: int,
) -> Dict[str, Any]:
    """Record an automation run execution telemetry entry."""
    now = utc_now_iso()
    async with get_db_connection() as db:
        cursor = await db.execute(
            """
            INSERT INTO execution_logs (
                form_url, form_title, total_questions, profile_matched,
                ai_solved, user_prompted, duration_ms, timestamp
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                form_url,
                form_title,
                total_questions,
                profile_matched,
                ai_solved,
                user_prompted,
                duration_ms,
                now,
            ),
        )
        await db.commit()
        new_id = cursor.lastrowid

    log_entry = await db_get_execution_log_by_id(new_id)
    if not log_entry:
        raise RuntimeError(f"Failed to fetch created execution log with id {new_id}")
    return log_entry


async def db_get_execution_log_by_id(log_id: int) -> Optional[Dict[str, Any]]:
    """Retrieve an execution log entry by its primary key ID."""
    async with get_db_connection() as db:
        async with db.execute(
            "SELECT * FROM execution_logs WHERE id = ? LIMIT 1;",
            (log_id,),
        ) as cursor:
            row = await cursor.fetchone()
            return _row_to_execution_log(row) if row else None


async def db_list_execution_logs(
    limit: int = 50,
    offset: int = 0,
) -> Tuple[List[Dict[str, Any]], int]:
    """Paginated retrieval of execution telemetry logs."""
    async with get_db_connection() as db:
        async with db.execute("SELECT COUNT(*) AS total FROM execution_logs;") as cursor:
            row = await cursor.fetchone()
            total = row["total"] if row else 0

        async with db.execute(
            "SELECT * FROM execution_logs ORDER BY id DESC LIMIT ? OFFSET ?;",
            (limit, offset),
        ) as cursor:
            rows = await cursor.fetchall()
            items = [_row_to_execution_log(row) for row in rows]
            return items, total


async def db_clear_execution_logs() -> int:
    """Purge all execution telemetry history."""
    async with get_db_connection() as db:
        cursor = await db.execute("DELETE FROM execution_logs;")
        await db.commit()
        return cursor.rowcount


# ==============================================================================
# Health & Diagnostics
# ==============================================================================

async def db_check_health() -> Dict[str, Any]:
    """
    Examines SQLite connectivity, journal mode, database file size,
    and returns row counts for all three core tables.
    """
    settings = get_settings()
    db_path = settings.resolved_db_path

    health_info: Dict[str, Any] = {
        "status": "unhealthy",
        "db_path": str(db_path),
        "size_bytes": 0,
        "journal_mode": "unknown",
        "tables": [],
        "error": None,
    }

    try:
        if db_path.exists():
            health_info["size_bytes"] = db_path.stat().st_size

        async with get_db_connection() as db:
            # Check journal mode
            async with db.execute("PRAGMA journal_mode;") as cursor:
                row = await cursor.fetchone()
                if row:
                    health_info["journal_mode"] = str(row[0]).lower()

            # Inspect table row counts
            for table_name in ["user_profile", "qa_memory_cache", "execution_logs"]:
                try:
                    async with db.execute(f"SELECT COUNT(*) AS count FROM {table_name};") as cursor:
                        count_row = await cursor.fetchone()
                        cnt = count_row["count"] if count_row else 0
                        health_info["tables"].append({
                            "table_name": table_name,
                            "row_count": cnt,
                        })
                except Exception as table_err:
                    health_info["tables"].append({
                        "table_name": table_name,
                        "row_count": -1,
                    })
                    logger.warning("Error checking table %s: %s", table_name, table_err)

        health_info["status"] = "healthy"
    except Exception as exc:
        health_info["status"] = "unhealthy"
        health_info["error"] = str(exc)
        logger.error("Database health check failed: %s", exc)

    return health_info

