"""A turn belongs to the (user, chat), not to a socket: it survives its socket, can be
stopped from any socket, is superseded by a new message, and a socket that opens the chat
meanwhile is told it is running."""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from models import StatusPayload, WSMessage
from servers.chat import chat_server, turns
from servers.chat.chat_server import ConnectionManager, app
from servers.chat.turns import RunStore, TurnRunner
from sparky.turn_notes import CURRENT_TURN, TurnControl, shielded_cleanup

USER, CHAT = "u1", "chat1"


class Sock:
    def __init__(self):
        self.frames: list[dict] = []

    def of(self, kind):
        return [f for f in self.frames if f["type"] == kind]

    def types(self):
        return [f["type"] for f in self.frames]


class FakeBot:
    """Replies after ``delay``; records what happened to each turn like the provider would."""

    def __init__(self, delay=0.0, fail=None):
        self.delay = delay
        self.fail = fail
        self.pending_interrupt = None
        self.thread: list[tuple[str, str]] = []  # (kind, text): the checkpoint, simplified
        self.stored_replies: list[str] = []  # what the chat history would hold
        self.active = 0
        self.max_active = 0
        self.cancel_reasons: list = []

    async def send_message(self, text, file_id=None, source=None):
        self.thread.append(("human", text))
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(self.delay)
            if self.fail:
                raise self.fail
            self.thread.append(("ai", f"reply to {text}"))
            self.stored_replies.append(f"reply to {text}")
            return f"reply to {text}"
        except asyncio.CancelledError:
            control = CURRENT_TURN.get()
            self.cancel_reasons.append(control.reason if control else None)
            raise
        finally:
            self.active -= 1

    async def resume_approval(self, *a, **k):  # pragma: no cover - not used here
        return ""

    async def abandon_approval(self, message):
        self.pending_interrupt = None
        return True


class FakeManager:
    """Connection-manager stand-in with real routing: sockets bound to chats."""

    def __init__(self, bot):
        self.bot = bot
        self.turns, self.turn_info, self.run_tasks = {}, {}, {}
        self.last_activity = {}
        self.bot_sessions = {USER: {CHAT: bot}}
        self.langchain_toolchains = {USER: object()}
        self.sockets: dict[Sock, str | None] = {}

    def connect(self, chat=CHAT):
        sock = Sock()
        self.sockets[sock] = chat
        return sock

    def bind(self, sock, chat):
        self.sockets[sock] = chat

    def disconnect(self, sock):
        self.sockets.pop(sock, None)

    def sockets_for_chat(self, user_id, chat_id):
        return [s for s, c in self.sockets.items() if c == chat_id and user_id == USER]

    async def send_to_sockets(self, user_id, sockets, text):
        for s in list(sockets):
            s.frames.append(json.loads(text))
        return len(sockets)

    async def send_to_chat(self, user_id, chat_id, text):
        return await self.send_to_sockets(user_id, self.sockets_for_chat(user_id, chat_id), text)

    def _chat_init_lock(self, user_id, chat_id):
        return asyncio.Lock()

    async def _create_bot_for_chat_unlocked(self, user_id, chat_id, must_exist=False):
        return self.bot


def make(bot=None):
    bot = bot or FakeBot()
    manager = FakeManager(bot)
    runner = TurnRunner(manager, RunStore(use_redis=False))
    runner._maybe_autoname = AsyncMock()
    return runner, manager, bot


@pytest.fixture(autouse=True)
def _no_events(monkeypatch):
    monkeypatch.setattr(turns, "emit_resource_event", AsyncMock())


async def start(runner, text, origin=None, **kw):
    return await runner.start_turn(USER, CHAT, text, None, None, origin=origin, supersede=True, **kw)


async def ended(handle, runner=None):
    """Wait for a cancelled turn to finish its clean-up (``cancel_turn`` returns at once)."""
    await asyncio.wait({handle.task}, timeout=5)
    for _ in range(100):
        if not runner or not runner._background:
            break
        await asyncio.sleep(0.01)


