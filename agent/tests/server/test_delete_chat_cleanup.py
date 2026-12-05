"""Deleting a chat: uploads removed safely, DB errors surface as 500, bot evicted."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from servers.chat import chat_server
from servers.chat.chat_server import ConnectionManager
from servers.chat.routes import user as user_routes
from services.chat_service import ChatService

ME = MagicMock(id="alice")


def _route_patches(delete_result=None, delete_side_effect=None, cm=None):
    svc = MagicMock()
    svc.user_owns_chat = AsyncMock(return_value=True)
    svc.delete_chat = AsyncMock(return_value=delete_result, side_effect=delete_side_effect)
    return (
        patch.object(user_routes, "_ensure_db", new=AsyncMock(return_value=object())),
        patch.object(user_routes, "ChatService", return_value=svc),
        patch.object(user_routes, "_get_connection_manager", new=AsyncMock(return_value=cm)),
        patch("knowledge_graph.retention.purge_chat", new=AsyncMock(return_value={})),
    )


# --- (b) disk files --------------------------------------------------------------


def test_removes_files_inside_uploads_only(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    (uploads / "a.txt").write_text("x")
    (uploads / "b.txt").write_text("x")
    outside = tmp_path / "secret.txt"
    outside.write_text("x")
    monkeypatch.chdir(tmp_path)

    user_routes._remove_uploaded_files(
        [
            "uploads/a.txt",
            "uploads/missing.txt",  # missing is fine
            "uploads/../secret.txt",
            "../secret.txt",
            "/etc/passwd",
            str(outside),
            "uploads/sub/b.txt",
            "uploads/..",
            "",
            "uploads\\b.txt",
            "b.txt",  # bare name is resolved inside uploads/
        ]
    )

    assert not (uploads / "a.txt").exists()
    assert not (uploads / "b.txt").exists()
    assert outside.exists()


def test_removal_failure_is_logged_not_raised(tmp_path, monkeypatch):
    (tmp_path / "uploads").mkdir()
    (tmp_path / "uploads" / "a.txt").write_text("x")
    monkeypatch.chdir(tmp_path)
    with patch.object(user_routes.os, "remove", side_effect=PermissionError("no")):
        user_routes._remove_uploaded_files(["uploads/a.txt"])  # must not raise


async def test_route_removes_returned_files():
    p = _route_patches(delete_result=["uploads/a.txt"])
    with p[0], p[1], p[2], p[3]:
        with patch.object(user_routes, "_remove_uploaded_files") as rm:
            out = await user_routes.delete_chat("alice", "c1", ME)
    rm.assert_called_once_with(["uploads/a.txt"])
    assert out["chat_id"] == "c1"


# --- (c) errors ------------------------------------------------------------------


async def test_service_lets_database_errors_surface():
    repo = MagicMock(delete_chat=AsyncMock(side_effect=RuntimeError("db down")))
    with pytest.raises(RuntimeError):
        await ChatService(repo).delete_chat("c1")


async def test_service_returns_none_only_when_chat_missing():
    svc = ChatService(MagicMock(delete_chat=AsyncMock(return_value=None)))
    assert await svc.delete_chat("c1") is None
    svc = ChatService(MagicMock(delete_chat=AsyncMock(return_value=["uploads/a"])))
    assert await svc.delete_chat("c1") == ["uploads/a"]


async def test_database_error_is_a_500_not_a_404():
    p = _route_patches(delete_side_effect=RuntimeError("db down"))
    with p[0], p[1], p[2], p[3]:
        with pytest.raises(HTTPException) as exc:
            await user_routes.delete_chat("alice", "c1", ME)
    assert exc.value.status_code == 500


async def test_missing_chat_is_a_404():
    p = _route_patches(delete_result=None)
    with p[0], p[1], p[2], p[3]:
        with pytest.raises(HTTPException) as exc:
            await user_routes.delete_chat("alice", "c1", ME)
    assert exc.value.status_code == 404


# --- (d) eviction ----------------------------------------------------------------


def _manager_with_bot():
    manager = ConnectionManager()
    bot = MagicMock(aclose=AsyncMock())
    manager.bot_sessions["alice"] = {"c1": bot, "c2": MagicMock()}
    manager.repositories["alice"] = {"c1": object(), "c2": object()}
    manager.current_chat["alice"] = "c1"
    manager._chat_init_lock("alice", "c1")
    return manager, bot


async def test_route_evicts_the_bot_after_delete():
    manager, bot = _manager_with_bot()
    p = _route_patches(delete_result=[], cm=manager)
    with p[0], p[1], p[2], p[3]:
        await user_routes.delete_chat("alice", "c1", ME)
    assert "c1" not in manager.bot_sessions["alice"]
    assert "c2" in manager.bot_sessions["alice"]
    assert "c1" not in manager.repositories["alice"]
    assert ("alice", "c1") not in manager._chat_init_locks
    assert "alice" not in manager.current_chat
    bot.aclose.assert_awaited_once()


async def test_eviction_failure_does_not_fail_the_delete():
    manager, bot = _manager_with_bot()
    bot.aclose.side_effect = RuntimeError("boom")
    p = _route_patches(delete_result=[], cm=manager)
    with p[0], p[1], p[2], p[3]:
        out = await user_routes.delete_chat("alice", "c1", ME)
    assert out["message"] == "Chat deleted successfully"


async def test_evict_unbinds_sockets_on_that_chat():
    manager, _ = _manager_with_bot()
    ws = MagicMock()
    manager.connect("alice", ws)
    manager.bind_chat("alice", ws, "c1")
    await manager.evict_chat("alice", "c1")
    assert manager.sockets_for_chat("alice", "c1") == []


async def test_switch_to_deleted_chat_is_refused_not_recreated(monkeypatch):
    monkeypatch.setenv("SPARKY_DB_URL", "postgresql://x/y")
    manager = ConnectionManager()
    manager.langchain_toolchains["alice"] = object()
    manager.current_chat["alice"] = "mine"
    repo = MagicMock(get_chat=AsyncMock(return_value=None))  # chat no longer exists
    with (
        patch.object(chat_server, "get_database_manager",
                     return_value=MagicMock(connect=AsyncMock())),
        patch.object(chat_server, "KnowledgeRepository", return_value=repo),
        patch.object(chat_server, "AgentOrchestrator") as bot_cls,
    ):
        with pytest.raises(PermissionError):
            await manager.switch_chat("alice", "gone")
    bot_cls.assert_not_called()
    assert "gone" not in manager.bot_sessions.get("alice", {})
    assert manager.current_chat["alice"] == "mine"


async def test_switch_after_eviction_does_not_reuse_stale_bot(monkeypatch):
    monkeypatch.setenv("SPARKY_DB_URL", "postgresql://x/y")
    manager, stale = _manager_with_bot()
    manager.langchain_toolchains["alice"] = object()
    stale.chat_ready = True
    await manager.evict_chat("alice", "c1")
    repo = MagicMock(get_chat=AsyncMock(return_value=None))
    with (
        patch.object(chat_server, "get_database_manager",
                     return_value=MagicMock(connect=AsyncMock())),
        patch.object(chat_server, "KnowledgeRepository", return_value=repo),
    ):
        with pytest.raises(PermissionError):
            await manager.switch_chat("alice", "c1")
    assert "c1" not in manager.bot_sessions["alice"]
