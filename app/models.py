"""
OmniForm AI: Pydantic v2 Domain Models & Validation Schemas
Defines structured request/response entities for User Profile, QA Cache,
Execution Logs, Settings Management, and System Health.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator


# ==============================================================================
# Enums
# ==============================================================================

class ProfileCategory(str, Enum):
    """Categorical classification for user profile fields."""
    PERSONAL = "personal"
    ACADEMIC = "academic"
    CONTACT = "contact"
    CUSTOM = "custom"


class HealthStatus(str, Enum):
    """Overall and component health status states."""
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    ONLINE = "online"
    OFFLINE = "offline"


# ==============================================================================
# User Profile Models
# ==============================================================================

class UserProfileBase(BaseModel):
    """Base fields for User Profile."""
    field_key: str = Field(
        ...,
        min_length=2,
        max_length=64,
        pattern=r"^[a-z0-9_]+$",
        description="Unique identifier key in snake_case (e.g., register_number)",
    )
    display_name: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="Human-readable title (e.g., University Register Number)",
    )
    aliases: List[str] = Field(
        default_factory=list,
        description="List of alternative label phrasings and abbreviations",
    )
    field_value: str = Field(
        ...,
        description="Actual value to be populated into corresponding form input",
    )
    category: ProfileCategory = Field(
        default=ProfileCategory.CUSTOM,
        description="Field category (personal, academic, contact, custom)",
    )

    @field_validator("aliases")
    @classmethod
    def clean_and_normalize_aliases(cls, aliases: List[str]) -> List[str]:
        """Strip whitespace and lowercase all aliases for deterministic fuzzy matching."""
        cleaned: List[str] = []
        for alias in aliases:
            if isinstance(alias, str):
                normalized = alias.strip().lower()
                if normalized and normalized not in cleaned:
                    cleaned.append(normalized)
        return cleaned


class UserProfileCreate(UserProfileBase):
    """Payload to create a new user profile field."""
    pass


class UserProfileUpdate(BaseModel):
    """Payload to partially or completely update an existing user profile field."""
    display_name: Optional[str] = Field(None, min_length=1, max_length=128)
    aliases: Optional[List[str]] = None
    field_value: Optional[str] = None
    category: Optional[ProfileCategory] = None

    @field_validator("aliases")
    @classmethod
    def clean_and_normalize_aliases(cls, aliases: Optional[List[str]]) -> Optional[List[str]]:
        if aliases is None:
            return None
        cleaned: List[str] = []
        for alias in aliases:
            if isinstance(alias, str):
                normalized = alias.strip().lower()
                if normalized and normalized not in cleaned:
                    cleaned.append(normalized)
        return cleaned


class UserProfileResponse(UserProfileBase):
    """Full user profile entity returned from SQLite storage."""
    id: int
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class UserProfileListResponse(BaseModel):
    """Container for multiple user profile entities."""
    total: int
    items: List[UserProfileResponse]


# ==============================================================================
# QA Memory Cache Models
# ==============================================================================

class QACacheBase(BaseModel):
    """Base fields for caching MCQ questions and verified answers."""
    question_hash: str = Field(
        ...,
        min_length=8,
        max_length=128,
        description="Deterministic SHA-256 hash of normalized question and options",
    )
    question_text: str = Field(
        ...,
        min_length=1,
        description="Raw or sanitized question text extracted from Google Form",
    )
    options_json: Union[List[str], Dict[str, Any]] = Field(
        ...,
        description="MCQ options provided in the question",
    )
    correct_answer: Union[str, List[str], Dict[str, Any]] = Field(
        ...,
        description="The resolved correct answer option(s) or explanation payload",
    )
    reasoning: Optional[str] = Field(
        default=None,
        description="Chain-of-thought or explanation supporting the answer choice",
    )
    source_model: str = Field(
        ...,
        description="Model or engine that solved this question (e.g., qwen2.5:3b, gemini-1.5-flash)",
    )
    confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Confidence score between 0.0 and 1.0",
    )


class QACacheCreate(QACacheBase):
    """Payload to upsert a QA cache item."""
    pass


class QACacheResponse(QACacheBase):
    """Persisted QA cache entity with auto-increment id and creation timestamp."""
    id: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class QACacheListResponse(BaseModel):
    """Paginated collection of QA memory cache items."""
    total: int
    limit: int
    offset: int
    items: List[QACacheResponse]


class QACacheLookupRequest(BaseModel):
    """Query model for checking zero-latency cache hits."""
    question_text: str
    options: List[str] = Field(default_factory=list)


# ==============================================================================
# Execution Logs Models
# ==============================================================================

class ExecutionLogBase(BaseModel):
    """Execution telemetry record for an automated form completion run."""
    form_url: str = Field(..., description="Target Google Form URL")
    form_title: str = Field(..., description="Scraped or detected title of the form")
    total_questions: int = Field(..., ge=0, description="Total fields/questions detected")
    profile_matched: int = Field(..., ge=0, description="Fields auto-filled from user profile")
    ai_solved: int = Field(..., ge=0, description="MCQs or subjective answers generated by AI")
    user_prompted: int = Field(..., ge=0, description="Fields requiring manual user fallback")
    duration_ms: int = Field(..., ge=0, description="Total execution time in milliseconds")


class ExecutionLogCreate(ExecutionLogBase):
    """Payload to persist a new execution log entry."""
    pass


class ExecutionLogResponse(ExecutionLogBase):
    """Persisted execution log record with identifier and completion timestamp."""
    id: int
    timestamp: datetime

    model_config = ConfigDict(from_attributes=True)


class ExecutionLogListResponse(BaseModel):
    """Paginated collection of execution logs."""
    total: int
    limit: int
    offset: int
    items: List[ExecutionLogResponse]


# ==============================================================================
# Settings Models
# ==============================================================================

class SettingsUpdateRequest(BaseModel):
    """Dynamic runtime settings update request payload."""
    OLLAMA_BASE_URL: Optional[str] = None
    PRIMARY_LOCAL_MODEL: Optional[str] = None
    FALLBACK_LOCAL_MODEL: Optional[str] = None
    VISION_LOCAL_MODEL: Optional[str] = None
    GEMINI_API_KEY: Optional[str] = None
    GROQ_API_KEY: Optional[str] = None
    CONFIDENCE_THRESHOLD: Optional[float] = Field(None, ge=0.0, le=1.0)
    BROWSER_PROFILE_DIR: Optional[str] = None
    LOG_LEVEL: Optional[str] = None


class SettingsResponse(BaseModel):
    """Safely masked settings object for frontend dashboard consumption."""
    APP_NAME: str
    APP_ENV: str
    HOST: str
    PORT: int
    DEBUG: bool
    LOG_LEVEL: str
    SQLITE_DB_PATH: str
    BROWSER_PROFILE_DIR: str
    OLLAMA_BASE_URL: str
    PRIMARY_LOCAL_MODEL: str
    FALLBACK_LOCAL_MODEL: str
    VISION_LOCAL_MODEL: str
    GEMINI_API_KEY: str  # Masked
    GROQ_API_KEY: str    # Masked
    GEMINI_API_KEY_MASKED: str
    GROQ_API_KEY_MASKED: str
    GEMINI_API_KEY_CONFIGURED: bool
    GROQ_API_KEY_CONFIGURED: bool
    CONFIDENCE_THRESHOLD: float
    RUNTIME_OVERRIDES: List[str]


# ==============================================================================
# System Health & Diagnostic Models
# ==============================================================================

class TableStat(BaseModel):
    """Diagnostic stat for a single database table."""
    table_name: str
    row_count: int


class DatabaseHealth(BaseModel):
    """SQLite subsystem diagnostic status."""
    status: HealthStatus
    db_path: str
    size_bytes: int
    journal_mode: str
    tables: List[TableStat]
    error: Optional[str] = None


class OllamaHealth(BaseModel):
    """Local Ollama instance connectivity and model inventory."""
    status: HealthStatus
    base_url: str
    available_models: List[str]
    has_primary_model: bool
    has_fallback_model: bool
    has_vision_model: bool
    error: Optional[str] = None


class CloudAPIHealth(BaseModel):
    """Diagnostic check for a cloud LLM provider."""
    provider: str
    configured: bool
    key_preview: str


class HealthCheckResponse(BaseModel):
    """Comprehensive health check payload for backend orchestrator."""
    status: HealthStatus
    app_version: str
    timestamp: datetime
    database: DatabaseHealth
    ollama: OllamaHealth
    cloud_providers: List[CloudAPIHealth]


# ==============================================================================
# AI Engine Evaluation Models
# ==============================================================================

class QuestionEvaluationRequest(BaseModel):
    """Payload for evaluating a single form field or academic quiz question."""
    question_text: str = Field(..., min_length=1, description="Label or question prompt")
    options: Optional[List[str]] = Field(default=None, description="Available radio/checkbox/dropdown choices")
    input_type: Optional[str] = Field(default="text", description="Input type (text, radio, checkbox, dropdown, date)")
    image_urls: Optional[List[str]] = Field(default=None, description="Optional image URLs or data URIs attached to the question")
    force_tier: Optional[str] = Field(default=None, description="Force specific tier: tier_0, tier_1, tier_2, or null for auto")


class QuestionEvaluationResponse(BaseModel):
    """Result payload from the 3-Tier AI router and solver engine."""
    tier_used: str = Field(..., description="Engine tier: TIER_0_FUZZY, TIER_0_CACHE, TIER_1_LOCAL_3B, TIER_2_VISION, TIER_2_CLOUD_GROQ, TIER_2_CLOUD_GEMINI, MANUAL_FALLBACK")
    category: str = Field(..., description="Classified category: PROFILE_KNOWN, PROFILE_MISSING, ACADEMIC_QUIZ")
    answer_value: Any = Field(..., description="The resolved answer (text string, selected option string, or array)")
    selected_options_exact: List[str] = Field(default_factory=list, description="Exact matching option strings for DOM selection")
    selected_indices: List[int] = Field(default_factory=list, description="0-based indices corresponding to selected options")
    confidence: float = Field(..., ge=0.0, le=1.0, description="Confidence score between 0.0 and 1.0")
    reasoning: Optional[str] = Field(default=None, description="Logical explanation or derivation")
    source_model: str = Field(..., description="Engine or model that resolved the question")
    suggested_key: Optional[str] = Field(default=None, description="Suggested snake_case key if PROFILE_MISSING")
    cached: bool = Field(default=False, description="True if loaded from or written to QA memory cache")
    latency_ms: int = Field(..., ge=0, description="Processing duration in milliseconds")


# ==============================================================================
# Browser Automation Request / Response Models
# ==============================================================================

class FormAutomationRequest(BaseModel):
    """Payload to trigger autonomous Google Form filling via Playwright."""
    form_url: str = Field(..., description="Target Google Form URL to auto-fill")
    auto_submit: bool = Field(default=False, description="Whether to automatically click Submit on completion")
    headless: bool = Field(default=False, description="Run browser in background headless mode")


class FormAutomationResponse(BaseModel):
    """Execution telemetry summary for an automated form run."""
    status: str
    form_url: str
    form_title: str
    total_questions: int
    profile_matched: int
    ai_solved: int
    user_prompted: int
    pages_processed: int
    duration_ms: int


# ==============================================================================
# Chrome Extension Native Integration Models
# ==============================================================================

class ExtensionQuestionItem(BaseModel):
    """Single question block scraped from native Google Form tab DOM."""
    id: Optional[Union[str, int]] = None
    index: int = Field(default=0, description="0-based index of question on page")
    title: str = Field(..., description="Cleaned question label / heading")
    description: Optional[str] = Field(default=None, description="Helper subtitle text")
    input_type: str = Field(default="short_text", description="Detected input type")
    options: List[str] = Field(default_factory=list, description="Available choices")
    image_urls: List[str] = Field(default_factory=list, description="Embedded diagram/chart URLs")
    is_required: bool = Field(default=False, description="Whether question has required indicator")


class ExtensionBatchSolveRequest(BaseModel):
    """Batch payload sent from Chrome Extension content script."""
    form_url: Optional[str] = Field(default="", description="Active tab URL")
    form_title: Optional[str] = Field(default="", description="Scraped form page title")
    questions: List[ExtensionQuestionItem] = Field(..., description="List of questions to solve")


class ExtensionSingleSolveResponse(BaseModel):
    """Result for a single field in batch extension solving."""
    id: Optional[Union[str, int]] = None
    index: int
    title: str
    tier_used: str
    category: str
    answer_value: Any
    selected_options_exact: List[str] = Field(default_factory=list)
    selected_indices: List[int] = Field(default_factory=list)
    confidence: float
    reasoning: Optional[str] = None
    source_model: str
    suggested_key: Optional[str] = None
    cached: bool = False
    latency_ms: int


class ExtensionBatchSolveResponse(BaseModel):
    """Batch completion summary returned to Chrome Extension."""
    success: bool
    form_title: str
    total_questions: int
    profile_matched: int
    ai_solved: int
    user_prompted: int
    active_model: str
    results: List[ExtensionSingleSolveResponse]
    total_duration_ms: int


# ==============================================================================
# Orchestrator & Human-in-the-Loop (HITL) Models
# ==============================================================================

class HumanInputSubmission(BaseModel):
    """Payload submitted by user to resolve a PROFILE_MISSING pause."""
    field_key: str = Field(..., min_length=2, max_length=64, description="Profile field key")
    value: str = Field(..., description="Value to populate and save")
    aliases: Optional[List[str]] = Field(default=None, description="Optional search aliases")
    save_permanent: bool = Field(default=True, description="Whether to persist into SQLite user_profile")


class VerifiedQuestionItem(BaseModel):
    """Individual question answer verification record."""
    index: int
    title: str
    input_type: str
    options: List[str] = Field(default_factory=list)
    answer_value: Any
    selected_options: List[str] = Field(default_factory=list)
    tier_used: str
    confidence: float
    reasoning: Optional[str] = None
    is_required: bool = False
    is_valid: bool = True
    validation_badge: str = "VERIFIED"
    validation_notes: str = ""


class QuestionAnswerUpdateRequest(BaseModel):
    """Payload to manually update/re-select an answer in the pre-submission preview."""
    index: int = Field(..., ge=0, description="Zero-based index of question to update")
    answer_value: Any = Field(..., description="User-chosen corrected value")
    selected_options: Optional[List[str]] = Field(default=None, description="Matching option strings if choice-based")
    save_permanent: bool = Field(default=True, description="Whether to persist correction to SQLite QA cache / profile")


class SubmissionPreviewData(BaseModel):
    """Comprehensive form verification summary and screenshot preview data."""
    session_id: str
    form_title: str
    form_url: str
    preview_image_url: Optional[str] = None
    total_questions: int
    verified_count: int
    all_valid: bool
    validation_summary: str
    questions: List[VerifiedQuestionItem]


class SubmissionApprovalRequest(BaseModel):
    """Payload submitted by user to grant or deny form submission permission."""
    approved: bool = Field(..., description="True to confirm and submit, False to keep unsubmitted")
    reason: Optional[str] = Field(default="", description="Optional review comment or rejection note")


class OrchestratorSessionStatus(BaseModel):
    """Live state of the background automation orchestrator."""
    session_id: Optional[str] = None
    status: str = Field(
        default="IDLE",
        description="IDLE, RUNNING, PAUSED_FOR_HUMAN, PAUSED_FOR_SUBMISSION_APPROVAL, COMPLETED, ABORTED, FAILED",
    )
    form_url: Optional[str] = None
    form_title: Optional[str] = None
    current_question_index: int = 0
    current_question_title: Optional[str] = None
    pending_human_question: Optional[Dict[str, Any]] = None
    pending_submission_preview: Optional[Dict[str, Any]] = None
    metrics: Dict[str, Any] = Field(default_factory=dict)


# ==============================================================================
# General API Response Envelope
# ==============================================================================

class GenericApiResponse(BaseModel):
    """Standard success/failure operation status response."""
    success: bool
    message: str
    data: Optional[Any] = None

