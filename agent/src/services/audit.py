"""The audit log: who changed what, on the server and in teams.

* :func:`record_audit` adds one ``audit_events`` row to the CALLER's session, so the event commits
  (or rolls back) together with the change it describes. It runs in a SAVEPOINT: if the audit
  insert itself fails, the change is not lost and the failure is only logged.
* :func:`audit_now` is for changes made through a store that owns its own sessions (skills, team
  MCP servers, team notes, documents): it writes the event in its own transaction, after the
  change succeeded. It never raises.
* Details are SCRUBBED centrally (:func:`scrub`): keys that can hold a secret or a body of text
  are replaced, long strings are cut. Call sites still pass names and flags, never values.
* Retention: the server setting ``audit_retention_days`` (default 365, at least 30), applied by
  :func:`purge_audit_events` from the chat server's periodic cleanup.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import and_, delete, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from database.auth_models import AuditEvent

logger = logging.getLogger(__name__)

RETENTION_KEY = "audit_retention_days"
DEFAULT_RETENTION_DAYS = 365
MIN_RETENTION_DAYS = 30
MAX_RETENTION_DAYS = 3650
PURGE_INTERVAL_SECONDS = 3600

REDACTED = "[redacted]"
MAX_STRING = 200
MAX_ITEMS = 50
MAX_DEPTH = 4
MAX_DETAILS_BYTES = 4000

# A details key is replaced when it CONTAINS any of these (case-insensitive): secrets, and the
# free-text bodies (note, document, message text) the log must never keep.
_DENY = re.compile(
    r"(pass(word|wd)?|secret|token|authorization|bearer|cookie|credential|api[_-]?key|private[_-]?key"
    r"|session|hash|header|env|value|text|body|content|summary|prompt|message)",
    re.IGNORECASE,
)
# A string value that looks like a credential is replaced whatever its key.
_SECRET_VALUE = re.compile(
    r"(^bearer\s+\S+|^sk-[A-Za-z0-9_-]{16,}|^eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.|^gh[pousr]_[A-Za-z0-9]{20,})",
    re.IGNORECASE,
)


def _scrub_value(value: Any, depth: int) -> Any:
    if isinstance(value, dict):
        if depth >= MAX_DEPTH:
            return REDACTED
        return {
            str(k)[:80]: (REDACTED if _DENY.search(str(k)) else _scrub_value(v, depth + 1))
            for k, v in list(value.items())[:MAX_ITEMS]
        }
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        out = [_scrub_value(v, depth + 1) for v in items[:MAX_ITEMS]]
        if len(items) > MAX_ITEMS:
            out.append(f"...(+{len(items) - MAX_ITEMS} more)")
        return out
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    text_value = str(value)
    if _SECRET_VALUE.search(text_value.strip()):
        return REDACTED
    return text_value if len(text_value) <= MAX_STRING else text_value[:MAX_STRING] + "…"


def scrub(details: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The details as they may be stored: secret-looking keys and values replaced, strings cut,
    and the whole thing capped. ``None`` / empty stays ``None``."""
    if not details or not isinstance(details, dict):
        return None
    clean = _scrub_value(details, 0)
    try:
        if len(json.dumps(clean, default=str)) > MAX_DETAILS_BYTES:
            return {"truncated": True, "keys": sorted(clean)[:MAX_ITEMS]}
    except (TypeError, ValueError):
        return {"truncated": True}
    return clean


def _snip(value: Any, limit: int = 200) -> Optional[str]:
    if value is None:
        return None
    s = str(value)
    return s if len(s) <= limit else s[:limit]


def client_ip(request: Any) -> Optional[str]:
    """The caller's address. ``X-Forwarded-For`` is used only when ``SPARKY_TRUST_PROXY_HEADERS``
    is set (the server sits behind a reverse proxy you control)."""
    if request is None:
        return None
    try:
        if os.getenv("SPARKY_TRUST_PROXY_HEADERS", "").lower() in ("1", "true", "yes"):
            forwarded = request.headers.get("x-forwarded-for", "")
            if forwarded.strip():
                return _snip(forwarded.split(",")[0].strip(), 64)
        client = getattr(request, "client", None)
        return _snip(client.host, 64) if client and client.host else None
    except Exception:
        return None


