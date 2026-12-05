"""RunScheduledTask handler: lifecycle, timeout, retries, owner checks (real Postgres, fake executor)."""

import asyncio

import pytest
from sched_helpers import FakeExecutor, spec

from commands.handlers.run_scheduled_task import execute_run, is_infra_error, sched_backend
from services.scheduled_task_service import PostgresScheduledTaskService, _session as svc_db

pytestmark = pytest.mark.integration


async def queued_run(svc, user, **extra):
    task = await svc.create(user, spec(**extra))
    return task, await svc.run_now(user, task["id"])


async def test_successful_run_records_the_chat_and_marker(svc, make_user, dispatched):
    user = await make_user()
    task, run_id = await queued_run(svc, user)
    ex = FakeExecutor()
    out = await execute_run(run_id, svc, ex)
    assert out["status"] == "succeeded"
    run = await svc.get_run(user, run_id)
    assert run["status"] == "succeeded" and run["chat_id"] == out["chat_id"]
    assert run["started_at"] and run["finished_at"] and run["error"] is None
    (prep,) = ex.prepared
    assert prep["user_id"] == user and prep["task_id"] == task["id"] and prep["run_id"] == run_id
    assert prep["chat_name"].startswith("t · ")
    (call,) = ex.prompts
    assert call["user_id"] == user and call["prompt"] == task["prompt"]
    assert call["backend_mode"] == "filesystem"  # unattended: no shell
    after = await svc.get(user, task["id"])
    assert after["last_status"] == "succeeded" and after["consecutive_failures"] == 0


async def test_redelivery_does_not_run_twice(svc, make_user, dispatched):
    user = await make_user()
    _, run_id = await queued_run(svc, user)
    ex = FakeExecutor()
    await execute_run(run_id, svc, ex)
    again = await execute_run(run_id, svc, ex)
    assert again["status"] == "skipped" and len(ex.prompts) == 1


async def test_second_run_of_a_busy_user_is_deferred(svc, make_user, dispatched):
    user = await make_user()
    _, r1 = await queued_run(svc, user, name="a")
    _, r2 = await queued_run(svc, user, name="b")
    gate = asyncio.Event()

    async def hold(_):
        await gate.wait()

    ex1, ex2 = FakeExecutor(hold), FakeExecutor()
    first = asyncio.create_task(execute_run(r1, svc, ex1))
    for _ in range(100):
        if (await svc.get_run(user, r1))["status"] == "running":
            break
        await asyncio.sleep(0.05)
    assert (await execute_run(r2, svc, ex2))["reason"] == "deferred"
    assert ex2.prompts == [] and (await svc.get_run(user, r2))["status"] == "queued"
    gate.set()
    await first
    assert (await execute_run(r2, svc, ex2))["status"] == "succeeded"


async def test_timeout_marks_the_run_timed_out(svc, make_user, dispatched, monkeypatch):
    monkeypatch.setenv("SPARKY_SCHED_RUN_TIMEOUT", "1")
    user = await make_user()
    task, run_id = await queued_run(svc, user)

    async def slow(_):
        await asyncio.sleep(30)

    out = await execute_run(run_id, svc, FakeExecutor(slow))
    assert out["status"] == "timed_out"
    run = await svc.get_run(user, run_id)
    assert run["status"] == "timed_out" and "timed out" in run["error"]
    after = await svc.get(user, task["id"])
    assert after["last_status"] == "timed_out" and after["consecutive_failures"] == 1


async def test_agent_failure_is_recorded_and_not_retried(svc, make_user, dispatched):
    user = await make_user()
    task, run_id = await queued_run(svc, user)

    async def boom(_):
        raise RuntimeError("the model refused")

    out = await execute_run(run_id, svc, FakeExecutor(boom))
    assert out["status"] == "failed"
    run = await svc.get_run(user, run_id)
    assert "RuntimeError" in run["error"] and "the model refused" in run["error"]
    assert (await svc.get(user, task["id"]))["consecutive_failures"] == 1


