"""Schedule validation and next-run computation for scheduled tasks.

Three schedule kinds, all evaluated in the task's IANA time zone and returned as
timezone-aware UTC datetimes:

* ``cron``: a standard 5-field expression (no seconds field, no ``@daily`` aliases).
* ``once``: a single ``run_at`` instant.
* ``interval``: every ``interval_seconds``, anchored to the previous scheduled time.

Daylight saving: cron expressions are matched against local wall-clock time. A wall
time that does not exist (spring-forward gap) runs shifted forward by the length of
the gap (02:30 becomes 03:30); a wall time that exists twice (fall-back overlap) runs
once, at its first occurrence. Fires are strictly increasing, so a gap never produces
a duplicate.

Environment: ``SPARKY_SCHED_MIN_INTERVAL_SECONDS`` (default 900) is the smallest
allowed gap between runs.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter

KINDS = ("cron", "once", "interval")
DEFAULT_MIN_INTERVAL_SECONDS = 900
MAX_CRON_CHARS = 120
MAX_INTERVAL_SECONDS = 366 * 24 * 3600
_FIRES_CHECKED = 5
_MAX_ITERATIONS = 800
# A shifted gap time can land later than the wall clock of "after"; look back this far.
_LOOKBACK = timedelta(hours=3)
UTC = timezone.utc


def min_interval_seconds() -> int:
    raw = (os.getenv("SPARKY_SCHED_MIN_INTERVAL_SECONDS") or "").strip()
    try:
        return max(1, int(raw)) if raw else DEFAULT_MIN_INTERVAL_SECONDS
    except ValueError:
        return DEFAULT_MIN_INTERVAL_SECONDS


def utcnow() -> datetime:
    return datetime.now(UTC)


def aware(value: datetime, tz: Optional[ZoneInfo] = None) -> datetime:
    """``value`` as an aware datetime (naive values are read in ``tz``, default UTC)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=tz or UTC)
    return value


def parse_timezone(name: Optional[str]) -> ZoneInfo:
    """The IANA zone ``name`` (``ValueError`` for an unknown one)."""
    name = (name or "UTC").strip() or "UTC"
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError(f"unknown time zone {name!r}")


def validate_cron(expr: Any) -> str:
    """Normalise a 5-field cron expression (``ValueError`` when invalid)."""
    if not isinstance(expr, str) or not expr.strip():
        raise ValueError("cron expression is required")
    expr = " ".join(expr.split())
    if len(expr) > MAX_CRON_CHARS:
        raise ValueError("cron expression is too long")
    if len(expr.split(" ")) != 5:
        raise ValueError(
            "cron expression must have exactly 5 fields: minute hour day month weekday"
        )
    if not croniter.is_valid(expr):
        raise ValueError(f"invalid cron expression {expr!r}")
    return expr


def _next_cron(expr: str, tz: ZoneInfo, after: datetime) -> datetime:
    """First fire of ``expr`` (wall-clock in ``tz``) strictly after the instant ``after``."""
    after = aware(after).astimezone(UTC)
    start = (after.astimezone(tz) - _LOOKBACK).replace(tzinfo=None)
    walker = croniter(expr, start)
    for _ in range(_MAX_ITERATIONS):
        wall = walker.get_next(datetime)
        candidate = wall.replace(tzinfo=tz, fold=0).astimezone(UTC)
        if candidate > after:
            return candidate
    raise ValueError("cron expression never fires")


def _next_interval(anchor: datetime, seconds: int, after: datetime) -> datetime:
    anchor = aware(anchor).astimezone(UTC)
    after = aware(after).astimezone(UTC)
    if anchor > after:
        return anchor
    step = timedelta(seconds=seconds)
    steps = int((after - anchor) / step) + 1
    return anchor + steps * step


def next_run(
    schedule: Dict[str, Any],
    after: datetime,
    *,
    anchor: Optional[datetime] = None,
) -> Optional[datetime]:
    """The next run strictly after ``after`` (UTC), or ``None`` when there is none.

    ``schedule`` is the normalised dict (``kind``, ``cron``/``run_at``/
    ``interval_seconds``, ``timezone``). For ``interval`` the runs are
    ``anchor + k * interval``; the anchor defaults to ``after``.
    """
    kind = schedule["kind"]
    if kind == "cron":
        return _next_cron(schedule["cron"], parse_timezone(schedule.get("timezone")), after)
    if kind == "once":
        run_at = aware(schedule["run_at"]).astimezone(UTC)
        return run_at if run_at > aware(after).astimezone(UTC) else None
    if kind == "interval":
        base = anchor if anchor is not None else after
        if anchor is None:
            return aware(after).astimezone(UTC) + timedelta(seconds=schedule["interval_seconds"])
        return _next_interval(base, schedule["interval_seconds"], after)
    raise ValueError(f"unknown schedule kind {kind!r}")


