"""Dropping a cached scheduled-task bot closes it."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from services.task_service import TaskService


def _service() -> TaskService:
    svc = TaskService.__new__(TaskService)
    svc.scheduled_task_chats = {}
    svc.bot_instances = {}
    return svc


async def test_remove_scheduled_task_chat_closes_the_bot():
    svc = _service()
    bot = MagicMock(aclose=AsyncMock())
    svc.scheduled_task_chats["nightly"] = ("c1", bot)
    svc.bot_instances["c1"] = bot

    assert await svc.remove_scheduled_task_chat("nightly") is True

    bot.aclose.assert_awaited_once()
    assert not svc.scheduled_task_chats and not svc.bot_instances


async def test_remove_unknown_scheduled_task_chat_returns_false():
    assert await _service().remove_scheduled_task_chat("nope") is False


async def test_close_failure_does_not_block_removal():
    svc = _service()
    bot = MagicMock(aclose=AsyncMock(side_effect=RuntimeError("x")))
    svc.scheduled_task_chats["nightly"] = ("c1", bot)
    assert await svc.remove_scheduled_task_chat("nightly") is True
    assert not svc.scheduled_task_chats