async def running(runner, bot=None):
    """Wait until the turn is registered (and, with ``bot``, until the model call began)."""
    for _ in range(300):
        if runner.is_running(USER, CHAT) and (bot is None or bot.active):
            return
        await asyncio.sleep(0.01)
    raise AssertionError("turn never started")


# -- the socket that started a turn is not the turn's owner -------------------------


async def test_closing_the_originating_socket_does_not_cancel_the_turn():
    runner, manager, bot = make(FakeBot(delay=0.2))
    a, b = manager.connect(), manager.connect()
    handle = await start(runner, "question", origin=a)
    await asyncio.sleep(0.05)
    manager.disconnect(a)  # the browser reconnected; the old socket closes

    result = await handle.task

    assert result.status == "done" and result.reply == "reply to question"
    assert [f["data"]["text"] for f in b.of("message")] == ["reply to question"]
    assert a.of("message") == []  # nobody delivers to a closed socket
    assert bot.stored_replies == ["reply to question"]
    record = await runner.get_record(handle.run_id)
    assert record["status"] == "done" and record["reply"] == "reply to question"


async def test_a_turn_with_no_socket_at_all_completes_and_is_stored():
    runner, manager, bot = make(FakeBot(delay=0.1))
    a = manager.connect()
    handle = await start(runner, "question", origin=a)
    manager.disconnect(a)  # nobody is connected any more

    result = await handle.task

    assert result.status == "done"
    assert bot.stored_replies == ["reply to question"]
    assert bot.thread == [("human", "question"), ("ai", "reply to question")]
    assert (await runner.get_record(handle.run_id))["reply"] == "reply to question"


async def test_a_socket_that_connects_later_gets_the_reply():
    runner, manager, bot = make(FakeBot(delay=0.15))
    a = manager.connect()
    handle = await start(runner, "question", origin=a)
    manager.disconnect(a)
    await asyncio.sleep(0.03)
    late = manager.connect()  # bound to the chat after the turn began

    await handle.task

    assert late.types().count("message") == 1


async def test_origin_socket_gets_no_user_message_echo_but_other_tabs_do():
    runner, manager, bot = make(FakeBot(delay=0.0))
    a, b = manager.connect(), manager.connect()
    handle = await start(runner, "hello", origin=a)
    await handle.task
    assert a.of("user_message") == []
    assert [f["data"]["text"] for f in b.of("user_message")] == ["hello"]
    assert a.types().count("message") == b.types().count("message") == 1


# -- reconnect ---------------------------------------------------------------------


async def test_reconnecting_socket_gets_the_running_status_then_the_reply_once():
    runner, manager, bot = make(FakeBot(delay=0.3))
    old = manager.connect()
    handle = await start(runner, "question", origin=old)
    await running(runner, bot)
    await asyncio.sleep(0.05)  # the question is on its way to the model

    new = manager.connect()  # connect -> ready -> switch_chat
    await runner.replay_state(USER, CHAT, lambda text: manager.send_to_sockets(USER, [new], text))
    manager.disconnect(old)
    await handle.task

    assert new.types() == ["status", "message"]
    status = new.of("status")[0]
    assert status["data"]["state"] == "running" and status["chat_id"] == CHAT
    assert new.of("message")[0]["data"]["text"] == "reply to question"


async def test_replay_state_says_idle_when_nothing_is_running():
    runner, manager, bot = make()
    sent: list[str] = []

    async def send(text):
        sent.append(text)

    await runner.replay_state(USER, CHAT, send)
    assert [(json.loads(t)["type"], json.loads(t)["data"]["state"]) for t in sent] == [("status", "idle")]


def test_running_status_wire_format():
    frame = json.loads(
        WSMessage(type="status", data=StatusPayload(message="m", state="running")).to_text()
    )
    assert frame["data"] == {"message": "m", "state": "running"}
    plain = json.loads(WSMessage(type="status", data=StatusPayload(message="m")).to_text())
    assert plain["data"] == {"message": "m"}  # unchanged for ordinary notices


# -- what cancels a turn ------------------------------------------------------------


