"""Resource events: validation, frame shape, publishing and the Redis round trip."""

from __future__ import annotations

import asyncio
import itertools
import json
import logging

import fakeredis
import fakeredis.aioredis
import pytest
from command_bus import EventMessage
from starlette.websockets import WebSocketState

from events import resource_events
from events.resource_events import (
    ACTIONS,
    FRAME_DATA_KEYS,
    FRAME_KEYS,
    RESOURCES,
    SCOPES,
    ResourceEvent,
    emit_resource_event,
    flush_resource_events,
)
from servers.chat.chat_server import ConnectionManager
from servers.chat.resource_events_subscriber import (
    deliver_resource_event,
    resync_clients,
    run_resource_events_subscriber,
)

REAL_DISPATCH = resource_events._dispatch  # before the autouse fixture patches it


class FakeSocket:
    def __init__(self, fail=False):
        self.sent: list[dict] = []
        self.fail = fail
        self.client_state = WebSocketState.CONNECTED
        self.application_state = WebSocketState.CONNECTED

    async def send_text(self, text):
        if self.fail:
            raise RuntimeError("socket closed")
        self.sent.append(json.loads(text))


def _connect(manager, user_id, *, roles=(), n=1):
    sockets = [FakeSocket() for _ in range(n)]
    for ws in sockets:
        manager.connect(user_id, ws, roles=list(roles), authenticated=True)
    return sockets


# --- validation and frame shape ------------------------------------------------------


def test_is_a_command_bus_event_message():
    assert issubclass(ResourceEvent, EventMessage)


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(resource="nope", action="updated", user_id="u"),
        dict(resource="chat", action="exploded", user_id="u"),
        dict(resource="chat", action="updated", scope="everyone", user_id="u"),
        dict(resource="chat", action="updated"),  # user scope needs an owner
    ],
)
def test_invalid_events_are_rejected(kwargs):
    with pytest.raises(ValueError):
        ResourceEvent(**kwargs)


def test_admin_scope_needs_no_owner_and_ids_are_strings():
    ev = ResourceEvent(resource="user", action="updated", id=42, scope="admin")
    assert ev.id == "42" and ev.user_id is None


def test_frame_matches_the_contract():
    ev = ResourceEvent(resource="chat", action="archived", id="c1", user_id="alice")
    assert ev.to_frame("alice") == {
        "type": "resource_event",
        "data": {"resource": "chat", "action": "archived", "id": "c1", "scope": "user"},
        "user_id": "alice",
        "chat_id": None,
    }


def test_frame_recipient_is_the_recipient_not_the_origin():
    ev = ResourceEvent(resource="env", action="updated", id="K", scope="admin", user_id="origin")
    assert ev.to_frame("admin1")["user_id"] == "admin1"


@pytest.mark.parametrize(
    "resource,action,scope",
    list(itertools.product(sorted(RESOURCES), sorted(ACTIONS), sorted(SCOPES))),
)
def test_every_event_type_frame_has_only_contract_keys(resource, action, scope):
    ev = ResourceEvent(
        resource=resource,
        action=action,
        id="some-id",
        scope=scope,
        user_id="alice",
    )
    frame = ev.to_frame("alice")
    assert set(frame) == FRAME_KEYS
    assert set(frame["data"]) == FRAME_DATA_KEYS
    assert frame["chat_id"] is None
    assert all(v is None or isinstance(v, str) for v in frame["data"].values())
    # Round trip over the wire never adds fields to the frame either.
    again = ResourceEvent.from_wire(ev.to_wire()).to_frame("alice")
    assert again == frame


def test_wire_payload_carries_no_extra_content():
    ev = ResourceEvent(resource="chat", action="updated", id="c1", user_id="alice")
    assert set(json.loads(ev.to_wire())) == {"resource", "action", "id", "scope", "user_id"}


# --- emit never raises ---------------------------------------------------------------


async def test_emit_publishes_a_validated_event(published_resource_events):
    await emit_resource_event("chat", "created", id="c1", user_id="alice")
    assert [(e.resource, e.action, e.id, e.scope, e.user_id) for e in published_resource_events] == [
        ("chat", "created", "c1", "user", "alice")
    ]


async def test_emit_skips_synthetic_users(published_resource_events):
    await emit_resource_event("chat_list", "updated", user_id="agent")
    await emit_resource_event("chat_list", "updated", user_id="default")
    assert published_resource_events == []


async def test_emit_with_invalid_input_does_not_raise(published_resource_events, caplog):
    with caplog.at_level(logging.WARNING):
        await emit_resource_event("bogus", "updated", user_id="alice")
        await emit_resource_event("chat", "updated")  # no owner
    assert published_resource_events == []


