"""Logging with secret redaction (rule 10: never print tokens)."""
from __future__ import annotations

import logging
import re
from typing import Iterable

_SECRETS: set[str] = set()
# Generic token shapes, in case something unregistered slips into a message.
_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?<!\d)\d{6,12}:[A-Za-z0-9_\-]{30,}"),       # Telegram bot token (also inside /bot<token>/ URLs)
    re.compile(r"ya29\.[A-Za-z0-9_\-\.]{20,}"),               # Google OAuth access token
    re.compile(r"1//[A-Za-z0-9_\-]{20,}"),                    # Google refresh token
    re.compile(r"EAA[A-Za-z0-9]{30,}"),                       # Meta access token
    re.compile(r"(?i)(api[_-]?key|token|secret|password)=([^&\s]+)"),
]


def register_secrets(values: Iterable[str | None]) -> None:
    for v in values:
        if v and len(v) >= 6:
            _SECRETS.add(v)


def redact(text: str) -> str:
    for s in _SECRETS:
        text = text.replace(s, "***")
    for p in _PATTERNS:
        text = p.sub(lambda m: (m.group(1) + "=***") if m.lastindex == 2 else "***", text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def setup(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.addFilter(RedactingFilter())
    handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # httpx logs full request URLs, which can carry API keys as query params.
    logging.getLogger("httpx").setLevel(logging.WARNING)


def get(name: str) -> logging.Logger:
    return logging.getLogger(name)