async def test_stop_from_another_socket_cancels_the_turn_and_marks_it_cancelled():
    runner, manager, bot = make(FakeBot(delay=30))
    a, b = manager.connect(), manager.connect()
    handle = await start(runner, "slow", origin=a)
    await running(runner, bot)

    assert await runner.cancel_turn(USER, CHAT, "stopped") is True  # sent by tab B
    await ended(handle)  # the clean-up and the cancelled status follow in the background

    assert handle.task.cancelled() or handle.task.done()
    assert bot.cancel_reasons == ["stopped"]
    for sock in (a, b):  # every socket on the chat sees the turn end
        status = sock.of("status")[-1]["data"]
        assert status["state"] == "cancelled" and "stop" in status["message"]
        assert sock.of("message") == []  # no reply and the note is never broadcast
    assert (await runner.get_record(handle.run_id))["status"] == "cancelled"
    assert not runner.is_running(USER, CHAT)
    assert bot.stored_replies == []


async def test_stop_with_nothing_running_is_a_no_op():
    runner, manager, bot = make()
    assert await runner.cancel_turn(USER, CHAT, "stopped") is False


async def test_a_new_message_supersedes_without_a_cancelled_marker():
    runner, manager, bot = make(FakeBot(delay=30))
    a = manager.connect()
    first = await start(runner, "first", origin=a)
    await running(runner, bot)
    bot.delay = 0
    second = await start(runner, "second", origin=a)
    result = await second.task

    assert bot.cancel_reasons == ["superseded"]
    assert result.reply == "reply to second"
    assert first.task.cancelled() or first.task.done()
    assert [s["data"].get("state") for s in a.of("status")] == []  # typing is not cut short
    assert bot.thread[0] == ("human", "first") and ("human", "second") in bot.thread


async def test_concurrent_sends_to_one_chat_never_run_two_turns():
    runner, manager, bot = make(FakeBot(delay=0.1))
    a, b = manager.connect(), manager.connect()
    handles = await asyncio.gather(
        start(runner, "from a", origin=a), start(runner, "from b", origin=b)
    )
    outcomes = await asyncio.gather(*(h.task for h in handles), return_exceptions=True)

    assert bot.max_active == 1
    statuses = sorted(
        "cancelled" if isinstance(o, asyncio.CancelledError) else o.status for o in outcomes
    )
    assert statuses == ["cancelled", "done"]  # one superseded the other
    assert len(bot.stored_replies) == 1


async def test_a_turn_that_runs_too_long_is_cancelled_with_a_timeout_reason(monkeypatch):
    monkeypatch.setenv("SPARKY_TURN_TIMEOUT_SECONDS", "0.1")
    runner, manager, bot = make(FakeBot(delay=30))
    a = manager.connect()
    handle = await start(runner, "slow", origin=a)
    await asyncio.wait({handle.task}, timeout=5)

    assert bot.cancel_reasons == ["timeout"]
    assert "time limit" in a.of("status")[-1]["data"]["message"]
    assert not runner.is_running(USER, CHAT)


async def test_a_turn_inside_the_time_limit_is_untouched(monkeypatch):
    monkeypatch.setenv("SPARKY_TURN_TIMEOUT_SECONDS", "5")
    runner, manager, bot = make(FakeBot(delay=0.05))
    handle = await start(runner, "quick", origin=manager.connect())
    assert (await handle.task).status == "done"
    assert handle.task  # the timer was released with the turn
    assert runner.manager.turn_info == {}


async def test_shutdown_cancels_running_turns_with_a_shutdown_reason():
    runner, manager, bot = make(FakeBot(delay=30))
    a = manager.connect()
    handle = await start(runner, "slow", origin=a)
    await running(runner, bot)

    assert await runner.shutdown() == 1

    assert bot.cancel_reasons == ["shutdown"]
    assert "shutting down" in a.of("status")[-1]["data"]["message"]
    assert await runner.shutdown() == 0
    assert handle.task.done()


