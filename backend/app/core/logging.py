"""Structured JSON logging with PII-safe redaction utilities."""

import json
import logging
import re
import sys
from datetime import datetime, timezone
from typing import Any, Dict

_REDACT_PATTERNS = [
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[REDACTED-SSN]"),
    (re.compile(r"\b(?:\d[ -]*?){13,19}\b"), "[REDACTED-CARD]"),
    (re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"), "[REDACTED-PAN]"),
    (re.compile(r"(?i)(?:aadhaar|aadhar|uid)\s*(?:number|no\.?|is|:)?\s*\d{4}[ -]?\d{4}[ -]?\d{4}\b"), "[REDACTED-AADHAAR]"),
    (re.compile(r"(?i)\b(?:cvv|cvc|security code|pin)\s*(?:is|:|=)?\s*\d{3,4}\b"), "[REDACTED-CVV]"),
    (re.compile(r"(?i)(authorization|x-api-key)\s*[:=]\s*(?:bearer\s+)?\S+"), r"\1=[REDACTED]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{6,}\b"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)(api[_-]?key|token|secret)\s*[:=]\s*\S+"), r"\1=[REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"), "[REDACTED-API-KEY]"),
]


def redact_sensitive_text(text: str) -> str:
    """Redact potential credentials, API keys, or raw sensitive identifiers from log output."""
    from app.core.config import get_settings

    masked = text
    settings = get_settings()
    if settings.llm_api_key:
        masked = masked.replace(settings.llm_api_key, "[REDACTED-API-KEY]")
    if settings.api_access_token:
        masked = masked.replace(settings.api_access_token, "[REDACTED-TOKEN]")
    for pattern, repl in _REDACT_PATTERNS:
        masked = pattern.sub(repl, masked)
    return masked


class StructuredJsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON for log aggregation and auditing."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive_text(record.getMessage()),
        }
        if hasattr(record, "call_id"):
            payload["call_id"] = record.call_id
        if hasattr(record, "event_type"):
            payload["event_type"] = record.event_type
        if record.exc_info:
            payload["exception"] = redact_sensitive_text(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logger with structured JSON output."""
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(StructuredJsonFormatter())
    root.handlers = [handler]


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
