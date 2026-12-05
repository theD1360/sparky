"""PostgresScheduledTaskService: CRUD, ownership, claims, catch-up, concurrency (real Postgres)."""

import asyncio
from datetime import datetime, timedelta

import pytest
from sched_helpers import HOURLY, force_due, spec
from sqlalchemy import text

from services import schedule_math as sm
from services.scheduled_task_service import (
    AUTO_PAUSE_FAILURES,
    MAX_TASKS_PER_USER,
    ConflictError,
    PostgresScheduledTaskService,
)
from services.scheduled_tasks_protocol import ScheduledTaskService

pytestmark = pytest.mark.integration


async def runs_of(db, task_id):
    async with db.get_session() as s:
        rows = (
            await s.execute(
                text("SELECT * FROM scheduled_task_runs WHERE task_id = :t ORDER BY created_at"),
                {"t": task_id},
            )
        ).mappings().all()
    return [dict(r) for r in rows]


def test_service_satisfies_the_protocol():
    assert isinstance(PostgresScheduledTaskService(), ScheduledTaskService)


# -- CRUD and validation ------------------------------------------------------------


async def test_create_returns_the_task_shape(svc, make_user):
    user = await make_user()
    task = await svc.create(user, spec(name=" Daily  digest ", model=None))
    assert task["name"] == "Daily digest"
    assert task["schedule"] == {"kind": "cron", "cron": "0 * * * *", "timezone": "UTC"}
    assert task["enabled"] is True and task["chat_mode"] == "fresh"
    assert task["next_run_at"] and task["last_run_at"] is None and task["last_status"] is None
    assert task["human_schedule"] == "Hourly (UTC)"
    assert {"id", "created_at", "updated_at", "continue_chat_id", "model"} <= set(task)
    assert await svc.list(user) == [task]
    assert await svc.get(user, task["id"]) == task


async def test_create_accepts_the_mcp_shape(svc, make_user):
    user = await make_user()
    task = await svc.create(
        user, {"name": "n", "prompt": "p", "schedule": "0 9 * * 1-5", "timezone": "Europe/Madrid"}
    )
    assert task["schedule"]["timezone"] == "Europe/Madrid"
    assert task["human_schedule"] == "Weekdays at 09:00 (Europe/Madrid)"


@pytest.mark.parametrize(
    "bad",
    [
        {"name": ""},
        {"prompt": " "},
        {"prompt": "x" * 8001},
        {"schedule": {"kind": "cron", "cron": "* * * * *", "timezone": "UTC"}},  # too often
        {"schedule": {"kind": "cron", "cron": "0 * * * * *", "timezone": "UTC"}},  # 6 fields
        {"schedule": {"kind": "cron", "cron": "0 * * * *", "timezone": "Nope/Zone"}},
        {"schedule": {"kind": "interval", "interval_seconds": 60, "timezone": "UTC"}},
        {"schedule": {"kind": "once", "run_at": "2020-01-01T00:00:00Z", "timezone": "UTC"}},
        {"chat_mode": "sideways"},
        {"model": "definitely not a model"},
    ],
)
async def test_invalid_specs_are_rejected(svc, make_user, bad):
    user = await make_user()
    with pytest.raises(ValueError):
        await svc.create(user, {**spec(), **bad})
    assert await svc.list(user) == []


async def test_task_limit_per_user(svc, make_user, monkeypatch):
    import services.scheduled_task_service as mod

    monkeypatch.setattr(mod, "MAX_TASKS_PER_USER", 2)
    user = await make_user()
    await svc.create(user, spec(name="a"))
    await svc.create(user, spec(name="b"))
    with pytest.raises(ValueError, match="at most 2"):
        await svc.create(user, spec(name="c"))
    other = await make_user()
    await svc.create(other, spec(name="c"))  # the limit is per user
    assert MAX_TASKS_PER_USER == 25


async def test_update_pause_resume_and_reschedule(svc, make_user):
    user = await make_user()
    task = await svc.create(user, spec())
    paused = await svc.update(user, task["id"], {"enabled": False})
    assert paused["enabled"] is False and paused["next_run_at"] is None
    resumed = await svc.update(user, task["id"], {"enabled": True})
    assert resumed["enabled"] is True and resumed["next_run_at"]
    moved = await svc.update(
        user, task["id"], {"schedule": {"kind": "cron", "cron": "0 9 * * *", "timezone": "Asia/Tokyo"}}
    )
    assert moved["human_schedule"] == "Daily at 09:00 (Asia/Tokyo)"
    assert moved["next_run_at"] != resumed["next_run_at"]
    renamed = await svc.update(user, task["id"], {"name": "New", "prompt": "Other"})
    assert (renamed["name"], renamed["prompt"]) == ("New", "Other")
    assert renamed["next_run_at"] == moved["next_run_at"]  # not touched
    with pytest.raises(ValueError):
        await svc.update(user, task["id"], {"schedule": {"kind": "cron", "cron": "*/1 * * * *", "timezone": "UTC"}})