async def test_cancelled_before_the_agent_started_still_records_the_question():
    """A stop during chat naming (before the bot's own turn) must not lose the question."""
    runner, manager, bot = make(FakeBot(delay=0))
    recorded = []

    async def record(text, exc, **kw):
        recorded.append((text, type(exc).__name__))

    bot.record_unstarted_turn = record

    async def slow_naming(*a, **k):
        await asyncio.sleep(30)

    runner._maybe_autoname = slow_naming
    handle = await start(runner, "named too slowly", origin=manager.connect())
    await asyncio.sleep(0.2)
    await runner.cancel_turn(USER, CHAT, "stopped")
    await ended(handle)

    assert recorded == [("named too slowly", "CancelledError")]
    assert bot.thread == []  # the model never saw it; the orchestrator records it
    assert handle.task.done()


async def test_a_failing_turn_sends_an_error_frame_and_no_message():
    runner, manager, bot = make(FakeBot(fail=RuntimeError("model exploded")))
    a = manager.connect()
    handle = await start(runner, "q", origin=a)
    result = await handle.task
    assert result.status == "error"
    assert a.of("error") and a.of("message") == []


# -- clean-up ordering, early cancels, limits, deletion, replay races ---------------------


class WritingBot(FakeBot):
    """Like the provider: a cancelled turn writes its note in shielded, slow clean-up."""

    def __init__(self, write_seconds=0.3, wait_seconds=5, **kw):
        super().__init__(**kw)
        self.write_seconds = write_seconds
        self.wait_seconds = wait_seconds
        self.events: list[str] = []
        self.recorded: list = []

    async def send_message(self, text, file_id=None, source=None):
        self.events.append(f"start {text}")
        try:
            return await super().send_message(text, file_id, source)
        except asyncio.CancelledError:
            async def write():
                await asyncio.sleep(self.write_seconds)
                self.events.append(f"note {text}")

            await shielded_cleanup(write(), timeout=self.wait_seconds, what="test")
            raise

    async def record_unstarted_turn(self, text, exc, **kw):
        self.recorded.append((text, type(exc).__name__, CURRENT_TURN.get().reason))


async def test_a_second_cancel_cannot_cut_the_cleanup_short():
    done = []

    async def write():
        await asyncio.sleep(0.2)
        done.append("written")

    async def turn():
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            await shielded_cleanup(write(), timeout=5, what="test")
            raise

    task = asyncio.create_task(turn())
    await asyncio.sleep(0.05)
    task.cancel()
    await asyncio.sleep(0.05)
    task.cancel()  # the second cancel arrives while the note is being written
    await asyncio.wait({task}, timeout=5)

    assert done == ["written"] and task.cancelled()


async def test_a_superseding_turn_waits_for_the_old_turns_cleanup():
    runner, manager, bot = make(WritingBot(delay=30, write_seconds=0.3))
    a = manager.connect()
    await start(runner, "first", origin=a)
    await running(runner, bot)
    bot.delay = 0

    second = await start(runner, "second", origin=a)
    await second.task

    assert bot.events == ["start first", "note first", "start second"]


async def test_a_cleanup_that_never_ends_is_waited_for_a_bounded_time(monkeypatch, caplog):
    monkeypatch.setattr(turns, "CANCEL_SETTLE_SECONDS", 0.2)
    runner, manager, bot = make(WritingBot(delay=30, write_seconds=3, wait_seconds=0.05))
    a = manager.connect()
    await start(runner, "first", origin=a)
    await running(runner, bot)
    bot.delay = 0
    started = time.monotonic()
    with caplog.at_level("WARNING"):
        second = await start(runner, "second", origin=a)
    assert time.monotonic() - started < 2
    assert "clean-up is still running" in caplog.text
    await second.task


async def test_stop_returns_at_once_and_the_cancelled_status_follows_the_cleanup():
    runner, manager, bot = make(WritingBot(delay=30, write_seconds=0.5))
    a = manager.connect()
    handle = await start(runner, "slow", origin=a)
    await running(runner, bot)

    started = time.monotonic()
    assert await runner.cancel_turn(USER, CHAT, "stopped") is True
    assert time.monotonic() - started < 0.25  # the receive loop is not held up
    assert a.of("status") == []  # cleanup still running

    await ended(handle)
    assert bot.events[-1] == "note slow"
    assert a.of("status")[-1]["data"]["state"] == "cancelled"


