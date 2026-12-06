"""Per-turn choice of which active views fill the prompt (``select_views`` and the
context block built on it). No database."""

from __future__ import annotations

import json
import uuid

import fakeredis
import pytest

from knowledge_graph import self_model as sm
from sparky.context_assembler import ContextAssembler


def vec(*xs):
    return [float(x) for x in xs]


def v(name, emb, node_type="opinion", text=None):
    return {"id": name, "node_type": node_type, "text": text or f"I think {name}", "embedding": emb}


def ids(res):
    return [x["id"] for x in res["selected"]]


# Orthogonal axes: a message along axis k is closest to the view with a 1 on axis k.
def axis(k, n=12):
    e = [0.0] * n
    e[k] = 1.0
    return e


def fleet(n=8):
    return [v(f"v{i}", axis(i)) for i in range(n)]


def test_pinned_views_are_the_same_for_different_messages():
    views = fleet()
    a = ids(sm.select_views(views, axis(7), 5))
    b = ids(sm.select_views(views, axis(5), 5))
    assert a[:3] == b[:3] == ["v0", "v1", "v2"]
    assert a[3] == "v7" and b[3] == "v5"  # the relevant one is picked for the message


def test_relevance_orders_the_rest_after_the_pinned_core():
    res = sm.select_views(fleet(), axis(6), 6)
    assert ids(res)[:3] == ["v0", "v1", "v2"] and ids(res)[3] == "v6"
    assert res["unshown"] == 2


def test_no_message_embedding_falls_back_to_standing_order():
    assert ids(sm.select_views(fleet(), None, 5)) == ["v0", "v1", "v2", "v3", "v4"]
    views = [v(f"v{i}", None) for i in range(6)]
    assert ids(sm.select_views(views, axis(5), 4)) == ["v0", "v1", "v2", "v3"]


def test_a_tension_partner_comes_in_and_never_replaces_a_pinned_view():
    views = fleet()
    # v7 is the most relevant; its partner v5 is not relevant at all
    res = sm.select_views(views, axis(7), 5, [("v7", "v5")])
    got = ids(res)
    assert {"v7", "v5"} <= set(got) and got[:3] == ["v0", "v1", "v2"]
    assert len(got) == 5
    # a partner that is pinned is already there; nothing else is displaced
    res = sm.select_views(views, axis(7), 5, [("v7", "v0")])
    assert set(ids(res)) == {"v0", "v1", "v2", "v7", "v3"}


def test_at_most_three_partners_are_pulled_in_and_the_anchor_is_never_the_victim():
    views = fleet(12)
    pairs = [("v10", f"v{i}") for i in (4, 5, 6, 7)]
    got = ids(sm.select_views(views, axis(10), 6, pairs))
    assert "v10" in got and got[:3] == ["v0", "v1", "v2"] and len(got) == 6
    assert len([p for p in ("v4", "v5", "v6", "v7") if p in got]) <= 3


def test_no_room_for_a_partner_leaves_the_pair_apart():
    views = fleet()
    assert ids(sm.select_views(views, axis(7), 3, [("v0", "v7")])) == ["v0", "v1", "v2"]


def test_near_duplicates_take_one_slot():
    a = axis(0)
    twin = [x + 0.001 for x in a]
    views = [
        v("a", a, text="I overstate how sure I am"),
        v("a2", twin, text="I overstate how certain I am"),
        v("b", axis(1)),
        v("c", axis(2)),
        v("d", axis(3)),
    ]
    res = sm.select_views(views, axis(0), 4)
    assert "a2" not in ids(res) and ids(res) == ["a", "b", "c", "d"]
    assert res["unshown"] == 0  # the twin is shown through the stronger one
    # the guard still keeps a negation apart
    views[1]["text"] = "I do not overstate how sure I am"
    assert "a2" in ids(sm.select_views(views, axis(0), 5))


def test_selection_is_deterministic_and_respects_the_cap():
    views = fleet(9)
    first = ids(sm.select_views(views, axis(4), 6, [("v4", "v8")]))
    assert first == ids(sm.select_views(list(views), axis(4), 6, [("v4", "v8")]))
    assert len(first) == 6
    assert len(sm.select_views(views, axis(4), 0)["selected"]) == 0


# -- the context block -----------------------------------------------------------------------


def srow(name, emb, **kw):
    return {
        "id": uuid.uuid4(), "node_type": "opinion", "label": name,
        "summary": f"I think {name}.", "embedding": emb, **kw,
    }


class Store:
    def __init__(self, rows, links=()):
        self.rows, self.links, self.calls = rows, list(links), 0

    async def active_self(self, user_id, **kw):
        self.calls += 1
        assert kw.get("all_views")
        return self.rows

    async def self_links(self, user_id):
        return self.links

    async def active_persona(self, user_id, **kw):
        return []


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SPARKY_DB_URL", "postgresql://u:p@localhost:1/none")
    monkeypatch.delenv("SPARKY_SELF_MAX_VIEWS", raising=False)
    monkeypatch.setenv("SPARKY_SELF_MAX_VIEWS", "5")


