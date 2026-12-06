"""Sparky's learned self-model (the ``self`` knowledge namespace), per user.

``GET /api/self-model``: the calling user's own self nodes only, split into the
ACTIVE ones (already part of their chats' prompts), the PENDING ones and the RETIRED
ones (views Sparky retired; ``retired_at`` / ``retired_reason`` added), plus ``links``
(typed links between two active views: ``a``, ``b``, ``relation``, ``note``, ``at``): id,
label, type, summary, date/verified flag, update time, evidence COUNT. Nobody
gets provenance, thread ids, quotes, or another user's nodes.
``DELETE /api/self-model/{id}``: delete one of the caller's OWN nodes (anyone
else's is a 404); emits a ``knowledge`` resource event for the caller.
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
from middleware.auth_middleware import get_current_active_user

from knowledge_graph.brain import invalidate_brain_cache
from knowledge_graph.self_model import live_links, self_cache_key
from knowledge_graph.store import KGStore

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/self-model", tags=["self-model"])


def _store() -> KGStore:
    return KGStore(get_database_manager())


def _public(row: Dict[str, Any]) -> Dict[str, Any]:
    updated = row.get("updated_at")
    is_fact = row.get("node_type") == "self_fact"
    out = {
        "id": str(row["id"]),
        "label": row.get("label"),
        "type": row.get("node_type"),
        "summary": row.get("summary"),
        "as_of": row.get("as_of") if is_fact else None,
        "verified": bool(row.get("verified")) if is_fact else None,
        "updated_at": updated.isoformat() if hasattr(updated, "isoformat") else updated,
        "evidence_count": row.get("evidence_count", 0),
        "active": bool(row.get("active")),
        "origin": row.get("origin"),
        "reason": row.get("reason") or None,
    }
    retired = row.get("retired")
    if retired:
        out["retired_at"] = retired.get("at")
        out["retired_reason"] = retired.get("reason") or None
    return out


@router.get("")
async def get_self_model(
    current_user: User = Depends(get_current_active_user),
) -> Dict[str, List[Dict[str, Any]]]:
    store = _store()
    uid = str(current_user.id)
    rows = await store.list_self(uid)
    # Links between the assistant's own views: only those whose two ends are both
    # returned with their text (active); a link to a pending or retired view is not shown.
    ids = {str(r["id"]) for r in rows if r["active"]}
    links = [
        {
            "a": str(l["source_id"]),
            "b": str(l["target_id"]),
            "relation": l["relation"],
            "note": l.get("note"),
            "at": l.get("at"),
        }
        for l in live_links(await store.self_links(uid), ids)
    ]
    return {
        "active": [_public(r) for r in rows if r["active"]],
        "pending": [_public(r) for r in rows if not r["active"] and not r.get("retired")],
        "retired": [_public(r) for r in rows if r.get("retired")],
        "links": links,
    }


@router.delete("/{node_id}")
async def delete_self_node(
    node_id: str,
    current_user: User = Depends(get_current_active_user),
) -> Dict[str, bool]:
    try:
        parsed = uuid.UUID(node_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Self-model item not found")
    uid = str(current_user.id)
    deleted = await _store().delete_self_node(uid, parsed)
    if not deleted:
        raise HTTPException(status_code=404, detail="Self-model item not found")
    try:
        from commands.bus_config import get_redis_client

        await asyncio.to_thread(get_redis_client().delete, self_cache_key(uid))
    except Exception:
        logger.warning("Failed to invalidate the self-model cache", exc_info=True)
    await asyncio.to_thread(invalidate_brain_cache, uid)  # the Brain map shows self nodes
    await emit_resource_event("knowledge", "deleted", id=str(parsed), user_id=uid)
    return {"ok": True}