async def test_the_first_cancel_reason_wins():
    control = TurnControl()
    control.cancel_for("stopped")
    control.cancel_for("timeout")
    control.cancel_for("superseded")
    assert control.reason == "stopped"


async def test_a_stop_is_not_relabelled_by_the_timeout_or_a_supersede(monkeypatch):
    monkeypatch.setenv("SPARKY_TURN_TIMEOUT_SECONDS", "0.3")
    runner, manager, bot = make(WritingBot(delay=30, write_seconds=0.6))
    a = manager.connect()
    handle = await start(runner, "slow", origin=a)
    await running(runner, bot)
    await runner.cancel_turn(USER, CHAT, "stopped")
    await asyncio.sleep(0.4)  # the time limit passes while the clean-up still runs
    runner.manager.turn_info  # noqa: B018 - still registered
    await ended(handle)

    assert bot.cancel_reasons == ["stopped"]
    assert "pressed stop" in a.of("status")[-1]["data"]["message"]


async def test_research_has_its_own_limit_and_mcp_runs_have_none(monkeypatch):
    monkeypatch.setenv("SPARKY_TURN_TIMEOUT_SECONDS", "0.1")
    monkeypatch.setenv("SPARKY_RESEARCH_TIMEOUT_SECONDS", "60")
    runner, manager, bot = make(FakeBot(delay=0.5))
    a = manager.connect()
    research = await start(runner, "/research how do tides work", origin=a)
    assert manager.turn_info[(USER, CHAT)].kind == "research"
    assert manager.turn_info[(USER, CHAT)].timer is not None
    assert (await research.task).status == "done"  # past the 0.1s chat limit: untouched

    mcp = await runner.start_turn(
        USER, CHAT, "from mcp", None, {"kind": "mcp", "client": "x"}, supersede=True
    )
    info = manager.turn_info[(USER, CHAT)]
    assert info.kind == "mcp" and info.timer is None
    assert (await mcp.task).status == "done"

    chat = await start(runner, "plain chat", origin=a)
    assert manager.turn_info[(USER, CHAT)].kind == "chat"
    await asyncio.wait({chat.task}, timeout=5)
    assert bot.cancel_reasons == ["timeout"]  # only the interactive turn timed out


async def test_the_research_limit_cancels_a_research_run(monkeypatch):
    monkeypatch.setenv("SPARKY_RESEARCH_TIMEOUT_SECONDS", "0.1")
    runner, manager, bot = make(FakeBot(delay=30))
    handle = await start(runner, "/research slow", origin=manager.connect())
    await asyncio.wait({handle.task}, timeout=5)
    assert bot.cancel_reasons == ["timeout"]


async def test_cancelled_while_the_chat_is_being_prepared_still_records_the_question():
    runner, manager, bot = make(WritingBot(delay=0))
    a = manager.connect()
    gate = asyncio.Event()
    real = manager._create_bot_for_chat_unlocked
    calls = []

    async def slow_first(user_id, chat_id, must_exist=False):
        calls.append(1)
        if len(calls) == 1:
            await gate.wait()  # tool initialisation that never finishes
        return await real(user_id, chat_id, must_exist=must_exist)

    manager._create_bot_for_chat_unlocked = slow_first
    handle = await start(runner, "asked during startup", origin=a)
    await asyncio.sleep(0.1)
    await runner.cancel_turn(USER, CHAT, "stopped")
    await ended(handle)

    assert bot.recorded == [("asked during startup", "CancelledError", "stopped")]
    assert a.of("status")[-1]["data"]["state"] == "cancelled" and a.of("error") == []


async def test_cancelled_before_the_first_step_still_records_and_reports():
    runner, manager, bot = make(WritingBot(delay=0))
    a = manager.connect()
    handle = await start(runner, "never ran", origin=a)
    await runner.cancel_turn(USER, CHAT, "stopped")  # the task has not taken a step yet
    await ended(handle)
    for _ in range(100):
        if bot.recorded and a.of("status"):
            break
        await asyncio.sleep(0.01)

    assert bot.recorded == [("never ran", "CancelledError", "stopped")]
    assert a.of("status")[-1]["data"]["state"] == "cancelled"
    assert (await runner.get_record(handle.run_id))["status"] == "cancelled"


