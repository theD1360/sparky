"""Durable LangGraph checkpoints stored in PostgreSQL.

LangGraph owns its own tables (``checkpoints``, ``checkpoint_blobs``,
``checkpoint_writes`` and ``checkpoint_migrations``); they are deliberately NOT
managed by Alembic. ``AsyncPostgresSaver.setup()`` runs its own migrations and
issues statements (e.g. ``CREATE INDEX CONCURRENTLY``) that cannot run inside
an Alembic transaction, so it is called *after* ``alembic upgrade head`` (see
``cli/db.py``) and again, idempotently, at server/worker startup.

A process-wide pool/saver singleton is kept per running event loop: the worker
and server each run one loop, while tests create fresh loops, so the singleton
is rebuilt whenever the stored loop differs or has been closed.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Optional

import psycopg.errors

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

logger = logging.getLogger(__name__)

_SQLALCHEMY_PREFIXES = (
    "postgresql+psycopg://",
    "postgresql+psycopg2://",
    "postgresql+asyncpg://",
)

_pool: Optional[AsyncConnectionPool] = None
_saver: Optional[AsyncPostgresSaver] = None
_loop: Optional[asyncio.AbstractEventLoop] = None
_lock: Optional[asyncio.Lock] = None
_lock_loop: Optional[asyncio.AbstractEventLoop] = None
# True once ``setup()`` has succeeded for the *current* saver; reset whenever
# the saver is recreated or discarded.
_setup_done: bool = False

# Fixed bigint key for the Postgres session-level advisory lock that serialises
# LangGraph's own migrations across processes (server, workers, ``db migrate``).
_SETUP_ADVISORY_LOCK_KEY = 0x5350524B43484B50  # "SPRKCHKP"
_DEFAULT_POOL_TIMEOUT = 30.0


def is_postgres_configured() -> bool:
    """True when ``SPARKY_DB_URL`` points at PostgreSQL."""
    url = os.getenv("SPARKY_DB_URL") or ""
    return url.startswith(("postgresql://", "postgres://", *_SQLALCHEMY_PREFIXES))


def get_checkpoint_db_url() -> str:
    """Return a plain libpq ``postgresql://`` URL derived from ``SPARKY_DB_URL``."""
    url = os.getenv("SPARKY_DB_URL")
    if not url:
        raise RuntimeError(
            "SPARKY_DB_URL is not set; LangGraph checkpoints require PostgreSQL."
        )
    for prefix in _SQLALCHEMY_PREFIXES:
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix):]
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return url
    raise RuntimeError(
        "SPARKY_DB_URL must be a PostgreSQL URL for LangGraph checkpoints "
        f"(got scheme {url.split(':', 1)[0]!r})."
    )


def _get_lock(loop: asyncio.AbstractEventLoop) -> asyncio.Lock:
    global _lock, _lock_loop
    if _lock is None or _lock_loop is not loop:
        _lock = asyncio.Lock()
        _lock_loop = loop
    return _lock


async def get_checkpointer(timeout: float | None = None) -> AsyncPostgresSaver:
    """Return the process-wide ``AsyncPostgresSaver`` (created lazily).

    Does not guarantee the tables exist; use ``ensure_checkpointer_ready()``
    before using the saver. ``timeout`` bounds how long a connection checkout
    waits (default 30s) for the pool created by this call.
    """
    global _pool, _saver, _loop, _setup_done
    loop = asyncio.get_running_loop()
    if _saver is not None and _loop is loop and not loop.is_closed():
        return _saver
    async with _get_lock(loop):
        if _saver is not None and _loop is loop and not loop.is_closed():
            return _saver
        # Stale singleton from a different/closed loop: drop it without
        # closing. Its pool's workers and connections belong to the old loop,
        # so they cannot be awaited from this one.
        _pool = _saver = _loop = None
        _setup_done = False
        pool = AsyncConnectionPool(
            conninfo=get_checkpoint_db_url(),
            open=False,
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,
                "row_factory": dict_row,
            },
            min_size=1,
            # >= 2: setup() holds one connection for the advisory lock and
            # uses another to run migrations.
            max_size=max(2, int(os.getenv("SPARKY_CHECKPOINT_POOL_SIZE") or 5)),
            timeout=timeout if timeout is not None else _DEFAULT_POOL_TIMEOUT,
        )
        await pool.open()
        _pool, _saver, _loop = pool, AsyncPostgresSaver(pool), loop
        return _saver


