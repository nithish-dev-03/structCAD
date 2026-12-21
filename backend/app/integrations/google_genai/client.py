import re
from dataclasses import dataclass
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
        is_quota_exhausted: bool = False,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.error_category = error_category
        self.is_retryable = is_retryable
        self.is_quota_exhausted = is_quota_exhausted
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True)
class GeminiErrorInfo:
    error_category: str
    is_retryable: bool
    is_quota_exhausted: bool
    retry_after_seconds: float | None
    diagnostic_message: str


_SENSITIVE_KEY_RE = re.compile(
    r"(AIza[0-9A-Za-z\-_]{10,}|AQ\.[0-9A-Za-z\-_\.]{10,}|(key|token|api_key|authorization)=[^&\s'\"]+)",
    re.IGNORECASE,
)
_RETRY_AFTER_RE = re.compile(
    r"(?:retry(?:\s+after|\s+in|_delay)?\s*[:=]?\s*|please\s+retry\s+in\s+)(\d+(?:\.\d+)?)\s*(s|sec|seconds|ms)?",
    re.IGNORECASE,
)


def redact_sensitive_text(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return "Unknown Gemini API error"
    return _SENSITIVE_KEY_RE.sub("[REDACTED]", text)[:400]


def extract_retry_after_seconds(exc: Exception) -> float | None:
    raw_retry = getattr(exc, "retry_after", None)
    if isinstance(raw_retry, (int, float)) and raw_retry >= 0:
        return float(raw_retry)
    text = str(exc or "")
    m = _RETRY_AFTER_RE.search(text)
    if not m:
        return None
    val = float(m.group(1))
    unit = (m.group(2) or "s").lower()
    if unit == "ms":
        return val / 1000.0
    return val


def classify_gemini_exception_detailed(exc: Exception) -> GeminiErrorInfo:
    """Classify Gemini/LangChain exceptions with retryability, quota detection, and retry guidance."""
    if isinstance(exc, GeminiAPIError):
        return GeminiErrorInfo(
            error_category=exc.error_category,
            is_retryable=exc.is_retryable,
            is_quota_exhausted=exc.is_quota_exhausted,
            retry_after_seconds=exc.retry_after_seconds,
            diagnostic_message=redact_sensitive_text(exc),
        )

    safe_msg = redact_sensitive_text(exc)
    low = f"{type(exc).__name__} {safe_msg}".lower()
    retry_after = extract_retry_after_seconds(exc)

    if isinstance(exc, AIConfigurationError):
        return GeminiErrorInfo("not_configured", False, False, None, safe_msg)
    if isinstance(exc, ValidationError) or "validationerror" in low or "pydantic" in low:
        return GeminiErrorInfo(
            "validation_error",
            False,
            False,
            None,
            f"Structured output failed schema validation: {safe_msg}",
        )
    if "jsondecodeerror" in low or "invalid json" in low or "outputparserexception" in low:
        return GeminiErrorInfo(
            "invalid_response",
            False,
            False,
            None,
            f"Gemini returned an unparseable structured response: {safe_msg}",
        )
    if isinstance(exc, (TimeoutError, asyncio_timeout_type())) or any(
        tok in low for tok in ("timeout", "timed out", "deadlineexceeded", "deadline exceeded", "504")
    ):
        return GeminiErrorInfo(
            "timeout",
            True,
            False,
            retry_after,
            f"Gemini API request timed out: {safe_msg}",
        )
    if any(
        tok in low
        for tok in ("401", "403", "unauthenticated", "permissiondenied", "api key not valid", "invalid api key")
    ):
        return GeminiErrorInfo(
            "auth_error",
            False,
            False,
            None,
            f"Gemini API authentication/permission failure: {safe_msg}",
        )
    if any(
        tok in low
        for tok in (
            "quota",
            "billing",
            "insufficient",
            "exhausted_quota",
            "limit: 0",
            "daily limit",
            "free_tier_requests",
        )
    ):
        return GeminiErrorInfo(
            "quota_exceeded",
            False,
            True,
            retry_after,
            f"Gemini API quota exhausted: {safe_msg}",
        )
    if any(tok in low for tok in ("429", "resourceexhausted", "rate limit", "too many requests")):
        return GeminiErrorInfo(
            "rate_limit",
            True,
            False,
            retry_after,
            f"Gemini API rate limited: {safe_msg}",
        )
    if any(
        tok in low
        for tok in ("500", "502", "503", "serviceunavailable", "internalservererror", "unavailable", "connection")
    ):
        return GeminiErrorInfo(
            "server_error",
            True,
            False,
            retry_after,
            f"Gemini API temporary service error: {safe_msg}",
        )
    if any(tok in low for tok in ("400", "invalidargument", "invalid argument", "unsupported")):
        if "unsupported" in low:
            return GeminiErrorInfo(
                "unsupported_content",
                False,
                False,
                None,
                f"Gemini rejected unsupported content: {safe_msg}",
            )
        return GeminiErrorInfo(
            "invalid_request",
            False,
            False,
            None,
            f"Gemini rejected invalid request: {safe_msg}",
        )
    if "empty" in low:
        return GeminiErrorInfo(
            "empty_response",
            False,
            False,
            None,
            f"Gemini returned an empty response: {safe_msg}",
        )
    return GeminiErrorInfo(
        "unknown_error",
        False,
        False,
        None,
        f"Gemini extraction error ({type(exc).__name__}): {safe_msg}",
    )


def classify_gemini_exception(exc: Exception) -> tuple[str, bool, str]:
    """Backward-compatible wrapper returning (error_category, is_retryable, safe_diagnostic_message)."""
    info = classify_gemini_exception_detailed(exc)
    return info.error_category, info.is_retryable, info.diagnostic_message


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