async def test_a_message_that_could_not_be_recorded_is_reported_to_the_client():
    runner, manager, bot = make(WritingBot(delay=0))
    a = manager.connect()

    async def no_bot(user_id, chat_id, must_exist=False):
        await asyncio.sleep(30)

    manager._create_bot_for_chat_unlocked = no_bot
    handle = await start(runner, "lost", origin=a)
    await asyncio.sleep(0.1)
    runner_cancel = runner.cancel_turn(USER, CHAT, "stopped")
    await runner_cancel
    await asyncio.wait({handle.task}, timeout=2)
    await asyncio.sleep(0.2)
    handle.task  # noqa: B018
    # the second attempt to get the bot hangs too: bounded, then the client is told
    for _ in range(200):
        if a.of("error"):
            break
        await asyncio.sleep(0.05)

    assert "did not reach the assistant" in a.of("error")[0]["data"]["message"]


async def test_a_deleted_chat_cancels_its_turn_and_leaves_no_note():
    manager = ConnectionManager()
    bot = WritingBot(delay=30, write_seconds=0.1)
    bot.chat_ready = True
    manager.bot_sessions[USER] = {CHAT: bot}
    manager.langchain_toolchains[USER] = object()

    async def create(user_id, chat_id, must_exist=False):
        return bot

    manager._create_bot_for_chat_unlocked = create
    runner = manager.turn_runner
    runner._maybe_autoname = AsyncMock()
    handle = await runner.start_turn(USER, CHAT, "slow", None, None, supersede=True)
    await running(runner, bot)

    await manager.evict_chat(USER, CHAT)  # the chat was deleted

    assert handle.task.done() and bot.cancel_reasons == ["chat_deleted"]
    assert bot.recorded == []  # nothing is written for a chat that is going away
    assert CHAT not in manager.bot_sessions.get(USER, {})


async def test_deleting_a_user_cancels_all_their_turns():
    runner, manager, bot = make(FakeBot(delay=30))
    handle = await start(runner, "slow", origin=manager.connect())
    await running(runner, bot)
    assert await runner.cancel_user_turns(USER, "chat_deleted") == 1
    assert handle.task.done() and bot.cancel_reasons == ["chat_deleted"]


async def test_a_socket_bound_after_the_turn_ended_is_told_idle():
    runner, manager, bot = make(FakeBot(delay=0))
    a = manager.connect()
    await (await start(runner, "q", origin=a)).task
    late = manager.connect()  # bound; the reply went out before it was
    await runner.replay_state(USER, CHAT, lambda t: manager.send_to_sockets(USER, [late], t))
    assert [(f["type"], f["data"].get("state")) for f in late.frames] == [("status", "idle")]


async def test_a_turn_that_ends_during_the_replay_sends_its_reply_after_the_running_frame():
    runner, manager, bot = make(FakeBot(delay=0.1))
    a = manager.connect()
    handle = await start(runner, "q", origin=a)
    await running(runner, bot)
    late = manager.connect()

    async def slow_send(text):
        await asyncio.sleep(0.3)  # the turn finishes while this frame is on its way
        await manager.send_to_sockets(USER, [late], text)

    await runner.replay_state(USER, CHAT, slow_send)
    await handle.task

    assert late.types() == ["status", "message"]
    assert late.of("status")[0]["data"]["state"] == "running"


async def test_every_closing_frame_is_one_the_ui_treats_as_the_end_of_working():
    ends = {"message", "error"}
    runner, manager, bot = make(FakeBot(fail=RuntimeError("x")))
    a = manager.connect()
    await (await start(runner, "q", origin=a)).task
    assert a.types()[-1] in ends
    runner, manager, bot = make(FakeBot(delay=30))
    b = manager.connect()
    handle = await start(runner, "q", origin=b)
    await running(runner, bot)
    await runner.cancel_turn(USER, CHAT, "stopped")
    await ended(handle)
    assert b.of("status")[-1]["data"]["state"] == "cancelled"


