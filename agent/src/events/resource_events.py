"""Resource events: tiny "this resource changed" signals pushed to browser tabs.

Every mutation site calls :func:`emit_resource_event` after its database write has
committed. The event is published to Redis (channel ``REDIS_RESOURCE_EVENTS_CHANNEL``)
from whichever process made the change (chat server or worker); the chat server's
subscriber (``servers.chat.resource_events_subscriber``) turns it into a WebSocket frame
for the affected sockets. Clients refetch the resource through the authenticated HTTP API.

Events are invalidation signals only. They carry the resource kind, the action and an
id/name, never any content (no chat names, message text, emails, env values, tokens).
Delivery is at-most-once.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Optional, Set

from command_bus import EventMessage
from pydantic import field_validator, model_validator

logger = logging.getLogger(__name__)

RESOURCES = frozenset(
    {
        "chat",
        "chat_list",
        "mcp_server",
        "user",
        "env",
        "tool_cache",
        "knowledge",
        "oauth_app",
        "scheduled_task",
        "scheduled_task_run",
        "team",
        "team_member",
        "invite",
        "team_collection",
        "team_skill",
        "team_mcp_server",
        "team_knowledge",
    }
)
ACTIONS = frozenset(
    {"created", "updated", "deleted", "archived", "unarchived", "reloaded"}
)
SCOPES = frozenset({"user", "admin", "all"})  # "all": every connected user

# Users that are not real accounts; never notified.
SYNTHETIC_USER_IDS = frozenset({"agent", "default"})

# Keys allowed in a frame (the wire contract).
FRAME_KEYS = frozenset({"type", "data", "user_id", "chat_id"})
FRAME_DATA_KEYS = frozenset({"resource", "action", "id", "scope"})

_PUBLISH_TIMEOUT_SECONDS = 1.0


def get_resource_events_channel() -> str:
    return os.getenv("REDIS_RESOURCE_EVENTS_CHANNEL", "sparky:resource-events")


class ResourceEvent(EventMessage):
    """A validated resource-change signal (a ``command_bus.EventMessage``)."""

    resource: str
    action: str
    id: Optional[str] = None
    scope: str = "user"
    user_id: Optional[str] = None

    @field_validator("resource")
    @classmethod
    def _check_resource(cls, v: str) -> str:
        if v not in RESOURCES:
            raise ValueError(f"unknown resource {v!r}")
        return v

    @field_validator("action")
    @classmethod
    def _check_action(cls, v: str) -> str:
        if v not in ACTIONS:
            raise ValueError(f"unknown action {v!r}")
        return v

    @field_validator("scope")
    @classmethod
    def _check_scope(cls, v: str) -> str:
        if v not in SCOPES:
            raise ValueError(f"unknown scope {v!r}")
        return v

    @field_validator("id", mode="before")
    @classmethod
    def _coerce_id(cls, v: Any) -> Optional[str]:
        return None if v is None else str(v)

    @model_validator(mode="after")
    def _user_scope_needs_owner(self) -> "ResourceEvent":
        if self.scope == "user" and not self.user_id:
            raise ValueError("user-scoped events need a user_id")
        return self

    def to_frame(self, recipient_user_id: str) -> Dict[str, Any]:
        """The WebSocket frame for one recipient (see docs/core/ws_models.md)."""
        return {
            "type": "resource_event",
            "data": {
                "resource": self.resource,
                "action": self.action,
                "id": self.id,
                "scope": self.scope,
            },
            "user_id": recipient_user_id,
            "chat_id": None,
        }

    def to_wire(self) -> str:
        return self.model_dump_json()

    @classmethod
    def from_wire(cls, raw: str | bytes) -> "ResourceEvent":
        """Parse a published payload; raises ``ValueError`` on anything invalid."""
        return cls.model_validate_json(raw)


_client_lock = threading.Lock()
_publish_client: Any = None

# Publishing happens on ONE dedicated thread so a slow Redis can never occupy the
# default executor; at most _MAX_BACKLOG events wait for it (more are dropped).
_MAX_BACKLOG = 100
_CIRCUIT_OPEN_SECONDS = 10.0
_executor: Optional[ThreadPoolExecutor] = None
_pending_tasks: Set["asyncio.Task[None]"] = set()
_backlog = 0
_dropped = 0
_circuit_open_until = 0.0


def _now() -> float:
    return time.monotonic()


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    with _client_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="resource-events"
            )
        return _executor


def _get_publish_client() -> Any:
    """Sync Redis client with short timeouts so an outage never stalls a caller."""
    global _publish_client
    with _client_lock:
        if _publish_client is None:
            import redis

            from commands.bus_config import get_redis_url

            _publish_client = redis.from_url(
                get_redis_url(),
                socket_connect_timeout=_PUBLISH_TIMEOUT_SECONDS,
                socket_timeout=_PUBLISH_TIMEOUT_SECONDS,
            )
        return _publish_client


def reset_publish_client() -> None:
    """Forget the client and close it (a broken connection is not reused)."""
    global _publish_client
    with _client_lock:
        client, _publish_client = _publish_client, None
    if client is not None:
        try:
            client.close()
        except Exception:
            pass


def dropped_resource_events() -> int:
    """How many events were dropped (full backlog or open circuit) so far."""
    return _dropped


def _circuit_is_open() -> bool:
    return _now() < _circuit_open_until


def _publish_sync(event: ResourceEvent) -> None:
    _get_publish_client().publish(get_resource_events_channel(), event.to_wire())


class _CircuitOpen(Exception):
    pass


def _publish_in_thread(event: ResourceEvent) -> None:
    # Events queued before the circuit opened must not each wait out a timeout.
    if _circuit_is_open():
        raise _CircuitOpen()
    _publish_sync(event)


async def _publish_task(event: ResourceEvent) -> None:
    global _backlog, _dropped, _circuit_open_until
    try:
        if _circuit_is_open():
            _dropped += 1
            return
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(_get_executor(), _publish_in_thread, event)
        except asyncio.CancelledError:
            raise
        except _CircuitOpen:
            _dropped += 1
        except Exception as e:
            _dropped += 1
            if not _circuit_is_open():
                logger.warning(
                    "Resource event publish failed (%s: %s); pausing publishing for %.0fs",
                    type(e).__name__,
                    e,
                    _CIRCUIT_OPEN_SECONDS,
                )
            _circuit_open_until = _now() + _CIRCUIT_OPEN_SECONDS
            reset_publish_client()
    finally:
        _backlog -= 1


def _dispatch(event: ResourceEvent) -> None:
    """Schedule publishing of ``event`` (fire-and-forget; never raises)."""
    global _backlog, _dropped
    try:
        if _circuit_is_open() or _backlog >= _MAX_BACKLOG:
            _dropped += 1
            return
        loop = asyncio.get_running_loop()
        _backlog += 1
        task = loop.create_task(_publish_task(event))
        _pending_tasks.add(task)
        task.add_done_callback(_pending_tasks.discard)
    except Exception as e:  # pragma: no cover - defensive
        logger.warning("Dropped resource event: %s", e)


async def flush_resource_events() -> None:
    """Wait until every scheduled publish has finished (tests and shutdown)."""
    while _pending_tasks:
        await asyncio.gather(*list(_pending_tasks), return_exceptions=True)


async def emit_resource_event(
    resource: str,
    action: str,
    *,
    id: Optional[str] = None,
    user_id: Optional[str] = None,
    scope: str = "user",
) -> None:
    """Publish a resource event without delaying the caller. Never raises.

    Publishing is scheduled in the background (see :func:`flush_resource_events`); a
    Redis outage or bad input is logged and the event dropped.
    """
    try:
        if scope == "user" and user_id in SYNTHETIC_USER_IDS:
            return
        event = ResourceEvent(
            resource=resource, action=action, id=id, scope=scope, user_id=user_id
        )
        _dispatch(event)
    except Exception as e:
        logger.warning("Dropped resource event %s/%s: %s", resource, action, e)