def _actor(actor: Any) -> Tuple[Optional[str], Optional[str]]:
    if actor is None:
        return None, None
    if isinstance(actor, (tuple, list)):
        return _snip(actor[0]), _snip(actor[1] if len(actor) > 1 else None)
    return _snip(getattr(actor, "id", None)), _snip(getattr(actor, "username", None))


async def _with_actor_name(db: Optional[AsyncSession], event: AuditEvent) -> None:
    """Fill in the actor's name when only the id was known (an MCP caller)."""
    if event.actor_id and not event.actor_name:
        try:
            from database.auth_models import User

            if db is None:
                return
            event.actor_name = (
                await db.execute(select(User.username).where(User.id == event.actor_id))
            ).scalar_one_or_none()
        except Exception:
            logger.debug("actor name not resolved", exc_info=True)


def build_event(
    actor: Any,
    action: str,
    *,
    target_type: Optional[str] = None,
    target_id: Any = None,
    target_name: Optional[str] = None,
    team_id: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
    request: Any = None,
) -> AuditEvent:
    actor_id, actor_name = _actor(actor)
    return AuditEvent(
        id=str(uuid.uuid4()),
        at=datetime.now(timezone.utc),
        actor_id=actor_id,
        actor_name=actor_name,
        action=_snip(action, 100),
        target_type=_snip(target_type, 50),
        target_id=_snip(target_id),
        target_name=_snip(target_name),
        team_id=team_id or None,
        details=scrub(details),
        ip=client_ip(request),
    )


async def record_audit(
    db: AsyncSession,
    actor: Any,
    action: str,
    *,
    target_type: Optional[str] = None,
    target_id: Any = None,
    target_name: Optional[str] = None,
    team_id: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
    request: Any = None,
) -> None:
    """Add the event to ``db``'s transaction (the caller commits). ``actor`` is a user, an
    ``(id, name)`` pair or ``None`` for the system. Never raises."""
    try:
        event = build_event(
            actor, action, target_type=target_type, target_id=target_id, target_name=target_name,
            team_id=team_id, details=details, request=request,
        )
        await _with_actor_name(db, event)
        async with db.begin_nested():
            db.add(event)
    except Exception:
        logger.warning("Could not record the audit event %s", action, exc_info=True)


async def record_all(db: AsyncSession, events: Optional[Iterable[Dict[str, Any]]]) -> None:
    """Record the ``record_audit`` keyword sets in ``events`` (``actor`` and ``action`` included)."""
    for e in events or ():
        await record_audit(db, **e)


async def audit_now(actor: Any, action: str, *, manager: Any = None, **kwargs: Any) -> None:
    """Record the event in its own transaction (for changes made through a store with its own
    sessions). ``manager`` is the database manager to use (default: the global one). Never raises."""
    try:
        if manager is None:
            from database.database import get_database_manager

            manager = get_database_manager()
        if not manager.engine:
            await manager.connect()
        event = build_event(actor, action, **kwargs)
        async with manager.get_session() as s:
            await _with_actor_name(s, event)
            s.add(event)
    except Exception:
        logger.warning("Could not record the audit event %s", action, exc_info=True)


# -- reading -----------------------------------------------------------------------------------


def encode_cursor(at: datetime, event_id: str) -> str:
    return base64.urlsafe_b64encode(f"{at.isoformat()}|{event_id}".encode()).decode()


