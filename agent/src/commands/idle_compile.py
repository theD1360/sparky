"""Compile a chat once it has gone quiet.

Compiling every N turns misses the tail of a conversation (and short chats
entirely), so each turn that did not trigger a compile leaves a marker here:
a sorted set of ``thread_id -> last activity`` plus the data the compile needs
(user and the checkpoint reached). The worker sweeps the set; threads idle for
``SPARKY_COMPILE_IDLE_SECONDS`` (default 60, 0 disables) are enqueued as an
ordinary incremental ``CompileGraphCommand`` (the per-thread cursor guarantees
nothing is compiled twice). A turn that triggers a compile clears the marker.

The marker doubles as the retry record. Claiming a thread does NOT delete its
marker: it pushes the due time out by ``SPARKY_COMPILE_RETRY_DELAY_SECONDS``
(a lease) and counts an attempt in Redis. The marker is removed only when a
compile of that checkpoint succeeds (``complete``), so a worker crash between
claim and enqueue, an enqueue failure, or a failed compile all come back at a
later sweep. After ``SPARKY_COMPILE_MAX_ATTEMPTS`` (default 3) the thread is
dropped with a warning until its next turn creates a fresh marker.

All functions take a sync Redis client and are plain blocking calls: callers on
an event loop run them with ``asyncio.to_thread``.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Awaitable, Callable, List, Optional

logger = logging.getLogger(__name__)

IDLE_ZSET_KEY = "sparky:compile:idle"
IDLE_META_KEY = "sparky:compile:idle:meta"
DEFAULT_IDLE_SECONDS = 60.0
DEFAULT_SWEEP_BATCH = 20
ATTEMPTS_KEY_PREFIX = "sparky:compile:attempts:"
ATTEMPTS_TTL_SECONDS = 24 * 3600
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_RETRY_DELAY_SECONDS = 120.0


def idle_seconds() -> float:
    raw = (os.getenv("SPARKY_COMPILE_IDLE_SECONDS") or "").strip()
    try:
        return max(0.0, float(raw)) if raw else DEFAULT_IDLE_SECONDS
    except ValueError:
        return DEFAULT_IDLE_SECONDS


def max_attempts() -> int:
    raw = (os.getenv("SPARKY_COMPILE_MAX_ATTEMPTS") or "").strip()
    try:
        return max(1, int(raw)) if raw else DEFAULT_MAX_ATTEMPTS
    except ValueError:
        return DEFAULT_MAX_ATTEMPTS


def retry_delay() -> float:
    raw = (os.getenv("SPARKY_COMPILE_RETRY_DELAY_SECONDS") or "").strip()
    try:
        return max(0.0, float(raw)) if raw else DEFAULT_RETRY_DELAY_SECONDS
    except ValueError:
        return DEFAULT_RETRY_DELAY_SECONDS


def _decode(value: Any) -> Optional[str]:
    if value is None:
        return None
    return value.decode() if isinstance(value, bytes) else str(value)


def _due_score(delay: float, now: Optional[float] = None) -> float:
    """Zset score that becomes claimable ``delay`` seconds from ``now``."""
    base = now if now is not None else time.time()
    return base + max(0.0, delay) - idle_seconds()


def mark_active(
    redis: Any,
    thread_id: str,
    user_id: Optional[str],
    checkpoint_id: str,
    mode: str = "chat",
    now: Optional[float] = None,
) -> None:
    """Record that ``thread_id`` has un-compiled turns up to ``checkpoint_id``.

    New activity is a fresh chance: it resets the thread's attempt count.
    """
    redis.delete(f"{ATTEMPTS_KEY_PREFIX}{thread_id}")
    redis.hset(
        IDLE_META_KEY,
        thread_id,
        json.dumps({"user_id": user_id, "checkpoint_id": checkpoint_id, "mode": mode}),
    )
    redis.zadd(IDLE_ZSET_KEY, {thread_id: now if now is not None else time.time()})


def defer(
    redis: Any,
    thread_id: str,
    user_id: Optional[str],
    checkpoint_id: str,
    mode: str = "chat",
    delay: Optional[float] = None,
) -> None:
    """Have a later sweep (re)compile this checkpoint after ``delay`` seconds.

    Used when a compile could not run now (lock held, budget used up, more
    chunks left, or it failed). Does not count as an attempt by itself and
    never resets the attempt count.
    """
    delay = retry_delay() if delay is None else delay
    redis.hset(
        IDLE_META_KEY,
        thread_id,
        json.dumps({"user_id": user_id, "checkpoint_id": checkpoint_id, "mode": mode}),
    )
    redis.zadd(IDLE_ZSET_KEY, {thread_id: _due_score(delay)})


def schedule_retry(
    redis: Any,
    thread_id: str,
    user_id: Optional[str],
    checkpoint_id: str,
    mode: str = "chat",
) -> bool:
    """Retry a compile that failed. Returns False when no retry is left.

    A marker already present was counted when the sweeper claimed it; a failure
    of a compile that did not come from the sweeper (the every-N-turns trigger)
    counts as the first attempt here.
    """
    if redis.zscore(IDLE_ZSET_KEY, thread_id) is None:
        key = f"{ATTEMPTS_KEY_PREFIX}{thread_id}"
        attempts = int(redis.incr(key))
        redis.expire(key, ATTEMPTS_TTL_SECONDS)
        if attempts >= max_attempts():
            logger.warning(
                "Compile of thread=%s failed %d time(s); giving up until the next "
                "turn",
                thread_id,
                attempts,
            )
            redis.delete(key)
            return False
    defer(redis, thread_id, user_id, checkpoint_id, mode)
    return True


def complete(redis: Any, thread_id: str, checkpoint_id: Optional[str] = None) -> None:
    """A compile succeeded: reset its attempts and drop its marker.

    The marker is kept when it records a NEWER checkpoint than the one compiled
    (turns arrived meanwhile), so those turns are still swept.
    """
    redis.delete(f"{ATTEMPTS_KEY_PREFIX}{thread_id}")
    raw = redis.hget(IDLE_META_KEY, thread_id)
    if raw and checkpoint_id:
        try:
            marked = json.loads(raw).get("checkpoint_id")
        except ValueError:
            marked = None
        if marked and marked != checkpoint_id:
            return
    clear(redis, thread_id)


def clear(redis: Any, *thread_ids: str) -> None:
    """Forget the marker of these threads (compiled, or the chat was deleted)."""
    if not thread_ids:
        return
    redis.zrem(IDLE_ZSET_KEY, *thread_ids)
    redis.hdel(IDLE_META_KEY, *thread_ids)


def claim_idle(
    redis: Any,
    *,
    idle: Optional[float] = None,
    limit: int = DEFAULT_SWEEP_BATCH,
    now: Optional[float] = None,
) -> List[dict]:
    """Take (lease) the threads idle for at least ``idle`` seconds.

    The claim is a compare-and-set of the thread's score inside a WATCHed
    transaction, so several workers sweeping at once never take the same
    thread. The marker stays, due again after the retry delay, until a compile
    succeeds; each claim counts an attempt and the thread is dropped (with a
    warning) once ``max_attempts()`` is exceeded.
    """
    from redis.exceptions import WatchError

    idle = idle_seconds() if idle is None else idle
    if idle <= 0:
        return []
    current = now if now is not None else time.time()
    cutoff = current - idle
    threads = redis.zrangebyscore(IDLE_ZSET_KEY, "-inf", cutoff, start=0, num=limit)
    claimed: List[dict] = []
    for raw in threads:
        thread_id = _decode(raw)
        try:
            with redis.pipeline() as pipe:
                pipe.watch(IDLE_ZSET_KEY)
                score = pipe.zscore(IDLE_ZSET_KEY, thread_id)
                if score is None or score > cutoff:
                    pipe.unwatch()
                    continue
                pipe.multi()
                pipe.zadd(
                    IDLE_ZSET_KEY,
                    {thread_id: current + retry_delay() - idle},
                )
                pipe.execute()
        except WatchError:
            continue  # another sweeper got it, or the set changed: next sweep
        meta_raw = redis.hget(IDLE_META_KEY, thread_id)
        try:
            meta = json.loads(meta_raw) if meta_raw else {}
        except ValueError:
            meta = {}
        if not meta.get("checkpoint_id"):
            logger.warning(
                "Idle compile for thread %s dropped: no checkpoint recorded", thread_id
            )
            clear(redis, thread_id)
            continue
        key = f"{ATTEMPTS_KEY_PREFIX}{thread_id}"
        attempts = int(redis.incr(key))
        redis.expire(key, ATTEMPTS_TTL_SECONDS)
        if attempts > max_attempts():
            logger.warning(
                "Idle compile for thread=%s abandoned after %d attempts; it will be "
                "retried after the chat's next turn",
                thread_id,
                attempts - 1,
            )
            clear(redis, thread_id)
            redis.delete(key)
            continue
        meta["thread_id"] = thread_id
        meta["attempt"] = attempts
        claimed.append(meta)
    return claimed


async def sweep_idle(
    redis: Any,
    enqueue: Optional[Callable[..., Awaitable[bool]]] = None,
    *,
    idle: Optional[float] = None,
    now: Optional[float] = None,
) -> int:
    """Enqueue a compile for every idle thread; returns how many were enqueued.

    The marker stays until a compile succeeds, so a failed enqueue (or a crash
    right here) is retried by a later sweep.
    """
    import asyncio

    if enqueue is None:
        from commands.enqueue import enqueue_graph_compile

        enqueue = enqueue_graph_compile
    claimed = await asyncio.to_thread(claim_idle, redis, idle=idle, now=now)
    sent = 0
    for meta in claimed:
        thread_id = meta["thread_id"]
        ok = await enqueue(
            thread_id,
            meta["checkpoint_id"],
            meta.get("mode") or "chat",
            meta.get("user_id"),
        )
        if ok:
            sent += 1
            logger.info(
                "Idle compile enqueued thread=%s checkpoint=%s user=%s",
                thread_id,
                meta["checkpoint_id"],
                meta.get("user_id"),
            )
        else:
            # The marker is still in place (leased): a later sweep retries it.
            logger.warning(
                "Idle compile enqueue failed for thread=%s (attempt %s); will retry",
                thread_id,
                meta.get("attempt"),
            )
    return sent