def upcoming(schedule: Dict[str, Any], count: int, now: Optional[datetime] = None) -> List[datetime]:
    """Up to ``count`` upcoming runs starting from ``now``."""
    now = now or utcnow()
    out: List[datetime] = []
    cursor = now
    anchor = now if schedule["kind"] == "interval" else None
    for _ in range(count):
        nxt = next_run(schedule, cursor, anchor=anchor)
        if nxt is None:
            break
        out.append(nxt)
        cursor = nxt
    return out


def normalize_schedule(raw: Any, default_timezone: Optional[str] = None) -> Dict[str, Any]:
    """Validate a schedule spec and return it in canonical form.

    Accepts ``{kind, cron | run_at | interval_seconds, timezone}`` (the HTTP shape) or a
    bare cron string (the MCP shape). Raises ``ValueError`` with a user-facing message.
    Does not check the minimum interval (see :func:`check_min_interval`).
    """
    if isinstance(raw, str):
        raw = {"kind": "cron", "cron": raw}
    if not isinstance(raw, dict):
        raise ValueError("schedule must be an object")
    kind = raw.get("kind")
    if kind not in KINDS:
        raise ValueError(f"schedule.kind must be one of {', '.join(KINDS)}")
    tz_name = raw.get("timezone") or default_timezone or "UTC"
    tz = parse_timezone(tz_name)
    out: Dict[str, Any] = {"kind": kind, "timezone": tz.key}
    if kind == "cron":
        out["cron"] = validate_cron(raw.get("cron"))
    elif kind == "once":
        value = raw.get("run_at")
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                raise ValueError("schedule.run_at must be an ISO 8601 date and time")
        if not isinstance(value, datetime):
            raise ValueError("schedule.run_at is required for a one-time task")
        try:
            out["run_at"] = aware(value, tz).astimezone(UTC)
        except (OverflowError, ValueError):
            raise ValueError("schedule.run_at is out of range")
    else:
        seconds = raw.get("interval_seconds")
        if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds <= 0:
            raise ValueError("schedule.interval_seconds must be a positive integer")
        if seconds > MAX_INTERVAL_SECONDS:
            raise ValueError("schedule.interval_seconds must be at most 366 days")
        out["interval_seconds"] = seconds
    return out


def check_min_interval(schedule: Dict[str, Any], now: Optional[datetime] = None) -> None:
    """Reject schedules that fire more often than ``SPARKY_SCHED_MIN_INTERVAL_SECONDS``."""
    floor = min_interval_seconds()
    kind = schedule["kind"]
    if kind == "interval":
        if schedule["interval_seconds"] < floor:
            raise ValueError(f"interval must be at least {floor} seconds")
    elif kind == "cron":
        fires = upcoming(schedule, _FIRES_CHECKED, now)
        gaps = [(b - a).total_seconds() for a, b in zip(fires, fires[1:])]
        if gaps and min(gaps) < floor:
            raise ValueError(
                f"schedule runs too often: runs must be at least {floor // 60} minutes apart"
            )


def check_once_in_future(schedule: Dict[str, Any], now: Optional[datetime] = None) -> None:
    if schedule["kind"] == "once" and schedule["run_at"] <= (now or utcnow()):
        raise ValueError("schedule.run_at must be in the future")


def _fmt_interval(seconds: int) -> str:
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds % size == 0:
            n = seconds // size
            return f"every {unit}" if n == 1 else f"every {n} {unit}s"
    return f"every {seconds} seconds"


_WEEKDAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")


def _human_cron(expr: str) -> Optional[str]:
    minute, hour, dom, month, dow = expr.split(" ")
    if minute.isdigit() and hour.isdigit():
        at = f"{int(hour):02d}:{int(minute):02d}"
        if dom == "*" and month == "*":
            if dow == "*":
                return f"Daily at {at}"
            if dow in ("1-5", "MON-FRI"):
                return f"Weekdays at {at}"
            if dow.isdigit() and 0 <= int(dow) <= 7:
                return f"Weekly on {_WEEKDAYS[int(dow) % 7]} at {at}"
        if month == "*" and dow == "*" and dom.isdigit():
            return f"Monthly on day {int(dom)} at {at}"
    if expr.startswith("0 * * * *"):
        return "Hourly"
    return None


def human_schedule(schedule: Dict[str, Any]) -> str:
    """Short description of a normalised schedule, e.g. ``Weekdays at 09:00 (Europe/Madrid)``."""
    kind = schedule["kind"]
    tz = schedule.get("timezone") or "UTC"
    if kind == "interval":
        return _fmt_interval(schedule["interval_seconds"]).capitalize()
    if kind == "once":
        local = aware(schedule["run_at"]).astimezone(parse_timezone(tz))
        return f"Once on {local:%Y-%m-%d %H:%M} ({tz})"
    text = _human_cron(schedule["cron"])
    return f"{text} ({tz})" if text else f"Cron {schedule['cron']} ({tz})"
