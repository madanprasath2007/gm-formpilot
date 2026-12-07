"""
OmniForm AI: Enterprise Configuration & Runtime Settings Manager
Handles environment variables, Pydantic v2 validation, thread-safe runtime overrides,
and structured logging initialization.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from threading import Lock
from typing import Any, Dict, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Base workspace directory
BASE_DIR: Path = Path(__file__).resolve().parent.parent


def mask_api_key(key: Optional[str]) -> str:
    """Safely mask sensitive API keys for UI/API exposure."""
    if not key or len(key.strip()) == 0:
        return ""
    stripped = key.strip()
    if len(stripped) <= 8:
        return "*" * len(stripped)
    return f"{stripped[:4]}...{stripped[-4:]}"


class AppSettings(BaseSettings):
    """Immutable environment baseline settings."""

    # Application Metadata
    APP_NAME: str = Field(default="GM FormPilot", description="Application display name")
    APP_ENV: str = Field(default="development", description="Environment: development, test, production")
    HOST: str = Field(default="127.0.0.1", description="Server bind host")
    PORT: int = Field(default=8000, description="Server bind port")
    DEBUG: bool = Field(default=False, description="FastAPI debug mode")
    LOG_LEVEL: str = Field(default="INFO", description="Standard logging level")

    # Storage Paths
    SQLITE_DB_PATH: str = Field(
        default="./omniform.db",
        description="Path to local SQLite database file",
    )
    BROWSER_PROFILE_DIR: str = Field(
        default="./browser_session",
        description="Directory for persistent browser profiles and cookies",
    )

    # Local AI Configuration (Ollama)
    OLLAMA_BASE_URL: str = Field(
        default="http://localhost:11434",
        description="Base URL for local Ollama server instance",
    )
    PRIMARY_LOCAL_MODEL: str = Field(
        default="qwen2.5:3b",
        description="Primary fast zero-shot model for form filling and reasoning",
    )
    FALLBACK_LOCAL_MODEL: str = Field(
        default="llama3.2:3b",
        description="Secondary local fallback model for Ollama",
    )
    VISION_LOCAL_MODEL: str = Field(
        default="moondream",
        description="Local vision-language model for multimodal/image MCQ solving",
    )

    # Cloud AI Fallback API Keys (Google Gemini & Groq)
    GEMINI_API_KEY: Optional[str] = Field(
        default="",
        description="Optional Google Gemini API key for cloud fallback",
    )
    GROQ_API_KEY: Optional[str] = Field(
        default="",
        description="Optional Groq Cloud API key for Llama 3.3 70B fast inference",
    )

    # Autonomous Confidence & Routing
    CONFIDENCE_THRESHOLD: float = Field(
        default=0.75,
        ge=0.0,
        le=1.0,
        description="Threshold below which answers trigger cloud LLM verification",
    )

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("DEBUG", mode="before")
    @classmethod
    def parse_debug_flag(cls, v: Any) -> bool:
        """Gracefully handle system env values like 'release' or string representations."""
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            clean = v.strip().lower()
            if clean in ("1", "true", "yes", "on", "debug"):
                return True
            if clean in ("0", "false", "no", "off", "release", "prod", "production", ""):
                return False
        return False

    @field_validator("CONFIDENCE_THRESHOLD")
    @classmethod
    def validate_confidence_threshold(cls, v: float) -> float:
        if not (0.0 <= v <= 1.0):
            raise ValueError("CONFIDENCE_THRESHOLD must be between 0.0 and 1.0")
        return round(v, 4)

    @property
    def resolved_db_path(self) -> Path:
        """Returns the fully resolved SQLite database path."""
        path = Path(self.SQLITE_DB_PATH)
        if not path.is_absolute():
            return BASE_DIR / path
        return path

    @property
    def resolved_browser_profile_dir(self) -> Path:
        """Returns the fully resolved browser profile directory."""
        path = Path(self.BROWSER_PROFILE_DIR)
        if not path.is_absolute():
            return BASE_DIR / path
        return path


class SettingsManager:
    """
    Thread-safe configuration manager providing dynamic runtime overrides
    without requiring backend server restarts.
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._base_settings = AppSettings()
        self._runtime_overrides: Dict[str, Any] = {}

    def get_settings(self) -> AppSettings:
        """Fetch active settings with runtime overrides applied."""
        with self._lock:
            if not self._runtime_overrides:
                return self._base_settings

            # Construct overridden dictionary
            current_dict = self._base_settings.model_dump()
            current_dict.update(self._runtime_overrides)
            return AppSettings.model_validate(current_dict)

    def update_settings(self, updates: Dict[str, Any]) -> AppSettings:
        """Apply runtime overrides after validation."""
        with self._lock:
            # Filter out None values and disallowed system keys
            valid_updates = {
                k: v for k, v in updates.items()
                if v is not None and hasattr(self._base_settings, k)
            }

            # Pre-validate by attempting instantiation
            test_dict = self._base_settings.model_dump()
            test_dict.update(self._runtime_overrides)
            test_dict.update(valid_updates)

            validated = AppSettings.model_validate(test_dict)
            self._runtime_overrides.update(valid_updates)
            return validated

    def reset_settings(self) -> AppSettings:
        """Purge all runtime overrides and revert to environment defaults."""
        with self._lock:
            self._runtime_overrides.clear()
            self._base_settings = AppSettings()
            return self._base_settings

    def get_public_view(self) -> Dict[str, Any]:
        """
        Returns active configuration safe for client-side / dashboard display,
        with secrets masked and runtime override indicators attached.
        """
        active = self.get_settings()
        data = active.model_dump()

        # Mask API Keys
        data["GEMINI_API_KEY_MASKED"] = mask_api_key(active.GEMINI_API_KEY)
        data["GROQ_API_KEY_MASKED"] = mask_api_key(active.GROQ_API_KEY)
        data["GEMINI_API_KEY_CONFIGURED"] = bool(active.GEMINI_API_KEY and active.GEMINI_API_KEY.strip())
        data["GROQ_API_KEY_CONFIGURED"] = bool(active.GROQ_API_KEY and active.GROQ_API_KEY.strip())

        # Never expose raw keys in public view
        data["GEMINI_API_KEY"] = data["GEMINI_API_KEY_MASKED"]
        data["GROQ_API_KEY"] = data["GROQ_API_KEY_MASKED"]

        # Indicate which keys are dynamically overridden at runtime
        with self._lock:
            data["RUNTIME_OVERRIDES"] = list(self._runtime_overrides.keys())

        return data


# Global Singleton Manager
settings_manager = SettingsManager()


def get_settings() -> AppSettings:
    """Helper shortcut to fetch current active settings."""
    return settings_manager.get_settings()


def setup_logging() -> logging.Logger:
    """Configures structured enterprise-grade console logging."""
    settings = get_settings()
    log_level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)

    log_format = (
        "[%(asctime)s.%(msecs)03d] [%(levelname)s] [%(name)s:%(lineno)d]: %(message)s"
    )
    date_format = "%Y-%m-%d %H:%M:%S"

    logging.basicConfig(
        level=log_level,
        format=log_format,
        datefmt=date_format,
        handlers=[
            logging.StreamHandler(sys.stdout),
        ],
        force=True,
    )

    logger = logging.getLogger("omniform")
    logger.setLevel(log_level)
    return logger


logger = setup_logging()

