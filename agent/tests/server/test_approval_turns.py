"""TurnRunner approval flow: pause, decide, supersede, expire, MCP auto-reject, restart."""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import fakeredis
import fakeredis.aioredis
import pytest

from servers.chat import turns
from servers.chat.turns import (
    NEW_MESSAGE_REJECTION,
    NO_APPROVER_MESSAGE,
    ApprovalError,
    RunStore,
    TurnRunner,
)

CMD = "echo approval-proof && " + "y" * 300


class FakeBot:
    """Orchestrator stand-in: ``script`` steps are ``pause:<cmd>`` or ``reply:<text>``."""

    def __init__(self, script):
        self.script = list(script)
        self.pending_interrupt = None
        self.resumed: list = []
        self.abandoned: list = []
        self.sent: list = []

    def _step(self):
        kind, _, value = self.script.pop(0).partition(":")
        if kind == "pause":
            self.pending_interrupt = {
                "actions": [{"name": "execute", "args": {"command": value}, "description": "Run"}]
            }
            return ""
        self.pending_interrupt = None
        return value

    async def send_message(self, text, file_id=None, source=None):
        self.sent.append(text)
        return self._step()

    async def resume_approval(self, decisions, source=None, anchor=None):
        self.resumed.append(decisions)
        self.pending_interrupt = None
        return self._step()

    async def abandon_approval(self, message):
        self.abandoned.append(message)
        self.pending_interrupt = None
        return True


class FakeManager:
    def __init__(self, bot, tabs=None):
        self.bot = bot
        self.turns, self.turn_info, self.run_tasks = {}, {}, {}
        self.last_activity = {}
        self.bot_sessions = {"u1": {"chat1": bot}}
        self.langchain_toolchains = {"u1": object(), "u2": object()}
        self.frames: list[dict] = []
        self.runner = None

    async def send_to_chat(self, user_id, chat_id, text):
        self.frames.append(json.loads(text))
        return 1

    def _chat_init_lock(self, user_id, chat_id):
        return asyncio.Lock()

    async def _create_bot_for_chat_unlocked(self, user_id, chat_id, must_exist=False):
        return self.bot

    def types(self):
        return [f["type"] for f in self.frames]

    def of(self, kind):
        return [f for f in self.frames if f["type"] == kind]


def make_runner(script, server=None):
    bot = FakeBot(script)
    manager = FakeManager(bot)
    runner = TurnRunner(manager, RunStore(use_redis=server is not None))
    if server is not None:
        runner.store._client = fakeredis.aioredis.FakeRedis(server=server)
    runner._maybe_autoname = AsyncMock()
    manager.runner = runner
    return runner, manager, bot


@pytest.fixture(autouse=True)
def _no_events(monkeypatch):
    monkeypatch.setattr(turns, "emit_resource_event", AsyncMock())


async def aid(runner, user="u1", chat="chat1"):
    return (await runner.approvals.load(user, chat))["approval_id"]


async def pause(runner, text="run it", source=None, **kw):
    result = await runner.run_turn("u1", "chat1", text, None, source, **kw)
    return result


@pytest.mark.asyncio
async def test_pause_publishes_the_full_command_and_waits():
    runner, manager, bot = make_runner([f"pause:{CMD}"])
    result = await pause(runner)

    assert result.status == "awaiting_approval" and result.reply is None
    request = manager.of("approval_request")[0]
    assert request["data"]["run_id"] == result.run_id
    assert request["data"]["actions"][0]["args"]["command"] == CMD  # nothing truncated
    assert request["data"]["expires_at"].endswith("Z")
    assert manager.of("message") == []  # no reply frame for a paused turn
    assert manager.turns == {}  # nothing running while we wait
    run = await runner.get_record(result.run_id)
    assert run["status"] == "awaiting_approval" and run["finished_at"] is None
    pending = await runner.pending_approval("u1", "chat1")
    assert pending["run_id"] == result.run_id
    assert pending["expires_at"] - pending["created_at"] == 600


