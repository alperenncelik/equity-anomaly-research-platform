"""
config/logging_setup.py — one place to configure logging for every entrypoint.

Features:
  * level from LOG_LEVEL (default INFO), per-module loggers via get_logger(name);
  * optional JSON lines (LOG_JSON=true) for log shippers, else a readable format;
  * optional rotating file handler (LOG_FILE, LOG_MAX_BYTES, LOG_BACKUP_COUNT);
  * a run/thread correlation id injected into every record (set_correlation_id);
  * a redaction filter that masks api keys / tokens / secrets so they never land
    in logs.

Call setup_logging() once at process start (idempotent). Entrypoints use it.
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import re
from logging.handlers import RotatingFileHandler

# ── correlation id ──────────────────────────────────────────────────────────────
_CORRELATION_ID: "contextvars.ContextVar[str]" = contextvars.ContextVar("correlation_id", default="-")


def set_correlation_id(value: str):
    """Set the correlation id for the current context (e.g. a run/thread id)."""
    return _CORRELATION_ID.set(value or "-")


def get_correlation_id() -> str:
    return _CORRELATION_ID.get()


class CorrelationIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.correlation_id = _CORRELATION_ID.get()
        return True


# ── secret redaction ────────────────────────────────────────────────────────────
# Masks `api_key=...`, `token: ...`, `secret ...`, `Bearer xyz`, etc. in messages.
_SECRET_RE = re.compile(
    r'(?i)(api[_-]?key|api[_-]?token|secret(?:_key)?|access[_-]?token|token|password|bearer)'
    r'(["\'=:\s]+)([^\s"\',}]+)'
)


class RedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True
        redacted = _SECRET_RE.sub(r"\1\2***", msg)
        if redacted != msg:
            record.msg = redacted
            record.args = ()
        return True


# ── formatters ────────────────────────────────────────────────────────────────
_PLAIN_FMT = "%(asctime)s %(levelname)s [%(correlation_id)s] %(name)s %(message)s"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "time": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            "correlation_id": getattr(record, "correlation_id", "-"),
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def setup_logging(level: str | None = None, json_format: bool | None = None,
                  log_file: str | None = None) -> logging.Logger:
    """Configure the root logger (idempotent — replaces existing handlers)."""
    level = (level or os.getenv("LOG_LEVEL", "INFO")).upper()
    json_format = _env_bool("LOG_JSON", False) if json_format is None else json_format
    log_file = log_file if log_file is not None else os.getenv("LOG_FILE")

    root = logging.getLogger()
    root.setLevel(getattr(logging, level, logging.INFO))
    for h in list(root.handlers):
        root.removeHandler(h)

    formatter: logging.Formatter = JsonFormatter() if json_format else logging.Formatter(_PLAIN_FMT)
    filters = [CorrelationIdFilter(), RedactionFilter()]

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    for f in filters:
        console.addFilter(f)
    root.addHandler(console)

    if log_file:
        max_bytes = int(os.getenv("LOG_MAX_BYTES", str(10 * 1024 * 1024)))
        backups = int(os.getenv("LOG_BACKUP_COUNT", "5"))
        fh = RotatingFileHandler(log_file, maxBytes=max_bytes, backupCount=backups)
        fh.setFormatter(formatter)
        for f in filters:
            fh.addFilter(f)
        root.addHandler(fh)

    return root


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
