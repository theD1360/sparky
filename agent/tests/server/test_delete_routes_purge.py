"""Delete routes purge checkpoints afterwards without changing their responses."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from servers.chat.routes import user as user_routes
from servers.chat.routes import user_management as um_routes

ME = MagicMock(id="alice")


def _patch_chat_delete(result):
    svc = MagicMock()
    svc.user_owns_chat = AsyncMock(return_value=True)
    svc.delete_chat = AsyncMock(return_value=result)
    return (
        patch.object(user_routes, "_ensure_db", new=AsyncMock(return_value=object())),
        patch.object(user_routes, "ChatService", return_value=svc),
    )


async def test_delete_chat_purges_after_success():
    p1, p2 = _patch_chat_delete([])
    with (
        p1,
        p2,
        patch(
            "knowledge_graph.retention.purge_chat", new=AsyncMock(return_value={})
        ) as purge,
    ):
        out = await user_routes.delete_chat("alice", "c1", ME)
    assert out == {"message": "Chat deleted successfully", "chat_id": "c1"}
    purge.assert_awaited_once_with("c1", "alice")


async def test_delete_chat_purge_failure_does_not_change_response():
    p1, p2 = _patch_chat_delete([])
    with (
        p1,
        p2,
        patch(
            "knowledge_graph.retention.purge_chat",
            new=AsyncMock(side_effect=RuntimeError("redis down")),
        ),
    ):
        out = await user_routes.delete_chat("alice", "c1", ME)
    assert out["message"] == "Chat deleted successfully"


async def test_delete_chat_not_found_does_not_purge():
    p1, p2 = _patch_chat_delete(None)
    with (
        p1,
        p2,
        patch("knowledge_graph.retention.purge_chat", new=AsyncMock()) as purge,
    ):
        with pytest.raises(HTTPException) as exc:
            await user_routes.delete_chat("alice", "c1", ME)
    assert exc.value.status_code == 404
    purge.assert_not_awaited()


def _delete_user(success, purge_side_effect=None):
    svc = MagicMock()
    svc.delete_user = AsyncMock(return_value=success)
    svc.is_active_admin = AsyncMock(return_value=False)
    repo = MagicMock()
    repo.get_user_chats = AsyncMock(return_value=[{"chat_id": "c1"}, {"chat_id": "c2"}])
    db_manager = MagicMock(engine=object())
    return (
        svc,
        patch.object(um_routes, "UserManagementService", return_value=svc),
        patch("database.database.get_database_manager", return_value=db_manager),
        patch("database.repository.KnowledgeRepository", return_value=repo),
        patch(
            "knowledge_graph.retention.purge_user",
            new=AsyncMock(side_effect=purge_side_effect, return_value={}),
        ),
        repo,
    )


async def _call_delete_user():
    fn = um_routes.delete_user
    fn = getattr(fn, "__wrapped__", fn)
    with patch.object(um_routes, "ensure_can_manage", new=AsyncMock()), patch(
        "services.teams.refuse_if_last_team_owner", new=AsyncMock()
    ), patch("services.teams.delete_solo_teams", new=AsyncMock()):
        return await fn("bob", current_user=MagicMock(), db=MagicMock())


async def test_delete_user_purges_with_chat_ids_enumerated_beforehand():
    _, p1, p2, p3, p4, repo = _delete_user(True)
    with p1, p2, p3, p4 as purge:
        out = await _call_delete_user()
    assert out == {"message": "User deleted successfully", "user_id": "bob"}
    purge.assert_awaited_once_with("bob", ["c1", "c2"])
    assert repo.get_user_chats.await_args.kwargs["include_archived"] is True


async def test_delete_user_purge_failure_still_succeeds():
    _, p1, p2, p3, p4, _ = _delete_user(True, RuntimeError("x"))
    with p1, p2, p3, p4:
        out = await _call_delete_user()
    assert out["message"] == "User deleted successfully"


async def test_delete_user_failure_does_not_purge():
    _, p1, p2, p3, p4, _ = _delete_user(False)
    with p1, p2, p3, p4 as purge:
        with pytest.raises(HTTPException) as exc:
            await _call_delete_user()
    assert exc.value.status_code == 404
    purge.assert_not_awaited()
