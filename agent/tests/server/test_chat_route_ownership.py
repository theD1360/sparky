"""Chat-id routes return 404 for a non-owner and perform no action."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from servers.chat.routes import chats as chats_routes
from servers.chat.routes import user as user_routes
from servers.chat.routes.user import UpdateChatNameRequest

BOB = MagicMock(id="bob")


def _svc(owns):
    svc = MagicMock()
    svc.user_owns_chat = AsyncMock(return_value=owns)
    for name in ("rename_chat", "delete_chat", "archive_chat", "unarchive_chat"):
        setattr(svc, name, AsyncMock(return_value=MagicMock(updated_at=None)))
    return svc


def _patches(svc):
    return (
        patch.object(user_routes, "_ensure_db", new=AsyncMock(return_value=object())),
        patch.object(user_routes, "ChatService", return_value=svc),
    )


CALLS = [
    ("rename_chat", lambda: user_routes.update_chat_name(
        "bob", "c1", UpdateChatNameRequest(chat_name="x"), BOB)),
    ("delete_chat", lambda: user_routes.delete_chat("bob", "c1", BOB)),
    ("archive_chat", lambda: user_routes.archive_chat("bob", "c1", BOB)),
    ("unarchive_chat", lambda: user_routes.unarchive_chat("bob", "c1", BOB)),
]


@pytest.mark.parametrize("action,call", CALLS, ids=[c[0] for c in CALLS])
async def test_non_owner_gets_404_and_nothing_happens(action, call):
    svc = _svc(False)
    p1, p2 = _patches(svc)
    with p1, p2, patch("knowledge_graph.retention.purge_chat", new=AsyncMock()) as purge:
        with pytest.raises(HTTPException) as exc:
            await call()
    assert exc.value.status_code == 404
    getattr(svc, action).assert_not_awaited()
    purge.assert_not_awaited()
    svc.user_owns_chat.assert_awaited_once_with("c1", "bob")


@pytest.mark.parametrize("action,call", CALLS, ids=[c[0] for c in CALLS])
async def test_owner_still_succeeds(action, call):
    svc = _svc(True)
    p1, p2 = _patches(svc)
    with p1, p2, patch("knowledge_graph.retention.purge_chat", new=AsyncMock()) as purge:
        await call()
    getattr(svc, action).assert_awaited_once()
    if action == "delete_chat":
        purge.assert_awaited_once_with("c1", "bob")


async def test_messages_route_404_for_non_owner():
    svc = _svc(False)
    repo = MagicMock(get_chat_messages=AsyncMock(return_value=[]))
    with (
        patch.object(chats_routes, "get_database_manager", return_value=MagicMock(engine=object())),
        patch.object(chats_routes, "KnowledgeRepository", return_value=repo),
        patch.object(chats_routes, "ChatService", return_value=svc),
    ):
        with pytest.raises(HTTPException) as exc:
            await chats_routes.get_chat_messages("c1", current_user=BOB)
    assert exc.value.status_code == 404
    repo.get_chat_messages.assert_not_awaited()


async def test_messages_route_allows_owner():
    svc = _svc(True)
    repo = MagicMock(get_chat_messages=AsyncMock(return_value=[]))
    with (
        patch.object(chats_routes, "get_database_manager", return_value=MagicMock(engine=object())),
        patch.object(chats_routes, "KnowledgeRepository", return_value=repo),
        patch.object(chats_routes, "ChatService", return_value=svc),
    ):
        out = await chats_routes.get_chat_messages("c1", current_user=BOB)
    assert out.messages == []


def test_messages_route_requires_authentication():
    from fastapi.testclient import TestClient
    from servers.chat.chat_server import app

    assert TestClient(app).get("/api/chats/c1/messages").status_code in (401, 403)


async def test_messages_route_returns_whole_chat_by_default():
    """The UI loads a chat in one request, so no default cap may hide the tail."""
    svc = _svc(True)
    repo = MagicMock(get_chat_messages=AsyncMock(return_value=[]))
    with patch.object(chats_routes, "get_database_manager", return_value=MagicMock()), \
         patch.object(chats_routes, "KnowledgeRepository", return_value=repo), \
         patch.object(chats_routes, "ChatService", return_value=svc):
        await chats_routes.get_chat_messages("c1", current_user=BOB)
    repo.get_chat_messages.assert_awaited_once_with("c1", limit=None, offset=0)
