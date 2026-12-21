import re
from typing import Any

from langchain_google_genai import ChatGoogleGenerativeAI, GoogleGenerativeAIEmbeddings
from pydantic import ValidationError

from app.core.config import Settings, get_settings


class AIConfigurationError(RuntimeError):
    """Raised when required Google Gemini environment variables are missing."""


class GeminiAPIError(RuntimeError):
    """Structured error carrying category, retryability, and redacted diagnostics."""

    def __init__(
        self,
        message: str,
        *,
        error_category: str,
        is_retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.error_category = error_category
        self.is_retryable = is_retryable


_SENSITIVE_KEY_RE = re.compile(
    r"(AIza[0-9A-Za-z\-_]{10,}|AQ\.[0-9A-Za-z\-_\.]{10,}|(key|token|api_key)=[^&\s'\"]+)",
    re.IGNORECASE,
)


def redact_sensitive_text(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return "Unknown Gemini API error"
    return _SENSITIVE_KEY_RE.sub("[REDACTED]", text)[:400]


def classify_gemini_exception(exc: Exception) -> tuple[str, bool, str]:
    """Classify Gemini/LangChain exceptions into actionable categories & retryability.

    Returns (error_category, is_retryable, safe_diagnostic_message).
    """
    safe_msg = redact_sensitive_text(exc)
    low = f"{type(exc).__name__} {safe_msg}".lower()

    if isinstance(exc, AIConfigurationError):
        return "not_configured", False, safe_msg
    if isinstance(exc, ValidationError) or "validationerror" in low or "pydantic" in low:
        return "validation_error", False, f"Structured output failed schema validation: {safe_msg}"
    if "jsondecodeerror" in low or "invalid json" in low or "outputparserexception" in low:
        return "invalid_response", False, f"Gemini returned an unparseable structured response: {safe_msg}"
    if isinstance(exc, (TimeoutError, asyncio_timeout_type())) or any(
        tok in low for tok in ("timeout", "timed out", "deadlineexceeded", "deadline exceeded", "504")
    ):
        return "timeout", True, f"Gemini API request timed out: {safe_msg}"
    if any(tok in low for tok in ("401", "403", "unauthenticated", "permissiondenied", "api key not valid", "invalid api key")):
        return "auth_error", False, f"Gemini API authentication/permission failure: {safe_msg}"
    if any(tok in low for tok in ("quota", "billing", "insufficient", "exhausted_quota")):
        return "quota_exceeded", False, f"Gemini API quota exceeded: {safe_msg}"
    if any(tok in low for tok in ("429", "resourceexhausted", "rate limit", "too many requests")):
        return "rate_limit", True, f"Gemini API rate limited: {safe_msg}"
    if any(tok in low for tok in ("500", "502", "503", "serviceunavailable", "internalservererror", "unavailable", "connection")):
        return "server_error", True, f"Gemini API temporary service error: {safe_msg}"
    if any(tok in low for tok in ("400", "invalidargument", "invalid argument", "unsupported")):
        if "unsupported" in low:
            return "unsupported_content", False, f"Gemini rejected unsupported content: {safe_msg}"
        return "invalid_request", False, f"Gemini rejected invalid request: {safe_msg}"
    if "empty" in low:
        return "empty_response", False, f"Gemini returned an empty response: {safe_msg}"
    return "unknown_error", False, f"Gemini extraction error ({type(exc).__name__}): {safe_msg}"


def asyncio_timeout_type() -> type[BaseException]:
    import asyncio

    return asyncio.TimeoutError


def get_gemini_chat_model(
    settings: Settings | None = None,
    *,
    timeout_seconds: float | None = None,
) -> ChatGoogleGenerativeAI:
    cfg = settings or get_settings()
    if not cfg.GOOGLE_API_KEY:
        raise AIConfigurationError(
            "GOOGLE_API_KEY is not configured. Set it in backend/.env to enable Gemini extraction."
        )
    if not cfg.GOOGLE_MODEL:
        raise AIConfigurationError(
            "GOOGLE_MODEL is not configured. Specify the Gemini model name in backend/.env."
        )
    effective_timeout = (
        float(timeout_seconds)
        if timeout_seconds is not None
        else float(getattr(cfg, "GEMINI_TIMEOUT_SECONDS", 45.0))
    )
    return ChatGoogleGenerativeAI(
        model=cfg.GOOGLE_MODEL,
        google_api_key=cfg.GOOGLE_API_KEY,
        temperature=0.0,
        max_retries=0,
        timeout=effective_timeout,
    )


def get_gemini_embeddings(settings: Settings | None = None) -> GoogleGenerativeAIEmbeddings:
    cfg = settings or get_settings()
    if not cfg.GOOGLE_API_KEY:
        raise AIConfigurationError(
            "GOOGLE_API_KEY is not configured. Set it in backend/.env to enable embeddings."
        )
    if not cfg.GOOGLE_EMBEDDING_MODEL:
        raise AIConfigurationError(
            "GOOGLE_EMBEDDING_MODEL is not configured. Specify an embedding model in backend/.env."
        )
    return GoogleGenerativeAIEmbeddings(
        model=cfg.GOOGLE_EMBEDDING_MODEL,
        google_api_key=cfg.GOOGLE_API_KEY,
    )