async def test_emit_never_raises_when_redis_is_down(monkeypatch, caplog, real_publish):

    def down():
        raise ConnectionError("redis is down")

    monkeypatch.setattr(resource_events, "_get_publish_client", down)
    with caplog.at_level(logging.WARNING):
        assert await emit_resource_event("chat", "updated", id="c1", user_id="alice") is None
        await flush_resource_events()
    assert any("publish failed" in r.message for r in caplog.records)


async def test_emit_never_raises_when_publish_fails(monkeypatch, real_publish):

    class Broken:
        def publish(self, *_):
            raise ConnectionError("boom")

    monkeypatch.setattr(resource_events, "_get_publish_client", lambda: Broken())
    await emit_resource_event("chat", "updated", id="c1", user_id="alice")
    await flush_resource_events()


def test_channel_is_configurable(monkeypatch):
    assert resource_events.get_resource_events_channel() == "sparky:resource-events"
    monkeypatch.setenv("REDIS_RESOURCE_EVENTS_CHANNEL", "custom")
    assert resource_events.get_resource_events_channel() == "custom"


# --- delivery ------------------------------------------------------------------------


async def test_user_scope_reaches_all_sockets_of_that_user_only():
    m = ConnectionManager()
    alice = _connect(m, "alice", n=2)
    bob = _connect(m, "bob")
    ev = ResourceEvent(resource="chat", action="updated", id="c1", user_id="alice")
    assert await deliver_resource_event(m, ev.to_wire()) == 2
    assert [len(s.sent) for s in alice] == [1, 1]
    assert bob[0].sent == []
    assert alice[0].sent[0] == ev.to_frame("alice")


async def test_user_scope_does_not_leak_to_admins():
    m = ConnectionManager()
    admin = _connect(m, "root", roles=["admin"])
    ev = ResourceEvent(resource="chat", action="updated", id="c1", user_id="alice")
    assert await deliver_resource_event(m, ev.to_wire()) == 0
    assert admin[0].sent == []


async def test_admin_scope_reaches_only_admin_sockets():
    m = ConnectionManager()
    root = _connect(m, "root", roles=["admin", "user"], n=2)
    plain = _connect(m, "alice", roles=["user"])
    unknown = _connect(m, "legacy")  # no roles known
    ev = ResourceEvent(resource="mcp_server", action="created", id="srv", scope="admin")
    assert await deliver_resource_event(m, ev.to_wire()) == 2
    assert [len(s.sent) for s in root] == [1, 1]
    assert plain[0].sent == [] and unknown[0].sent == []
    assert root[0].sent[0]["user_id"] == "root"
    assert root[0].sent[0]["data"]["scope"] == "admin"


async def test_all_scope_reaches_every_authenticated_user_and_not_legacy_sockets():
    m = ConnectionManager()
    (alice,) = _connect(m, "alice")
    (root,) = _connect(m, "root", roles=["admin"])
    legacy = FakeSocket()
    m.connect("old", legacy)
    event = ResourceEvent(resource="knowledge", action="updated", scope="all")
    assert event.to_frame("alice")["data"]["scope"] == "all"
    reached = await deliver_resource_event(m, event.to_wire())
    assert reached == 2
    assert len(alice.sent) == 1 and len(root.sent) == 1 and legacy.sent == []


async def test_roles_are_forgotten_on_last_disconnect():
    m = ConnectionManager()
    a, b = _connect(m, "root", roles=["admin"], n=2)
    m.disconnect("root", a)
    assert "admin" in m.user_roles["root"]
    m.disconnect("root", b)
    assert "root" not in m.user_roles


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "{}",
        json.dumps({"resource": "chat", "action": "updated", "scope": "user"}),
        json.dumps({"resource": "x", "action": "updated", "scope": "admin"}),
        json.dumps({"resource": "chat", "action": "updated", "scope": "weird", "user_id": "alice"}),
        b"\xff\xfe",
        None,
    ],
)
async def test_invalid_payloads_are_ignored(raw):
    m = ConnectionManager()
    alice = _connect(m, "alice", roles=["admin"])
    assert await deliver_resource_event(m, raw) == 0
    assert alice[0].sent == []


async def test_a_dead_socket_never_breaks_delivery():
    m = ConnectionManager()
    good, dead = FakeSocket(), FakeSocket(fail=True)
    m.connect("alice", dead, authenticated=True)
    m.connect("alice", good, authenticated=True)
    ev = ResourceEvent(resource="chat_list", action="updated", user_id="alice")
    assert await deliver_resource_event(m, ev.to_wire()) == 1
    assert len(good.sent) == 1