def decode_cursor(cursor: str) -> Tuple[datetime, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        at, event_id = raw.split("|", 1)
        parsed = datetime.fromisoformat(at)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed, event_id
    except Exception:
        raise ValueError("Invalid cursor") from None


def parse_time(value: Optional[str], name: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"'{name}' must be an ISO date or time") from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def event_view(e: AuditEvent) -> Dict[str, Any]:
    return {
        "id": e.id,
        "at": e.at.isoformat() if e.at else None,
        "actor_id": e.actor_id,
        "actor_name": e.actor_name,
        "action": e.action,
        "target_type": e.target_type,
        "target_id": e.target_id,
        "target_name": e.target_name,
        "team_id": e.team_id,
        "details": e.details or {},
        "ip": e.ip,
    }


def _filtered(
    *,
    actor: Optional[str] = None,
    action: Optional[str] = None,
    target_type: Optional[str] = None,
    team_id: Optional[str] = None,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
):
    stmt = select(AuditEvent)
    if actor:
        stmt = stmt.where(
            or_(
                AuditEvent.actor_id == actor,
                AuditEvent.actor_name.ilike(f"%{_like_escape(actor)}%", escape="\\"),
            )
        )
    if action:
        stmt = stmt.where(AuditEvent.action.like(f"{_like_escape(action)}%", escape="\\"))
    if target_type:
        stmt = stmt.where(AuditEvent.target_type == target_type)
    if team_id:
        stmt = stmt.where(AuditEvent.team_id == team_id)
    if start:
        stmt = stmt.where(AuditEvent.at >= start)
    if end:
        stmt = stmt.where(AuditEvent.at <= end)
    return stmt


async def list_events(
    db: AsyncSession, *, limit: int = 50, before: Optional[str] = None, **filters: Any
) -> Dict[str, Any]:
    """Newest first, keyset-paged: ``next_cursor`` (pass it as ``before``) is ``None`` on the last page."""
    stmt = _filtered(**filters)
    if before:
        at, event_id = decode_cursor(before)
        stmt = stmt.where(or_(AuditEvent.at < at, and_(AuditEvent.at == at, AuditEvent.id < event_id)))
    stmt = stmt.order_by(AuditEvent.at.desc(), AuditEvent.id.desc()).limit(limit + 1)
    rows = list((await db.execute(stmt)).scalars().all())
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "events": [event_view(r) for r in rows],
        "next_cursor": encode_cursor(rows[-1].at, rows[-1].id) if more and rows else None,
    }


CSV_COLUMNS = ["at", "actor_id", "actor_name", "action", "target_type", "target_id", "target_name",
               "team_id", "ip", "details"]
MAX_EXPORT_ROWS = 50000


def _csv_cell(value: Any) -> str:
    s = "" if value is None else str(value)
    # a spreadsheet would run a cell that starts like a formula
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


async def export_csv(db: AsyncSession, **filters: Any) -> str:
    stmt = _filtered(**filters).order_by(AuditEvent.at.desc(), AuditEvent.id.desc()).limit(MAX_EXPORT_ROWS)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)
    for e in (await db.execute(stmt)).scalars().all():
        v = event_view(e)
        writer.writerow(
            [_csv_cell(json.dumps(v["details"], sort_keys=True) if c == "details" else v[c]) for c in CSV_COLUMNS]
        )
    return out.getvalue()


# -- retention ---------------------------------------------------------------------------------


def clamp_retention(days: Any) -> int:
    try:
        n = int(days)
    except (TypeError, ValueError):
        return DEFAULT_RETENTION_DAYS
    return max(MIN_RETENTION_DAYS, min(MAX_RETENTION_DAYS, n))


async def retention_days(db: AsyncSession) -> int:
    from services.teams import get_setting

    return clamp_retention(await get_setting(db, RETENTION_KEY, DEFAULT_RETENTION_DAYS))


_last_purge = 0.0


async def purge_audit_events(*, force: bool = False) -> int:
    """Delete events older than the retention (at most once an hour unless ``force``)."""
    global _last_purge
    now = time.monotonic()
    if not force and _last_purge and now - _last_purge < PURGE_INTERVAL_SECONDS:
        return 0
    _last_purge = now
    from database.database import get_database_manager

    manager = get_database_manager()
    if not manager.engine:
        await manager.connect()
    async with manager.get_session() as s:
        days = await retention_days(s)
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        result = await s.execute(delete(AuditEvent).where(AuditEvent.at < cutoff))
        return int(result.rowcount or 0)