async def test_delete_removes_the_task_and_its_runs(svc, make_user, db, dispatched):
    user = await make_user()
    task = await svc.create(user, spec())
    await svc.run_now(user, task["id"])
    await svc.delete(user, task["id"])
    assert await svc.list(user) == []
    assert await runs_of(db, task["id"]) == []


# -- ownership ----------------------------------------------------------------------


async def test_a_foreign_task_id_is_not_found_for_every_operation(svc, make_user, dispatched):
    owner, intruder = await make_user(), await make_user()
    task = await svc.create(owner, spec())
    run_id = await svc.run_now(owner, task["id"])
    tid = task["id"]
    for call in (
        svc.get(intruder, tid),
        svc.update(intruder, tid, {"name": "x"}),
        svc.delete(intruder, tid),
        svc.run_now(intruder, tid),
        svc.list_runs(intruder, tid),
        svc.get_run(intruder, run_id),
    ):
        with pytest.raises(KeyError):
            await call
    assert await svc.list(intruder) == []
    assert await svc.list_run_feed(intruder) == []
    assert (await svc.get(owner, tid))["name"] == "t"  # untouched


# -- resource events ----------------------------------------------------------------


async def test_mutations_emit_resource_events(svc, make_user, dispatched, published_resource_events):
    user = await make_user()
    events = published_resource_events

    def seen():
        return [(e.resource, e.action, e.id, e.user_id) for e in events]

    task = await svc.create(user, spec())
    assert ("scheduled_task", "created", task["id"], user) in seen()
    events.clear()
    await svc.update(user, task["id"], {"enabled": False})
    assert seen() == [("scheduled_task", "updated", task["id"], user)]
    events.clear()
    run_id = await svc.run_now(user, task["id"])
    assert ("scheduled_task_run", "updated", run_id, user) in seen()
    assert ("scheduled_task", "updated", task["id"], user) in seen()
    events.clear()
    await svc.begin_run(run_id)
    await svc.finish_run(run_id, "succeeded")
    assert ("scheduled_task_run", "updated", run_id, user) in seen()
    events.clear()
    await svc.delete(user, task["id"])
    assert seen() == [("scheduled_task", "deleted", task["id"], user)]


# -- run now ------------------------------------------------------------------------


async def test_run_now_queues_and_dispatches_once(svc, make_user, db, dispatched):
    user = await make_user()
    task = await svc.create(user, spec())
    run_id = await svc.run_now(user, task["id"], trigger="mcp")
    assert dispatched == [run_id]
    run = await svc.get_run(user, run_id)
    assert run["status"] == "queued" and run["trigger"] == "mcp" and run["task_name"] == "t"
    assert (await svc.get(user, task["id"]))["last_status"] == "queued"
    with pytest.raises(ConflictError):
        await svc.run_now(user, task["id"])
    with pytest.raises(ValueError):
        await svc.run_now(user, task["id"], trigger="bogus")


async def test_run_now_works_for_a_paused_task(svc, make_user, dispatched):
    user = await make_user()
    task = await svc.create(user, spec(enabled=False))
    assert await svc.run_now(user, task["id"])


async def test_run_listing_and_paging(svc, make_user, db, dispatched):
    user = await make_user()
    task = await svc.create(user, spec())
    ids = []
    for _ in range(3):
        rid = await svc.run_now(user, task["id"])
        await svc.begin_run(rid)
        await svc.finish_run(rid, "succeeded")
        ids.append(rid)
    runs = await svc.list_runs(user, task["id"], limit=2)
    assert [r["id"] for r in runs] == [ids[2], ids[1]]
    older = await svc.list_runs(user, task["id"], limit=5, before=ids[1])
    assert [r["id"] for r in older] == [ids[0]]
    feed = await svc.list_run_feed(user, status="succeeded", limit=10)
    assert [r["id"] for r in feed] == ids[::-1]
    assert await svc.list_run_feed(user, status="failed") == []
    with pytest.raises(ValueError):
        await svc.list_run_feed(user, status="exploded")


# -- claims -------------------------------------------------------------------------