@pytest.mark.asyncio
async def test_approve_resumes_the_same_run_and_replies():
    runner, manager, bot = make_runner([f"pause:{CMD}", "reply:done!"])
    paused = await pause(runner)
    handle = await runner.resume_turn("u1", "chat1", paused.run_id, await aid(runner), [{"type": "approve"}])
    result = await handle.task

    assert bot.resumed == [[{"type": "approve"}]]
    assert result.run_id == paused.run_id and result.status == "done" and result.reply == "done!"
    assert manager.of("approval_resolved")[0]["data"]["resolution"] == "approved"
    assert manager.of("message")[-1]["data"]["text"] == "done!"
    run = await runner.get_record(paused.run_id)
    assert run["status"] == "done" and run["reply"] == "done!"
    assert run["approvals"][0]["decision"] == "approved" and run["approvals"][0]["by"] == "user"
    assert await runner.pending_approval("u1", "chat1") is None


@pytest.mark.asyncio
async def test_deny_passes_the_reason_and_the_turn_completes():
    runner, manager, bot = make_runner([f"pause:{CMD}", "reply:understood"])
    paused = await pause(runner)
    handle = await runner.resume_turn(
        "u1", "chat1", paused.run_id, await aid(runner), [{"type": "reject", "message": "too risky"}]
    )
    result = await handle.task
    assert bot.resumed == [[{"type": "reject", "message": "too risky"}]]
    assert result.reply == "understood"
    assert manager.of("approval_resolved")[0]["data"]["resolution"] == "denied"


@pytest.mark.asyncio
async def test_decision_ownership_run_id_and_shape_are_checked():
    runner, manager, bot = make_runner([f"pause:{CMD}", "reply:ok"])
    paused = await pause(runner)
    a1 = await aid(runner)

    with pytest.raises(ApprovalError) as e:  # another user cannot decide for this chat
        await runner.resume_turn("u2", "chat1", paused.run_id, a1, [{"type": "approve"}])
    assert e.value.code == "not_found"
    with pytest.raises(ApprovalError) as e:
        await runner.resume_turn("u1", "chat1", "stale-run", a1, [{"type": "approve"}])
    assert e.value.code == "run_mismatch"
    with pytest.raises(ApprovalError) as e:  # right run, wrong pause
        await runner.resume_turn("u1", "chat1", paused.run_id, "other-pause", [{"type": "approve"}])
    assert e.value.code == "run_mismatch"
    for bad in ([], [{"type": "approve"}, {"type": "approve"}], [{"type": "edit"}]):
        with pytest.raises(ApprovalError) as e:
            await runner.resume_turn("u1", "chat1", paused.run_id, a1, bad)
        assert e.value.code == "invalid"
    assert bot.resumed == []  # nothing ran for any refused decision

    handle = await runner.resume_turn("u1", "chat1", paused.run_id, a1, [{"type": "approve"}])
    await handle.task
    with pytest.raises(ApprovalError):  # a second tab deciding again
        await runner.resume_turn("u1", "chat1", paused.run_id, a1, [{"type": "approve"}])
    assert len(bot.resumed) == 1


@pytest.mark.asyncio
async def test_new_message_rejects_the_pending_actions_and_proceeds():
    runner, manager, bot = make_runner([f"pause:{CMD}", "reply:fresh"])
    paused = await pause(runner)
    result = await runner.run_turn("u1", "chat1", "something else", supersede=True)

    assert bot.abandoned == [NEW_MESSAGE_REJECTION]
    assert result.status == "done" and result.reply == "fresh"
    resolved = manager.of("approval_resolved")[0]["data"]
    assert resolved["run_id"] == paused.run_id and resolved["resolution"] == "superseded"
    assert (await runner.get_record(paused.run_id))["status"] == "cancelled"
    assert await runner.pending_approval("u1", "chat1") is None


@pytest.mark.asyncio
async def test_expired_request_is_rejected_on_next_interaction(monkeypatch):
    runner, manager, bot = make_runner([f"pause:{CMD}", "reply:later"])
    paused = await pause(runner)
    pending = await runner.approvals.load("u1", "chat1")
    pending["expires_at"] = time.time() - 1
    await runner.approvals.save(pending)

    with pytest.raises(ApprovalError) as e:
        await runner.resume_turn("u1", "chat1", paused.run_id, await aid(runner), [{"type": "approve"}])
    assert e.value.code == "expired"
    assert bot.resumed == [] and bot.abandoned == ["approval expired"]
    assert manager.of("approval_resolved")[0]["data"]["resolution"] == "expired"
    # the next normal message works
    assert (await runner.run_turn("u1", "chat1", "hi")).reply == "later"


