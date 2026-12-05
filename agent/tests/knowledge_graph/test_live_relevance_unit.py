"""Relevance formula, learning flag in the compiler, and knowledge events (no Postgres)."""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone

import fakeredis
import pytest
from langchain_core.messages import AIMessage, HumanMessage
from test_compiler_unit import FakeStore, make_compiler, make_delta

from events import resource_events
from knowledge_graph import relevance as rel
from knowledge_graph.schema import GraphDelta


REAL_DISPATCH = resource_events._dispatch  # before the autouse fixture patches it


def seen(published):
    return [(e.resource, e.action, e.scope, e.user_id) for e in published]


# -- formula ------------------------------------------------------------------------------


NOW = datetime(2026, 1, 10, tzinfo=timezone.utc)


def test_fresh_max_weight_identical_vectors_is_one():
    r, sim = rel.edge_relevance(5.0, NOW, [1, 0], [2, 0], NOW)
    assert sim == pytest.approx(1.0) and r == pytest.approx(1.0)


def test_strength_is_log_scaled_so_one_sighting_is_not_crushed():
    r, _ = rel.edge_relevance(1.0, NOW, [1, 0], [1, 0], NOW)
    assert r == pytest.approx(math.log(2) / math.log(6)) and r > 0.38
    r, _ = rel.edge_relevance(99.0, NOW, [1, 0], [1, 0], NOW)  # capped at 1
    assert r == pytest.approx(1.0)


def test_zero_vector_is_neutral_not_nan():
    r, sim = rel.edge_relevance(5.0, NOW, [0, 0], [1, 0], NOW)
    assert sim is None and r == pytest.approx(0.5) and not math.isnan(r)


def test_recency_never_removes_more_than_half():
    old = NOW - timedelta(days=100000)
    r, _ = rel.edge_relevance(5.0, old, [1, 0], [1, 0], NOW)
    assert r == pytest.approx(0.5, abs=1e-6)
    r30, _ = rel.edge_relevance(5.0, NOW - timedelta(days=30), [1, 0], [1, 0], NOW)
    assert r30 == pytest.approx(0.5 + 0.5 * math.exp(-0.05 * 30))


def test_negative_similarity_is_clamped_to_zero():
    r, sim = rel.edge_relevance(5.0, NOW, [1, 0], [-1, 0], NOW)
    assert sim == 0.0 and r == 0.0


def test_missing_embedding_is_neutral_and_flagged():
    for a, b in ((None, [1, 0]), ([1, 0], None), (None, None)):
        r, sim = rel.edge_relevance(5.0, NOW, a, b, NOW)
        assert sim is None
        assert r == pytest.approx(0.5)


def test_min_edge_relevance_env(monkeypatch):
    monkeypatch.delenv("SPARKY_KG_MIN_EDGE_RELEVANCE", raising=False)
    assert rel.min_edge_relevance() == 0.05
    monkeypatch.setenv("SPARKY_KG_MIN_EDGE_RELEVANCE", "0.4")
    assert rel.min_edge_relevance() == 0.4
    monkeypatch.setenv("SPARKY_KG_MIN_EDGE_RELEVANCE", "junk")
    assert rel.min_edge_relevance() == 0.05


# -- "Don't learn from this chat" in the compiler ---------------------------------------------


class OptOutStore(FakeStore):
    def __init__(self, enabled):
        super().__init__()
        self.enabled = enabled
        self.asked = []

    async def chat_learning_enabled(self, thread_id, *, session=None):
        self.asked.append(thread_id)
        return self.enabled


async def test_learning_disabled_extracts_nothing_and_skips_with_reason(published_resource_events):
    store, redis = OptOutStore(False), fakeredis.FakeRedis()
    extracted = []

    async def extractor(text, mode):
        extracted.append(text)
        return make_delta()

    comp = make_compiler(store, redis, extractor=extractor)
    result = await comp.compile("t", "c1", user_id="u")
    assert result == {"status": "skipped", "reason": "learning_disabled"}
    assert extracted == [] and store.calls == 0 and not store.episodes
    assert published_resource_events == []


async def test_learning_disabled_is_not_requeued_by_idle_compile():
    from commands import idle_compile

    store, redis = OptOutStore(False), fakeredis.FakeRedis()
    idle_compile.mark_active(redis, "t", "u", "c1", now=1.0)
    await make_compiler(store, redis).compile("t", "c1", user_id="u")
    assert idle_compile.claim_idle(redis, idle=1, now=10**9) == []
    assert redis.zscore(idle_compile.IDLE_ZSET_KEY, "t") is None


async def test_cursor_advances_past_opted_out_messages():
    from knowledge_graph.compiler import COMPILE_CURSOR_KEY_PREFIX

    msgs = [HumanMessage("hi", id="m1"), AIMessage("yo", id="m2")]
    redis = fakeredis.FakeRedis()
    await make_compiler(OptOutStore(False), redis, messages=msgs).compile("t", "c1", user_id="u")
    assert redis.get(f"{COMPILE_CURSOR_KEY_PREFIX}t") == b"m2"