async def test_claim_creates_one_run_and_moves_next_run_forward(svc, make_user, db):
    user = await make_user()
    task = await svc.create(user, spec())
    await force_due(db, task["id"], 30)
    claimed = await svc.claim_due()
    assert [c["task_id"] for c in claimed] == [task["id"]] and claimed[0]["status"] == "queued"
    after = await svc.get(user, task["id"])
    assert after["next_run_at"] > sm.utcnow().isoformat()
    assert after["last_status"] == "queued" and after["last_run_at"]
    assert await svc.claim_due() == []  # not due any more


async def test_two_concurrent_sweeps_claim_a_task_once(svc, make_user, db):
    user = await make_user()
    tasks = [await svc.create(user, spec(name=f"t{i}")) for i in range(6)]
    for t in tasks:
        await force_due(db, t["id"], 30)
    results = await asyncio.gather(*[PostgresScheduledTaskService().claim_due() for _ in range(4)])
    claimed = [c for r in results for c in r]
    assert sorted(c["task_id"] for c in claimed) == sorted(t["id"] for t in tasks)
    async with db.get_session() as s:
        total = (await s.execute(text("SELECT count(*) FROM scheduled_task_runs"))).scalar_one()
    assert total == len(tasks)


async def test_missed_runs_catch_up_with_a_single_run(svc, make_user, db):
    user = await make_user()
    task = await svc.create(user, spec(schedule={"kind": "cron", "cron": "*/15 * * * *", "timezone": "UTC"}))
    await force_due(db, task["id"], 3 * 3600)  # three hours of missed fires, inside the 24h grace
    claimed = await svc.claim_due()
    assert len(claimed) == 1 and claimed[0]["status"] == "queued"
    assert len(await runs_of(db, task["id"])) == 1
    assert await svc.claim_due() == []


async def test_a_run_missed_beyond_the_grace_window_is_skipped(svc, make_user, db):
    user = await make_user()
    task = await svc.create(user, spec())
    await force_due(db, task["id"], 2 * 24 * 3600)
    claimed = await svc.claim_due()
    assert claimed[0]["status"] == "skipped"
    (run,) = await runs_of(db, task["id"])
    assert run["status"] == "skipped" and run["finished_at"] and "missed" in run["error"]
    after = await svc.get(user, task["id"])
    assert after["last_status"] == "skipped" and after["last_run_at"] is None
    assert after["next_run_at"] > sm.utcnow().isoformat()  # still scheduled


async def test_grace_window_is_configurable(svc, make_user, db, monkeypatch):
    monkeypatch.setenv("SPARKY_SCHED_MISSED_GRACE", "60")
    user = await make_user()
    task = await svc.create(user, spec())
    await force_due(db, task["id"], 600)
    assert (await svc.claim_due())[0]["status"] == "skipped"


async def test_once_task_fires_exactly_once_then_disables(svc, make_user, db):
    user = await make_user()
    run_at = (sm.utcnow() + timedelta(hours=1)).isoformat()
    task = await svc.create(user, spec(schedule={"kind": "once", "run_at": run_at, "timezone": "UTC"}))
    assert task["next_run_at"] == sm.normalize_schedule(task["schedule"])["run_at"].isoformat()
    await force_due(db, task["id"], 5)
    assert len(await svc.claim_due()) == 1
    assert len(await svc.claim_due()) == 0
    after = await svc.get(user, task["id"])
    assert after["enabled"] is False and after["next_run_at"] is None
    assert len(await runs_of(db, task["id"])) == 1


async def test_interval_keeps_its_grid_after_a_late_claim(svc, make_user, db):
    user = await make_user()
    task = await svc.create(user, spec(schedule={"kind": "interval", "interval_seconds": 3600, "timezone": "UTC"}))
    due = sm.utcnow() - timedelta(minutes=20)
    async with db.get_session() as s:
        await s.execute(text("UPDATE scheduled_tasks SET next_run_at = :t WHERE id = :i"), {"t": due, "i": task["id"]})
    await svc.claim_due()
    after = await svc.get(user, task["id"])
    assert datetime.fromisoformat(after["next_run_at"]) == due + timedelta(hours=1)


async def test_paused_tasks_are_not_claimed(svc, make_user, db):
    user = await make_user()
    task = await svc.create(user, spec())
    await svc.update(user, task["id"], {"enabled": False})
    await force_due(db, task["id"], 30)
    assert await svc.claim_due() == []


# -- run lifecycle ------------------------------------------------------------------


