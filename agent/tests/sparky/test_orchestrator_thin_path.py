"""AgentOrchestrator: thin chat path (checkpointed provider, background writes)."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any, List
from unittest.mock import ANY, AsyncMock, MagicMock

import fakeredis
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from events import BotEvents
from sparky.agent_orchestrator import AgentOrchestrator
from sparky.providers import ProviderConfig
from sparky.providers.langchain_provider import TurnResponse


def make_provider(reply: str = "answer", **response_kwargs: Any) -> MagicMock:
    provider = MagicMock()
    provider.config = ProviderConfig(model_name="gemini-test", api_key="k")
    provider.initialize_model.return_value = (MagicMock(), {})
    provider.start_chat = AsyncMock(return_value=None)
    provider.get_thread_messages = AsyncMock(return_value=[SimpleNamespace(id="m")])
    provider.get_checkpoint_id = AsyncMock(return_value="ckpt-1")
    response_kwargs.setdefault("checkpoint_id", "ckpt-1")
    response_kwargs.setdefault("checkpoint_id_before", "ckpt-0")
    provider.send_message = AsyncMock(
        return_value=TurnResponse(reply, **response_kwargs)
    )
    provider.extract_text.side_effect = lambda r: r.content
    return provider


def make_services() -> dict:
    message_service = MagicMock()
    message_service.save_message = AsyncMock(return_value="message:1")
    message_service.get_history_for_seed = AsyncMock(return_value=[])
    chat_service = MagicMock()
    chat_service.get_or_create_chat = AsyncMock(return_value=object())
    chat_service.link_chat = AsyncMock(return_value=True)
    chat_service.link_message = AsyncMock(return_value=True)
    user_service = MagicMock()
    user_service.get_user = AsyncMock(return_value=object())
    token_service = MagicMock()
    token_service.emit_usage = AsyncMock()
    token_service.extract_actual_usage.return_value = {"total_tokens": 7}
    return {
        "message_service": message_service,
        "chat_service": chat_service,
        "user_service": user_service,
        "token_service": token_service,
        "file_service": MagicMock(),
    }


@pytest.fixture
def enqueue(monkeypatch):
    mock = AsyncMock(return_value=True)
    monkeypatch.setattr("commands.enqueue.enqueue_graph_compile", mock)
    return mock


async def build(
    monkeypatch,
    provider=None,
    services=None,
    user_id="alice",
    postgres=True,
    every=None,
    redis_client=None,
):
    if postgres:
        monkeypatch.setenv("SPARKY_DB_URL", "postgresql://u:p@localhost:1/none")
    else:
        monkeypatch.setenv("SPARKY_DB_URL", "sqlite:///x.db")
    if every is None:
        monkeypatch.delenv("SPARKY_COMPILE_EVERY_TURNS", raising=False)
    else:
        monkeypatch.setenv("SPARKY_COMPILE_EVERY_TURNS", str(every))
    provider = provider or make_provider()
    services = services or make_services()
    assembler = MagicMock()
    assembler.assemble = AsyncMock(return_value="CONTEXT-BLOCK")
    bot = AgentOrchestrator(
        provider=provider,
        context_assembler=assembler,
        checkpointer=InMemorySaver(),
        redis_client=(
            redis_client if redis_client is not None else fakeredis.FakeRedis()
        ),
        **services,
    )
    await bot.start_chat(user_id=user_id, chat_id="chat-1")
    return bot, provider, services, assembler


async def settle(bot):
    await asyncio.gather(*list(bot._background_tasks))


@pytest.mark.asyncio
async def test_send_message_uses_thread_and_context_not_pre_search(
    monkeypatch, enqueue
):
    bot, provider, services, assembler = await build(monkeypatch)
    assert not hasattr(bot, "knowledge")

    text = await bot.send_message("hello there", extra_system_context="EXTRA")
    await settle(bot)

    assert text == "answer"
    assembler.assemble.assert_awaited_once_with(
        "alice", "hello there", extra_system_context="EXTRA", thread_id="chat-1",
        runtime=ANY,
    )
    kwargs = provider.send_message.await_args.kwargs
    assert provider.send_message.await_args.args == ("hello there",)
    assert kwargs["thread_id"] == "chat-1"
    assert kwargs["system_context"] == "CONTEXT-BLOCK"
    assert "seed_messages" not in kwargs
    assert not any("pre_search" in name for name in dir(bot))


@pytest.mark.asyncio
async def test_start_chat_writes_no_identity_messages(monkeypatch):
    bot, provider, services, _ = await build(monkeypatch)
    services["message_service"].save_message.assert_not_awaited()
    provider.initialize_model.assert_called()
    assert (
        provider.initialize_model.call_args.kwargs["checkpointer"] is bot._checkpointer
    )
    assert bot.chat_ready


@pytest.mark.asyncio
async def test_token_usage_is_emitted_from_response(monkeypatch, enqueue):
    bot, provider, services, _ = await build(monkeypatch)
    await bot.send_message("hi")
    await settle(bot)
    services["token_service"].emit_usage.assert_awaited_once_with({"total_tokens": 7})


@pytest.mark.asyncio
async def test_messages_saved_in_order_and_tool_rows_drained_before_return(
    monkeypatch, enqueue
):
    provider = make_provider()
    saved: List[tuple] = []

    async def slow_save(**kw):
        await asyncio.sleep(
            0.2 if kw["message_type"] in ("tool_use", "tool_result") else 0
        )
        saved.append((kw["message_type"], kw["role"]))
        return f"message:{len(saved)}"

    services = make_services()
    services["message_service"].save_message = AsyncMock(side_effect=slow_save)
    bot, provider, services, _ = await build(
        monkeypatch, provider=provider, services=services
    )

    notifier_seen_at: List[float] = []

    async def notifier(tool_name, args):
        notifier_seen_at.append(time.monotonic())

    bot.events.subscribe(BotEvents.TOOL_USE, notifier)

    async def fake_turn(*args, **kwargs):
        t0 = time.monotonic()
        await bot.events.async_dispatch(BotEvents.TOOL_USE, "web_search", {"q": "x"})
        dispatch_time = time.monotonic() - t0
        assert dispatch_time < 0.1  # the slow save did not block the dispatch
        await bot.events.async_dispatch(
            BotEvents.TOOL_RESULT, "web_search", "ok", "success"
        )
        return TurnResponse("final")

    provider.send_message.side_effect = fake_turn
    text = await bot.send_message("go")

    assert text == "final"
    assert notifier_seen_at
    # Tool rows are written (and in order) before the answer row and before returning.
    assert saved == [
        ("message", "user"),
        ("tool_use", "model"),
        ("tool_result", "model"),
        ("message", "model"),
    ]
    assert services["chat_service"].link_message.await_count == 4


@pytest.mark.asyncio
async def test_failing_background_save_does_not_break_the_turn(monkeypatch, enqueue):
    services = make_services()
    calls = {"n": 0}

    async def flaky(**kw):
        calls["n"] += 1
        if kw["message_type"] == "tool_use":
            raise RuntimeError("db hiccup")
        return "message:x"

    services["message_service"].save_message = AsyncMock(side_effect=flaky)
    bot, provider, _, _ = await build(monkeypatch, services=services)

    async def fake_turn(*a, **k):
        await bot.events.async_dispatch(BotEvents.TOOL_USE, "t", {})
        await bot.events.async_dispatch(BotEvents.TOOL_RESULT, "t", "r", "success")
        return TurnResponse("fine")

    provider.send_message.side_effect = fake_turn
    assert await bot.send_message("go") == "fine"
    assert calls["n"] == 4  # the writer kept going after the failure


@pytest.mark.asyncio
async def test_message_service_saves_without_embedding():
    from services.message_service import MessageService

    repo = MagicMock()
    repo.add_node = AsyncMock()
    service = MessageService(repo)
    await service.save_message(content="hi", role="user")
    assert repo.add_node.await_args.kwargs["embed"] is False


@pytest.mark.asyncio
async def test_link_message_does_not_re_embed():
    from services.chat_service import ChatService

    repo = MagicMock()
    repo.get_node = AsyncMock(
        side_effect=[
            SimpleNamespace(id="chat:c"),
            SimpleNamespace(id="message:m", node_type="ChatMessage", properties={}),
        ]
    )
    repo.get_edges = AsyncMock(return_value=[])
    repo.add_edge = AsyncMock()
    repo.update_node = AsyncMock()
    assert await ChatService(repo).link_message("c", "message:m")
    assert repo.update_node.await_args.kwargs["embed"] is False


# -- compile triggers ----------------------------------------------------------


@pytest.mark.asyncio
async def test_research_turn_enqueues_once_with_research_mode(monkeypatch, enqueue):
    bot, provider, _, assembler = await build(monkeypatch, every=0)

    await bot.send_message("/Research what is pgvector?")
    await settle(bot)

    enqueue.assert_awaited_once_with("chat-1", "ckpt-1", "research", "alice")
    sent = provider.send_message.await_args.args[0]
    assert "what is pgvector?" in sent
    assert "researcher" in sent and "source URL" in sent
    assert not sent.startswith("/research")
    assembler.assemble.assert_awaited_once_with(
        "alice", "what is pgvector?", extra_system_context=None, thread_id="chat-1",
        runtime=ANY,
    )


@pytest.mark.asyncio
async def test_research_is_not_treated_as_mcp_prompt_command(monkeypatch, enqueue):
    from sparky.middleware import CommandPromptMiddleware

    provider = make_provider()
    services = make_services()
    bot, provider, _, _ = await build(monkeypatch, provider=provider, services=services)
    bot.langchain_toolchain = MagicMock()
    bot.langchain_toolchain.get_prompt = AsyncMock(
        side_effect=AssertionError("prompt lookup")
    )
    bot.langchain_toolchain.list_prompts = AsyncMock(return_value=[])
    bot.middleware_registry.register_many([CommandPromptMiddleware()])

    await bot.send_message("/research tell me things")
    await settle(bot)

    bot.langchain_toolchain.get_prompt.assert_not_awaited()
    assert "tell me things" in provider.send_message.await_args.args[0]


@pytest.mark.asyncio
async def test_saved_message_keeps_the_research_prefix(monkeypatch, enqueue):
    bot, provider, services, _ = await build(monkeypatch, every=0)
    await bot.send_message("/research why?")
    first = services["message_service"].save_message.await_args_list[0].kwargs
    assert first["content"] == "/research why?" and first["role"] == "user"


@pytest.mark.asyncio
async def test_compaction_enqueues_chat_compile(monkeypatch, enqueue):
    provider = make_provider(compacted=True)
    bot, provider, _, _ = await build(monkeypatch, provider=provider, every=0)
    await bot.send_message("hi")
    await settle(bot)
    # Compaction compiles the thread as it was BEFORE the turn (the dropped
    # messages are only there), using the id the provider captured.
    enqueue.assert_awaited_once_with("chat-1", "ckpt-0", "chat", "alice")
    provider.get_checkpoint_id.assert_not_awaited()


@pytest.mark.asyncio
async def test_compacted_research_turn_compiles_the_research_checkpoint(
    monkeypatch, enqueue
):
    provider = make_provider(compacted=True)
    bot, provider, _, _ = await build(monkeypatch, provider=provider, every=0)
    await bot.send_message("/research q")
    await settle(bot)
    enqueue.assert_awaited_once_with("chat-1", "ckpt-1", "research", "alice")


@pytest.mark.asyncio
async def test_every_n_turns_enqueues_once_and_resets(monkeypatch, enqueue):
    redis_client = fakeredis.FakeRedis()
    bot, _, _, _ = await build(monkeypatch, every=3, redis_client=redis_client)

    for i in range(2):
        await bot.send_message(f"m{i}")
        await settle(bot)
    enqueue.assert_not_awaited()
    assert redis_client.get("sparky:compile:turns:chat-1") == b"2"

    await bot.send_message("m2")
    await settle(bot)
    enqueue.assert_awaited_once_with("chat-1", "ckpt-1", "chat", "alice")
    assert redis_client.get("sparky:compile:turns:chat-1") is None  # reset on enqueue

    await bot.send_message("m3")
    await settle(bot)
    assert enqueue.await_count == 1


@pytest.mark.asyncio
async def test_every_zero_disables_the_counter(monkeypatch, enqueue):
    redis_client = fakeredis.FakeRedis()
    bot, _, _, _ = await build(monkeypatch, every=0, redis_client=redis_client)
    for i in range(12):
        await bot.send_message(f"m{i}")
        await settle(bot)
    enqueue.assert_not_awaited()
    assert redis_client.get("sparky:compile:turns:chat-1") is None


@pytest.mark.asyncio
async def test_default_threshold_is_three_turns(monkeypatch, enqueue):
    bot, _, _, _ = await build(monkeypatch)
    for i in range(2):
        await bot.send_message(f"m{i}")
        await settle(bot)
    enqueue.assert_not_awaited()
    await bot.send_message("m2")
    await settle(bot)
    assert enqueue.await_count == 1


@pytest.mark.asyncio
async def test_non_due_turn_leaves_an_idle_marker_and_a_due_turn_clears_it(
    monkeypatch, enqueue
):
    import json as _json

    redis_client = fakeredis.FakeRedis()
    bot, _, _, _ = await build(monkeypatch, every=2, redis_client=redis_client)

    await bot.send_message("first")
    await settle(bot)
    enqueue.assert_not_awaited()
    assert redis_client.zscore("sparky:compile:idle", "chat-1") is not None
    meta = _json.loads(redis_client.hget("sparky:compile:idle:meta", "chat-1"))
    assert meta == {"user_id": "alice", "checkpoint_id": "ckpt-1", "mode": "chat"}

    await bot.send_message("second")  # due: enqueued, marker cleared
    await settle(bot)
    enqueue.assert_awaited_once()
    assert redis_client.zscore("sparky:compile:idle", "chat-1") is None
    assert redis_client.hget("sparky:compile:idle:meta", "chat-1") is None


@pytest.mark.asyncio
async def test_failed_enqueue_keeps_the_idle_marker_for_retry(monkeypatch, enqueue):
    enqueue.return_value = False
    redis_client = fakeredis.FakeRedis()
    bot, _, _, _ = await build(monkeypatch, every=1, redis_client=redis_client)
    await bot.send_message("hi")
    await settle(bot)
    assert redis_client.zscore("sparky:compile:idle", "chat-1") is not None


@pytest.mark.asyncio
async def test_idle_marker_disabled_and_skipped_for_autonomous_users(
    monkeypatch, enqueue
):
    redis_client = fakeredis.FakeRedis()
    monkeypatch.setenv("SPARKY_COMPILE_IDLE_SECONDS", "0")
    bot, _, _, _ = await build(monkeypatch, every=5, redis_client=redis_client)
    await bot.send_message("hi")
    await settle(bot)
    assert redis_client.zscore("sparky:compile:idle", "chat-1") is None

    monkeypatch.delenv("SPARKY_COMPILE_IDLE_SECONDS")
    bot2, _, _, _ = await build(
        monkeypatch, user_id="agent", every=5, redis_client=redis_client
    )
    await bot2.send_message("task")
    await settle(bot2)
    assert redis_client.zscore("sparky:compile:idle", "chat-1") is None


@pytest.mark.asyncio
async def test_counter_falls_back_to_memory_without_redis(monkeypatch, enqueue):
    class BrokenRedis:
        def incr(self, key):
            raise ConnectionError("down")

        def delete(self, key):
            raise ConnectionError("down")

    bot, _, _, _ = await build(monkeypatch, every=2, redis_client=BrokenRedis())
    await bot.send_message("a")
    await settle(bot)
    enqueue.assert_not_awaited()
    await bot.send_message("b")
    await settle(bot)
    enqueue.assert_awaited_once()


@pytest.mark.asyncio
async def test_synthetic_agent_user_is_not_passed_to_the_compiler(monkeypatch, enqueue):
    bot, _, _, assembler = await build(monkeypatch, user_id="agent", every=1)
    await bot.send_message("do the task")
    await settle(bot)
    enqueue.assert_awaited_once_with("chat-1", "ckpt-1", "chat", None)
    assembler.assemble.assert_awaited_once_with(
        None, "do the task", extra_system_context=None, thread_id="chat-1",
        runtime=ANY,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["raises", "returns_false"])
async def test_enqueue_failure_does_not_fail_the_turn(monkeypatch, enqueue, failure):
    if failure == "raises":
        enqueue.side_effect = RuntimeError("redis down")
    else:
        enqueue.return_value = False
    bot, _, _, _ = await build(monkeypatch, every=1)
    assert await bot.send_message("hi") == "answer"
    await settle(bot)
    enqueue.assert_awaited_once()


@pytest.mark.asyncio
async def test_no_compile_without_postgres(monkeypatch, enqueue):
    bot, _, _, _ = await build(monkeypatch, postgres=False, every=1)
    await bot.send_message("/research x")
    assert not bot._background_tasks
    enqueue.assert_not_awaited()


@pytest.mark.asyncio
async def test_compile_is_not_awaited_on_the_response_path(monkeypatch, enqueue):
    gate = asyncio.Event()

    async def slow(*a, **k):
        await gate.wait()
        return True

    enqueue.side_effect = slow
    bot, _, _, _ = await build(monkeypatch, every=1)
    assert await asyncio.wait_for(bot.send_message("hi"), 1) == "answer"
    assert bot._background_tasks  # still running, reference held
    gate.set()
    await settle(bot)
    assert not bot._background_tasks


# -- legacy history seeding ------------------------------------------------------


@pytest.mark.asyncio
async def test_legacy_history_is_seeded_on_first_turn_only(monkeypatch, enqueue):
    provider = make_provider()
    provider.get_thread_messages = AsyncMock(return_value=[])  # no checkpoint yet
    services = make_services()
    services["message_service"].get_history_for_seed = AsyncMock(
        return_value=[
            {"role": "user", "content": "earlier question"},
            {"role": "model", "content": "earlier answer"},
        ]
    )
    bot, provider, _, _ = await build(
        monkeypatch, provider=provider, services=services, every=0
    )

    await bot.send_message("first now")
    await bot.send_message("second now")

    first, second = provider.send_message.await_args_list
    seed = first.kwargs["seed_messages"]
    assert [(type(m).__name__, m.content) for m in seed] == [
        ("HumanMessage", "earlier question"),
        ("AIMessage", "earlier answer"),
    ]
    assert "seed_messages" not in second.kwargs
    services["message_service"].get_history_for_seed.assert_awaited_once_with(
        "chat-1", limit=50
    )


@pytest.mark.asyncio
async def test_existing_checkpoint_is_never_reseeded(monkeypatch, enqueue):
    bot, provider, services, _ = await build(
        monkeypatch, every=0
    )  # thread has messages
    await bot.send_message("hi")
    assert "seed_messages" not in provider.send_message.await_args.kwargs
    services["message_service"].get_history_for_seed.assert_not_awaited()


@pytest.mark.asyncio
async def test_history_for_seed_filters_internal_rows_and_caps_at_limit():
    from services.message_service import MessageService

    def row(i, role="user", internal=False, message_type="message", content=None):
        return SimpleNamespace(
            content=content if content is not None else f"c{i}",
            properties={
                "role": role,
                "internal": internal,
                "message_type": message_type,
            },
        )

    nodes = [
        row(0, internal=True, message_type="internal", content="identity"),
        row(1, "model", internal=True, message_type="internal", content="ack"),
        row(2, message_type="summary", content="old summary"),
        row(3, "model", message_type="tool_use", content="Using tool"),
        row(4, message_type="thought", content="thinking"),
    ] + [row(100 + i, "user" if i % 2 == 0 else "model") for i in range(60)]
    repo = MagicMock()
    repo.get_chat_messages = AsyncMock(return_value=nodes)

    history = await MessageService(repo).get_history_for_seed("chat-1", limit=50)

    assert len(history) == 50
    assert history[0]["content"] == "c110" and history[-1]["content"] == "c159"
    assert all(h["content"] not in ("identity", "ack", "old summary") for h in history)
    assert {h["role"] for h in history} == {"user", "model"}


@pytest.mark.asyncio
async def test_token_service_is_moved_onto_the_orchestrator_bus(monkeypatch):
    from services.token_usage import TokenUsageService
    from utils.events import Events

    provider = make_provider()
    stale = Events()
    token_service = TokenUsageService(events=stale, provider=provider)
    services = make_services()
    services["token_service"] = token_service
    bot, *_ = await build(monkeypatch, provider=provider, services=services)

    assert token_service.events is bot.events


@pytest.mark.asyncio
async def test_memory_tool_context_is_the_users_typed_text_for_the_turn(
    monkeypatch, enqueue
):
    from knowledge_graph.recall import (
        CURRENT_THREAD_ID,
        CURRENT_USER_ID,
        CURRENT_USER_TEXT,
    )

    seen = {}
    provider = make_provider()

    async def send(message, **kwargs):
        seen["user"] = CURRENT_USER_ID.get()
        seen["text"] = CURRENT_USER_TEXT.get()
        seen["thread"] = CURRENT_THREAD_ID.get()
        return TurnResponse("answer")

    provider.send_message = AsyncMock(side_effect=send)
    bot, provider, _, _ = await build(monkeypatch, provider=provider)
    await bot.send_message("remember that my dog is Biscuit")
    await settle(bot)
    assert seen == {
        "user": "alice",
        "text": "remember that my dog is Biscuit",
        "thread": "chat-1",
    }
    # nothing leaks past the turn
    assert CURRENT_USER_ID.get() is None and CURRENT_USER_TEXT.get() is None


@pytest.mark.asyncio
async def test_an_autonomous_run_knows_its_owner_for_plans_only(monkeypatch, enqueue):
    """A scheduled run has no memory user (nothing is read or learned for it) but its plan progress
    must reach its owner's plan: ``CURRENT_PLAN_USER`` carries the owner for the turn, and only that."""
    from knowledge_graph.plans import CURRENT_PLAN_USER
    from knowledge_graph.recall import CURRENT_USER_ID

    seen = {}
    provider = make_provider()

    async def send(message, **kwargs):
        seen["memory_user"], seen["plan_user"] = CURRENT_USER_ID.get(), CURRENT_PLAN_USER.get()
        return TurnResponse("answer")

    provider.send_message = AsyncMock(side_effect=send)
    bot, provider, _, _ = await build(monkeypatch, provider=provider)
    bot._autonomous = True
    await bot.send_message("/execute_plan x")
    await settle(bot)
    assert seen == {"memory_user": None, "plan_user": "alice"}
    assert CURRENT_PLAN_USER.get() is None  # nothing leaks past the turn
