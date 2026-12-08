"""The audit log API.

* ``GET /api/admin/audit`` (``audit.view``): administrative and team events, newest first.
  Filters: ``actor`` (user id or part of the name), ``action`` (prefix, e.g. ``team.`` or
  ``user.roles``), ``target_type``, ``team_id``, ``from`` / ``to`` (ISO times). Keyset paging:
  ``limit`` (1-200, default 50) and ``before`` (the ``next_cursor`` of the previous page).
  Returns ``{events, next_cursor}``.
* ``GET /api/admin/audit/export`` (``audit.view``): the same filters as a CSV download (at most
  50,000 rows). Exporting is itself recorded.
* ``GET /api/admin/audit/mcp`` (``audit.view``): the calls MCP clients made (the ``mcp_audit``
  table) with filters ``user``, ``tool``, ``client_id``, ``ok``, ``from`` / ``to`` and the same paging.
* ``GET /api/teams/{id}/audit`` (team permission ``team.settings.manage``): only that team's events.

Details never hold a secret (see ``services.audit.scrub``).
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.auth_models import User
from database.oauth_models import McpAudit
from middleware.auth_middleware import get_db, require_permission, require_team_permission
from services import audit

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/audit", tags=["audit"])
team_audit_router = APIRouter(prefix="/api/teams", tags=["audit"])


def _times(start: Optional[str], end: Optional[str]) -> Dict[str, Optional[datetime]]:
    try:
        return {"start": audit.parse_time(start, "from"), "end": audit.parse_time(end, "to")}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


async def _page(db: AsyncSession, limit: int, before: Optional[str], **filters: Any) -> Dict[str, Any]:
    try:
        return await audit.list_events(db, limit=limit, before=before, **filters)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.get("")
async def list_audit(
    actor: Optional[str] = Query(None),
    action: Optional[str] = Query(None),
    target_type: Optional[str] = Query(None),
    team_id: Optional[str] = Query(None),
    from_: Optional[str] = Query(None, alias="from"),
    to: Optional[str] = Query(None),
    before: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    _: User = Depends(require_permission("audit.view")),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    return await _page(
        db, limit, before, actor=actor, action=action, target_type=target_type, team_id=team_id,
        **_times(from_, to),
    )


@router.get("/export")
async def export_audit(
    request: Request,
    actor: Optional[str] = Query(None),
    action: Optional[str] = Query(None),
    target_type: Optional[str] = Query(None),
    team_id: Optional[str] = Query(None),
    from_: Optional[str] = Query(None, alias="from"),
    to: Optional[str] = Query(None),
    user: User = Depends(require_permission("audit.view")),
    db: AsyncSession = Depends(get_db),
) -> Response:
    filters = dict(actor=actor, action=action, target_type=target_type, team_id=team_id, **_times(from_, to))
    body = await audit.export_csv(db, **filters)
    await audit.record_audit(
        db, user, "audit.export", target_type="audit", request=request,
        details={"filters": {k: v for k, v in (("actor", actor), ("action", action),
                                               ("target_type", target_type), ("team_id", team_id),
                                               ("from", from_), ("to", to)) if v}},
    )
    await db.commit()
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="sparky-audit-log.csv"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.get("/mcp")
async def list_mcp_audit(
    user: Optional[str] = Query(None),
    tool: Optional[str] = Query(None),
    client_id: Optional[str] = Query(None),
    ok: Optional[bool] = Query(None),
    from_: Optional[str] = Query(None, alias="from"),
    to: Optional[str] = Query(None),
    before: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    _: User = Depends(require_permission("audit.view")),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    t = _times(from_, to)
    stmt = select(McpAudit)
    if user:
        names = select(User.id).where(User.username.ilike(f"%{audit._like_escape(user)}%", escape="\\"))
        stmt = stmt.where(or_(McpAudit.user_id == user, McpAudit.user_id.in_(names)))
    if tool:
        stmt = stmt.where(McpAudit.tool.like(f"{audit._like_escape(tool)}%", escape="\\"))
    if client_id:
        stmt = stmt.where(McpAudit.client_id == client_id)
    if ok is not None:
        stmt = stmt.where(McpAudit.ok == ok)
    if t["start"]:
        stmt = stmt.where(McpAudit.ts >= t["start"])
    if t["end"]:
        stmt = stmt.where(McpAudit.ts <= t["end"])
    if before:
        try:
            at, raw_id = audit.decode_cursor(before)
            row_id = int(raw_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid cursor") from None
        stmt = stmt.where(or_(McpAudit.ts < at, and_(McpAudit.ts == at, McpAudit.id < row_id)))
    rows = list(
        (await db.execute(stmt.order_by(McpAudit.ts.desc(), McpAudit.id.desc()).limit(limit + 1))).scalars().all()
    )
    more = len(rows) > limit
    rows = rows[:limit]
    ids = {r.user_id for r in rows if r.user_id}
    names = {}
    if ids:
        names = dict((await db.execute(select(User.id, User.username).where(User.id.in_(ids)))).all())
    return {
        "calls": [
            {
                "id": r.id,
                "at": r.ts.isoformat() if r.ts else None,
                "user_id": r.user_id,
                "user_name": names.get(r.user_id),
                "client_id": r.client_id,
                "tool": r.tool,
                "scope": r.scope,
                "args": r.args_redacted or {},
                "ok": bool(r.ok),
                "error": r.error,
                "chat_id": r.chat_id,
                "duration_ms": r.duration_ms,
            }
            for r in rows
        ],
        "next_cursor": audit.encode_cursor(rows[-1].ts, str(rows[-1].id)) if more and rows else None,
    }


@team_audit_router.get("/{team_id}/audit")
async def list_team_audit(
    team_id: str,
    actor: Optional[str] = Query(None),
    action: Optional[str] = Query(None),
    from_: Optional[str] = Query(None, alias="from"),
    to: Optional[str] = Query(None),
    before: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    _: User = Depends(require_team_permission("team.settings.manage")),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    # the team is fixed by the path; a client cannot widen it
    return await _page(db, limit, before, actor=actor, action=action, team_id=team_id, **_times(from_, to))
