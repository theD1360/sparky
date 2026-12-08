"""Plans (documents of ``kind: "plan"``), per user. See ``knowledge_graph/plans.py``.

``GET /api/plans[?chat_id=<id>]``: the caller's plans, newest first. Each item has ``id``,
``name`` (the document's file name), ``title``, ``goal``, ``status`` (``draft`` | ``approved`` |
``in_progress`` | ``done`` | ``abandoned``), ``reviewed``, ``collection_id``, ``created_at``,
``chat_id`` (the chat that wrote it), ``active_chat_id`` (the chat running it now),
``steps`` (``id``, ``text``, ``status`` = ``pending`` | ``in_progress`` | ``completed`` |
``skipped``, ``note``, ``updated_at``) and ``step_counts``. ``chat_id`` keeps only the plan that
chat is running.
``GET /api/plans/{id}``: one plan, plus ``chats`` (the chats that ran it: ``chat_id``,
``started_at``, ``ended_at``, ``note``, ``unattended``), ``log`` (the run log Sparky recorded with ``note_plan_step``, newest first, at most 100 entries:
``step_id``, ``step``, ``note``, ``status``, ``chat_id``, ``at``; notes are untrusted plain text), ``text`` (its markdown) and the fields an editor
needs (``approach``, ``risks``, ``success_criteria``). The id may be that of ANY version of the plan: an
older one answers with that version read-only (``is_latest`` false). Version fields: ``plan_id`` (stable, the
first version's id), ``version`` (1 = first), ``version_count``, ``latest_id``, ``previous_version_id``,
``author`` (``user`` | ``sparky``), ``note``, ``proposal`` (a proposed edit of this version that waits for
approval: ``id``, ``author``, ``note``, ``created_at``, ``title``, or null) and ``proposed_for`` (set on a
proposed edit: the version it would replace). Only the latest version is listed in ``GET /api/plans`` and
``GET /api/documents``, searched by ``search_documents``, and runs.
``GET /api/plans/{id}/versions``: the plan's versions, newest first: ``id``, ``version`` (null for a proposed
edit), ``created_at``, ``author``, ``status``, ``step_count``, ``title``, ``note``, ``is_latest``, ``proposal``.
``PUT /api/plans/{id}``: edit the plan (the id must be its latest version, else 409). Body: ``steps``
(``[{id?, text}]``, the whole list; an ``id`` keeps that step's status and note, a step without one is matched
to an old step by text or position, else it is new and pending; steps left out are dropped) and optional
``title``, ``goal``, ``approach``, ``risks``, ``success_criteria`` (omitted = unchanged), ``note``. It makes a
NEW version (new text, passages and embeddings) that is the plan at once, with status and step state carried
over, and returns it like ``GET``. An edit that changes nothing returns the plan as it is. Invalid fields are a 422;
an abandoned plan cannot be edited (409). Any pending proposed edit of the old version is deleted.
``POST /api/plans/{id}/approve``: draft -> approved; the document becomes reviewed (searchable and
citable). Approving an approved plan is a no-op; an abandoned or finished plan is a 409. The id of a PROPOSED
EDIT (a draft version Sparky made with ``update_plan_text``) approves it: it replaces the approved version
as the plan, carrying the plan status and every step's state by step id; a run in progress goes on with it.
``POST /api/plans/{id}/abandon``: stop a plan (any status but done; a 409 for a done one).
A plan runs from a chat with ``/execute-plan <name or id>`` (the web UI's Run button sends it) or from
a scheduled task whose prompt is that command; there is no endpoint that starts a run. A plan that is not the caller's, or an unknown id, is a 404.
Deleting a plan (``DELETE /api/documents/{id}``) is the way to discard a draft (or a proposed edit, which
deletes only that version); deleting the plan itself deletes all its versions.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List, Optional

from database.auth_models import User
from database.database import get_database_manager
from database.embeddings import EmbeddingManager
from fastapi import APIRouter, Depends, HTTPException, Query
from middleware.auth_middleware import get_current_active_user
from pydantic import BaseModel, Field

from knowledge_graph import documents as docs
from knowledge_graph import plans as plans_lib
from knowledge_graph.store import KGStore

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/plans", tags=["plans"])


def _store() -> KGStore:
    return KGStore(get_database_manager())


def _embed_batch(texts: List[str]) -> List[List[float]]:
    return EmbeddingManager.get_instance().embed_batch(texts)


class StepIn(BaseModel):
    id: Optional[str] = Field(None, max_length=40)
    text: str = Field("", max_length=2000)


class PlanEdit(BaseModel):
    title: Optional[str] = Field(None, max_length=400)
    goal: Optional[str] = Field(None, max_length=10000)
    approach: Optional[str] = Field(None, max_length=20000)
    risks: Optional[str] = Field(None, max_length=20000)
    success_criteria: Optional[str] = Field(None, max_length=20000)
    steps: List[StepIn] = Field(..., max_length=200)
    note: str = Field("", max_length=1000)


def _failure(e: Exception) -> HTTPException:
    if isinstance(e, plans_lib.PlanNotFound):
        return HTTPException(status_code=404, detail="Plan not found")
    if isinstance(e, plans_lib.PlanInvalid):
        return HTTPException(status_code=422, detail=str(e))
    return HTTPException(status_code=409, detail=str(e))


async def _detail(store: KGStore, uid: str, plan_id: Any) -> Dict[str, Any]:
    """The plan (any version) with its text, the editable fields and where it sits in its history."""
    plan = await plans_lib.plan_detail(store, uid, plan_id)
    plan["text"] = await plans_lib.plan_markdown(store, uid, plan["id"])
    row = await store.get_document(uid, uuid.UUID(plan["id"]))
    plan.update(plans_lib.plan_fields(row or {}, plan["text"]))
    return plan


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
        return await _detail(store, uid, plan_id)
    except plans_lib.PlanError as e:
        raise _failure(e)


@router.get("/{plan_id}/versions")
async def plan_versions(
    plan_id: str, current_user: User = Depends(get_current_active_user)
) -> List[Dict[str, Any]]:
    try:
        return await plans_lib.list_versions(_store(), str(current_user.id), plan_id)
    except plans_lib.PlanError as e:
        raise _failure(e)


@router.put("/{plan_id}")
async def edit_plan(
    plan_id: str, body: PlanEdit, current_user: User = Depends(get_current_active_user)
) -> Dict[str, Any]:
    store, uid = _store(), str(current_user.id)
    changes = body.model_dump(exclude_none=True, exclude={"steps", "note"})
    changes["steps"] = [{"id": s.id, "text": s.text} for s in body.steps]
    try:
        out = await plans_lib.edit_plan(
            store, uid, plan_id, changes, author="user", embed_batch=_embed_batch, note=body.note
        )
        return await _detail(store, uid, out["plan"]["id"])
    except plans_lib.PlanError as e:
        raise _failure(e)
    except docs.DocumentError as e:
        raise HTTPException(status_code=422, detail=str(e))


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
