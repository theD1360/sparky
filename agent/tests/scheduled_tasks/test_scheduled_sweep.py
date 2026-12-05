"""The worker sweep: claim, dispatch, redispatch, reap (real Postgres)."""

from datetime import timedelta

import pytest
from sched_helpers import force_due, spec

from commands.scheduled_sweep import sweep_scheduled_tasks
from services import schedule_math as sm

pytestmark = pytest.mark.integration


async def test_sweep_dispatches_due_tasks_once(svc, make_user, db):
    user = await make_user()
    task = await svc.create(user, spec())
    await force_due(db, task["id"], 20)
    sent = []

    async def dispatch(run_id):
        sent.append(run_id)

    stats = await sweep_scheduled_tasks(svc, dispatch, prune=False)
    assert stats["claimed"] == 1 and stats["dispatched"] == 1 and len(sent) == 1
    again = await sweep_scheduled_tasks(svc, dispatch, prune=False)
    assert again["claimed"] == 0 and len(sent) == 1  # nothing new, run is fresh


async def test_sweep_does_not_dispatch_skipped_runs(svc, make_user, db):
    user = await make_user()
    task = await svc.create(user, spec())
    await force_due(db, task["id"], 3 * 24 * 3600)
    sent = []

    async def dispatch(run_id):
        sent.append(run_id)

    stats = await sweep_scheduled_tasks(svc, dispatch, prune=False)
    assert stats["skipped"] == 1 and stats["claimed"] == 0 and sent == []


async def test_sweep_redispatches_lost_runs_and_reaps_dead_ones(svc, make_user, db, dispatched):
    user = await make_user()
    task = await svc.create(
        user, spec(schedule={"kind": "interval", "interval_seconds": 86400, "timezone": "UTC"})
    )
    run_id = await svc.run_now(user, task["id"])  # message "lost": it stays queued
    sent = []

    async def dispatch(rid):
        sent.append(rid)

    later = sm.utcnow() + timedelta(minutes=5)
    stats = await sweep_scheduled_tasks(svc, dispatch, now=later, prune=False)
    assert sent == [run_id] and stats["redispatched"] == 1
    await svc.begin_run(run_id, now=later)
    stats = await sweep_scheduled_tasks(svc, dispatch, now=later + timedelta(hours=2), prune=False)
    assert stats["reaped"] == 1
    assert (await svc.get_run(user, run_id))["status"] == "failed"


async def test_two_sweeps_at_once_run_a_due_task_once(svc, make_user, db):
    import asyncio

    user = await make_user()
    task = await svc.create(user, spec())
    await force_due(db, task["id"], 20)
    sent = []

    async def dispatch(run_id):
        sent.append(run_id)

    await asyncio.gather(*[sweep_scheduled_tasks(svc, dispatch, prune=False) for _ in range(3)])
    assert len(sent) == 1
