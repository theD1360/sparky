"""Audit trail for MCP tool calls: argument redaction and the ``mcp_audit`` writer."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlsplit

from sqlalchemy import delete

from database.oauth_models import McpAudit

from . import store

logger = logging.getLogger(__name__)

MAX_TEXT_CHARS = 200
_SECRET_KEY = re.compile(
    r"(token|secret|password|passwd|authorization|api[_-]?key|bearer|credential|cookie)",
    re.IGNORECASE,
)
# Argument names whose value is free text (message bodies, memory text, ...): only the
# length is stored.
_BODY_KEYS = {
    "text",
    "message",
    "messages",
    "content",
    "query",
    "prompt",
    "value",
    "description",
    "body",
}
# Mappings whose every value is a secret candidate, whatever its name.
_SECRET_MAPS = {"headers", "env"}
_URL_LIKE = re.compile(r"^[a-z][a-z0-9+.\-]*://", re.IGNORECASE)

DEFAULT_RETENTION_DAYS = 90
PURGE_INTERVAL_SECONDS = 3600.0
_last_purge = 0.0


def _clean_url(value: str) -> str:
    """The URL without userinfo, query string and fragment."""
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        netloc = host + (f":{parts.port}" if parts.port else "")
        return f"{parts.scheme}://{netloc}{parts.path}"
    except ValueError:
        return "[invalid url]"


def _truncate(value: str) -> str:
    if len(value) <= MAX_TEXT_CHARS:
        return value
    return f"{value[:MAX_TEXT_CHARS]}...(+{len(value) - MAX_TEXT_CHARS} chars)"


def redact(value: Any, key: str = "", depth: int = 0) -> Any:
    """A JSON-safe copy of a tool argument with secrets masked and text truncated."""
    if key and _SECRET_KEY.search(key):
        return "[redacted]"
    lowered = key.lower()
    if lowered in _BODY_KEYS and value is not None and not isinstance(value, (bool, int, float)):
        try:
            size = len(value) if isinstance(value, str) else len(json.dumps(value, default=str))
        except Exception:
            size = 0
        return f"[{size} chars]"
    if lowered in _SECRET_MAPS and isinstance(value, dict):
        return {str(k): "[redacted]" for k in list(value)[:50]}
    if isinstance(value, str):
        if _URL_LIKE.match(value):
            return _truncate(_clean_url(value))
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


def retention_days() -> int:
    try:
        return int(os.getenv("SPARKY_MCP_AUDIT_RETENTION_DAYS") or DEFAULT_RETENTION_DAYS)
    except ValueError:
        return DEFAULT_RETENTION_DAYS


async def purge_old_audit(*, force: bool = False) -> int:
    """Delete audit rows older than the retention (at most once an hour unless forced).

    ``SPARKY_MCP_AUDIT_RETENTION_DAYS=0`` keeps everything.
    """
    global _last_purge
    now = time.monotonic()
    if not force and _last_purge and now - _last_purge < PURGE_INTERVAL_SECONDS:
        return 0
    _last_purge = now
    days = retention_days()
    if days <= 0:
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    async with store.session() as s:
        result = await s.execute(delete(McpAudit).where(McpAudit.ts < cutoff))
        return int(result.rowcount or 0)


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
        return
    try:
        await purge_old_audit()
    except Exception:
        logger.warning("mcp audit purge failed", exc_info=True)
