"""Structured logging with automatic secret redaction."""

from __future__ import annotations

import logging
import re

_SECRET_PATTERN = re.compile(
    r"(?i)(api[_-]?key|secret|password|token|authorization)\s*[:=]\s*['\"]?([A-Za-z0-9_\-\.]{8,})['\"]?"
)
_DSN_PATTERN = re.compile(r"(postgresql(?:\+\w+)?://[^:\s]+:)([^@\s]+)(@)")


def _redact(text: str) -> str:
    text = _SECRET_PATTERN.sub(r"\1=***REDACTED***", text)
    return _DSN_PATTERN.sub(r"\1***REDACTED***\3", text)


class SecretRedactionFilter(logging.Filter):
    """Redact potential secrets from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _redact(record.msg)
        if record.args:
            redacted_args = []
            for arg in record.args:
                if isinstance(arg, str):
                    redacted_args.append(_redact(arg))
                else:
                    redacted_args.append(arg)
            record.args = tuple(redacted_args)
        return True


def configure_logging(level: str = "INFO") -> logging.Logger:
    """Configure root logger for the FastAPI service."""
    logger = logging.getLogger("dcr_nexus")
    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
        )
        handler.setFormatter(formatter)
        handler.addFilter(SecretRedactionFilter())
        logger.addHandler(handler)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    return logger

