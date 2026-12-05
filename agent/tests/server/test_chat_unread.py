"""Unread indicator: read/unread routes, scoping, and unread derivation (real Postgres)."""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import urlparse

import pytest
from fastapi import HTTPException

from servers.chat.routes import user as user_routes

BOB = MagicMock(id="bob")


def _svc(owns=True, result=True):
    svc = MagicMock()
    svc.user_owns_chat = AsyncMock(return_value=owns)
    svc.mark_chat_read = AsyncMock(return_value=MagicMock() if result else None)
    return svc


def _patched(svc):
    return (
        patch.object(user_routes, "_ensure_db", new=AsyncMock(return_value=object())),
        patch.object(user_routes, "ChatService", return_value=svc),
    )


async def test_read_route_marks_read_and_emits_chat_list_once():
    svc = _svc()
    p1, p2 = _patched(svc)
    with p1, p2, patch.object(user_routes, "emit_resource_event", new=AsyncMock()) as emit:
        out = await user_routes.mark_chat_read("bob", "c1", BOB)
    svc.mark_chat_read.assert_awaited_once_with("c1", unread=False)
    emit.assert_awaited_once_with("chat_list", "updated", user_id="bob")
    assert out == {"chat_id": "c1", "read": True}


async def test_unread_route_passes_unread_flag():
    svc = _svc()
    p1, p2 = _patched(svc)
    with p1, p2, patch.object(user_routes, "emit_resource_event", new=AsyncMock()):
        out = await user_routes.mark_chat_unread("bob", "c1", BOB)
    svc.mark_chat_read.assert_awaited_once_with("c1", unread=True)
    assert out["read"] is False


@pytest.mark.parametrize("fn", ["mark_chat_read", "mark_chat_unread"])
async def test_foreign_chat_is_404_and_untouched(fn):
    svc = _svc(owns=False)
    p1, p2 = _patched(svc)
    with p1, p2, patch.object(user_routes, "emit_resource_event", new=AsyncMock()) as emit:
        with pytest.raises(HTTPException) as exc:
            await getattr(user_routes, fn)("bob", "c1", BOB)
    assert exc.value.status_code == 404
    svc.mark_chat_read.assert_not_awaited()
    emit.assert_not_awaited()


@pytest.mark.parametrize("fn", ["mark_chat_read", "mark_chat_unread"])
async def test_mismatched_path_user_is_403(fn):
    with pytest.raises(HTTPException) as exc:
        await getattr(user_routes, fn)("alice", "c1", BOB)
    assert exc.value.status_code == 403


async def test_missing_chat_is_404():
    svc = _svc(result=False)
    p1, p2 = _patched(svc)
    with p1, p2, patch.object(user_routes, "emit_resource_event", new=AsyncMock()) as emit:
        with pytest.raises(HTTPException) as exc:
            await user_routes.mark_chat_read("bob", "c1", BOB)
    assert exc.value.status_code == 404
    emit.assert_not_awaited()


# --- derivation against a real database ---------------------------------------------

TEST_DB_URL = os.getenv("SPARKY_TEST_DB_URL", "")
_db_name = urlparse(TEST_DB_URL).path.lstrip("/") if TEST_DB_URL else ""
needs_db = pytest.mark.skipif(
    not TEST_DB_URL or "test" not in _db_name or _db_name == "sparky_db",
    reason="needs SPARKY_TEST_DB_URL naming a database that contains 'test'",
)

IDS = ["user:unr-u", "chat:unr-a", "chat:unr-legacy", "chat:unr-new"] + [f"message:unr-{i}" for i in range(1, 8)]


@pytest.fixture
async def repo():
    from database.database import DatabaseManager
    from database.repository import KnowledgeRepository

    manager = DatabaseManager(db_url=TEST_DB_URL)
    await manager.connect()
    repository = KnowledgeRepository(manager)
    yield repository
    for node_id in IDS:
        await repository.delete_node(node_id)
    await manager.close()


async def _msg(repo, n, chat, role, when, **props):
    from database.models import Node
    from sqlalchemy import update

    await repo.add_node(f"message:unr-{n}", "ChatMessage", f"m{n}", content="x",
                        properties={"role": role, "message_type": "message", **props}, embed=False)
    async with repo.db_manager.get_session() as s:
        await s.execute(update(Node).where(Node.id == f"message:unr-{n}").values(created_at=when))
        await s.commit()
    await repo.add_edge(f"chat:{chat}", f"message:unr-{n}", "CONTAINS")


async def _chats(repo):
    return {c["chat_id"]: c for c in await repo.get_user_chats("unr-u")}


@needs_db
async def test_unread_derivation_and_read_state(repo):
    base = datetime.utcnow() - timedelta(hours=1)
    await repo.add_node("user:unr-u", "User", "u", embed=False)
    for cid in ("unr-a", "unr-legacy"):
        await repo.add_node(f"chat:{cid}", "Chat", cid,
                            properties={"chat_id": cid, "chat_name": cid, "user_id": "unr-u"}, embed=False)
        await repo.add_edge(f"chat:{cid}", "user:unr-u", "BELONGS_TO")
    await _msg(repo, 1, "unr-a", "user", base)
    await _msg(repo, 2, "unr-a", "model", base + timedelta(minutes=1))
    await _msg(repo, 3, "unr-legacy", "model", base + timedelta(minutes=1))

    # Legacy chat (no last_read_at) counts as read; so does a never-marked chat.
    chats = await _chats(repo)
    assert chats["unr-legacy"]["unread_count"] == 0
    assert chats["unr-a"]["unread_count"] == 0

    await repo.set_chat_last_read("unr-a", base + timedelta(seconds=30))
    await _msg(repo, 4, "unr-a", "model", base + timedelta(minutes=2))
    await _msg(repo, 5, "unr-a", "user", base + timedelta(minutes=3))  # own message
    await _msg(repo, 6, "unr-a", "model", base + timedelta(minutes=4), message_type="tool_result")
    chats = await _chats(repo)
    assert chats["unr-a"]["unread_count"] == 2  # messages 2 and 4

    updated_before = (await repo.get_node("chat:unr-a")).updated_at
    await repo.set_chat_last_read("unr-a")  # now
    await repo.set_chat_last_read("unr-a")  # idempotent
    assert (await _chats(repo))["unr-a"]["unread_count"] == 0
    assert (await repo.get_node("chat:unr-a")).updated_at == updated_before

    await repo.mark_chat_unread("unr-a")
    assert (await _chats(repo))["unr-a"]["unread_count"] == 1


@needs_db
async def test_new_chat_starts_read_so_its_first_replies_can_be_unread(repo):
    base = datetime.utcnow()
    await repo.add_node("user:unr-u", "User", "u", embed=False)
    await repo.create_chat("unr-new", "new", "unr-u")
    assert (await _chats(repo))["unr-new"]["unread_count"] == 0
    await _msg(repo, 7, "unr-new", "model", base + timedelta(seconds=5))
    assert (await _chats(repo))["unr-new"]["unread_count"] == 1
