"""Structured JSONL logging, correlation IDs, and error classification."""

import asyncio
import json
import logging
import os
import sys
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from rath_cli.context import ContextError
from rath_cli.provider.base import (
    AuthenticationError,
    ContextLengthError,
    InvalidRequestError,
    ProviderConnectionError,
    ProviderError,
    ProviderUnavailableError,
    RateLimitError,
    UnsupportedCapabilityError,
)

# Library best practice: attach NullHandler so importing harness never emits noise.
_ROOT_LOGGER = logging.getLogger("rath_cli")
_ROOT_LOGGER.addHandler(logging.NullHandler())
_MANAGED_HANDLERS: set[logging.Handler] = set()

_session_id_var: ContextVar[str | None] = ContextVar("rath_session_id", default=None)
_run_id_var: ContextVar[str | None] = ContextVar("rath_run_id", default=None)

_STRUCTURED_FIELDS: tuple[str, ...] = (
    "event",
    "session_id",
    "run_id",
    "provider",
    "model",
    "turn",
    "tool",
    "tool_calls",
    "duration_ms",
    "attempt",
    "delay_seconds",
    "error_category",
    "stop_reason",
    "input_tokens",
    "output_tokens",
    "cached_tokens",
    "reasoning_tokens",
    "total_tokens",
    "estimated_cost_usd",
    "is_error",
    "compacted_count",
)


def classify_error(exc: BaseException) -> str:
    """Classify an exception into a stable, low-cardinality error category."""
    if isinstance(exc, asyncio.CancelledError):
        return "cancelled"
    if isinstance(exc, AuthenticationError):
        return "auth"
    if isinstance(exc, RateLimitError):
        return "rate_limit"
    if isinstance(exc, ContextLengthError):
        return "context_length"
    if isinstance(exc, UnsupportedCapabilityError):
        return "unsupported_capability"
    if isinstance(exc, InvalidRequestError):
        return "invalid_request"
    if isinstance(exc, ProviderUnavailableError):
        return "provider_unavailable"
    if isinstance(exc, ProviderConnectionError):
        return "connection"
    if isinstance(exc, ProviderError):
        return "provider_error"
    if isinstance(exc, ContextError):
        return "context_overflow"
    from rath_cli.session.models import SessionError

    if isinstance(exc, SessionError):
        return "session"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, PermissionError):
        return "permission"
    return "internal"


@contextmanager
def bind_correlation(
    *,
    session_id: str | None = None,
    run_id: str | None = None,
) -> Generator[None]:
    """Bind ``session_id`` and ``run_id`` into async-safe ContextVars for logging."""
    tok_session = _session_id_var.set(session_id) if session_id is not None else None
    tok_run = _run_id_var.set(run_id) if run_id is not None else None
    try:
        yield
    finally:
        if tok_run is not None:
            try:
                _run_id_var.reset(tok_run)
            except ValueError:
                pass
        if tok_session is not None:
            try:
                _session_id_var.reset(tok_session)
            except ValueError:
                pass


class CorrelationFilter(logging.Filter):
    """Inject active ``session_id`` and ``run_id`` ContextVars into every LogRecord."""

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "session_id", None) is None:
            record.session_id = _session_id_var.get()
        if getattr(record, "run_id", None) is None:
            record.run_id = _run_id_var.get()
        return True


class JsonLogFormatter(logging.Formatter):
    """Serialize log records as single-line UTC JSON objects with secret redaction."""

    def __init__(self, *, secrets: Sequence[str] = ()) -> None:
        super().__init__()
        self._secrets = tuple(s for s in secrets if s)

    def format(self, record: logging.LogRecord) -> str:
        from rath_cli.session.redaction import redact_text

        message = redact_text(record.getMessage(), self._secrets)
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC)
            .isoformat()
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": message,
        }
        for key in _STRUCTURED_FIELDS:
            val = getattr(record, key, None)
            if val is not None:
                if isinstance(val, str):
                    val = redact_text(val, self._secrets)
                payload[key] = val
        return json.dumps(payload, separators=(",", ":"))


def _open_private_log_file(path: Path) -> Path:
    resolved = path.expanduser()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(resolved.parent, 0o700)
    except OSError:
        pass
    fd = os.open(resolved, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
    os.close(fd)
    try:
        os.chmod(resolved, 0o600)
    except OSError:
        pass
    return resolved


def configure_logging(
    level: str = "WARNING",
    *,
    log_file: str | Path | None = None,
    stderr: bool = False,
    stream: TextIO | None = None,
    secrets: Sequence[str] = (),
) -> logging.Logger:
    """Configure structured JSONL handlers on the ``harness`` logger.

    Always removes previously attached harness-managed handlers so repeated
    configuration (e.g. in tests or restarts) never duplicates log lines.
    Never writes to stderr unless ``stderr=True`` (keep ``False`` in TUI mode!).
    """
    logger = logging.getLogger("rath_cli")
    numeric_level = getattr(logging, level.strip().upper(), logging.WARNING)
    logger.setLevel(numeric_level)
    logger.propagate = False

    # Close and remove any previously attached managed handlers.
    for existing in list(logger.handlers):
        if existing in _MANAGED_HANDLERS:
            logger.removeHandler(existing)
            _MANAGED_HANDLERS.discard(existing)
            existing.close()

    formatter = JsonLogFormatter(secrets=secrets)
    corr_filter = CorrelationFilter()

    if log_file is not None:
        safe_path = _open_private_log_file(Path(log_file))
        fh = logging.FileHandler(safe_path, encoding="utf-8")
        fh.setLevel(numeric_level)
        fh.setFormatter(formatter)
        fh.addFilter(corr_filter)
        _MANAGED_HANDLERS.add(fh)
        logger.addHandler(fh)

    if stderr:
        sh = logging.StreamHandler(stream if stream is not None else sys.stderr)
        sh.setLevel(numeric_level)
        sh.setFormatter(formatter)
        sh.addFilter(corr_filter)
        _MANAGED_HANDLERS.add(sh)
        logger.addHandler(sh)

    return logger
