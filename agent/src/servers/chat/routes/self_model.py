"""Sparky's learned self-model (the ``self`` knowledge namespace).

``GET /api/self-model``: any authenticated user sees the ACTIVE self nodes (they
are already part of every chat's prompt): label, type, summary, date/verified
flag and update time, nothing else. Admins also get the PENDING nodes with their
ids and evidence COUNTS. Nobody gets provenance, user ids, thread ids or quotes.
``DELETE /api/self-model/{id}``: admins only; emits a ``knowledge`` resource event.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Dict, List

from database.auth_models import User
from database.database import get_database_manager
from events.resource_events import emit_resource_event
from fastapi import APIRouter, Depends, HTTPException
from middleware.auth_middleware import get_current_active_user, get_db, require_admin
from sqlalchemy.ext.asyncio import AsyncSession

from knowledge_graph import brain as brain_module
from knowledge_graph.brain import invalidate_brain_cache
from knowledge_graph.self_model import SELF_CACHE_KEY
from knowledge_graph.store import KGStore

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/self-model", tags=["self-model"])


def _store() -> KGStore:
    return KGStore(get_database_manager())


def _public(row: Dict[str, Any], *, admin: bool = False) -> Dict[str, Any]:
    updated = row.get("updated_at")
    is_fact = row.get("node_type") == "self_fact"
    out: Dict[str, Any] = {
        "label": row.get("label"),
        "type": row.get("node_type"),
        "summary": row.get("summary"),
        "as_of": row.get("as_of") if is_fact else None,
        "verified": bool(row.get("verified")) if is_fact else None,
        "updated_at": updated.isoformat() if hasattr(updated, "isoformat") else updated,
    }
    if admin:
        out["id"] = str(row["id"])
        out["evidence_count"] = row.get("evidence_count", 0)
        out["active"] = bool(row.get("active"))
    return out


async def _is_admin(user: User, db: AsyncSession) -> bool:
    try:
        from services.user_management_service import UserManagementService

        return "admin" in await UserManagementService(db).get_user_roles(user.id)
    except Exception:
        logger.warning("Could not resolve roles for the self-model view", exc_info=True)
        return False


@router.get("")
async def get_self_model(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, List[Dict[str, Any]]]:
    rows = await _store().list_self()
    admin = await _is_admin(current_user, db)
    body: Dict[str, List[Dict[str, Any]]] = {
        "active": [_public(r, admin=admin) for r in rows if r["active"]]
    }
    if admin:
        body["pending"] = [_public(r, admin=True) for r in rows if not r["active"]]
    return body


@router.delete("/{node_id}")
@require_admin
async def delete_self_node(
    node_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, bool]:
    try:
        parsed = uuid.UUID(node_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Self-model item not found")
    shared = await brain_module.self_node_is_active(_store(), parsed)  # before it is gone
    deleted = await _store().delete_self_node(parsed)
    if not deleted:
        raise HTTPException(status_code=404, detail="Self-model item not found")
    try:
        from commands.bus_config import get_redis_client

        await asyncio.to_thread(get_redis_client().delete, SELF_CACHE_KEY)
    except Exception:
        logger.warning("Failed to invalidate the self-model cache", exc_info=True)
    await asyncio.to_thread(invalidate_brain_cache)  # the Brain map shows self nodes
    await emit_resource_event("knowledge", "deleted", id=str(parsed), scope="all" if shared else "admin")
    return {"ok": True}