async def test_infra_failure_is_retried_once_on_the_same_run_and_not_counted(svc, make_user, dispatched):
    user = await make_user()
    task, run_id = await queued_run(svc, user)

    async def net(_):
        raise ConnectionError("provider unreachable")

    ex = FakeExecutor(net)
    out = await execute_run(run_id, svc, ex)
    assert out["status"] == "retrying" and out["attempt"] == 2
    run = await svc.get_run(user, run_id)
    # not terminal: nothing in the UI reports a final outcome for attempt 1
    assert run["status"] == "queued" and run["attempt"] == 2
    assert "ConnectionError" in run["error"]
    after = await svc.get(user, task["id"])
    assert after["consecutive_failures"] == 0 and after["last_status"] == "queued"
    # the retry only starts after the back-off
    assert (await execute_run(run_id, svc, FakeExecutor()))["reason"] == "deferred"
    # second attempt reuses attempt 1's chat and, failing again, is final
    from sqlalchemy import text as sql

    async with svc_db() as s:
        await s.execute(sql("UPDATE scheduled_task_runs SET not_before = NULL WHERE id = :i"), {"i": run_id})
    ex2 = FakeExecutor(net)
    ex2.existing_chats |= ex.existing_chats
    out2 = await execute_run(run_id, svc, ex2)
    assert out2["status"] == "failed"
    assert ex2.prompts[0]["chat_id"] == ex.prompts[0]["chat_id"]
    final = await svc.get_run(user, run_id)
    assert final["status"] == "failed" and final["attempt"] == 2
    assert (await svc.get(user, task["id"]))["consecutive_failures"] == 1


async def test_disabled_owner_is_refused(svc, make_user, dispatched):
    user = await make_user(active=False)
    _, run_id = await queued_run(svc, user)
    ex = FakeExecutor()
    out = await execute_run(run_id, svc, ex)
    assert out["status"] == "failed" and ex.prompts == []
    assert "disabled" in (await svc.get_run(user, run_id))["error"]


async def test_continue_mode_reuses_the_chat_and_recovers_from_a_deleted_one(svc, make_user, dispatched):
    user = await make_user()
    task = await svc.create(user, spec(chat_mode="continue"))
    ex = FakeExecutor()
    r1 = await svc.run_now(user, task["id"])
    await execute_run(r1, svc, ex)
    chat1 = (await svc.get_run(user, r1))["chat_id"]
    assert (await svc.get(user, task["id"]))["continue_chat_id"] == chat1

    r2 = await svc.run_now(user, task["id"])
    await execute_run(r2, svc, ex)
    assert (await svc.get_run(user, r2))["chat_id"] == chat1

    ex.existing_chats.clear()  # the user deleted the chat
    r3 = await svc.run_now(user, task["id"])
    await execute_run(r3, svc, ex)
    chat3 = (await svc.get_run(user, r3))["chat_id"]
    assert chat3 != chat1 and (await svc.get(user, task["id"]))["continue_chat_id"] == chat3


async def test_fresh_mode_uses_a_new_chat_per_run(svc, make_user, dispatched):
    user = await make_user()
    task = await svc.create(user, spec())
    chats = []
    for _ in range(2):
        rid = await svc.run_now(user, task["id"])
        await execute_run(rid, svc, FakeExecutor())
        chats.append((await svc.get_run(user, rid))["chat_id"])
    assert chats[0] != chats[1]


async def test_missing_run_is_a_noop(svc, db):
    assert (await execute_run("nope", svc, FakeExecutor()))["reason"] == "not_found"


def test_sched_backend_defaults_to_filesystem_and_rejects_nonsense(monkeypatch):
    monkeypatch.delenv("SPARKY_SCHED_BACKEND", raising=False)
    assert sched_backend() == "filesystem"
    monkeypatch.setenv("SPARKY_SCHED_BACKEND", "state")
    assert sched_backend() == "state"
    monkeypatch.setenv("SPARKY_SCHED_BACKEND", "bogus")
    assert sched_backend() == "filesystem"


def test_infra_error_classification():
    class RateLimitError(Exception):
        pass

    class Http(Exception):
        status_code = 503

    assert is_infra_error(ConnectionError()) and is_infra_error(RateLimitError())
    assert is_infra_error(Http())
    assert not is_infra_error(ValueError()) and not is_infra_error(PermissionError())
    assert not is_infra_error(RuntimeError("model said no"))