async def _discard_checkpointer() -> None:
    """Close and forget the pool/saver after a failure so the next call is clean."""
    global _pool, _saver, _loop, _setup_done
    pool, loop = _pool, _loop
    _pool = _saver = _loop = None
    _setup_done = False
    if pool is not None and loop is asyncio.get_running_loop():
        try:
            await pool.close(timeout=2.0)
        except BaseException as e:  # noqa: BLE001 - best effort, incl. cancellation
            logger.debug("Closing failed checkpoint pool: %s", e)


async def _run_setup(saver: AsyncPostgresSaver, pool: AsyncConnectionPool) -> None:
    """Run ``saver.setup()`` under a cross-process advisory lock."""
    async with pool.connection() as lock_conn:
        # Poll pg_try_advisory_lock instead of blocking in pg_advisory_lock:
        # a waiter sitting in a running statement holds a virtual xid, which
        # would stall the lock holder's CREATE INDEX CONCURRENTLY (deadlock).
        while True:
            cur = await lock_conn.execute(
                "SELECT pg_try_advisory_lock(%s) AS locked",
                (_SETUP_ADVISORY_LOCK_KEY,),
            )
            row = await cur.fetchone()
            if row and row["locked"]:
                break
            await asyncio.sleep(0.2)
        try:
            try:
                await saver.setup()
            except psycopg.errors.UniqueViolation:
                # Another process won the race despite the lock (e.g. a
                # process that does not take it); setup is idempotent.
                logger.info("Checkpoint setup raced with another process; retrying")
                await saver.setup()
        finally:
            try:
                await lock_conn.execute(
                    "SELECT pg_advisory_unlock(%s)", (_SETUP_ADVISORY_LOCK_KEY,)
                )
            except Exception as e:  # lock is released when the session ends anyway
                logger.debug("Advisory unlock failed: %s", e)


async def _setup_checkpointer(timeout: float | None) -> AsyncPostgresSaver:
    global _setup_done
    saver = await get_checkpointer(timeout)
    if not _setup_done:
        pool = _pool
        assert pool is not None
        await _run_setup(saver, pool)
        _setup_done = True
        pool.timeout = _DEFAULT_POOL_TIMEOUT
        logger.info("LangGraph checkpoint tables ready")
    return saver


async def setup_checkpointer(timeout: float | None = None) -> None:
    """Create/upgrade LangGraph's checkpoint tables (idempotent, retryable).

    Runs ``setup()`` only if it has not already succeeded for the current
    saver. With ``timeout`` the whole operation (connect + setup) is bounded
    by ``asyncio.wait_for``. On any failure the pool is closed and discarded so
    a later call starts from scratch.
    """
    try:
        if timeout is not None:
            await asyncio.wait_for(_setup_checkpointer(timeout), timeout)
        else:
            await _setup_checkpointer(None)
    except BaseException:
        await _discard_checkpointer()
        raise


async def ensure_checkpointer_ready() -> AsyncPostgresSaver:
    """Return the saver after making sure ``setup()`` has succeeded."""
    await setup_checkpointer()
    saver = _saver
    assert saver is not None
    return saver


async def close_checkpointer() -> None:
    """Close the pool and clear the singleton."""
    global _pool, _saver, _loop, _setup_done
    pool, loop = _pool, _loop
    _pool = _saver = _loop = None
    _setup_done = False
    if pool is not None and loop is asyncio.get_running_loop():
        await pool.close()
