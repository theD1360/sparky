"""Schedule validation and next-run computation (pure, no database)."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from services import schedule_math as sm

UTC = timezone.utc


def cron(expr, tz="UTC"):
    return sm.normalize_schedule({"kind": "cron", "cron": expr, "timezone": tz})


def utc(*a):
    return datetime(*a, tzinfo=UTC)


# -- cron, time zones, DST ---------------------------------------------------------


def test_cron_runs_in_the_task_time_zone():
    nxt = sm.next_run(cron("0 9 * * *", "Europe/Madrid"), utc(2026, 1, 10, 0, 0))
    assert nxt == utc(2026, 1, 10, 8, 0)  # 09:00 CET = 08:00 UTC
    nxt = sm.next_run(cron("0 9 * * *", "Europe/Madrid"), utc(2026, 7, 10, 0, 0))
    assert nxt == utc(2026, 7, 10, 7, 0)  # 09:00 CEST = 07:00 UTC


def test_next_run_is_strictly_after():
    sched = cron("0 * * * *")
    assert sm.next_run(sched, utc(2026, 1, 1, 10, 0)) == utc(2026, 1, 1, 11, 0)


def test_dst_gap_runs_shifted_forward_once():
    # US spring forward 2026-03-08: 02:00-03:00 does not exist in New York.
    sched = cron("30 2 * * *", "America/New_York")
    after = utc(2026, 3, 8, 0, 0)
    first = sm.next_run(sched, after)
    assert first.astimezone(ZoneInfo("America/New_York")).strftime("%H:%M") == "03:30"
    # and the next day is the normal 02:30 again, one fire per day
    second = sm.next_run(sched, first)
    assert second.astimezone(ZoneInfo("America/New_York")).strftime("%m-%d %H:%M") == "03-09 02:30"


def test_dst_gap_never_produces_a_duplicate_fire():
    sched = cron("0,30 * * * *", "America/New_York")
    fires = sm.upcoming(sched, 12, utc(2026, 3, 8, 5, 0))
    assert fires == sorted(set(fires))
    assert all((b - a) >= timedelta(minutes=30) for a, b in zip(fires, fires[1:]))


def test_dst_overlap_runs_once_at_the_first_occurrence():
    # US fall back 2026-11-01: 01:30 happens twice in New York.
    sched = cron("30 1 * * *", "America/New_York")
    fires = sm.upcoming(sched, 3, utc(2026, 11, 1, 0, 0))
    local = [f.astimezone(ZoneInfo("America/New_York")) for f in fires]
    assert [f.strftime("%m-%d %H:%M") for f in local] == ["11-01 01:30", "11-02 01:30", "11-03 01:30"]
    assert fires[0] == utc(2026, 11, 1, 5, 30)  # first occurrence (EDT, UTC-4)


# -- validation ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "expr", ["* * * * * *", "*/5 * * *", "@daily", "", "60 * * * *", "a b c d e", "0 0 * * * 2030"]
)
def test_only_valid_five_field_cron_is_accepted(expr):
    with pytest.raises(ValueError):
        sm.validate_cron(expr)


def test_five_field_cron_is_normalised():
    assert sm.validate_cron("  0   9 * *  1-5 ") == "0 9 * * 1-5"


def test_unknown_time_zone_is_rejected():
    with pytest.raises(ValueError, match="time zone"):
        sm.normalize_schedule({"kind": "cron", "cron": "0 9 * * *", "timezone": "Mars/Base"})


def test_unknown_kind_is_rejected():
    with pytest.raises(ValueError):
        sm.normalize_schedule({"kind": "weekly"})


def test_a_bare_string_is_a_cron_schedule():
    assert sm.normalize_schedule("0 9 * * *")["kind"] == "cron"


def test_min_interval_rejects_frequent_cron(monkeypatch):
    monkeypatch.delenv("SPARKY_SCHED_MIN_INTERVAL_SECONDS", raising=False)
    with pytest.raises(ValueError, match="too often"):
        sm.check_min_interval(cron("*/5 * * * *"))
    with pytest.raises(ValueError, match="too often"):
        sm.check_min_interval(cron("0,10 * * * *"))  # gaps of 10 and 50 minutes
    sm.check_min_interval(cron("*/15 * * * *"))
    sm.check_min_interval(cron("0 9 * * 1-5"))


def test_min_interval_applies_to_intervals(monkeypatch):
    monkeypatch.delenv("SPARKY_SCHED_MIN_INTERVAL_SECONDS", raising=False)
    with pytest.raises(ValueError, match="at least 900"):
        sm.check_min_interval({"kind": "interval", "interval_seconds": 600, "timezone": "UTC"})
    sm.check_min_interval({"kind": "interval", "interval_seconds": 900, "timezone": "UTC"})


def test_min_interval_is_configurable(monkeypatch):
    monkeypatch.setenv("SPARKY_SCHED_MIN_INTERVAL_SECONDS", "60")
    sm.check_min_interval(cron("*/5 * * * *"))


# -- once ---------------------------------------------------------------------------


def test_once_fires_at_run_at_then_never():
    run_at = utc(2026, 6, 1, 12, 0)
    sched = sm.normalize_schedule({"kind": "once", "run_at": run_at.isoformat(), "timezone": "UTC"})
    assert sm.next_run(sched, run_at - timedelta(minutes=1)) == run_at
    assert sm.next_run(sched, run_at) is None


def test_once_naive_run_at_is_read_in_the_task_zone():
    sched = sm.normalize_schedule(
        {"kind": "once", "run_at": "2026-06-01T09:00:00", "timezone": "Europe/Madrid"}
    )
    assert sched["run_at"] == utc(2026, 6, 1, 7, 0)


def test_once_in_the_past_is_rejected():
    sched = sm.normalize_schedule({"kind": "once", "run_at": "2020-01-01T00:00:00Z"})
    with pytest.raises(ValueError, match="future"):
        sm.check_once_in_future(sched)


# -- interval -----------------------------------------------------------------------


def test_interval_is_anchored_to_the_previous_scheduled_time():
    sched = {"kind": "interval", "interval_seconds": 3600, "timezone": "UTC"}
    anchor = utc(2026, 1, 1, 10, 0)
    # the sweep ran 20 minutes late: the next run keeps the :00 grid
    assert sm.next_run(sched, utc(2026, 1, 1, 10, 20), anchor=anchor) == utc(2026, 1, 1, 11, 0)
    # many intervals missed: next is the first grid point after now
    assert sm.next_run(sched, utc(2026, 1, 1, 15, 5), anchor=anchor) == utc(2026, 1, 1, 16, 0)


def test_interval_without_anchor_is_now_plus_interval():
    sched = {"kind": "interval", "interval_seconds": 900, "timezone": "UTC"}
    now = utc(2026, 1, 1, 10, 0)
    assert sm.next_run(sched, now) == utc(2026, 1, 1, 10, 15)


@pytest.mark.parametrize("bad", [0, -5, "x", None, True])
def test_interval_seconds_must_be_a_positive_integer(bad):
    with pytest.raises(ValueError):
        sm.normalize_schedule({"kind": "interval", "interval_seconds": bad})


# -- descriptions and preview -------------------------------------------------------


def test_human_schedule():
    assert sm.human_schedule(cron("0 9 * * 1-5", "Europe/Madrid")) == "Weekdays at 09:00 (Europe/Madrid)"
    assert sm.human_schedule(cron("30 8 * * *")) == "Daily at 08:30 (UTC)"
    assert sm.human_schedule(cron("0 7 * * 1")) == "Weekly on Monday at 07:00 (UTC)"
    assert sm.human_schedule({"kind": "interval", "interval_seconds": 7200, "timezone": "UTC"}) == "Every 2 hours"


def test_upcoming_lists_consecutive_runs():
    fires = sm.upcoming(cron("0 9 * * *"), 3, utc(2026, 1, 1, 10, 0))
    assert fires == [utc(2026, 1, 2, 9, 0), utc(2026, 1, 3, 9, 0), utc(2026, 1, 4, 9, 0)]
