"""Audit trail for MCP tool calls: argument redaction and the ``mcp_audit`` writer."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Optional

from database.oauth_models import McpAudit

from . import store

logger = logging.getLogger(__name__)

MAX_TEXT_CHARS = 200
_SECRET_KEY = re.compile(
    r"(token|secret|password|passwd|authorization|api[_-]?key|bearer|credential|cookie)",
    re.IGNORECASE,
)
# Argument names whose value is free text (message bodies, memory text, ...).
_BODY_KEYS = {"text", "message", "content", "query", "prompt", "value"}


def _truncate(value: str) -> str:
    if len(value) <= MAX_TEXT_CHARS:
        return value
    return f"{value[:MAX_TEXT_CHARS]}...(+{len(value) - MAX_TEXT_CHARS} chars)"


def redact(value: Any, key: str = "", depth: int = 0) -> Any:
    """A JSON-safe copy of a tool argument with secrets masked and text truncated."""
    if key and _SECRET_KEY.search(key):
        return "[redacted]"
    if isinstance(value, str):
        return _truncate(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if depth >= 3:
        return "[nested]"
    if isinstance(value, dict):
        return {str(k): redact(v, str(k), depth + 1) for k, v in list(value.items())[:50]}
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        out = [redact(v, key, depth + 1) for v in items[:20]]
        if len(items) > 20:
            out.append(f"...(+{len(items) - 20} items)")
        return out
    return _truncate(repr(value))


def redact_args(kwargs: dict[str, Any]) -> dict[str, Any]:
    return {k: redact(v, k) for k, v in kwargs.items()}


async def write_audit(
    *,
    user_id: Optional[str],
    client_id: Optional[str],
    tool: str,
    scope: Optional[str],
    args: dict[str, Any],
    ok: bool,
    error: Optional[str],
    chat_id: Optional[str],
    duration_ms: int,
) -> None:
    """Insert one audit row. Never raises: auditing must not break a call."""
    try:
        async with store.session() as s:
            s.add(
                McpAudit(
                    ts=datetime.now(timezone.utc),
                    user_id=user_id,
                    client_id=client_id,
                    tool=tool,
                    scope=scope,
                    args_redacted=redact_args(args),
                    ok=ok,
                    error=(error or None) and error[:500],
                    chat_id=chat_id,
                    duration_ms=duration_ms,
                )
            )
    except Exception:
        logger.warning("mcp audit write failed for tool %s", tool, exc_info=True)
