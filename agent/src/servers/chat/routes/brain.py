"""The Brain map API (JWT, scoped to the calling user).

``GET /api/brain/graph``: nodes, links and layout for the knowledge map
(``include_episodes=true`` adds the user's per-chat episode summaries;
``include_documents=true`` adds the caller's own uploaded documents as plain nodes).
``GET /api/brain/node/{id}``: one node with neighbours and ``can_forget``
(``include_documents=true`` also resolves the caller's own document ids and adds a
``document`` object; passage text is never returned).
``DELETE /api/brain/node/{id}``: forget one of the caller's persona nodes,
private conversation-derived domain nodes or own self nodes. Anything the caller may not see is a 404, never a 403.
See ``knowledge_graph/brain.py`` for the visibility rules and the math.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Dict, Optional

from database.auth_models import User
from database.database import get_database_manager
from events.resource_events import emit_resource_event
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from middleware.auth_middleware import get_current_active_user

from knowledge_graph import brain
from knowledge_graph.compiler import PERSONA_CACHE_KEY_PREFIX
from knowledge_graph.schema import ORIGIN_TOOL_FINDING, is_conversation_provenance
from knowledge_graph.self_model import self_cache_key
from knowledge_graph.store import KGStore


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/brain", tags=["brain"])

NOT_FOUND = "Node not found"


def _store() -> KGStore:
    return KGStore(get_database_manager())


def _parse_namespaces(raw: Optional[str]) -> list:
    if raw is None or not raw.strip():
        return list(brain.NAMESPACES)
    wanted = [p.strip() for p in raw.split(",") if p.strip()]
    bad = [p for p in wanted if p not in brain.NAMESPACES]
    if bad:
        raise HTTPException(status_code=400, detail=f"Unknown namespace: {bad[0]}")
    return [ns for ns in brain.NAMESPACES if ns in set(wanted)]


@router.get("/graph")
async def get_graph(
    namespaces: Optional[str] = Query(None),
    limit: int = Query(brain.DEFAULT_LIMIT),
    include_episodes: bool = Query(False),
    include_documents: bool = Query(False),
    current_user: User = Depends(get_current_active_user),
) -> Dict[str, Any]:
    wanted = _parse_namespaces(namespaces)
    admin = False  # no role changes what the map shows: self nodes are the caller's own
    return await brain.get_graph(
        _store(), str(current_user.id), admin, wanted,
        max(1, min(brain.MAX_LIMIT, limit)), include_episodes=include_episodes,
        include_documents=include_documents,
    )


@router.get("/node/{node_id}")
async def get_node(
    node_id: str,
    include_episodes: bool = Query(False),
    include_documents: bool = Query(False),
    current_user: User = Depends(get_current_active_user),
) -> Dict[str, Any]:
    admin = False  # no role changes what the map shows: self nodes are the caller's own
    body = await brain.get_node_detail(
        _store(), str(current_user.id), admin, node_id, include_episodes, include_documents
    )
    if body is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return body


@router.delete("/node/{node_id}", status_code=204)
async def forget_node(
    node_id: str,
    current_user: User = Depends(get_current_active_user),
) -> Response:
    try:
        parsed = uuid.UUID(node_id)
    except ValueError:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    uid = str(current_user.id)
    store = _store()
    node = await store.get_node(parsed)
    if node is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    ns = str(getattr(node["namespace"], "value", node["namespace"]))
    if ns == "persona" and node.get("user_id") == uid:
        removed = await store.delete_persona_nodes(uid, [parsed])  # same path as forget_memory
        if not removed:
            raise HTTPException(status_code=404, detail=NOT_FOUND)
        await _persona_changed(uid)
    elif (
        ns == "domain"
        and node.get("user_id") == uid
        and is_conversation_provenance(node.get("provenance"))
    ):
        # The owner forgets a private, conversation-derived note (same path as
        # forget_memory). Shared domain knowledge is never deletable here.
        removed = await store.delete_conversation_nodes(uid, [parsed])
        if not removed:
            raise HTTPException(status_code=404, detail=NOT_FOUND)
        await _persona_changed(uid)
    elif (
        ns == "domain"
        and node.get("user_id") == uid
        and node.get("node_type") == "finding"
        and (node.get("provenance") or {}).get("origin") == ORIGIN_TOOL_FINDING
    ):
        # The owner forgets one of their findings (saved by note_finding).
        if not await store.delete_findings(uid, [parsed]):
            raise HTTPException(status_code=404, detail=NOT_FOUND)
        await _persona_changed(uid)
    elif ns == "self" and node.get("user_id") == uid:
        if not await store.delete_self_node(uid, parsed):
            raise HTTPException(status_code=404, detail=NOT_FOUND)
        await _self_changed(uid, str(parsed))
    else:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return Response(status_code=204)


async def _persona_changed(user_id: str) -> None:
    """Mirror ``GraphCompiler.persona_changed``: drop the persona cache and the
    brain cache, then tell the user's tabs."""
    try:
        from commands.bus_config import get_redis_client

        await asyncio.to_thread(
            get_redis_client().delete, f"{PERSONA_CACHE_KEY_PREFIX}{user_id}"
        )
    except Exception:
        logger.warning("Failed to invalidate the persona cache", exc_info=True)
    try:  # an entity no note is about any more has nothing left to show
        await _store().prune_orphan_entities(user_id)
    except Exception:
        logger.warning("Failed to prune orphan entities", exc_info=True)
    await asyncio.to_thread(brain.invalidate_brain_cache, user_id)
    await emit_resource_event("knowledge", "deleted", user_id=user_id)


async def _self_changed(user_id: str, node_id: str) -> None:
    """Same as ``DELETE /api/self-model/{id}``: drop the user's self cache and map."""
    try:
        from commands.bus_config import get_redis_client

        await asyncio.to_thread(get_redis_client().delete, self_cache_key(user_id))
    except Exception:
        logger.warning("Failed to invalidate the self-model cache", exc_info=True)
    await asyncio.to_thread(brain.invalidate_brain_cache, user_id)
    await emit_resource_event("knowledge", "deleted", id=node_id, user_id=user_id)
