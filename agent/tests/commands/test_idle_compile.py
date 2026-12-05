"""Idle-chat compile markers: mark, claim atomically, enqueue, retry."""

from __future__ import annotations

import fakeredis
import pytest

from commands import idle_compile as ic


def test_mark_and_clear():
    r = fakeredis.FakeRedis()
    ic.mark_active(r, "t1", "u1", "c1", now=100.0)
    assert r.zscore(ic.IDLE_ZSET_KEY, "t1") == 100.0
    ic.clear(r, "t1", "t2")
    assert r.zscore(ic.IDLE_ZSET_KEY, "t1") is None
    assert r.hget(ic.IDLE_META_KEY, "t1") is None


def test_remarking_moves_the_deadline_and_keeps_latest_checkpoint():
    r = fakeredis.FakeRedis()
    ic.mark_active(r, "t1", "u1", "c1", now=100.0)
    ic.mark_active(r, "t1", "u1", "c2", now=150.0)
    assert ic.claim_idle(r, idle=60, now=200.0) == []  # only 50s quiet
    (meta,) = ic.claim_idle(r, idle=60, now=211.0)
    assert meta["checkpoint_id"] == "c2" and meta["thread_id"] == "t1"


def test_claim_is_atomic_and_only_takes_idle_threads():
    r = fakeredis.FakeRedis()
    ic.mark_active(r, "old", "u1", "c1", now=0.0)
    ic.mark_active(r, "fresh", "u2", "c2", now=95.0)
    first = ic.claim_idle(r, idle=60, now=100.0)
    assert [m["thread_id"] for m in first] == ["old"]
    assert first[0]["user_id"] == "u1"
    assert ic.claim_idle(r, idle=60, now=100.0) == []  # a second sweeper gets nothing
    assert r.zscore(ic.IDLE_ZSET_KEY, "fresh") == 95.0


def test_zero_idle_disables_and_env_parsing(monkeypatch):
    r = fakeredis.FakeRedis()
    ic.mark_active(r, "t", None, "c", now=0.0)
    assert ic.claim_idle(r, idle=0, now=10_000.0) == []
    monkeypatch.setenv("SPARKY_COMPILE_IDLE_SECONDS", "0")
    assert ic.idle_seconds() == 0
    monkeypatch.setenv("SPARKY_COMPILE_IDLE_SECONDS", "junk")
    assert ic.idle_seconds() == ic.DEFAULT_IDLE_SECONDS
    monkeypatch.delenv("SPARKY_COMPILE_IDLE_SECONDS")
    assert ic.idle_seconds() == 60


async def test_sweep_enqueues_idle_threads_with_their_metadata():
    r = fakeredis.FakeRedis()
    ic.mark_active(r, "t1", "u1", "c1", mode="chat", now=0.0)
    calls = []

    async def enqueue(*args):
        calls.append(args)
        return True

    assert await ic.sweep_idle(r, enqueue, idle=60, now=100.0) == 1
    assert calls == [("t1", "c1", "chat", "u1")]
    assert await ic.sweep_idle(r, enqueue, idle=60, now=100.0) == 0


async def test_failed_enqueue_is_retried_by_the_next_sweep(caplog):
    r = fakeredis.FakeRedis()
    ic.mark_active(r, "t1", "u1", "c1", now=0.0)

    async def down(*args):
        return False

    with caplog.at_level("WARNING"):
        assert await ic.sweep_idle(r, down, idle=60, now=100.0) == 0
    assert "enqueue failed" in caplog.text
    assert r.zscore(ic.IDLE_ZSET_KEY, "t1") is not None

    sent = []

    async def up(*args):
        sent.append(args)
        return True

    assert await ic.sweep_idle(r, up, idle=60, now=time_after(r)) == 1
    assert sent[0][1] == "c1"


def time_after(r) -> float:
    return r.zscore(ic.IDLE_ZSET_KEY, "t1") + 61


def test_marker_without_checkpoint_is_dropped(caplog):
    r = fakeredis.FakeRedis()
    r.zadd(ic.IDLE_ZSET_KEY, {"t1": 0})
    with caplog.at_level("WARNING"):
        assert ic.claim_idle(r, idle=60, now=100.0) == []
    assert "no checkpoint" in caplog.text
    assert r.zscore(ic.IDLE_ZSET_KEY, "t1") is None


