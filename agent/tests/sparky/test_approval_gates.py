"""Approval gates: ``execute`` pauses for the human (Deep Agents human-in-the-loop).

Real AgentOrchestrator + LangChainProvider + Deep Agents graph (scripted fake model,
real ``LocalShellBackend`` in a temp workspace). The Postgres test at the end runs the
same flow on the real Postgres checkpointer.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from urllib.parse import urlparse

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from test_checkpointed_provider import RecordingModel
from test_orchestrator_real_provider import build, new_model, settle

from sparky.agent_runtime import build_interrupt_on
from sparky.turn_notes import is_turn_note


async def build_gated(monkeypatch, **kw):
    """Orchestrator whose caller can show an approval request (the chat server)."""
    out = await build(monkeypatch, **kw)
    out[0].interactive_approvals = True
    return out


def call(name, args, call_id="c1"):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


def execute(command, call_id="c1"):
    return call("execute", {"command": command}, call_id)


def shell_model(*script):
    return new_model(RecordingModel, script=iter(list(script)))


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("SPARKY_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("SPARKY_AGENT_BACKEND", "shell")
    monkeypatch.delenv("SPARKY_APPROVE_SHELL", raising=False)
    return tmp_path


def assert_valid_history(messages):
    """Every tool call has its tool result (no dangling call a model would reject)."""
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    for m in messages:
        for c in getattr(m, "tool_calls", None) or []:
            assert c["id"] in answered, f"dangling tool call {c}"


def saved_replies(services):
    """Stored assistant text replies (tool rows have another message_type)."""
    return [
        c.kwargs.get("content")
        for c in services["message_service"].save_message.await_args_list
        if c.kwargs.get("role") == "model" and c.kwargs.get("message_type") == "message"
    ]


# -- build_interrupt_on --------------------------------------------------------------


def test_build_interrupt_on_gates_only_execute_with_approve_or_reject(monkeypatch):
    cfg = build_interrupt_on("shell", False)
    assert list(cfg) == ["execute"]
    assert cfg["execute"]["allowed_decisions"] == ["approve", "reject"]
    desc = cfg["execute"]["description"]({"args": {"command": "ls -la /x"}}, None, None)
    assert "ls -la /x" in desc


def test_build_interrupt_on_off_for_unattended_other_modes_and_flag(monkeypatch):
    assert build_interrupt_on("shell", True) is None
    assert build_interrupt_on("filesystem", False) is None
    assert build_interrupt_on("state", False) is None
    monkeypatch.setenv("SPARKY_APPROVE_SHELL", "false")
    assert build_interrupt_on("shell", False) is None


# -- interrupt / approve / reject ----------------------------------------------------


@pytest.mark.asyncio
async def test_execute_pauses_with_the_full_command_and_nothing_runs(monkeypatch, workspace):
    long_cmd = "touch marker.txt && echo " + "x" * 400
    bot, model, services, _ = await build_gated(
        monkeypatch, model=shell_model(execute(long_cmd), AIMessage(content="done")), every=0
    )
    text = await bot.send_message("run it")
    await settle(bot)

    assert text == ""
    actions = bot.pending_interrupt["actions"]
    assert actions[0]["name"] == "execute"
    assert actions[0]["args"]["command"] == long_cmd  # never truncated
    assert not (workspace / "marker.txt").exists()
    assert saved_replies(services) == []  # no reply stored for a paused turn


@pytest.mark.asyncio
async def test_file_read_is_not_gated(monkeypatch, workspace):
    (workspace / "a.txt").write_text("hello")
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(call("read_file", {"file_path": "/a.txt"}), AIMessage(content="read it")),
        every=0,
    )
    assert await bot.send_message("read a.txt") == "read it"
    assert bot.pending_interrupt is None


@pytest.mark.asyncio
async def test_approve_runs_the_command_and_finishes_the_turn(monkeypatch, workspace):
    bot, model, services, _ = await build_gated(
        monkeypatch,
        model=shell_model(execute("touch marker.txt"), AIMessage(content="all done")),
        every=0,
    )
    await bot.send_message("run it")
    reply = await bot.resume_approval([{"type": "approve"}])
    await settle(bot)

    assert reply == "all done"
    assert (workspace / "marker.txt").exists()
    assert bot.pending_interrupt is None
    assert saved_replies(services) == ["all done"]
    messages = await bot.provider.get_thread_messages("chat-1")
    assert_valid_history(messages)


@pytest.mark.asyncio
async def test_reject_returns_a_tool_message_and_the_turn_completes(monkeypatch, workspace):
    bot, model, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(execute("touch marker.txt"), AIMessage(content="ok, not running it")),
        every=0,
    )
    await bot.send_message("run it")
    reply = await bot.resume_approval([{"type": "reject", "message": "not now"}])

    assert reply == "ok, not running it"
    assert not (workspace / "marker.txt").exists()
    messages = await bot.provider.get_thread_messages("chat-1")
    tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
    assert len(tool_msgs) == 1 and "not now" in tool_msgs[0].content
    assert tool_msgs[0].status == "error"
    assert_valid_history(messages)


@pytest.mark.asyncio
async def test_flag_off_runs_without_asking(monkeypatch, workspace):
    monkeypatch.setenv("SPARKY_APPROVE_SHELL", "false")
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(execute("touch marker.txt"), AIMessage(content="ran")),
        every=0,
    )
    assert await bot.send_message("run it") == "ran"
    assert bot.pending_interrupt is None
    assert (workspace / "marker.txt").exists()


@pytest.mark.asyncio
async def test_subagent_execute_is_gated_too(monkeypatch, workspace):
    task = call("task", {"description": "do it", "subagent_type": "general-purpose"}, "t1")
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(
            task, execute("touch sub.txt", "s1"), AIMessage(content="sub done"), AIMessage(content="parent done")
        ),
        every=0,
    )
    assert await bot.send_message("delegate") == ""
    assert bot.pending_interrupt["actions"][0]["args"] == {"command": "touch sub.txt"}
    assert not (workspace / "sub.txt").exists()
    assert await bot.resume_approval([{"type": "approve"}]) == "parent done"
    assert (workspace / "sub.txt").exists()


# -- abandoning / failing a paused turn leaves the thread consistent -----------------


@pytest.mark.asyncio
async def test_abandoned_approval_then_normal_message_works(monkeypatch, workspace):
    model = shell_model(execute("touch marker.txt"), AIMessage(content="second reply"))
    bot, model, _, _ = await build_gated(monkeypatch, model=model, every=0)
    await bot.send_message("run it")

    assert await bot.abandon_approval("user sent a new message") is True
    assert bot.pending_interrupt is None
    messages = await bot.provider.get_thread_messages("chat-1")
    assert_valid_history(messages)  # the paused tool call got a rejected result

    assert await bot.send_message("never mind, hello") == "second reply"
    assert not (workspace / "marker.txt").exists()
    sent_to_model = model.calls[-1]
    assert_valid_history(sent_to_model)
    texts = [m.text for m in sent_to_model if isinstance(m, HumanMessage)]
    assert texts == ["run it", "never mind, hello"]
    assert_valid_history(await bot.provider.get_thread_messages("chat-1"))


@pytest.mark.asyncio
async def test_repair_never_touches_a_thread_that_is_legitimately_paused(monkeypatch, workspace):
    model = shell_model(execute("touch marker.txt"), AIMessage(content="done"))
    bot, model, _, _ = await build_gated(monkeypatch, model=model, every=0)
    await bot.send_message("run it")
    assert bot.pending_interrupt is not None  # the paused tool call has no result yet
    before = await bot.provider.get_thread_messages("chat-1")
    assert isinstance(before[-1], AIMessage) and before[-1].tool_calls

    assert await bot.provider.repair_interrupted_thread("chat-1") is False

    assert [m.id for m in await bot.provider.get_thread_messages("chat-1")] == [m.id for m in before]
    assert await bot.provider.get_pending_actions("chat-1")  # still waiting for the decision
    assert await bot.resume_approval([{"type": "approve"}]) == "done"  # and it still resumes
    assert (workspace / "marker.txt").exists()


@pytest.mark.asyncio
async def test_a_new_message_closes_a_still_paused_thread_by_itself(monkeypatch, workspace):
    # The pending record may be gone (restart): the provider closes the paused turn.
    model = shell_model(execute("touch marker.txt"), AIMessage(content="fresh"))
    bot, model, _, _ = await build_gated(monkeypatch, model=model, every=0)
    await bot.send_message("run it")
    assert await bot.send_message("hello") == "fresh"
    assert not (workspace / "marker.txt").exists()
    assert_valid_history(model.calls[-1])


def exploding_after(first):
    def script():
        yield first
        raise RuntimeError("model exploded")

    return new_model(RecordingModel, script=script())


@pytest.mark.asyncio
async def test_failed_resume_after_the_command_ran_keeps_its_record(monkeypatch, workspace):
    bot, model, _, _ = await build_gated(
        monkeypatch, model=exploding_after(execute("touch marker.txt")), every=0
    )
    await bot.send_message("run it")

    with pytest.raises(RuntimeError, match="model exploded"):
        await bot.resume_approval([{"type": "approve"}])

    assert (workspace / "marker.txt").exists()  # it ran, and the history says so
    messages = await bot.provider.get_thread_messages("chat-1")
    assert [type(m).__name__ for m in messages] == [
        "HumanMessage", "AIMessage", "ToolMessage", "AIMessage"
    ]
    assert messages[1].tool_calls[0]["args"] == {"command": "touch marker.txt"}
    assert messages[-1].content == (
        "[This turn failed with an error after running some tools and before I replied: "
        "RuntimeError: model exploded. The completed tool calls above did happen.]"
    )
    assert is_turn_note(messages[-1])
    assert_valid_history(messages)
    assert bot.pending_interrupt is None
    assert await bot.send_message("again") == "echo:again"
    assert_valid_history(await bot.provider.get_thread_messages("chat-1"))


@pytest.mark.asyncio
async def test_failed_resume_before_anything_ran_keeps_the_question_and_notes_the_failure(monkeypatch, workspace):
    # Earlier history exists; the anchor (message count at turn start) is what is kept,
    # not "everything before the last user message".
    script = iter([AIMessage(content="first reply"), execute("touch marker.txt")])

    def model_script():
        yield next(script)
        yield next(script)
        raise RuntimeError("model exploded")

    bot, model, _, _ = await build_gated(
        monkeypatch, model=new_model(RecordingModel, script=model_script()), every=0
    )
    assert await bot.send_message("hello") == "first reply"
    await bot.send_message("run it")
    assert bot.pending_interrupt["anchor"] == 2

    with pytest.raises(RuntimeError, match="model exploded"):
        await bot.resume_approval([{"type": "reject", "message": "no"}], anchor=2)

    # The question stays, the completed (rejected) call pair stays, a note says why. Nothing
    # ran, so the note does not claim tools did.
    messages = await bot.provider.get_thread_messages("chat-1")
    assert [type(m).__name__ for m in messages] == [
        "HumanMessage", "AIMessage", "HumanMessage", "AIMessage", "ToolMessage", "AIMessage"
    ]
    assert [m.content for m in messages[:3]] == ["hello", "first reply", "run it"]
    assert messages[3].tool_calls[0]["args"] == {"command": "touch marker.txt"}
    assert messages[4].status == "error" and "User rejected" in messages[4].content
    assert messages[5].content == (
        "[This turn failed with an error before I replied: RuntimeError: model exploded.]"
    )
    assert_valid_history(messages)
    assert not (workspace / "marker.txt").exists()


@pytest.mark.asyncio
async def test_a_second_pause_in_one_run_carries_the_same_anchor(monkeypatch, workspace):
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(
            execute("touch one.txt", "c1"), execute("touch two.txt", "c2"), AIMessage(content="both")
        ),
        every=0,
    )
    await bot.send_message("go")
    first = bot.pending_interrupt
    assert await bot.resume_approval([{"type": "approve"}], anchor=first["anchor"]) == ""
    second = bot.pending_interrupt
    assert second["actions"][0]["args"] == {"command": "touch two.txt"}
    assert second["anchor"] == first["anchor"]
    assert await bot.resume_approval([{"type": "approve"}], anchor=second["anchor"]) == "both"
    assert (workspace / "one.txt").exists() and (workspace / "two.txt").exists()


@pytest.mark.asyncio
async def test_concurrent_abandon_writes_one_result_with_a_deterministic_id(monkeypatch, workspace):
    bot, _, _, _ = await build_gated(
        monkeypatch, model=shell_model(execute("touch marker.txt")), every=0
    )
    await bot.send_message("run it")
    provider = bot.provider

    results = await asyncio.gather(
        provider.abandon_pending("chat-1", "expired"),
        provider.abandon_pending("chat-1", "user sent a new message"),
        provider.abandon_pending("chat-1", "expired"),
    )

    assert sorted(results) == [False, False, True]  # re-read under the lock: closed once
    tools = [m for m in await provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)]
    assert len(tools) == 1 and tools[0].id == "closed-tool-c1"
    # a duplicate write of the same result replaces it instead of adding a second one
    await provider.agent.aupdate_state(
        provider._thread_config("chat-1"),
        {"messages": [ToolMessage(content="again", tool_call_id="c1", id="closed-tool-c1")]},
        as_node="tools",
    )
    tools = [m for m in await provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)]
    assert len(tools) == 1


@pytest.mark.asyncio
async def test_a_caller_without_an_approver_gets_its_commands_rejected(monkeypatch, workspace):
    # Not interactive (agent task, scheduled run, terminal CLI): no pause, the agent
    # sees the rejection, reports it, and the thread is left valid.
    bot, model, _, _ = await build(
        monkeypatch,
        model=shell_model(execute("touch marker.txt"), AIMessage(content="I could not run it")),
        every=0,
    )
    assert await bot.send_message("run it") == "I could not run it"
    assert bot.pending_interrupt is None
    assert not (workspace / "marker.txt").exists()
    messages = await bot.provider.get_thread_messages("chat-1")
    tools = [m for m in messages if isinstance(m, ToolMessage)]
    assert len(tools) == 1 and "No approver available" in tools[0].content
    assert_valid_history(messages)
    assert await bot.provider.get_pending_actions("chat-1") == []


@pytest.mark.asyncio
async def test_a_runaway_chain_of_commands_without_an_approver_is_closed(monkeypatch, workspace):
    from sparky import agent_runtime

    monkeypatch.setattr(agent_runtime, "MAX_AUTO_REJECTS", 2)
    bot, _, _, _ = await build(
        monkeypatch,
        model=shell_model(*[execute("touch x.txt", f"c{i}") for i in range(6)]),
        every=0,
    )
    with pytest.raises(RuntimeError, match="too many rejected"):
        await bot.send_message("loop")
    assert await bot.provider.get_pending_actions("chat-1") == []
    assert_valid_history(await bot.provider.get_thread_messages("chat-1"))


@pytest.mark.asyncio
async def test_an_unattended_run_never_gets_execute_even_with_the_shell_backend(monkeypatch, workspace):
    from unittest.mock import patch

    from sparky.agent_runtime import effective_backend_mode
    from sparky.providers import LangChainProvider, ProviderConfig
    from langgraph.checkpoint.memory import InMemorySaver

    assert effective_backend_mode("shell", True) == "filesystem"
    assert effective_backend_mode("shell", False) == "shell"
    assert effective_backend_mode(None, True) == "filesystem"  # env says shell
    model = shell_model(execute("touch marker.txt"), AIMessage(content="no shell here"))
    provider = LangChainProvider(
        ProviderConfig(model_name="gemini-test", api_key="k", backend_mode="shell", unattended=True)
    )
    with patch("sparky.providers.langchain_provider.create_chat_model", return_value=model):
        provider.initialize_model(None, checkpointer=InMemorySaver())
    response = await provider.send_message("run it", thread_id="t-unattended")
    assert response.interrupt is None
    assert not (workspace / "marker.txt").exists()  # no execute tool: the call failed
    tools = [m for m in await provider.get_thread_messages("t-unattended") if isinstance(m, ToolMessage)]
    assert tools and tools[0].status == "error"


@pytest.mark.asyncio
async def test_file_tools_cannot_write_safety_code_or_build_definitions(monkeypatch, workspace):
    (workspace / "agent/src/sparky").mkdir(parents=True)
    protected = [
        "/agent/src/sparky/agent_runtime.py",
        "/agent/src/servers/chat/turns.py",
        "/agent/src/servers/chat/mcp/tools_turns.py",
        "/Dockerfile",
        "/agent/Dockerfile.worker",
        "/docker-compose.yml",
        "/docker-compose.override.yml",
        "/.github/workflows/ci.yml",
        "/agent/pyproject.toml",
        "/web_ui/package.json",
        "/web_ui/package-lock.json",
    ]
    script = [
        call("write_file", {"file_path": path, "content": "x"}, f"w{i}")
        for i, path in enumerate(protected)
    ]
    script.append(call("write_file", {"file_path": "/notes/todo.txt", "content": "ok"}, "ok1"))
    script.append(AIMessage(content="done"))
    bot, _, _, _ = await build_gated(monkeypatch, model=shell_model(*script), every=0)
    assert await bot.send_message("write them") == "done"

    tools = {m.tool_call_id: m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)}
    for i, path in enumerate(protected):
        assert "permission denied" in tools[f"w{i}"].content.lower(), (path, tools[f"w{i}"].content)
        assert not (workspace / path.lstrip("/")).exists(), path
    assert (workspace / "notes/todo.txt").read_text() == "ok"  # a normal write still works


@pytest.mark.asyncio
async def test_abandon_without_a_paused_turn_is_a_noop(monkeypatch):
    bot, _, _, _ = await build_gated(monkeypatch, every=0)
    assert await bot.send_message("hi") == "echo:hi"
    assert await bot.abandon_approval("x") is False


# -- real Postgres checkpointer ------------------------------------------------------

TEST_DB_URL = os.getenv("SPARKY_TEST_DB_URL", "")
_db_name = urlparse(TEST_DB_URL).path.lstrip("/")
needs_pg = pytest.mark.skipif(
    not TEST_DB_URL or "test" not in _db_name,
    reason="needs SPARKY_TEST_DB_URL pointing at a database whose name contains 'test'",
)


@needs_pg
@pytest.mark.integration
@pytest.mark.asyncio
async def test_approve_reject_and_abandon_on_the_postgres_checkpointer(monkeypatch, workspace):
    from unittest.mock import patch

    from langgraph.types import Command  # noqa: F401  (resume goes through the provider)

    from sparky.checkpointing import close_checkpointer, ensure_checkpointer_ready
    from sparky.providers import LangChainProvider, ProviderConfig

    monkeypatch.setenv("SPARKY_DB_URL", TEST_DB_URL)
    saver = await ensure_checkpointer_ready()

    def provider_for(model):
        p = LangChainProvider(ProviderConfig(model_name="gemini-test", api_key="k"))
        with patch("sparky.providers.langchain_provider.create_chat_model", return_value=model):
            p.initialize_model(None, checkpointer=saver)
        return p

    try:
        # interrupt -> approve (survives a brand new provider: "restart")
        t1 = f"hitl-{uuid.uuid4()}"
        first = provider_for(shell_model(execute("touch pg_ok.txt")))
        paused = await first.send_message("go", thread_id=t1)
        assert paused.interrupt["actions"][0]["args"] == {"command": "touch pg_ok.txt"}
        assert not (workspace / "pg_ok.txt").exists()
        second = provider_for(shell_model(AIMessage(content="finished")))
        assert await second.get_pending_actions(t1) == paused.interrupt["actions"]
        done = await second.resume_message([{"type": "approve"}], thread_id=t1)
        assert done.content == "finished" and (workspace / "pg_ok.txt").exists()

        # interrupt -> reject
        t2 = f"hitl-{uuid.uuid4()}"
        p = provider_for(shell_model(execute("touch pg_no.txt"), AIMessage(content="skipped")))
        await p.send_message("go", thread_id=t2)
        done = await p.resume_message([{"type": "reject", "message": "no"}], thread_id=t2)
        assert done.content == "skipped" and not (workspace / "pg_no.txt").exists()
        assert_valid_history(await p.get_thread_messages(t2))

        # interrupt -> abandoned -> the next message works
        t3 = f"hitl-{uuid.uuid4()}"
        model3 = shell_model(execute("touch pg_x.txt"), AIMessage(content="next ok"))
        p = provider_for(model3)
        await p.send_message("go", thread_id=t3)
        assert await p.abandon_pending(t3, "user sent a new message")
        assert (await p.send_message("hello", thread_id=t3)).content == "next ok"
        assert_valid_history(model3.calls[-1])
        assert_valid_history(await p.get_thread_messages(t3))
    finally:
        await close_checkpointer()