NAMES = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel"]


def rows8():
    return [srow(n, axis(i)) for i, n in enumerate(NAMES)]


def asm(store, msg_axis, redis=None):
    return ContextAssembler(
        store=store, redis_client=redis or fakeredis.FakeRedis(),
        embedder=(lambda t: axis(msg_axis)) if msg_axis is not None else (lambda t: [0.0] * 12),
    )


def own(block):
    return block.split("<own_views>")[1].split("</own_views>")[0]


async def test_block_shows_pinned_then_relevant_and_a_more_line():
    out = own(await asm(Store(rows8()), 6).assemble("u", "tell me about golf"))
    lines = [l for l in out.splitlines() if l]
    assert [l.split("] ")[1][:20] for l in lines[:5]] == [
        f"I think {n}." for n in ("alpha", "bravo", "charlie", "golf", "delta")
    ]
    assert lines[-1] == "(+3 more active views not shown this turn; list_self_model shows all)"


async def test_block_without_a_message_embedding_uses_standing_order():
    out = own(await asm(Store(rows8()), None).assemble("u", "hi"))
    assert "I think delta." in out and "I think golf." not in out
    assert "(+3 more active views" in out


async def test_no_more_line_when_everything_is_shown(monkeypatch):
    monkeypatch.setenv("SPARKY_SELF_MAX_VIEWS", "10")
    out = own(await asm(Store(rows8()), 1).assemble("u", "hi"))
    assert "more active views" not in out


def tension(rows, i, j):
    return {"relation": "IN_TENSION_WITH", "source_id": rows[i]["id"], "target_id": rows[j]["id"]}


async def test_a_tension_pair_is_shown_together_with_its_line():
    rows = rows8()
    store = Store(rows, [tension(rows, 7, 5)])
    out = own(await asm(store, 7).assemble("u", "hotel please"))
    assert "I think hotel." in out and "I think foxtrot." in out
    assert 'Tension: "I think hotel." vs "I think foxtrot."' in out or \
        'Tension: "I think foxtrot." vs "I think hotel."' in out


async def test_a_half_shown_tension_never_renders_a_line(monkeypatch):
    monkeypatch.setenv("SPARKY_SELF_MAX_VIEWS", "3")  # pinned core only, no room to swap
    rows = rows8()
    out = own(await asm(Store(rows, [tension(rows, 0, 7)]), 7).assemble("u", "hi"))
    assert "Tension:" not in out and "I think hotel." not in out


async def test_cache_holds_every_active_view_and_is_not_keyed_by_message():
    rows = rows8()
    store, redis = Store(rows), fakeredis.FakeRedis()
    a = await asm(store, 1, redis).assemble("u", "first message")
    cached = json.loads(redis.get(sm.self_cache_key("u")))
    assert len([i for i in cached if i.get("node_type") == "opinion"]) == 8
    assert all(i["emb"] for i in cached)
    b = await asm(store, 6, redis).assemble("u", "another message")
    assert store.calls == 1  # the second turn used the cache, selection ran again
    assert own(a) != own(b)
    assert len(redis.keys("sparky:self:active:*")) == 1


async def test_char_budget_still_holds(monkeypatch):
    monkeypatch.setenv("SPARKY_CONTEXT_MAX_BLOCK_CHARS", "3500")
    rows = [srow(f"{n} " + "word " * 80, axis(i)) for i, n in enumerate(NAMES)]
    out = await asm(Store(rows), 3).assemble("u", "hi")
    assert len(out) <= 3500


def test_a_pair_both_picked_by_relevance_is_not_broken_by_a_partner():
    views = fleet(12)
    # v10 and v11 are both relevant to the message (axis mix) and in tension
    q = [0.0] * 12
    q[10] = q[11] = 1.0
    got = ids(sm.select_views(views, q, 5, [("v10", "v11"), ("v10", "v6")]))
    assert {"v10", "v11"} <= set(got) and len(got) == 5


def test_odd_inputs_never_crash():
    assert sm.select_views([], axis(0), 5) == {"selected": [], "unshown": 0}
    assert ids(sm.select_views(fleet(4), axis(0), 2)) == ["v0", "v1"]  # cap below pinned
    assert ids(sm.select_views(fleet(5), [1.0, 2.0], 4)) == ["v0", "v1", "v2", "v3"]  # wrong dimension
    mixed = [v("a", None), v("b", axis(1)), v("c", None), v("d", axis(3)), v("e", axis(4))]
    got = ids(sm.select_views(mixed, axis(4), 5))
    assert sorted(got) == ["a", "b", "c", "d", "e"]