# -- another user's chat is out of reach ---------------------------------------------


async def test_stop_and_replay_cannot_act_on_or_reveal_another_users_chat():
    runner, manager, bot = make(FakeBot(delay=30))
    handle = await start(runner, "bob's question", origin=manager.connect())
    await running(runner, bot)

    assert await runner.cancel_turn("mallory", CHAT, "stopped") is False
    assert runner.is_running(USER, CHAT)  # the owner's turn is untouched

    seen: list[str] = []

    async def send(text):
        seen.append(text)

    await runner.replay_state("mallory", CHAT, send)
    frames = [json.loads(t) for t in seen]
    assert [(f["type"], f["data"]["state"]) for f in frames] == [("status", "idle")]
    assert frames[0]["user_id"] == "mallory"
    await runner.cancel_turn(USER, CHAT, "stopped")
    await ended(handle)


async def test_cancel_during_an_approval_pause_clears_the_request_and_a_late_decision_is_refused():
    from servers.chat.turns import ApprovalError

    runner, manager, bot = make(FakeBot(delay=0))
    bot.pending_interrupt = None
    now = time.time()
    record = {
        "approval_id": "a1", "run_id": "r1", "user_id": USER, "chat_id": CHAT,
        "actions": [{"name": "execute", "args": {"command": "rm x"}, "description": "Run"}],
        "anchor": 0, "created_at": now, "expires_at": now + 600, "source": None,
    }
    await runner.approvals.save(record)
    await runner.store.save({"run_id": "r1", "user_id": USER, "chat_id": CHAT, "status": "awaiting_approval"})
    sock = manager.connect()

    assert await runner.cancel_turn(USER, CHAT, "stopped") is True  # no task running: closes the pause
    for _ in range(100):
        if sock.of("approval_resolved"):
            break
        await asyncio.sleep(0.01)

    assert sock.of("approval_resolved")[0]["data"]["resolution"] == "denied"
    assert await runner.approvals.load(USER, CHAT) is None
    assert (await runner.get_record("r1"))["status"] == "cancelled"
    with pytest.raises(ApprovalError) as refused:
        await runner.resume_turn(USER, CHAT, "r1", "a1", [{"type": "approve"}])
    assert refused.value.code == "not_found"
    assert await runner.cancel_turn(USER, CHAT, "stopped") is False  # nothing left to stop


# -- over the real WebSocket endpoint ------------------------------------------------


def _endpoint_manager(bot):
    manager = ConnectionManager()
    manager.initialize_tools_for_user = AsyncMock(
        return_value=(MagicMock(_cached_tools=[]), None)
    )

    async def fake_create(user_id, chat_id, chat_name=None):
        manager.bot_sessions.setdefault(user_id, {})[chat_id] = bot
        return bot

    manager.create_bot_for_chat = fake_create
    manager.switch_chat = lambda user_id, chat_id: fake_create(user_id, chat_id)
    manager.turn_runner._maybe_autoname = AsyncMock()
    return manager


def _bot(delay):
    bot = SimpleNamespace(
        chat_ready=True,
        provider=SimpleNamespace(config=SimpleNamespace(model_name="m")),
        pending_interrupt=None,
        reasons=[],
        replies=[],
        started=False,
    )

    async def send_message(text, file_id=None, **_):
        bot.started = True
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            bot.reasons.append(CURRENT_TURN.get().reason)
            raise
        bot.replies.append(text)
        return f"reply to {text}"

    bot.send_message = send_message
    return bot


def _wait_for(condition, seconds=10):
    deadline = time.time() + seconds
    while not condition():
        assert time.time() < deadline, "condition never became true"
        time.sleep(0.01)


def _open(client, chat_id="c1"):
    ctx = client.websocket_connect("/ws/chat")
    ws = ctx.__enter__()
    ws.send_json({"type": "connect", "data": {"user_id": "bob"}})
    assert ws.receive_json()["type"] == "ready"
    ws.send_json({"type": "switch_chat", "data": {"chat_id": chat_id}})
    assert ws.receive_json()["type"] == "chat_ready"
    idle = ws.receive_json()  # nothing runs yet: the tab is told so (clears any stale "working")
    assert idle["type"] == "status" and idle["data"]["state"] == "idle"
    return ctx, ws


