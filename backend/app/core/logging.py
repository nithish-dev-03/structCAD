import logging
import re
import sys
from typing import Any

SECRET_PATTERNS = [
    re.compile(r"(AIza[0-9A-Za-z\-_]{20,})"),
    re.compile(r"(Bearer\s+[A-Za-z0-9\-._~+/]+=*)", re.IGNORECASE),
    re.compile(r"(postgresql(?:\+\w+)?://[^:]+:)([^@]+)(@)", re.IGNORECASE),
]


class SecretRedactionFilter(logging.Filter):
    """Ensure API keys, JWTs, and database credentials are never emitted to logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_secrets(a) if isinstance(a, str) else a for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_secrets(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def redact_secrets(text: str) -> str:
    masked = text
    masked = SECRET_PATTERNS[0].sub("[REDACTED_GOOGLE_KEY]", masked)
    masked = SECRET_PATTERNS[1].sub("Bearer [REDACTED_TOKEN]", masked)
    masked = SECRET_PATTERNS[2].sub(r"\1[REDACTED_PASSWORD]\3", masked)
    return masked


def configure_logging(debug: bool = False) -> logging.Logger:
    level = logging.DEBUG if debug else logging.INFO
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        logging.Formatter(
            '{"timestamp":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","message":"%(message)s"}'
        )
    )
    handler.addFilter(SecretRedactionFilter())

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(level)
    root_logger.addHandler(handler)
    return logging.getLogger("structural_cad")


def safe_log_dict(data: dict[str, Any]) -> dict[str, Any]:
    sensitive_keys = {"password", "token", "secret", "api_key", "google_api_key", "authorization"}
    return {
        k: "[REDACTED]" if any(s in k.lower() for s in sensitive_keys) else v
        for k, v in data.items()
    }
