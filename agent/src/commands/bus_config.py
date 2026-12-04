"""Shared command bus configuration (Redis-backed)."""

from __future__ import annotations

import logging
import os
from typing import Optional

from command_bus import CommandBus, Router
from command_bus.adapters import (
    RedisQueueAdapter,
    RedisResponseStore,
    migrate_redis_list_to_stream,
)

logger = logging.getLogger(__name__)

_router: Optional[Router] = None
_redis_client = None


def get_redis_url() -> str:
    return os.getenv("REDIS_URL", "redis://localhost:6379/0")


def get_redis_queue_name() -> str:
    return os.getenv("REDIS_QUEUE_NAME", "sparky:commands")


def get_redis_events_channel() -> str:
    return os.getenv("REDIS_EVENTS_CHANNEL", "sparky:events")


def get_response_ttl_seconds() -> int:
    return int(os.getenv("REDIS_COMMAND_BUS_RESPONSE_TTL_SECONDS", "3600"))


def get_visibility_timeout_seconds() -> int:
    """Seconds an un-acked stream entry stays claimed before another worker may reclaim it."""
    return int(os.getenv("REDIS_COMMAND_BUS_VISIBILITY_TIMEOUT_SECONDS", "900"))


def _ensure_router() -> Router:
    global _router
    if _router is None:
        _router = Router()
    return _router


def get_router() -> Router:
    """Return the shared command router with handlers registered."""
    from commands.handlers.register import register_handlers

    register_handlers()
    return _ensure_router()


def reset_redis_client() -> None:
    """Drop cached Redis client (e.g. after env override in worker)."""
    global _redis_client
    _redis_client = None


def get_redis_client():
    """Shared sync Redis client for queue, response store, and pub/sub."""
    global _redis_client
    if _redis_client is None:
        import redis

        _redis_client = redis.from_url(get_redis_url(), decode_responses=False)
    return _redis_client


def create_bus(queue_name: Optional[str] = None) -> CommandBus:
    """Create a Redis-backed command bus."""
    from commands.handlers.register import register_handlers

    register_handlers()
    router = _ensure_router()
    qn = queue_name or get_redis_queue_name()
    ttl = get_response_ttl_seconds()
    rc = get_redis_client()
    adapter = RedisQueueAdapter(
        redis_client=rc,
        queue_name=qn,
        default_visibility_timeout=get_visibility_timeout_seconds(),
    )
    response_store = RedisResponseStore(
        redis_client=rc,
        key_prefix=f"{qn}:response:",
        default_ttl_seconds=ttl,
    )
    logger.debug("Created Redis command bus queue=%s", qn)
    return CommandBus(
        queue_adapter=adapter,
        command_router=router,
        response_store=response_store,
        response_ttl_seconds=ttl,
    )


def migrate_legacy_list_queue(queue_name: Optional[str] = None) -> int:
    """Convert a pre-3.0 Redis List queue into the Stream that command-bus 3.x uses.

    A key can't be both a list and a stream, so entries are moved to a temp
    stream, the (now empty, auto-deleted) list key is freed, and the temp stream
    is renamed into place. If a producer already re-created the key as a stream
    in the meantime, the temp entries are appended to it instead.

    Returns the number of messages migrated (0 when the key is not a list).
    """
    rc = get_redis_client()
    qn = queue_name or get_redis_queue_name()
    key_type = rc.type(qn)
    if isinstance(key_type, bytes):
        key_type = key_type.decode("utf-8")
    if key_type != "list":
        return 0

    tmp = f"{qn}:list-migration"
    migrated = migrate_redis_list_to_stream(rc, qn, stream_key=tmp)
    if rc.exists(tmp) and not rc.renamenx(tmp, qn):
        for _entry_id, fields in rc.xrange(tmp):
            rc.xadd(qn, fields)
        rc.delete(tmp)
    logger.info("Migrated %d message(s) from Redis list %r to stream", migrated, qn)
    return migrated