async def test_incoming_payload_cannot_smuggle_content_into_a_frame():
    m = ConnectionManager()
    (alice,) = _connect(m, "alice")
    raw = json.dumps(
        {
            "resource": "chat",
            "action": "updated",
            "id": "c1",
            "scope": "user",
            "user_id": "alice",
            "chat_name": "secret title",
            "text": "secret message",
        }
    )
    await deliver_resource_event(m, raw)
    assert "secret" not in json.dumps(alice.sent)
    assert set(alice.sent[0]) == FRAME_KEYS


# --- full round trip: publish -> fakeredis pub/sub -> subscriber -> sockets ---------------


async def _wait_for(predicate, timeout=3.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if predicate():
            return True
        await asyncio.sleep(0.02)
    return False


async def test_round_trip_through_redis_pubsub(monkeypatch):
    server = fakeredis.FakeServer()
    sync_client = fakeredis.FakeRedis(server=server)
    monkeypatch.setattr(resource_events, "_dispatch", REAL_DISPATCH)
    monkeypatch.setattr(resource_events, "_get_publish_client", lambda: sync_client)

    import redis.asyncio as aioredis

    monkeypatch.setattr(
        aioredis,
        "from_url",
        lambda *a, **k: fakeredis.aioredis.FakeRedis(server=server, decode_responses=True),
    )

    m = ConnectionManager()
    alice = _connect(m, "alice", n=2)
    bob = _connect(m, "bob")
    root = _connect(m, "root", roles=["admin"])

    task = asyncio.create_task(run_resource_events_subscriber(m))
    try:
        await asyncio.sleep(0.2)  # let it subscribe (pub/sub is at-most-once)
        await emit_resource_event("chat", "archived", id="c9", user_id="alice")
        await emit_resource_event("env", "updated", id="AGENT_MODEL", scope="admin")
        await flush_resource_events()
        assert await _wait_for(lambda: all(s.sent for s in alice) and root[0].sent)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    for s in alice:
        assert s.sent == [
            {
                "type": "resource_event",
                "data": {"resource": "chat", "action": "archived", "id": "c9", "scope": "user"},
                "user_id": "alice",
                "chat_id": None,
            }
        ]
    assert bob[0].sent == []
    assert root[0].sent[0]["data"] == {
        "resource": "env",
        "action": "updated",
        "id": "AGENT_MODEL",
        "scope": "admin",
    }


# --- real publish path: fire-and-forget, circuit breaker, backlog ---------------------------


@pytest.fixture
def real_publish(monkeypatch):
    """The real _dispatch with fresh module state; yields a helper to set the client."""
    monkeypatch.setattr(resource_events, "_dispatch", REAL_DISPATCH)
    monkeypatch.setattr(resource_events, "_circuit_open_until", 0.0)
    monkeypatch.setattr(resource_events, "_dropped", 0)
    monkeypatch.setattr(resource_events, "_backlog", 0)
    clock = {"t": 1000.0}
    monkeypatch.setattr(resource_events, "_now", lambda: clock["t"])

    def use(client):
        monkeypatch.setattr(resource_events, "_get_publish_client", lambda: client)

    use.clock = clock
    return use


class FailingClient:
    def __init__(self):
        self.calls = 0
        self.closed = False

    def publish(self, *_):
        self.calls += 1
        raise ConnectionError("redis is down")

    def close(self):
        self.closed = True


class SlowClient:
    def __init__(self, gate):
        self.gate = gate
        self.calls = 0

    def publish(self, *_):
        self.calls += 1
        self.gate.wait(5)


async def test_publishes_through_fakeredis(real_publish):
    server = fakeredis.FakeServer()
    sub = fakeredis.FakeRedis(server=server).pubsub()
    sub.subscribe(resource_events.get_resource_events_channel())
    sub.get_message(timeout=1)  # subscribe confirmation
    real_publish(fakeredis.FakeRedis(server=server))
    await emit_resource_event("chat", "created", id="c1", user_id="alice")
    await flush_resource_events()
    msg = sub.get_message(timeout=1)
    assert ResourceEvent.from_wire(msg["data"]).id == "c1"


async def test_caller_returns_immediately_when_redis_is_down(real_publish):
    import threading
    import time

    gate = threading.Event()
    real_publish(SlowClient(gate))  # a publish that hangs
    start = time.monotonic()
    for i in range(5):
        await emit_resource_event("chat", "updated", id=str(i), user_id="alice")
    assert time.monotonic() - start < 0.5
    gate.set()
    await flush_resource_events()


async def test_circuit_opens_after_a_failure_and_closes_after_the_pause(real_publish, caplog, monkeypatch):
    client = FailingClient()
    real_publish(client)
    monkeypatch.setattr(resource_events, "_publish_client", client)  # what reset closes
    with caplog.at_level(logging.WARNING, logger=resource_events.logger.name):
        await emit_resource_event("chat", "updated", id="1", user_id="alice")
        await flush_resource_events()
        assert client.calls == 1 and client.closed  # old client closed on reset
        assert resource_events._circuit_is_open()
        # While open: nothing is published and nothing more is logged.
        for i in range(3):
            await emit_resource_event("chat", "updated", id=str(i), user_id="alice")
        await flush_resource_events()
        assert client.calls == 1
        assert resource_events.dropped_resource_events() == 4
        # After the pause a new attempt is made (and fails again: a new period, one warning).
        real_publish.clock["t"] += resource_events._CIRCUIT_OPEN_SECONDS + 1
        assert not resource_events._circuit_is_open()
        await emit_resource_event("chat", "updated", id="2", user_id="alice")
        await flush_resource_events()
    assert client.calls == 2
    warnings = [r for r in caplog.records if "publish failed" in r.message]
    assert len(warnings) == 2  # one per open-circuit period


async def test_circuit_closes_and_publishing_resumes_when_redis_is_back(real_publish):
    real_publish(FailingClient())
    await emit_resource_event("chat", "updated", id="1", user_id="alice")
    await flush_resource_events()
    server = fakeredis.FakeServer()
    sub = fakeredis.FakeRedis(server=server).pubsub()
    sub.subscribe(resource_events.get_resource_events_channel())
    sub.get_message(timeout=1)
    real_publish(fakeredis.FakeRedis(server=server))
    real_publish.clock["t"] += resource_events._CIRCUIT_OPEN_SECONDS + 1
    await emit_resource_event("chat", "updated", id="back", user_id="alice")
    await flush_resource_events()
    assert ResourceEvent.from_wire(sub.get_message(timeout=1)["data"]).id == "back"


async def test_backlog_is_bounded_and_drops_are_counted(real_publish, monkeypatch):
    import threading

    gate = threading.Event()
    client = SlowClient(gate)
    real_publish(client)
    monkeypatch.setattr(resource_events, "_MAX_BACKLOG", 3)
    for i in range(10):
        await emit_resource_event("chat", "updated", id=str(i), user_id="alice")
    assert resource_events.dropped_resource_events() == 7
    gate.set()
    await flush_resource_events()
    assert client.calls == 3
    assert resource_events._backlog == 0


async def test_publishing_uses_one_dedicated_thread(real_publish):
    import threading

    names = set()

    class Spy:
        def publish(self, *_):
            names.add(threading.current_thread().name)

    real_publish(Spy())
    for i in range(5):
        await emit_resource_event("chat", "updated", id=str(i), user_id="alice")
    await flush_resource_events()
    assert len(names) == 1 and next(iter(names)).startswith("resource-events")


async def test_emit_keeps_strong_references_until_done(real_publish):
    real_publish(fakeredis.FakeRedis())
    await emit_resource_event("chat", "updated", id="1", user_id="alice")
    assert len(resource_events._pending_tasks) == 1
    await flush_resource_events()
    assert not resource_events._pending_tasks


# --- roles cache and authenticated-only delivery ---------------------------------------------


def test_unauthenticated_connect_never_overwrites_cached_roles():
    m = ConnectionManager()
    m.connect("root", FakeSocket(), roles=["admin"], authenticated=True)
    m.connect("root", FakeSocket(), roles=[], authenticated=False)  # legacy user_id connect
    assert m.user_roles["root"] == {"admin"}
    m.connect("root", FakeSocket(), roles=None, authenticated=True)  # failed lookup
    assert m.user_roles["root"] == {"admin"}


async def test_load_user_roles_returns_none_when_unknown(monkeypatch):
    from servers.chat import chat_server

    assert await chat_server._load_user_roles(None) is None

    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr("database.database.get_database_manager", boom)
    assert await chat_server._load_user_roles(type("U", (), {"id": "x"})()) is None


async def test_sockets_without_a_verified_token_get_no_resource_events():
    m = ConnectionManager()
    legacy = FakeSocket()
    m.connect("root", legacy)  # legacy, no token
    authed = FakeSocket()
    m.user_roles["root"] = {"admin"}
    m.connect("root", authed, authenticated=True)
    user_ev = ResourceEvent(resource="chat", action="updated", id="c", user_id="root")
    admin_ev = ResourceEvent(resource="env", action="updated", id="K", scope="admin")
    assert await deliver_resource_event(m, user_ev.to_wire()) == 1
    assert await deliver_resource_event(m, admin_ev.to_wire()) == 1
    assert legacy.sent == [] and len(authed.sent) == 2
    # Ordinary chat frames still reach the legacy socket.
    assert await m.send_to_user("root", "{}") == 2
    m.disconnect("root", authed)
    assert id(authed) not in m.authenticated_sockets


# --- stalled sockets -------------------------------------------------------------------------


class StalledSocket(FakeSocket):
    async def send_text(self, text):
        await asyncio.sleep(60)


async def test_a_stalled_socket_times_out_is_dropped_and_does_not_block_others(monkeypatch):
    from servers.chat import resource_events_subscriber as sub

    monkeypatch.setattr(sub, "SEND_TIMEOUT_SECONDS", 0.2)
    m = ConnectionManager()
    stalled = StalledSocket()
    m.connect("alice", stalled, authenticated=True)
    good = FakeSocket()
    m.connect("alice", good, authenticated=True)
    ev = ResourceEvent(resource="chat_list", action="updated", user_id="alice")
    loop = asyncio.get_running_loop()
    start = loop.time()
    assert await deliver_resource_event(m, ev.to_wire()) == 1
    assert loop.time() - start < 1.0
    assert len(good.sent) == 1
    assert stalled not in m.active_connections["alice"]


async def test_sockets_are_written_concurrently(monkeypatch):
    from servers.chat import resource_events_subscriber as sub

    monkeypatch.setattr(sub, "SEND_TIMEOUT_SECONDS", 0.3)
    m = ConnectionManager()
    for _ in range(4):
        m.connect("alice", StalledSocket(), authenticated=True)
    ev = ResourceEvent(resource="chat_list", action="updated", user_id="alice")
    loop = asyncio.get_running_loop()
    start = loop.time()
    assert await deliver_resource_event(m, ev.to_wire()) == 0
    assert loop.time() - start < 0.6  # 4 serial timeouts would take 1.2s


# --- resync after re-subscribe -----------------------------------------------------------------


def _frames(sock):
    return [(f["data"]["resource"], f["data"]["action"], f["data"]["id"], f["data"]["scope"]) for f in sock.sent]


async def test_resync_clients_sends_reload_frames_to_authenticated_users_and_admins():
    m = ConnectionManager()
    (alice,) = _connect(m, "alice", roles=["user"])
    (root,) = _connect(m, "root", roles=["admin"])
    legacy = FakeSocket()
    m.connect("old", legacy)
    await resync_clients(m)
    assert sorted(_frames(alice)) == [
        ("chat_list", "reloaded", None, "user"),
        ("knowledge", "reloaded", None, "user"),
        ("mcp_server", "reloaded", None, "user"),
    ]
    assert sorted(_frames(root)) == sorted(
        [
            ("chat_list", "reloaded", None, "user"),
            ("knowledge", "reloaded", None, "user"),
            ("mcp_server", "reloaded", None, "user"),
            ("mcp_server", "reloaded", None, "admin"),
            ("user", "reloaded", None, "admin"),
            ("env", "reloaded", None, "admin"),
        ]
    )
    assert legacy.sent == []


async def test_subscriber_resyncs_after_every_resubscribe_but_not_the_first(monkeypatch):
    from servers.chat import resource_events_subscriber as sub
    import redis.asyncio as aioredis

    server = fakeredis.FakeServer()
    created = []

    class Flaky(fakeredis.aioredis.FakeRedis):
        def pubsub(self, **kw):
            ps = super().pubsub(**kw)

            async def broken(*a, **k):
                raise ConnectionError("connection lost")

            ps.get_message = broken
            return ps

    def from_url(*a, **k):
        # The first connection breaks right after subscribing; later ones are healthy.
        cls = Flaky if not created else fakeredis.aioredis.FakeRedis
        client = cls(server=server, decode_responses=True)
        created.append(client)
        return client

    monkeypatch.setattr(aioredis, "from_url", from_url)
    calls = []

    async def fake_resync(manager):
        calls.append(1)

    monkeypatch.setattr(sub, "resync_clients", fake_resync)
    real_sleep = asyncio.sleep

    async def fast_sleep(_):
        await real_sleep(0)

    monkeypatch.setattr(sub.asyncio, "sleep", fast_sleep)
    m = ConnectionManager()
    task = asyncio.create_task(run_resource_events_subscriber(m))
    try:
        assert await _wait_for(lambda: len(created) >= 2)
        assert await _wait_for(lambda: len(calls) == 1)
        await real_sleep(0.2)
        assert len(calls) == 1  # the first subscribe never resyncs; the second once
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
