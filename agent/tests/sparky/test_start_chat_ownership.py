"""start_chat must refuse another user's chat, while owner and worker runs work."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_orchestrator_real_provider import build
from test_orchestrator_thin_path import make_services

from services.chat_service import ChatService


class _Repo:
    def __init__(self, owner):
        self.owner = owner

        class _Result:
            def all(self):
                return []

        class _Session:
            async def execute(self, stmt):
                return _Result()

        @asynccontextmanager
        async def get_session():
            yield _Session()

        self.db_manager = SimpleNamespace(get_session=get_session)

    async def get_chat(self, chat_id):
        return SimpleNamespace(id=f"chat:{chat_id}", properties={"user_id": self.owner})


def owned_services(owner: str) -> dict:
    services = make_services()
    chat_service = ChatService(_Repo(owner))
    chat_service.link_chat = AsyncMock(return_value=True)
    services["chat_service"] = chat_service
    return services


async def test_non_owner_start_chat_raises_permission_error(monkeypatch):
    with pytest.raises(PermissionError):
        await build(monkeypatch, services=owned_services("alice"), user_id="bob")


async def test_owner_start_chat_works(monkeypatch):
    bot, *_ = await build(monkeypatch, services=owned_services("alice"))
    assert bot.chat_ready


async def test_autonomous_worker_run_in_owned_chat_works(monkeypatch):
    # agent_task_executor passes the chat owner's id, with autonomous=True
    bot, *_ = await build(
        monkeypatch,
        services=owned_services("alice"),
        user_id="alice",
        start_kwargs={"autonomous": True, "thread_id": "chat-1:task:t1"},
    )
    assert bot.chat_ready