async def test_begin_run_is_idempotent_and_one_run_per_user(svc, make_user, dispatched):
    user, other = await make_user(), await make_user()
    t1, t2 = await svc.create(user, spec(name="a")), await svc.create(user, spec(name="b"))
    t3 = await svc.create(other, spec(name="c"))
    r1, r2 = await svc.run_now(user, t1["id"]), await svc.run_now(user, t2["id"])
    r3 = await svc.run_now(other, t3["id"])
    assert await svc.begin_run(r1) == "started"
    assert await svc.begin_run(r1) == "gone"  # redelivery
    assert await svc.begin_run(r2) == "deferred"  # same user is busy
    assert await svc.begin_run(r3) == "started"  # another user is not blocked
    await svc.finish_run(r1, "succeeded")
    assert await svc.begin_run(r2) == "started"


async def test_simultaneous_begins_start_only_one_run_per_user(svc, make_user, dispatched):
    user = await make_user()
    ids = [await svc.run_now(user, (await svc.create(user, spec(name=f"t{i}")))["id"]) for i in range(4)]
    outcomes = await asyncio.gather(*[PostgresScheduledTaskService().begin_run(r) for r in ids])
    assert sorted(outcomes) == ["deferred"] * 3 + ["started"]


async def test_retry_waits_for_its_back_off(svc, make_user, dispatched):
    user = await make_user()
    task = await svc.create(user, spec())
    rid = await svc.run_now(user, task["id"])
    await svc.begin_run(rid)
    assert await svc.queue_retry(rid, 300, "boom") is True
    run = await svc.get_run(user, rid)  # the SAME run, non-terminal, attempt 2
    assert run["status"] == "queued" and run["attempt"] == 2 and run["error"].startswith("boom")
    assert await svc.begin_run(rid) == "deferred"
    assert await svc.begin_run(rid, now=sm.utcnow() + timedelta(seconds=301)) == "started"
    assert await svc.queue_retry(rid, 300) is False  # only one retry
    assert (await svc.get(user, task["id"]))["consecutive_failures"] == 0


async def test_failures_auto_pause_the_task_and_success_resets(svc, make_user, dispatched):
    user = await make_user()
    task = await svc.create(user, spec())
    for _ in range(AUTO_PAUSE_FAILURES - 1):
        rid = await svc.run_now(user, task["id"])
        await svc.begin_run(rid)
        await svc.finish_run(rid, "failed", "boom")
    mid = await svc.get(user, task["id"])
    assert mid["enabled"] is True and mid["consecutive_failures"] == AUTO_PAUSE_FAILURES - 1
    rid = await svc.run_now(user, task["id"])
    await svc.begin_run(rid)
    await svc.finish_run(rid, "succeeded")
    assert (await svc.get(user, task["id"]))["consecutive_failures"] == 0
    for _ in range(AUTO_PAUSE_FAILURES):
        rid = await svc.run_now(user, task["id"])
        await svc.begin_run(rid)
        info = await svc.finish_run(rid, "timed_out", "slow")
    paused = await svc.get(user, task["id"])
    assert info["auto_paused"] is True
    assert paused["enabled"] is False and paused["next_run_at"] is None
    assert paused["last_status"] == "timed_out"
    resumed = await svc.update(user, task["id"], {"enabled": True})
    assert resumed["consecutive_failures"] == 0 and resumed["next_run_at"]


async def test_stale_queued_runs_are_redispatched_and_dead_runs_reaped(svc, make_user, db, dispatched):
    user = await make_user()
    task = await svc.create(user, spec())
    rid = await svc.run_now(user, task["id"])
    assert await svc.requeue_stale() == []  # just queued
    assert await svc.requeue_stale(now=sm.utcnow() + timedelta(minutes=3)) == [rid]
    await svc.begin_run(rid)
    assert await svc.reap_stale() == 0
    assert await svc.reap_stale(now=sm.utcnow() + timedelta(hours=2)) == 1
    assert (await svc.get_run(user, rid))["status"] == "failed"


async def test_old_runs_are_pruned(svc, make_user, db, dispatched):
    user = await make_user()
    task = await svc.create(user, spec())
    rid = await svc.run_now(user, task["id"])
    await svc.begin_run(rid)
    await svc.finish_run(rid, "succeeded")
    assert await svc.prune_runs() == 0
    assert await svc.prune_runs(now=sm.utcnow() + timedelta(days=91)) == 1


async def test_preview_does_not_store_anything(svc, make_user):
    user = await make_user()
    out = await svc.preview(user, {"kind": "cron", "cron": "0 9 * * 1-5", "timezone": "Europe/Madrid"})
    assert len(out["next_runs"]) == 3 and out["human_schedule"].startswith("Weekdays at 09:00")
    with pytest.raises(ValueError):
        await svc.preview(user, {"kind": "cron", "cron": "* * * * *", "timezone": "UTC"})
    assert await svc.list(user) == []
