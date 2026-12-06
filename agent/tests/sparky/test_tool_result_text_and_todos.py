"""Command results become text, call ids need a real tool_call_id, write_todos is on."""

from __future__ import annotations

from typing import Any, List
from unittest.mock import patch

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from events import BotEvents
from knowledge_graph.compiler import _assistant_turn_is_local
from sparky.call_context import known_ids
from sparky.providers import LangChainProvider, ProviderConfig
from sparky.providers.langchain_callbacks import (
    MAX_BUILTIN_RESULT_CHARS,
    LangChainEventCallbackHandler,
)
from utils.events import Events


def _handler():
    events, seen = Events(), []

    async def on_use(name, args, **ids):
        seen.append(("use", name, args, ids))

    async def on_result(name, text, status=None, **ids):
        seen.append(("result", name, text, status, ids))

    events.subscribe(BotEvents.TOOL_USE, on_use)
    events.subscribe(BotEvents.TOOL_RESULT, on_result)
    return LangChainEventCallbackHandler(events, []), seen


async def _run(handler, output, **start):
    await handler.on_tool_start({"name": "task"}, "{}", run_id="r1", inputs={}, **start)
    await handler.on_tool_end(output, run_id="r1")


@pytest.mark.asyncio
async def test_command_result_is_the_last_tool_message_text():
    handler, seen = _handler()
    cmd = Command(
        update={
            "files": {},
            "messages": [ToolMessage(content="the report", tool_call_id="t1")],
        }
    )
    await _run(handler, cmd, tool_call_id="t1")
    assert seen[-1][2] == "the report"


@pytest.mark.asyncio
async def test_command_result_with_text_blocks_and_cap():
    handler, seen = _handler()
    blocks = [{"type": "text", "text": "one"}, {"type": "text", "text": "two"}]
    cmd = Command(update={"messages": [ToolMessage(content=blocks, tool_call_id="t")]})
    await _run(handler, cmd)
    assert seen[-1][2] == "one\ntwo"
    big = Command(
        update={"messages": [ToolMessage(content="x" * 30_000, tool_call_id="t")]}
    )
    await _run(handler, big)
    assert seen[-1][2].endswith("...[truncated]")
    assert len(seen[-1][2]) < MAX_BUILTIN_RESULT_CHARS + 50


@pytest.mark.asyncio
async def test_plain_outputs_and_commands_without_messages_are_unchanged():
    handler, seen = _handler()
    await _run(handler, ToolMessage(content="plain", tool_call_id="t"))
    assert seen[-1][2] == "plain"
    await _run(handler, "text")
    assert seen[-1][2] == "text"


@pytest.mark.asyncio
async def test_no_call_id_without_tool_call_id_and_runs_are_cleared():
    handler, seen = _handler()
    await handler.on_tool_start({"name": "ls"}, "{}", run_id="r1", inputs={})
    assert "call_id" not in seen[-1][3]
    assert "r1" in handler._builtin_runs
    await handler.on_tool_error(RuntimeError("x"), run_id="r1")
    assert not handler._builtin_runs
    assert seen[-1][0] == "result" and seen[-1][3] == "error"

    await handler.on_tool_start({"name": "ls"}, "{}", run_id="r2", inputs={})
    await handler.on_chat_model_start({}, [], run_id="m1", metadata=None)
    await handler.on_llm_error(RuntimeError("x"), run_id="m1")
    assert not handler._llm_identities
    await handler.on_chat_model_start({}, [], run_id="m2", metadata=None)
    handler.reset()
    assert not handler._builtin_runs and not handler._llm_identities


def test_known_ids_keeps_only_the_three_keys():
    assert known_ids(
        {"call_id": "a", "parent_call_id": "p", "agent": "x", "other": 1, "x": None}
    ) == {"call_id": "a", "parent_call_id": "p", "agent": "x"}
    assert known_ids({"call_id": ""}) == {}


@pytest.mark.asyncio
async def test_forwarders_ignore_unknown_keys():
    from commands.events import RedisTaskEventSink

    sink = RedisTaskEventSink("u", "c", "t")
    with patch("commands.events.publish_task_event") as pub:
        await sink.forward_tool_use("n", {}, call_id="1", bogus=2)
        await sink.forward_thought("t", agent="a", bogus=2)
    assert pub.call_count == 2


class _Model(GenericFakeChatModel):
    names: List[str] = []

    def bind_tools(self, tools: Any, **kwargs: Any):
        type(self).names = [getattr(t, "name", None) or t.get("name") for t in tools]
        return self


@pytest.mark.asyncio
async def test_write_todos_is_a_stock_tool_reported_with_its_todos():
    todos = [{"content": "a", "status": "in_progress"}]
    msgs = [
        AIMessage(
            content="",
            tool_calls=[{"name": "write_todos", "args": {"todos": todos}, "id": "w1"}],
        ),
        AIMessage(content="done"),
    ]
    provider = LangChainProvider(ProviderConfig(model_name="gemini-test", api_key="k"))
    with patch(
        "sparky.providers.langchain_provider.create_chat_model",
        return_value=_Model(messages=iter(msgs)),
    ):
        provider.initialize_model(checkpointer=InMemorySaver())
    events, seen = Events(), []

    async def on_use(name, args, **ids):
        seen.append(("use", name, args, ids))

    async def on_result(name, text, status=None, **ids):
        seen.append(("result", name, text, status, ids))

    events.subscribe(BotEvents.TOOL_USE, on_use)
    events.subscribe(BotEvents.TOOL_RESULT, on_result)
    resp = await provider.send_message(
        "plan", thread_id="t", events=events, executed_tool_calls=[]
    )
    assert "write_todos" in _Model.names
    assert resp.content == "done"  # not paused for approval
    use = next(e for e in seen if e[0] == "use" and e[1] == "write_todos")
    assert use[2] == {"todos": todos}
    res = next(e for e in seen if e[0] == "result" and e[1] == "write_todos")
    assert res[3] == "success" and not res[2].startswith("Command(")


def test_write_todos_does_not_taint_a_turn():
    from langchain_core.messages import HumanMessage

    msgs = [
        HumanMessage(content="hi"),
        AIMessage(
            content="",
            tool_calls=[{"name": "write_todos", "args": {"todos": []}, "id": "w"}],
        ),
        ToolMessage(content="Updated todo list to []", tool_call_id="w", name="write_todos"),
        AIMessage(content="ok"),
    ]
    assert _assistant_turn_is_local(msgs, 3)
