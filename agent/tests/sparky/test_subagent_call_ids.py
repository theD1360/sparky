"""Call identifiers: a tool call or thought made inside a ``task`` sub-agent says which
``task`` call it belongs to (and the sub-agent's name); top-level ones say nothing."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import patch

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from events import BotEvents
from models import (
    MessageType,
    ThoughtPayload,
    ToolResultPayload,
    ToolUsePayload,
    WSMessage,
)
from sparky.call_context import current_tool_call, identity_from_metadata
from sparky.providers import LangChainProvider, ProviderConfig
from sparky.tool_registry import ToolResult
from utils.events import Events


class _RoleModel(BaseChatModel):
    """Decides by the first human message: the main agent ("go") spawns two ``task``
    calls at once; a sub-agent ("A" / "B") makes one tool call, then reports."""

    @property
    def _llm_type(self) -> str:
        return "role-model"

    def bind_tools(self, tools: Any, **kwargs: Any):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        brief = next(m.content for m in messages if isinstance(m, HumanMessage))
        answered = any(isinstance(m, ToolMessage) for m in messages)
        if brief == "go":
            if answered:
                msg = AIMessage(content="all done")
            else:
                msg = AIMessage(
                    content="planning",
                    tool_calls=[
                        {
                            "name": "task",
                            "args": {"description": d, "subagent_type": "general-purpose"},
                            "id": f"task_{d}",
                        }
                        for d in ("A", "B")
                    ],
                )
        elif answered:
            msg = AIMessage(content=f"report {brief}")
        else:
            msg = AIMessage(
                content=f"thinking {brief}",
                tool_calls=[
                    {"name": "lookup", "args": {"q": brief}, "id": f"lookup_{brief}"},
                    {
                        "name": "read_file",
                        "args": {"file_path": "/a.txt"},
                        "id": f"read_{brief}",
                    },
                ],
            )
        return ChatResult(generations=[ChatGeneration(message=msg)])


@tool
def lookup(q: str) -> str:
    """Wrapped (MCP-style) tool."""
    return f"found:{q}"


@pytest.mark.asyncio
async def test_inner_calls_are_attributed_to_their_task_call(tmp_path, monkeypatch):
    monkeypatch.setenv("SPARKY_WORKSPACE", str(tmp_path))
    (tmp_path / "a.txt").write_text("hi\n")
    frames: List[tuple] = []
    events = Events()

    async def on_use(name, args, **ids):
        frames.append(("use", name, ids))

    async def on_result(name, text, status=None, **ids):
        frames.append(("result", name, ids))

    async def on_thought(text, **ids):
        frames.append(("thought", text, ids))

    events.subscribe(BotEvents.TOOL_USE, on_use)
    events.subscribe(BotEvents.TOOL_RESULT, on_result)
    events.subscribe(BotEvents.THOUGHT, on_thought)

    async def execute_tool(name: str, args: dict) -> ToolResult:
        # What AgentOrchestrator.execute_tool_call reads before it reports the call.
        ident = current_tool_call.get()
        ids = ident.event_kwargs() if ident else {}
        await events.async_dispatch(BotEvents.TOOL_USE, name, args, **ids)
        await events.async_dispatch(BotEvents.TOOL_RESULT, name, "ok", "success", **ids)
        return ToolResult(status="success", result="ok")

    provider = LangChainProvider(ProviderConfig(model_name="gemini-test", api_key="k"))
    with patch(
        "sparky.providers.langchain_provider.create_chat_model",
        return_value=_RoleModel(),
    ):
        provider.initialize_model(
            checkpointer=InMemorySaver(),
            langchain_tools=[lookup],
            execute_tool_callback=execute_tool,
        )
    await provider.send_message("go", thread_id="t", events=events, executed_tool_calls=[])

    def ids_of(kind: str, name: str) -> List[Dict[str, str]]:
        return [f[2] for f in frames if f[0] == kind and f[1] == name]

    # The task calls themselves are top level; their call id is what children carry.
    task_uses = ids_of("use", "task")
    assert sorted(i["call_id"] for i in task_uses) == ["task_A", "task_B"]
    assert all("parent_call_id" not in i and "agent" not in i for i in task_uses)
    assert sorted(i["call_id"] for i in ids_of("result", "task")) == ["task_A", "task_B"]

    for tool_name, prefix in (("lookup", "lookup"), ("read_file", "read")):
        for kind in ("use", "result"):
            by_call = {i["call_id"]: i for i in ids_of(kind, tool_name)}
            assert set(by_call) == {f"{prefix}_A", f"{prefix}_B"}, (kind, tool_name)
            for brief in ("A", "B"):
                got = by_call[f"{prefix}_{brief}"]
                assert got["parent_call_id"] == f"task_{brief}"
                assert got["agent"] == "general-purpose"

    thoughts = {f[1]: f[2] for f in frames if f[0] == "thought"}
    assert thoughts["thinking A"] == {"parent_call_id": "task_A", "agent": "general-purpose"}
    assert thoughts["thinking B"] == {"parent_call_id": "task_B", "agent": "general-purpose"}
    # The main agent's own thought is top level and has no identifiers at all.
    assert thoughts["planning"] == {}


def test_a_top_level_call_has_no_parent():
    ident = identity_from_metadata({"lc_agent_name": None, "lc_versions": {}}, "c1")
    assert ident.event_kwargs() == {"call_id": "c1"}
    assert ident.parent_call_id is None and ident.agent is None
    assert identity_from_metadata(None).event_kwargs() == {}


def test_a_sub_agent_call_carries_the_parent_id_and_name():
    ident = identity_from_metadata(
        {"lc_subagent_tool_call_id": "t9", "lc_agent_name": "researcher"}, "c2"
    )
    assert ident.event_kwargs() == {
        "call_id": "c2",
        "parent_call_id": "t9",
        "agent": "researcher",
    }
    assert ident.event_kwargs(with_call_id=False) == {
        "parent_call_id": "t9",
        "agent": "researcher",
    }


def _frame(payload) -> Dict[str, Any]:
    kind = {
        ToolUsePayload: MessageType.tool_use,
        ToolResultPayload: MessageType.tool_result,
        ThoughtPayload: MessageType.thought,
    }[type(payload)]
    return json.loads(WSMessage(type=kind, data=payload).to_text())["data"]


def test_payloads_carry_the_identifiers_only_when_set():
    use = _frame(
        ToolUsePayload(name="ls", args={}, call_id="c", parent_call_id="p", agent="researcher")
    )
    assert (use["call_id"], use["parent_call_id"], use["agent"]) == ("c", "p", "researcher")
    result = _frame(
        ToolResultPayload(name="ls", result="x", status="error", call_id="c", parent_call_id="p")
    )
    assert result["call_id"] == "c" and result["parent_call_id"] == "p"
    assert result["status"] == "error" and "agent" not in result
    thought = _frame(ThoughtPayload(text="hm", parent_call_id="p", agent="a"))
    assert thought == {"text": "hm", "parent_call_id": "p", "agent": "a"}
    # An old-style frame is unchanged.
    assert _frame(ToolUsePayload(name="ls", args={})) == {"name": "ls", "args": {}}
    assert _frame(ThoughtPayload(text="hm")) == {"text": "hm"}


@pytest.mark.asyncio
async def test_websocket_forwarder_and_redis_sink_pass_the_identifiers(monkeypatch):
    from commands import events as task_events
    from utils.websocket_forwarder import WebSocketForwarder

    sent: List[str] = []

    class Socket:
        async def send_text(self, text):
            sent.append(text)

    fwd = WebSocketForwarder(Socket(), "s", "u", "c")
    await fwd.forward_tool_use("ls", {}, call_id="c1", parent_call_id="p1", agent="a")
    await fwd.forward_tool_result("ls", "x", "success", call_id="c1", parent_call_id="p1")
    await fwd.forward_thought("hm", parent_call_id="p1", agent="a")
    data = [json.loads(s)["data"] for s in sent]
    assert data[0]["parent_call_id"] == "p1" and data[0]["call_id"] == "c1"
    assert data[1]["parent_call_id"] == "p1" and data[1]["status"] == "success"
    assert data[2]["parent_call_id"] == "p1" and data[2]["agent"] == "a"

    published: List[Dict[str, Any]] = []
    monkeypatch.setattr(
        task_events, "publish_task_event", lambda **kw: published.append(kw["data"])
    )
    sink = task_events.RedisTaskEventSink("u", "c", "t")
    await sink.forward_tool_use("ls", {}, call_id="c1", parent_call_id="p1", agent="a")
    await sink.forward_tool_result("ls", "x", "error", call_id="c1")
    await sink.forward_thought("hm", parent_call_id="p1")
    assert published[0]["parent_call_id"] == "p1" and published[0]["agent"] == "a"
    assert published[1]["call_id"] == "c1" and "parent_call_id" not in published[1]
    assert published[2]["parent_call_id"] == "p1"


@pytest.mark.asyncio
async def test_message_service_stores_the_identifiers_and_history_returns_them():
    from unittest.mock import AsyncMock, MagicMock

    from services.chat_history import load_visible_messages
    from services.message_service import MessageService

    repo = MagicMock()
    repo.add_node = AsyncMock()
    service = MessageService(repository=repo)
    await service.save_message(
        content="r",
        role="model",
        message_type="tool_result",
        tool_name="ls",
        call_meta={"call_id": "c", "parent_call_id": "p", "agent": "a", "status": "error"},
    )
    props = repo.add_node.await_args.kwargs["properties"]
    assert props["call_id"] == "c" and props["parent_call_id"] == "p"
    assert props["agent"] == "a" and props["status"] == "error"
    await service.save_message(content="plain", role="model", message_type="tool_use")
    props = repo.add_node.await_args.kwargs["properties"]
    assert not {"call_id", "parent_call_id", "agent", "status"} & set(props)

    new = SimpleNamespace(
        id="m1", content="r", created_at=None,
        properties={"role": "model", "message_type": "tool_result", "tool_name": "ls",
                    "call_id": "c", "parent_call_id": "p", "agent": "a", "status": "error"},
    )
    old = SimpleNamespace(
        id="m2", content="r", created_at=None,
        properties={"role": "model", "message_type": "tool_result", "tool_name": "ls"},
    )
    history_repo = MagicMock()
    history_repo.get_chat_messages = AsyncMock(return_value=[new, old])
    history_repo.db_manager = None  # attachment lookup is best effort
    rows = await load_visible_messages(history_repo, "chat-1")
    assert (rows[0]["call_id"], rows[0]["parent_call_id"]) == ("c", "p")
    assert (rows[0]["agent"], rows[0]["status"]) == ("a", "error")
    assert all(rows[1][k] is None for k in ("call_id", "parent_call_id", "agent", "status"))


@pytest.mark.asyncio
async def test_orchestrator_persists_the_identifiers_and_status(monkeypatch):
    from test_orchestrator_thin_path import build, settle

    monkeypatch.setattr("commands.enqueue.enqueue_graph_compile", __import__("unittest.mock").mock.AsyncMock())
    bot, _, services, _ = await build(monkeypatch)
    ids = {"call_id": "c1", "parent_call_id": "t1", "agent": "researcher"}
    await bot.events.async_dispatch(BotEvents.TOOL_USE, "ls", {"p": 1}, **ids)
    await bot.events.async_dispatch(BotEvents.TOOL_RESULT, "ls", "out", "error", **ids)
    await bot.events.async_dispatch(
        BotEvents.THOUGHT, "hm", parent_call_id="t1", agent="researcher"
    )
    await bot.events.async_dispatch(BotEvents.TOOL_USE, "ls", {})  # top level, no ids
    await bot._drain_writer(5)
    calls = [c.kwargs for c in services["message_service"].save_message.await_args_list]
    by_type = {c["message_type"]: c for c in reversed(calls)}  # first of each type
    assert by_type["tool_use"]["call_meta"] == ids
    assert by_type["tool_result"]["call_meta"] == {**ids, "status": "error"}
    assert by_type["thought"]["call_meta"] == {"parent_call_id": "t1", "agent": "researcher"}
    assert "call_meta" not in calls[-1]


@pytest.mark.asyncio
async def test_old_style_callbacks_do_not_receive_the_identifiers(monkeypatch):
    from test_orchestrator_thin_path import make_provider, make_services
    import fakeredis
    from unittest.mock import AsyncMock, MagicMock
    from sparky.agent_orchestrator import AgentOrchestrator

    monkeypatch.setenv("SPARKY_DB_URL", "sqlite:///x.db")
    seen: List[tuple] = []

    def on_tool_use(name, args):
        seen.append((name, args))

    bot = AgentOrchestrator(
        provider=make_provider(),
        context_assembler=MagicMock(),
        checkpointer=InMemorySaver(),
        redis_client=fakeredis.FakeRedis(),
        on_tool_use=on_tool_use,
        **make_services(),
    )
    await bot.events.async_dispatch(BotEvents.TOOL_USE, "ls", {}, call_id="c")
    assert seen == [("ls", {})]