@pytest.mark.asyncio
async def test_expiry_sweep_and_replay_both_reject_overdue_requests():
    runner, manager, bot = make_runner([f"pause:{CMD}"])
    await pause(runner)
    pending = await runner.approvals.load("u1", "chat1")
    pending["expires_at"] = time.time() - 1
    await runner.approvals.save(pending)
    assert await runner.expire_overdue() == 1
    assert bot.abandoned == ["approval expired"]
    sent: list = []

    async def send(frame):
        sent.append(frame)

    assert await runner.replay_pending("u1", "chat1", send) is False and sent == []


@pytest.mark.asyncio
async def test_mcp_turn_auto_rejects_and_the_agent_carries_on():
    runner, manager, bot = make_runner([f"pause:{CMD}", "reply:could not run it"])
    source = {"kind": "mcp", "client": "Claude Code"}
    result = await pause(runner, source=source)

    assert result.status == "done" and result.reply == "could not run it"
    assert bot.resumed == [[{"type": "reject", "message": NO_APPROVER_MESSAGE}]]
    assert manager.of("approval_request") == []  # the MCP caller is never asked
    run = await runner.get_record(result.run_id)
    assert run["approvals"][0]["decision"] == "rejected" and run["approvals"][0]["by"] == "system"
    assert run["approvals"][0]["reason"] == NO_APPROVER_MESSAGE
    assert run["approvals"][0]["command"] == CMD[:200]
    assert await runner.pending_approval("u1", "chat1") is None


@pytest.mark.asyncio
async def test_mcp_turn_cannot_loop_forever(monkeypatch):
    monkeypatch.setattr(turns, "MAX_AUTO_REJECTS", 2)
    runner, manager, bot = make_runner([f"pause:{CMD}"] * 5)
    result = await pause(runner, source={"kind": "mcp", "client": "x"})
    assert result.status == "error"
    assert len(bot.resumed) == 2 and bot.abandoned == [NO_APPROVER_MESSAGE]


@pytest.mark.asyncio
async def test_pending_approval_survives_a_server_restart():
    server = fakeredis.FakeServer()
    runner, manager, bot = make_runner([f"pause:{CMD}"], server=server)
    paused = await pause(runner)

    # "Restart": new runner / manager / bot, only Redis is shared.
    runner2, manager2, bot2 = make_runner(["reply:after restart"], server=server)
    frames: list = []

    async def send(frame):
        frames.append(json.loads(frame))

    assert await runner2.replay_pending("u1", "chat1", send) is True
    assert frames[0]["type"] == "approval_request"
    assert frames[0]["data"]["actions"][0]["args"]["command"] == CMD
    assert frames[0]["data"]["run_id"] == paused.run_id

    with pytest.raises(ApprovalError):  # still ownership-checked after a restart
        await runner2.resume_turn("u2", "chat1", paused.run_id, await aid(runner2), [{"type": "approve"}])
    handle = await runner2.resume_turn("u1", "chat1", paused.run_id, await aid(runner2), [{"type": "approve"}])
    result = await handle.task
    assert result.status == "done" and result.reply == "after restart"
    assert bot2.resumed == [[{"type": "approve"}]]
    assert (await runner2.get_record(paused.run_id))["status"] == "done"


@pytest.mark.asyncio
async def test_audit_log_has_who_chat_hash_and_command_head(caplog):
    caplog.set_level("INFO", logger="sparky.approvals")
    runner, manager, bot = make_runner([f"pause:{CMD}", "reply:ok"])
    paused = await pause(runner)
    handle = await runner.resume_turn("u1", "chat1", paused.run_id, await aid(runner), [{"type": "approve"}])
    await handle.task
    lines = [r.getMessage() for r in caplog.records if r.name == "sparky.approvals"]
    assert any("request" in l and "user=u1" in l and "chat=chat1" in l and "cmd_sha256=" in l for l in lines)
    assert any("decision=approved" in l and f"cmd={CMD[:200]!r}" in l for l in lines)


