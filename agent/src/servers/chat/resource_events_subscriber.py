"""Redis pub/sub subscriber: turn resource events into WebSocket frames.

Runs in the chat server (which owns the WebSockets). Events come from any process via
``events.resource_events.emit_resource_event``. Delivery is at-most-once and never raises.
Frames never carry resource content (see ``events.resource_events``).
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any

from events.resource_events import ResourceEvent, get_resource_events_channel

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from servers.chat.chat_server import ConnectionManager

ADMIN_ROLE = "admin"


SEND_TIMEOUT_SECONDS = 2.0


async def _send_event(connection_manager: Any, event: ResourceEvent) -> int:
    """Send ``event`` to its recipients' authenticated sockets; returns sockets reached.

    A socket that connected without a verified token never receives resource events.
    Sockets are written concurrently, each with a timeout (a timeout counts as a failed
    send and the manager drops the socket), so a stalled socket cannot block the loop.
    """
    if event.scope == "all":
        recipients = list(connection_manager.active_connections.keys())
    elif event.scope == "admin":
        recipients = [
            uid
            for uid in list(connection_manager.active_connections.keys())
            if ADMIN_ROLE in connection_manager.user_roles.get(uid, ())
            or getattr(connection_manager, "user_permissions", {}).get(uid)
        ]
    else:
        recipients = [event.user_id] if event.user_id else []

    sends = []
    for uid in recipients:
        sockets = connection_manager.authenticated_sockets_for(uid)
        if not sockets:
            continue
        text = json.dumps(event.to_frame(uid))
        sends.append(
            connection_manager.send_to_sockets(
                uid, sockets, text, timeout=SEND_TIMEOUT_SECONDS, concurrent=True
            )
        )
    if not sends:
        return 0
    return sum(await asyncio.gather(*sends))


async def deliver_resource_event(connection_manager: Any, raw: Any) -> int:
    """Parse one published payload and send it to its recipients.

    ``scope == "user"`` goes to the authenticated sockets of ``user_id``;
    ``scope == "all"`` goes to every connected user's authenticated sockets;
    ``scope == "admin"`` goes to the authenticated sockets of every connected user whose
    roles (recorded at authenticated connect time) include admin. Returns the number of
    sockets reached. Invalid payloads are ignored.
    """
    try:
        if isinstance(raw, (bytes, bytearray)):
            raw = bytes(raw).decode("utf-8")
        event = ResourceEvent.from_wire(raw)
        return await _send_event(connection_manager, event)
    except Exception as e:
        logger.debug("Ignoring invalid or undeliverable resource event: %s", e)
        return 0


async def resync_clients(connection_manager: Any) -> None:
    """Tell connected clients to refetch after a gap in event delivery.

    Pub/sub is at-most-once, so events published while the subscriber was disconnected
    are lost. Every authenticated user gets ``chat_list/reloaded``,
    ``mcp_server/reloaded`` and ``knowledge/reloaded`` (user scope); admins get ``mcp_server/reloaded``,
    ``user/reloaded`` and ``env/reloaded`` (admin scope). All with a null id.
    """
    try:
        events = []
        for uid in list(connection_manager.active_connections.keys()):
            if not connection_manager.authenticated_sockets_for(uid):
                continue
            for resource in ("chat_list", "mcp_server", "knowledge"):
                events.append(
                    ResourceEvent(
                        resource=resource, action="reloaded", scope="user", user_id=uid
                    )
                )
        for resource in ("mcp_server", "user", "env"):
            events.append(
                ResourceEvent(resource=resource, action="reloaded", scope="admin")
            )
        await asyncio.gather(*(_send_event(connection_manager, e) for e in events))
    except Exception as e:
        logger.debug("Resource events resync failed: %s", e)


async def run_resource_events_subscriber(
    connection_manager: "ConnectionManager",
) -> None:
    """Listen on REDIS_RESOURCE_EVENTS_CHANNEL until cancelled; reconnects after errors."""
    try:
        import redis.asyncio as aioredis
    except ImportError:
        logger.error("redis.asyncio not available; resource event subscriber not started")
        return

    from commands.bus_config import get_redis_url

    url = get_redis_url()
    channel = get_resource_events_channel()

    subscribed_before = False
    while True:
        redis_client = None
        pubsub = None
        try:
            redis_client = aioredis.from_url(
                url,
                decode_responses=True,
                socket_connect_timeout=5.0,
                socket_timeout=5.0,
            )
            pubsub = redis_client.pubsub()
            await pubsub.subscribe(channel)
            logger.info("Resource events subscriber listening on %s", channel)
            if subscribed_before:
                # Events published during the gap are lost; make clients refetch.
                await resync_clients(connection_manager)
            subscribed_before = True

            while True:
                msg = await pubsub.get_message(
                    ignore_subscribe_messages=True, timeout=1.0
                )
                if msg is None or msg.get("type") != "message":
                    continue
                data = msg.get("data")
                if isinstance(data, (str, bytes)):
                    await deliver_resource_event(connection_manager, data)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.warning("Resource events subscriber error: %s; retrying in 5s", e)
            try:
                await asyncio.sleep(5.0)
            except asyncio.CancelledError:
                break
        finally:
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(channel)
                    await pubsub.close()
                except BaseException:
                    pass
            if redis_client is not None:
                try:
                    await redis_client.aclose()
                except BaseException:
                    pass
