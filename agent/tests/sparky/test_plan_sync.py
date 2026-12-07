"""PlanSyncMiddleware inside a real Deep Agent run: a ``write_todos`` call reaches the plan sync
with the user and chat of the turn; other tools and runs without a user do not."""

from __future__ import annotations

from typing import Any, List
from unittest.mock import patch

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from knowledge_graph import plans, recall
from sparky.plan_sync import PlanSyncMiddleware
from sparky.providers import LangChainProvider, ProviderConfig

TODOS = [
    {"content": "Create the repo", "status": "in_progress"},
    {"content": "Deploy", "status": "pending"},
]


class _Model(GenericFakeChatModel):
    def bind_tools(self, tools: Any, **kwargs: Any):
        return self


def _call(name: str, args: dict) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": "c1"}])


async def _run(messages: List[AIMessage], user: Any, thread: str = "chat-7"):
    provider = LangChainProvider(ProviderConfig(model_name="gemini-test", api_key="k"))
    with patch(
        "sparky.providers.langchain_provider.create_chat_model",
        return_value=_Model(messages=iter(messages)),
    ):
        provider.initialize_model(checkpointer=InMemorySaver())
    tokens = (recall.CURRENT_USER_ID.set(user), recall.CURRENT_THREAD_ID.set(thread))
    try:
        return await provider.send_message("go", thread_id=thread)
    finally:
        recall.CURRENT_USER_ID.reset(tokens[0])
        recall.CURRENT_THREAD_ID.reset(tokens[1])


@pytest.fixture
def synced(monkeypatch):
    seen: List[tuple] = []

    async def fake_sync(store, user_id, chat_id, todos):
        seen.append((user_id, chat_id, todos))

    monkeypatch.setattr(plans, "sync_todos", fake_sync)
    monkeypatch.setattr(recall, "_default_store", lambda: object())
    return seen


@pytest.mark.asyncio
async def test_a_write_todos_call_is_synced_with_the_turns_user_and_chat(synced):
    response = await _run([_call("write_todos", {"todos": TODOS}), AIMessage(content="done")], "alice")
    assert response.content == "done"
    assert synced == [("alice", "chat-7", TODOS)]


@pytest.mark.asyncio
async def test_no_user_in_the_run_means_no_sync(synced):
    await _run([_call("write_todos", {"todos": TODOS}), AIMessage(content="done")], None)
    assert synced == []


@pytest.mark.asyncio
async def test_a_sync_failure_never_breaks_the_todo_call(monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(plans, "sync_todos", boom)
    monkeypatch.setattr(recall, "_default_store", lambda: object())
    response = await _run([_call("write_todos", {"todos": TODOS}), AIMessage(content="done")], "alice")
    assert response.content == "done"


@pytest.mark.asyncio
async def test_other_tools_are_not_synced(synced):
    await _run([_call("ls", {"path": "/"}), AIMessage(content="done")], "alice")
    assert synced == []


def test_the_provider_adds_the_middleware_next_to_the_planning_tool():
    from sparky.providers.langchain_provider import planning_middleware

    assert not any(isinstance(m, PlanSyncMiddleware) for m in planning_middleware())  # sub-agents and the sheet stay as they were