# -- one run, several pauses -------------------------------------------------------------


@pytest.mark.asyncio
async def test_two_sequential_commands_in_one_run_get_distinct_approval_ids():
    runner, manager, bot = make_runner(["pause:echo one", "pause:echo two", "reply:both ran"])
    paused = await pause(runner)
    first_id = await aid(runner)
    handle = await runner.resume_turn("u1", "chat1", paused.run_id, first_id, [{"type": "approve"}])
    again = await handle.task  # the resumed turn pauses a second time: same run, new request

    assert again.status == "awaiting_approval" and again.run_id == paused.run_id
    second_id = await aid(runner)
    assert second_id != first_id
    requests = manager.of("approval_request")
    assert [r["data"]["approval_id"] for r in requests] == [first_id, second_id]
    assert {r["data"]["run_id"] for r in requests} == {paused.run_id}
    assert requests[1]["data"]["actions"][0]["args"]["command"] == "echo two"

    # the first pause's id cannot answer the second request
    with pytest.raises(ApprovalError) as e:
        await runner.resume_turn("u1", "chat1", paused.run_id, first_id, [{"type": "approve"}])
    assert e.value.code == "run_mismatch"
    assert bot.resumed == [[{"type": "approve"}]]

    handle = await runner.resume_turn("u1", "chat1", paused.run_id, second_id, [{"type": "approve"}])
    result = await handle.task
    assert result.status == "done" and result.reply == "both ran"
    assert [f["data"]["approval_id"] for f in manager.of("approval_resolved")] == [first_id, second_id]
    run = await runner.get_record(paused.run_id)
    assert [a["command"] for a in run["approvals"]] == ["echo one", "echo two"]


# -- claiming is atomic ---------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("use_redis", [False, True])
async def test_two_tabs_approving_at_once_resume_exactly_once(use_redis):
    server = fakeredis.FakeServer() if use_redis else None
    runner, manager, bot = make_runner([f"pause:{CMD}", "reply:ran once"], server=server)
    paused = await pause(runner)
    approval_id = await aid(runner)
    gate = asyncio.Event()
    real_load = runner.store.load

    async def slow_load(run_id):  # widen the window between validation and claim
        await gate.wait()
        return await real_load(run_id)

    runner.store.load = slow_load
    calls = [
        asyncio.create_task(
            runner.resume_turn("u1", "chat1", paused.run_id, approval_id, [{"type": "approve"}])
        )
        for _ in range(3)
    ]
    await asyncio.sleep(0)
    gate.set()
    results = await asyncio.gather(*calls, return_exceptions=True)
    handles = [r for r in results if not isinstance(r, Exception)]
    errors = [r for r in results if isinstance(r, ApprovalError)]
    assert len(handles) == 1 and len(errors) == 2
    assert (await handles[0].task).reply == "ran once"
    assert len(bot.resumed) == 1
    assert len(manager.of("approval_resolved")) == 1


@pytest.mark.asyncio
async def test_two_processes_share_one_claim_through_redis_getdel():
    server = fakeredis.FakeServer()
    runner_a, _, bot_a = make_runner([f"pause:{CMD}"], server=server)
    paused = await pause(runner_a)
    approval_id = await aid(runner_a)
    runner_b, _, bot_b = make_runner(["reply:b ran"], server=server)
    await runner_b.approvals.load("u1", "chat1")  # B has the record cached too
    first = await runner_b.resume_turn("u1", "chat1", paused.run_id, approval_id, [{"type": "approve"}])
    with pytest.raises(ApprovalError):  # A's cache is stale: Redis says it is gone
        await runner_a.resume_turn("u1", "chat1", paused.run_id, approval_id, [{"type": "approve"}])
    await first.task
    assert bot_a.resumed == [] and len(bot_b.resumed) == 1


@pytest.mark.asyncio
async def test_the_resumed_turn_is_registered_before_anything_else_is_awaited():
    runner, manager, bot = make_runner([f"pause:{CMD}", "reply:ok"])
    paused = await pause(runner)
    handle = await runner.resume_turn("u1", "chat1", paused.run_id, await aid(runner), [{"type": "approve"}])
    assert manager.turns[("u1", "chat1")] is handle.task  # visible as running immediately
    await handle.task