@pytest.fixture
def client():
    """A test client whose sockets share one event loop (as in the real server)."""
    import anyio.from_thread

    client = TestClient(app)
    with anyio.from_thread.start_blocking_portal() as portal:
        client.portal = portal
        try:
            yield client
        finally:
            client.portal = None


def test_closing_the_websocket_that_asked_does_not_lose_the_reply(client):
    bot = _bot(delay=0.4)
    manager = _endpoint_manager(bot)
    with patch.object(chat_server, "_connection_manager", manager):
        ctx_a, a = _open(client)
        ctx_b, b = _open(client)  # the browser's new socket, same chat
        try:
            a.send_json({"type": "message", "data": {"text": "hi"}})
            assert b.receive_json()["type"] == "user_message"  # other tabs see the question
            ctx_a.__exit__(None, None, None)  # the old socket closes mid-turn
            frame = b.receive_json()
            assert frame["type"] == "message" and "reply to hi" in frame["data"]["text"]
            assert bot.replies == ["hi"] and bot.reasons == []
        finally:
            ctx_b.__exit__(None, None, None)


def test_closing_the_only_websocket_does_not_cancel_the_turn(client):
    bot = _bot(delay=0.4)
    manager = _endpoint_manager(bot)
    with patch.object(chat_server, "_connection_manager", manager):
        ctx, ws = _open(client)
        ws.send_json({"type": "message", "data": {"text": "hi"}})
        _wait_for(lambda: bot.started)
        ctx.__exit__(None, None, None)  # nobody is connected any more
        assert not manager.is_connected("bob")
        _wait_for(lambda: bot.replies == ["hi"] and not manager.turns)
        assert bot.reasons == []
        records = [r[1] for r in manager.turn_runner.store._memory.values()]
        assert [(r["status"], r["reply"]) for r in records] == [("done", "reply to hi")]


def test_a_stop_frame_from_a_second_socket_cancels_the_turn(client):
    bot = _bot(delay=30)
    manager = _endpoint_manager(bot)
    with patch.object(chat_server, "_connection_manager", manager):
        ctx_a, a = _open(client)
        ctx_b, b = _open(client)
        try:
            a.send_json({"type": "message", "data": {"text": "slow"}})
            assert b.receive_json()["type"] == "user_message"
            b.send_json({"type": "stop", "chat_id": "c1", "data": {}})
            for sock in (a, b):
                status = sock.receive_json()
                assert status["type"] == "status" and status["data"]["state"] == "cancelled"
            assert bot.reasons == ["stopped"]
            _wait_for(lambda: not manager.turns)
        finally:
            ctx_b.__exit__(None, None, None)
            ctx_a.__exit__(None, None, None)


def test_a_socket_that_switches_to_a_running_chat_is_told_it_is_running(client):
    bot = _bot(delay=0.6)
    manager = _endpoint_manager(bot)
    with patch.object(chat_server, "_connection_manager", manager):
        ctx_a, a = _open(client)
        try:
            a.send_json({"type": "message", "data": {"text": "slow"}})
            _wait_for(lambda: bot.started)
            ctx_b = client.websocket_connect("/ws/chat")
            b = ctx_b.__enter__()
            try:
                b.send_json({"type": "connect", "data": {"user_id": "bob"}})
                assert b.receive_json()["type"] == "ready"
                b.send_json({"type": "switch_chat", "data": {"chat_id": "c1"}})
                assert b.receive_json()["type"] == "chat_ready"
                status = b.receive_json()
                assert status["type"] == "status" and status["data"]["state"] == "running"
                assert status["chat_id"] == "c1"
                reply = b.receive_json()
                assert reply["type"] == "message" and "reply to slow" in reply["data"]["text"]
            finally:
                ctx_b.__exit__(None, None, None)
        finally:
            ctx_a.__exit__(None, None, None)
