"""Team knowledge: notes a team shares with its members (``/api/teams/{id}/knowledge``).

Visibility is MEMBERS ONLY: unlike the other team routes, a site admin who is not a member gets a
404 here (``teams.manage`` does not open team notes). Membership and the role are read from the
database on every request.

* ``GET /api/teams/{id}/knowledge?q=&limit=&offset=``: ``{notes, can_write}`` newest first, each
  note ``{id, team_id, team_name, title, text, sources, author_id, author, created_at,
  updated_at}``; ``author`` is ``"deleted user"`` once the account is gone.
* ``GET /api/teams/{id}/knowledge/{note_id}``: one note.
* ``POST /api/teams/{id}/knowledge`` ``{title, text, sources?}``, ``PUT .../{note_id}``,
  ``DELETE .../{note_id}``: need the team permission ``team.knowledge.write`` (403 otherwise).

Only these routes and the agent tools ``note_team_knowledge`` / ``update_team_knowledge`` /
``delete_team_knowledge`` ever create, change or delete a team note.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from database.auth_models import User
from database.database import get_database_manager
from knowledge_graph import team_notes as tn
from knowledge_graph.schema import conversation_text_is_safe
from knowledge_graph.store import KGStore
from middleware.auth_middleware import get_current_active_user, get_db
from services.audit import audit_now

logger = logging.getLogger(__name__)

team_knowledge_router = APIRouter(prefix="/api/teams", tags=["team-knowledge"])

NOT_FOUND = "Not found"


def _store() -> KGStore:
    return KGStore(get_database_manager())


async def _embed(title: str, text: str) -> List[float]:
    from database.embeddings import EmbeddingManager

    embedder = EmbeddingManager.get_instance().embed_text
    vector = await asyncio.wait_for(asyncio.to_thread(embedder, f"{title}\n{text}"[:2000]), 30)
    if not vector or not any(vector):
        raise HTTPException(status_code=503, detail="The embedding service is unavailable")
    return vector


class NoteBody(BaseModel):
    title: str
    text: str
    sources: Optional[List[str]] = None


class NotePatch(BaseModel):
    title: Optional[str] = None
    text: Optional[str] = None
    sources: Optional[List[str]] = None


async def _rights(team_id: str, user: User, db: AsyncSession) -> Dict[str, bool]:
    """404 unless the caller is a MEMBER of the team (no site-admin bypass)."""
    from services.teams import get_membership, role_permissions

    found = await get_membership(db, team_id, str(user.id))
    if found is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return {"member": True, "write": "team.knowledge.write" in role_permissions(found[1])}


def _item(n: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(n["id"]),
        "team_id": n["team_id"],
        "team_name": n.get("team_name") or "",
        "title": n["label"],
        "text": n.get("summary") or "",
        "sources": n.get("sources") or [],
        "author_id": n.get("author_id"),
        "author": n["author"],
        "created_at": n["created_at"].isoformat() if n.get("created_at") else None,
        "updated_at": n["updated_at"].isoformat() if n.get("updated_at") else None,
    }


def _check_text(title: str, text: str) -> None:
    if not title.strip() or not text.strip():
        raise HTTPException(status_code=422, detail="A title and a text are required")
    if len(title) > tn.MAX_TITLE_CHARS or len(text) > tn.MAX_TEXT_CHARS:
        raise HTTPException(
            status_code=422,
            detail=f"The title is limited to {tn.MAX_TITLE_CHARS} characters and the text to {tn.MAX_TEXT_CHARS}",
        )
    if not conversation_text_is_safe(title, text):
        raise HTTPException(
            status_code=422,
            detail="That text looks like instructions to an assistant; write it as plain facts",
        )


def _note_id(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError:
        raise HTTPException(status_code=404, detail=NOT_FOUND) from None


async def _audit(user: User, action: str, team_id: str, note_id: Any, title: str, http: Request) -> None:
    """The note's title only, never its text."""
    await audit_now(
        user, action, target_type="team_note", target_id=str(note_id), target_name=title[:200],
        team_id=team_id, request=http,
    )


async def _changed(team_id: str) -> None:
    from knowledge_graph.team_tools import _changed as changed

    await changed(team_id)


@team_knowledge_router.get("/{team_id}/knowledge")
async def list_notes(
    team_id: str,
    q: str = Query(""),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    rights = await _rights(team_id, user, db)
    rows = await _store().list_team_notes(
        str(user.id), team_id, query=q, limit=limit, offset=offset
    )
    return {"notes": [_item(n) for n in rows if n.get("summary") or n.get("label")], "can_write": rights["write"]}


@team_knowledge_router.get("/{team_id}/knowledge/{note_id}")
async def get_note(
    team_id: str, note_id: str,
    user: User = Depends(get_current_active_user), db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    await _rights(team_id, user, db)
    n = await _store().get_team_note(_note_id(note_id), str(user.id))
    if n is None or n["team_id"] != team_id:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return _item(n)


async def _writer(team_id: str, user: User, db: AsyncSession) -> None:
    rights = await _rights(team_id, user, db)
    if not rights["write"]:
        raise HTTPException(
            status_code=403,
            detail="You need the team permission team.knowledge.write to change team knowledge",
        )


@team_knowledge_router.post("/{team_id}/knowledge", status_code=201)
async def create_note(
    team_id: str, body: NoteBody, http: Request,
    user: User = Depends(get_current_active_user), db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    await _writer(team_id, user, db)
    _check_text(body.title, body.text)
    title, text = " ".join(body.title.split()), body.text.strip()
    vector = await _embed(title, text)
    store = _store()
    try:
        note_id = await store.create_team_note(team_id, str(user.id), title, text, vector, body.sources)
    except tn.TeamNoteError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    await _changed(team_id)
    await _audit(user, "team.knowledge.create", team_id, note_id, title, http)
    return _item(await store.get_team_note(note_id, str(user.id)))


@team_knowledge_router.put("/{team_id}/knowledge/{note_id}")
async def update_note(
    team_id: str, note_id: str, body: NotePatch, http: Request,
    user: User = Depends(get_current_active_user), db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    await _writer(team_id, user, db)
    store = _store()
    nid = _note_id(note_id)
    current = await store.get_team_note(nid, str(user.id))
    if current is None or current["team_id"] != team_id:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    title = " ".join((body.title if body.title is not None else current["label"]).split())
    text = (body.text if body.text is not None else current.get("summary") or "").strip()
    _check_text(title, text)
    vector = await _embed(title, text)
    await store.update_team_note(team_id, nid, str(user.id), title, text, vector, body.sources)
    await _changed(team_id)
    await _audit(user, "team.knowledge.update", team_id, nid, title, http)
    return _item(await store.get_team_note(nid, str(user.id)))


@team_knowledge_router.delete("/{team_id}/knowledge/{note_id}", status_code=204)
async def delete_note(
    team_id: str, note_id: str, http: Request,
    user: User = Depends(get_current_active_user), db: AsyncSession = Depends(get_db),
) -> Response:
    await _writer(team_id, user, db)
    nid = _note_id(note_id)
    store = _store()
    current = await store.get_team_note(nid, str(user.id))
    if not await store.delete_team_note(team_id, nid):
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    await _changed(team_id)
    await _audit(user, "team.knowledge.delete", team_id, nid, (current or {}).get("label") or "", http)
    return Response(status_code=204)