# -- a failure after the claim never strands the pause ---------------------------------


@pytest.mark.asyncio
async def test_a_resume_that_never_reached_the_agent_puts_the_request_back():
    runner, manager, bot = make_runner([f"pause:{CMD}", "reply:ok"])
    paused = await pause(runner)
    approval_id = await aid(runner)
    calls = {"n": 0}
    real = manager._create_bot_for_chat_unlocked

    async def flaky(user_id, chat_id, must_exist=False):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("bot factory down")
        return await real(user_id, chat_id, must_exist)

    manager._create_bot_for_chat_unlocked = flaky
    handle = await runner.resume_turn("u1", "chat1", paused.run_id, approval_id, [{"type": "approve"}])
    result = await handle.task

    assert result.status == "awaiting_approval" and bot.resumed == []
    pending = await runner.pending_approval("u1", "chat1")
    assert pending["approval_id"] == approval_id  # decidable again
    assert (await runner.get_record(paused.run_id))["status"] == "awaiting_approval"
    assert [f["data"]["approval_id"] for f in manager.of("approval_request")] == [approval_id, approval_id]
    assert any("pending again" in f["data"]["message"] for f in manager.of("error"))
    again = await runner.resume_turn("u1", "chat1", paused.run_id, approval_id, [{"type": "approve"}])
    assert (await again.task).reply == "ok"


@pytest.mark.asyncio
async def test_a_failed_request_frame_leaves_the_request_pending_and_replayable():
    runner, manager, bot = make_runner([f"pause:{CMD}"])

    async def broken_deliver(frame, chat_id):
        raise ConnectionError("socket closed")

    result = await pause(runner, deliver=broken_deliver)
    assert result.status == "awaiting_approval"
    assert (await runner.get_record(result.run_id))["status"] == "awaiting_approval"
    sent: list = []

    async def send(frame):
        sent.append(json.loads(frame))

    assert await runner.replay_pending("u1", "chat1", send) is True
    assert sent[0]["type"] == "approval_request"


@pytest.mark.asyncio
async def test_an_error_after_a_pause_closes_the_pause():
    runner, manager, bot = make_runner([f"pause:{CMD}"])
    runner._request_approval = AsyncMock(side_effect=RuntimeError("boom"))
    result = await pause(runner)
    assert result.status == "error"
    assert bot.abandoned == ["The turn failed; the command was not run"]
    assert bot.pending_interrupt is None


# -- reconcile ----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_run_awaiting_approval_without_a_pending_record_is_reported_closed():
    runner, manager, bot = make_runner([f"pause:{CMD}"])
    paused = await pause(runner)
    run = await runner.get_record(paused.run_id)
    assert (await runner.reconcile_run(run))["status"] == "awaiting_approval"

    pending = await runner.approvals.load("u1", "chat1")
    await runner.approvals.save({**pending, "expires_at": time.time() - 1})
    assert (await runner.reconcile_run(run))["status"] == "expired"

    await runner.approvals.claim("u1", "chat1")  # record gone (lost / claimed elsewhere)
    assert (await runner.reconcile_run(run))["status"] == "cancelled"
    done = {"run_id": "x", "status": "done"}
    assert await runner.reconcile_run(done) is done


@pytest.mark.asyncio
async def test_a_decision_that_arrives_while_the_pausing_turn_is_finishing_is_accepted():
    runner, manager, bot = make_runner([f"pause:{CMD}", "reply:fast"])
    decided: list = []

    async def fast_client(frame, chat_id):
        data = json.loads(frame)
        if data["type"] == "approval_request":  # answered the instant it is shown
            decided.append(
                asyncio.create_task(
                    runner.resume_turn(
                        "u1", "chat1", data["data"]["run_id"], data["data"]["approval_id"], [{"type": "approve"}]
                    )
                )
            )

    result = await pause(runner, deliver=fast_client)
    assert result.status == "awaiting_approval"
    handle = await decided[0]
    assert (await handle.task).reply == "fast"
    assert len(bot.resumed) == 1