async def test_learning_enabled_still_compiles_and_research_ignores_flag():
    store = OptOutStore(True)
    assert (await make_compiler(store).compile("t", "c1", user_id="u"))["status"] == "compiled"
    off = OptOutStore(False)
    res = await make_compiler(off).compile("research-1", "c9", mode="research")
    assert res["status"] == "compiled" and off.asked == []


async def test_remember_still_works_when_learning_is_disabled(published_resource_events):
    comp = make_compiler(OptOutStore(False))
    saved = await comp.remember_fact("u", "I like tea", thread_id="t")
    assert saved["summary"] == "I like tea"
    assert seen(published_resource_events) == [("knowledge", "updated", "user", "u")]


# -- knowledge events: once per compile, right scope ---------------------------------------------


def _delta(**parts):
    return GraphDelta.model_validate(parts)


DOMAIN = {
    "domain_nodes": [
        {"key": "a", "node_type": "fact", "label": "A", "snippet": "s",
         "source_urls": ["https://example.com/a"]}
    ]
}
PERSONA = {"persona_nodes": [{"key": "p", "node_type": "goal", "label": "Ship"}]}


async def test_persona_only_compile_emits_one_user_event(published_resource_events):
    await make_compiler(delta=_delta(**PERSONA)).compile("t", "c1", user_id="u")
    assert seen(published_resource_events) == [("knowledge", "updated", "user", "u")]


async def test_shared_domain_compile_emits_one_event_for_everyone(published_resource_events):
    await make_compiler(delta=_delta(**DOMAIN)).compile("t", "c1", user_id="u")
    assert seen(published_resource_events) == [("knowledge", "updated", "all", None)]


async def test_mixed_compile_emits_a_single_event(published_resource_events):
    await make_compiler().compile("t", "c1", user_id="u")  # domain + persona
    assert seen(published_resource_events) == [("knowledge", "updated", "all", None)]


async def test_episode_only_compile_emits_user_event(published_resource_events):
    delta = _delta(episode={"title": "Chat", "summary": "We talked about tea."})
    await make_compiler(delta=delta).compile("t", "c1", user_id="u")
    assert seen(published_resource_events) == [("knowledge", "updated", "user", "u")]


async def test_nothing_changed_emits_nothing(published_resource_events):
    await make_compiler(delta=_delta()).compile("t", "c1", user_id="u")
    assert published_resource_events == []


async def test_self_change_notifies_only_its_owner(published_resource_events):
    await make_compiler().self_changed("u")
    assert seen(published_resource_events) == [("knowledge", "updated", "user", "u")]


async def test_events_carry_no_content(published_resource_events):
    await make_compiler().compile("t", "c1", user_id="u")
    blob = json.dumps([e.model_dump() for e in published_resource_events])
    assert "Ship" not in blob and "example.com" not in blob


class _Socket:
    def __init__(self):
        from starlette.websockets import WebSocketState

        self.sent = []
        self.client_state = WebSocketState.CONNECTED
        self.application_state = WebSocketState.CONNECTED

    async def send_text(self, text):
        self.sent.append(json.loads(text))


async def test_worker_published_event_reaches_the_server_websocket(monkeypatch):
    """The compile runs in the worker: the event goes through Redis pub/sub and the
    server-side delivery turns it into a frame for the right sockets."""
    from servers.chat.chat_server import ConnectionManager
    from servers.chat.resource_events_subscriber import deliver_resource_event

    server = fakeredis.FakeServer()
    pub = fakeredis.FakeRedis(server=server)
    ps = fakeredis.FakeRedis(server=server).pubsub()
    ps.subscribe(resource_events.get_resource_events_channel())
    ps.get_message(timeout=1)  # subscribe ack
    monkeypatch.setattr(resource_events, "_dispatch", REAL_DISPATCH)
    monkeypatch.setattr(resource_events, "_get_publish_client", lambda: pub)

    await make_compiler(delta=_delta(**PERSONA)).compile("t", "c1", user_id="alice")
    await resource_events.flush_resource_events()
    msg = ps.get_message(timeout=2)
    assert msg and msg["type"] == "message"

    m = ConnectionManager()
    alice, bob = _Socket(), _Socket()
    m.connect("alice", alice, roles=[], authenticated=True)
    m.connect("bob", bob, roles=[], authenticated=True)
    assert await deliver_resource_event(m, msg["data"]) == 1
    assert alice.sent[0]["data"] == {
        "resource": "knowledge", "action": "updated", "id": None, "scope": "user"
    }
    assert bob.sent == []


async def test_maintenance_merge_announces_the_change(published_resource_events):
    from knowledge_graph.maintenance import merge_persona_duplicates

    class S:
        async def merge_persona_duplicates(self, user_id, dry_run=False):
            return {"removed": 2}

    await merge_persona_duplicates(S(), "u", compiler=make_compiler())
    assert seen(published_resource_events) == [("knowledge", "updated", "user", "u")]
    published_resource_events.clear()
    await merge_persona_duplicates(S(), "u", dry_run=True, compiler=make_compiler())
    assert published_resource_events == []