# -- retries: the marker is a lease, bounded attempts -------------------------------


def test_claim_leases_the_marker_so_a_crash_before_enqueue_loses_nothing():
    r = fakeredis.FakeRedis()
    ic.mark_active(r, "t1", "u1", "c1", now=0.0)
    (meta,) = ic.claim_idle(r, idle=60, now=100.0)
    assert meta["attempt"] == 1
    # the worker "crashed" here: no enqueue, no completion. The marker is still
    # there, not claimable right away (another sweeper would double-enqueue)...
    assert r.hget(ic.IDLE_META_KEY, "t1") is not None
    assert ic.claim_idle(r, idle=60, now=101.0) == []
    # ...and becomes due again after the retry delay.
    (again,) = ic.claim_idle(r, idle=60, now=100.0 + ic.retry_delay() + 1)
    assert again["thread_id"] == "t1" and again["attempt"] == 2


def test_gives_up_after_bounded_attempts_with_a_warning(caplog, monkeypatch):
    monkeypatch.setenv("SPARKY_COMPILE_MAX_ATTEMPTS", "3")
    r = fakeredis.FakeRedis()
    ic.mark_active(r, "t1", "u1", "c1", now=0.0)
    now = 100.0
    for attempt in (1, 2, 3):
        (meta,) = ic.claim_idle(r, idle=60, now=now)
        assert meta["attempt"] == attempt
        now += ic.retry_delay() + 1
    with caplog.at_level("WARNING"):
        assert ic.claim_idle(r, idle=60, now=now) == []
    assert "abandoned after 3 attempts" in caplog.text
    assert r.zscore(ic.IDLE_ZSET_KEY, "t1") is None
    assert not r.exists(ic.ATTEMPTS_KEY_PREFIX + "t1")
    # a new turn starts afresh
    ic.mark_active(r, "t1", "u1", "c9", now=now)
    assert ic.claim_idle(r, idle=60, now=now + 61)[0]["attempt"] == 1


def test_complete_clears_marker_unless_newer_turns_arrived():
    r = fakeredis.FakeRedis()
    ic.mark_active(r, "t1", "u1", "c1", now=0.0)
    ic.complete(r, "t1", "c1")
    assert r.zscore(ic.IDLE_ZSET_KEY, "t1") is None

    ic.mark_active(r, "t1", "u1", "c2", now=0.0)  # a newer turn marked meanwhile
    ic.complete(r, "t1", "c1")
    assert r.zscore(ic.IDLE_ZSET_KEY, "t1") is not None


def test_failed_compile_without_a_marker_is_retried_with_bounded_attempts(caplog, monkeypatch):
    monkeypatch.setenv("SPARKY_COMPILE_MAX_ATTEMPTS", "3")
    r = fakeredis.FakeRedis()
    # the every-N-turns compile failed: no marker existed, schedule_retry makes one
    assert ic.schedule_retry(r, "t1", "u1", "c1")
    assert r.zscore(ic.IDLE_ZSET_KEY, "t1") is not None
    # a marker already present (counted by the sweeper) is not counted twice
    (meta,) = ic.claim_idle(r, idle=60, now=r.zscore(ic.IDLE_ZSET_KEY, "t1") + 61)
    assert meta["attempt"] == 2
    assert ic.schedule_retry(r, "t1", "u1", "c1")
    assert int(r.get(ic.ATTEMPTS_KEY_PREFIX + "t1")) == 2
    r.zrem(ic.IDLE_ZSET_KEY, "t1")
    r.set(ic.ATTEMPTS_KEY_PREFIX + "t1", 2)
    with caplog.at_level("WARNING"):
        assert ic.schedule_retry(r, "t1", "u1", "c1") is False
    assert "giving up" in caplog.text
    assert r.zscore(ic.IDLE_ZSET_KEY, "t1") is None


async def test_sweep_keeps_the_marker_when_enqueue_fails_and_clears_nothing_early():
    r = fakeredis.FakeRedis()
    ic.mark_active(r, "t1", "u1", "c1", now=0.0)

    async def up(*args):
        return True

    assert await ic.sweep_idle(r, up, idle=60, now=100.0) == 1
    # enqueued is not completed: the marker stays until a compile succeeds
    assert r.zscore(ic.IDLE_ZSET_KEY, "t1") is not None
