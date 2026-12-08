"""Plans (documents of ``kind: "plan"``), per user. See ``knowledge_graph/plans.py``.

``GET /api/plans[?chat_id=<id>]``: the caller's plans, newest first. Each item has ``id``,
``name`` (the document's file name), ``title``, ``goal``, ``status`` (``draft`` | ``approved`` |
``in_progress`` | ``done`` | ``abandoned``), ``reviewed``, ``collection_id``, ``created_at``,
``chat_id`` (the chat that wrote it), ``active_chat_id`` (the chat running it now),
``steps`` (``id``, ``text``, ``status`` = ``pending`` | ``in_progress`` | ``completed`` |
``skipped``, ``note``, ``updated_at``) and ``step_counts``. ``chat_id`` keeps only the plan that
chat is running.
``GET /api/plans/{id}``: one plan, plus ``chats`` (the chats that ran it: ``chat_id``,
``started_at``, ``ended_at``, ``note``) and ``text`` (its markdown).
``POST /api/plans/{id}/approve``: draft -> approved; the document becomes reviewed (searchable and
citable). Approving an approved plan is a no-op; an abandoned or finished plan is a 409.
``POST /api/plans/{id}/abandon``: stop a plan (any status but done; a 409 for a done one).
A plan runs from a chat with ``/execute_plan <name>`` (the web UI's Run button sends it); there is
no endpoint that starts a run. A plan that is not the caller's, or an unknown id, is a 404.
Deleting a plan (``DELETE /api/documents/{id}``) is the way to discard a draft.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from database.auth_models import User
from database.database import get_database_manager
from fastapi import APIRouter, Depends, HTTPException, Query
from middleware.auth_middleware import get_current_active_user

from knowledge_graph import plans as plans_lib
from knowledge_graph.store import KGStore

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/plans", tags=["plans"])


def _store() -> KGStore:
    return KGStore(get_database_manager())


def _failure(e: Exception) -> HTTPException:
    if isinstance(e, plans_lib.PlanNotFound):
        return HTTPException(status_code=404, detail="Plan not found")
    return HTTPException(status_code=409, detail=str(e))


@router.get("")
async def list_plans(
    chat_id: Optional[str] = Query(None),
    current_user: User = Depends(get_current_active_user),
) -> List[Dict[str, Any]]:
    plans = await plans_lib.list_plans(_store(), str(current_user.id))
    if chat_id:
        base = chat_id.split(":task:", 1)[0]
        active = [p for p in plans if p.get("active_chat_id") == base]
        if active:
            plans = active
        else:
            # Nothing running here: the plan this chat finished last, so the chat still shows it
            # (done) instead of losing it the moment its last step is ticked off.
            # List rows carry no chat history, so read it for finished plans only (newest first).
            plans_found: List[Dict[str, Any]] = []
            for p in plans:
                if p.get("status") != "done":
                    continue
                detail = await plans_lib.get_plan(_store(), str(current_user.id), p["id"])
                chats = detail.get("chats") or []
                if chats and isinstance(chats[-1], dict) and chats[-1].get("chat_id") == base:
                    plans_found.append(p)
                    break
            plans = plans_found
    return plans


@router.get("/{plan_id}")
async def get_plan(
    plan_id: str, current_user: User = Depends(get_current_active_user)
) -> Dict[str, Any]:
    store, uid = _store(), str(current_user.id)
    try:
        plan = await plans_lib.get_plan(store, uid, plan_id)
    except plans_lib.PlanError as e:
        raise _failure(e)
    plan["text"] = await plans_lib.plan_markdown(store, uid, plan["id"])
    return plan


@router.post("/{plan_id}/approve")
async def approve_plan(
    plan_id: str, current_user: User = Depends(get_current_active_user)
) -> Dict[str, Any]:
    try:
        return await plans_lib.approve_plan(_store(), str(current_user.id), plan_id)
    except plans_lib.PlanError as e:
        raise _failure(e)


@router.post("/{plan_id}/abandon")
async def abandon_plan(
    plan_id: str, current_user: User = Depends(get_current_active_user)
) -> Dict[str, Any]:
    try:
        return await plans_lib.abandon_plan(_store(), str(current_user.id), plan_id)
    except plans_lib.PlanError as e:
        raise _failure(e)
