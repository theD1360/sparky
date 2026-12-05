"""KGStore against a real Postgres + pgvector database."""

from __future__ import annotations

import asyncio
import os

import pytest
from conftest import emb, unit
from sqlalchemy import text

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"
    ),
]



def prov(n=1, urls=None, snippet="s"):
    return {
        "thread_id": f"t{n}",
        "checkpoint_id": f"c{n}",
        "source_urls": urls or [f"http://src/{n}"],
        "snippet": snippet,
    }


async def count(db_manager, table="kg_nodes", where="TRUE"):
    async with db_manager.get_session() as s:
        return (
            await s.execute(text(f"SELECT count(*) FROM {table} WHERE {where}"))
        ).scalar_one()


async def domain(store, label, vec, node_type="concept", n=1):
    return await store.upsert_node(
        "domain", node_type, label, f"about {label}", vec, prov(n)
    )


async def test_similarity_089_merges_and_enriches(store, db_manager):
    first_id, created = await store.upsert_node(
        "domain", "concept", "A", "first summary", unit(0), prov(1)
    )
    assert created
    second_id, created = await store.upsert_node(
        "domain", "concept", "A2", "second summary", emb(0.89), prov(2)
    )
    assert (second_id, created) == (first_id, False)
    assert await count(db_manager) == 1
    node = await store.get_node(first_id)
    assert "first summary" in node["summary"] and "second summary" in node["summary"]
    p = node["provenance"]
    assert p["thread_id"] == "t1"
    assert [s["checkpoint_id"] for s in p["sources"]] == ["c1", "c2"]
    assert p["source_urls"] == ["http://src/1", "http://src/2"]


async def test_similarity_087_inserts_second_row(store, db_manager):
    a, _ = await domain(store, "A", unit(0))
    b, created = await domain(store, "B", emb(0.87), n=2)
    assert created and a != b
    assert await count(db_manager) == 2


async def test_merge_skips_summary_already_contained_and_caps(store):
    nid, _ = await store.upsert_node(
        "domain", "concept", "A", "long summary text", unit(0), prov(1)
    )
    await store.upsert_node("domain", "concept", "A", "summary", emb(0.95), prov(2))
    assert (await store.get_node(nid))["summary"] == "long summary text"
    await store.upsert_node("domain", "concept", "A", "x" * 5000, emb(0.95), prov(3))
    assert len((await store.get_node(nid))["summary"]) == 2000


async def test_identical_sighting_not_duplicated_in_sources(store):
    nid, _ = await store.upsert_node("domain", "concept", "A", "s", unit(0), prov(1))
    await store.upsert_node("domain", "concept", "A", "s", unit(0), prov(1))
    assert len((await store.get_node(nid))["provenance"]["sources"]) == 1


async def test_domain_and_persona_do_not_cross_match(store, db_manager):
    d, _ = await domain(store, "A", unit(0))
    p, created = await store.upsert_node(
        "persona", "preference", "Likes A", "s", unit(0), prov(2), user_id="alice"
    )
    assert created and p != d
    assert await count(db_manager) == 2


async def test_persona_is_isolated_per_user(store, db_manager):
    a, _ = await store.upsert_node(
        "persona", "goal", "G", "s", unit(0), prov(1), user_id="alice"
    )
    b, created = await store.upsert_node(
        "persona", "goal", "G", "s", unit(0), prov(2), user_id="bob"
    )
    assert created and a != b
    again, created = await store.upsert_node(
        "persona", "goal", "G", "s", unit(0), prov(3), user_id="alice"
    )
    assert (again, created) == (a, False)
    assert await store.find_similar("persona", unit(0), user_id="carol") == []
    assert await count(db_manager) == 2


async def test_find_similar_strict_threshold_and_ordering(store):
    near, _ = await domain(store, "near", emb(0.95, 1))
    mid, _ = await domain(store, "mid", emb(0.90, 2), n=2)
    rows = await store.find_similar("domain", unit(0), limit=5)
    assert [r["id"] for r in rows] == [near, mid]
    assert rows[0]["similarity"] > rows[1]["similarity"]
    assert await store.find_similar("domain", unit(0), threshold=0.96) == []


async def test_user_anchor_is_unique(store, db_manager):
    a = await store.get_or_create_user_anchor("alice")
    assert await store.get_or_create_user_anchor("alice") == a
    assert await store.get_or_create_user_anchor("bob") != a
    assert await count(db_manager, where="node_type = 'user'") == 2
    node = await store.get_node(a)
    assert node["namespace"] == "persona" and node["has_embedding"] is False


async def test_edge_upsert_reinforces_and_caps(store, db_manager):
    a, _ = await domain(store, "A", unit(0))
    b, _ = await domain(store, "B", unit(5), n=2)
    first = await store.upsert_edge(
        a, b, "domain", "RELATES_TO", {"checkpoint_id": "c1"}
    )
    assert first["created"] and first["evidence_count"] == 1 and first["weight"] == 1.0
    second = await store.upsert_edge(
        a, b, "domain", "RELATES_TO", {"checkpoint_id": "c2"}
    )
    assert not second["created"] and second["id"] == first["id"]
    assert second["evidence_count"] == 2 and second["weight"] == pytest.approx(1.25)
    assert await count(db_manager, "kg_edges") == 1
    for i in range(30):
        last = await store.upsert_edge(
            a, b, "domain", "RELATES_TO", {"checkpoint_id": f"x{i}"}
        )
    assert last["weight"] == 5.0
    async with db_manager.get_session() as s:
        provenance = (
            await s.execute(text("SELECT provenance FROM kg_edges"))
        ).scalar_one()
    assert provenance["checkpoint_id"] == "c1"
    assert len(provenance["sources"]) == 20
    assert provenance["sources"][-1]["checkpoint_id"] == "x29"


async def test_active_persona_threshold_and_decay(store, db_manager):
    anchor = await store.get_or_create_user_anchor("alice")
    nodes = {}
    for i, label in enumerate(["two", "three", "old", "fresh"]):
        nodes[label], _ = await store.upsert_node(
            "persona",
            "preference",
            label,
            f"{label} summary",
            unit(10 + i),
            prov(i),
            user_id="alice",
        )
    other, _ = await store.upsert_node(
        "persona", "goal", "bobs", "s", unit(20), prov(9), user_id="bob"
    )
    bob_anchor = await store.get_or_create_user_anchor("bob")

    async def reinforce(label, times, anchor_id=anchor, node=None):
        for i in range(times):
            await store.upsert_edge(
                anchor_id, node or nodes[label], "persona", "PREFERS", prov(i)
            )

    await reinforce("two", 2)
    await reinforce("three", 3)
    await reinforce("old", 5)
    await reinforce("fresh", 3)
    await reinforce("bobs", 5, anchor_id=bob_anchor, node=other)

    rows = await store.active_persona("alice")
    labels = [r["label"] for r in rows]
    assert "two" not in labels and "bobs" not in labels
    assert labels[0] == "old"  # highest weight, no decay yet
    assert set(labels) == {"old", "three", "fresh"}
    assert all(r["relation"] == "PREFERS" and r["evidence_count"] >= 3 for r in rows)

    async with db_manager.get_session() as s:
        await s.execute(
            text(
                "UPDATE kg_edges SET last_reinforced_at = now() - interval '60 days' "
                "WHERE target_id = :id"
            ),
            {"id": nodes["old"]},
        )
    labels = [r["label"] for r in await store.active_persona("alice")]
    assert labels[-1] == "old"
    assert await store.active_persona("alice", min_evidence=6) == []
    assert len(await store.active_persona("alice", limit=1)) == 1


async def test_domain_context_top_k_with_neighbors(store):
    center, _ = await domain(store, "center", unit(0))
    near, _ = await domain(store, "near", emb(0.7, 1), n=2)
    far, _ = await domain(store, "far", emb(0.2, 2), n=3)
    outer, _ = await domain(store, "outer", emb(0.15, 7), n=4)  # related enough for the default floor
    await store.upsert_edge(center, outer, "domain", "SUPPORTS", prov())
    await store.upsert_edge(near, center, "domain", "PART_OF", prov())
    # a persona node must never show up
    await store.upsert_node(
        "persona", "goal", "persona", "s", unit(0), prov(), user_id="alice"
    )

    ctx = await store.domain_context(unit(0), k=2)
    assert [c["label"] for c in ctx] == ["center", "near"]
    assert ctx[0]["similarity"] == pytest.approx(1.0)
    assert {"id", "node_type", "summary", "provenance"} <= ctx[0].keys()
    center_n = {
        (n["direction"], n["relation"], n["label"]) for n in ctx[0]["neighbors"]
    }
    assert center_n == {("out", "SUPPORTS", "outer"), ("in", "PART_OF", "near")}
    assert ctx[1]["neighbors"][0]["direction"] == "out"
    filtered = await store.domain_context(unit(0), k=5, min_similarity=0.5)
    assert [c["label"] for c in filtered] == ["center", "near"]
    assert far not in [c["id"] for c in filtered]
    everything = await store.domain_context(unit(0), k=10)
    # ordered by similarity; the persona node never appears
    assert [c["label"] for c in everything] == ["center", "near", "far", "outer"]
    sims = [c["similarity"] for c in everything]
    assert sims == sorted(sims, reverse=True)
    assert sims[2] == pytest.approx(0.2, abs=1e-3)


async def test_domain_context_caps_neighbors_at_five(store):
    hub, _ = await domain(store, "hub", unit(0))
    for i in range(7):
        n, _ = await domain(store, f"n{i}", emb(0.5, 30 + i), n=i)
        await store.upsert_edge(hub, n, "domain", "RELATES_TO", prov())
    ctx = await store.domain_context(unit(0), k=1)
    assert len(ctx[0]["neighbors"]) == 5


async def _gap_pair(store, sim, node_types=("concept", "concept")):
    a, _ = await store.upsert_node("domain", node_types[0], "A", "a", unit(0), prov(1))
    b, _ = await store.upsert_node(
        "domain", node_types[1], "B", "b", emb(sim), prov(2), threshold=0.999
    )
    return a, b


async def test_find_gaps_returns_unlinked_pair(store):
    a, b = await _gap_pair(store, 0.80)
    gaps = await store.find_gaps([a])
    assert len(gaps) == 1
    assert gaps[0]["a"]["id"] == a and gaps[0]["b"]["id"] == b
    assert gaps[0]["similarity"] == pytest.approx(0.80, abs=1e-3)
    assert {"id", "label", "summary"} == set(gaps[0]["a"])


async def test_find_gaps_unordered_pairs_not_duplicated(store):
    a, b = await _gap_pair(store, 0.80)
    assert len(await store.find_gaps([a, b])) == 1


@pytest.mark.parametrize("sim", [0.95, 0.50, 0.7495, 0.8805])
async def test_find_gaps_ignores_out_of_band(store, sim):
    a, _ = await _gap_pair(store, sim)
    assert await store.find_gaps([a]) == []


@pytest.mark.parametrize("sim", [0.7505, 0.8795])
async def test_find_gaps_includes_just_inside_band(store, sim):
    a, b = await _gap_pair(store, sim)
    gaps = await store.find_gaps([a])
    assert [g["b"]["id"] for g in gaps] == [b]


@pytest.mark.parametrize("sim, merges", [(0.8795, False), (0.8805, True)])
async def test_merge_threshold_boundary(store, db_manager, sim, merges):
    first, _ = await domain(store, "A", unit(0))
    second, created = await domain(store, "B", emb(sim), n=2)
    assert created is (not merges)
    assert (second == first) is merges
    assert await count(db_manager) == (1 if merges else 2)


# -- concurrency (real transactions through separate sessions) --------------

N_WRITERS = 6


_barrier = None


async def _locked_upsert(store, namespace, label, summary, vec, n, user_id=None):
    async with store.session() as s:
        await s.execute(text("SELECT 1"))  # make sure the connection is open
        if _barrier is not None:
            await _barrier.wait()  # start all writers together
        await store.lock_scope(namespace, user_id, session=s)
        return await store.upsert_node(
            namespace,
            "concept" if namespace == "domain" else "goal",
            label,
            summary,
            vec,
            prov(n),
            user_id=user_id,
            session=s,
        )


@pytest.fixture(autouse=True)
def _start_together():
    global _barrier
    _barrier = asyncio.Barrier(N_WRITERS)
    yield
    _barrier = None


async def test_concurrent_new_concept_inserts_exactly_one_row(store, db_manager):
    results = await asyncio.gather(
        *(
            _locked_upsert(store, "domain", "Same", f"frag{i}", unit(0), i)
            for i in range(N_WRITERS)
        )
    )
    assert len({r[0] for r in results}) == 1
    assert sum(1 for _, created in results if created) == 1
    assert await count(db_manager) == 1


async def test_concurrent_persona_inserts_one_row_per_user(store, db_manager):
    results = await asyncio.gather(
        *(
            _locked_upsert(
                store, "persona", "G", f"f{i}", unit(0), i, user_id=f"user{i % 2}"
            )
            for i in range(N_WRITERS)
        )
    )
    assert sum(1 for _, created in results if created) == 2
    assert await count(db_manager) == 2


async def test_concurrent_merges_keep_every_fragment_and_source(store):
    nid, _ = await store.upsert_node(
        "domain", "concept", "A", "base", unit(0), prov(100)
    )
    results = await asyncio.gather(
        *(
            _locked_upsert(
                store, "domain", "A", f"frag{i}", emb(0.95, i + 1), i, user_id=None
            )
            for i in range(N_WRITERS)
        )
    )
    assert all(r == (nid, False) for r in results)
    node = await store.get_node(nid)
    for i in range(N_WRITERS):
        assert f"frag{i}" in node["summary"]
    checkpoints = {s["checkpoint_id"] for s in node["provenance"]["sources"]}
    assert checkpoints == {"c100"} | {f"c{i}" for i in range(N_WRITERS)}
    for i in range(N_WRITERS):
        assert f"http://src/{i}" in node["provenance"]["source_urls"]


async def test_lock_scope_blocks_same_scope_not_others(store, db_manager):
    async with store.session() as holder:
        await store.lock_scope("domain", session=holder)
        await store.lock_scope("persona", "alice", session=holder)
        # The same transaction may re-take its own locks.
        await store.lock_scope("domain", session=holder)

        async def contender(namespace, user_id):
            async with store.session() as s:
                await s.execute(text("SET LOCAL lock_timeout = '300ms'"))
                await store.lock_scope(namespace, user_id, session=s)

        with pytest.raises(Exception, match="lock"):
            await contender("domain", None)
        with pytest.raises(Exception, match="lock"):
            await contender("persona", "alice")
        await contender("persona", "bob")  # unrelated scope is free
    await contender("domain", None)  # released at commit


async def test_domain_node_with_user_id_rejected_by_real_store(store):
    with pytest.raises(ValueError):
        await store.upsert_node(
            "domain", "concept", "A", "s", unit(0), prov(), user_id="alice"
        )


@pytest.mark.parametrize("forward", [True, False])
async def test_find_gaps_ignores_linked_pair(store, forward):
    a, b = await _gap_pair(store, 0.80)
    src, dst = (a, b) if forward else (b, a)
    await store.upsert_edge(src, dst, "domain", "RELATES_TO", prov())
    assert await store.find_gaps([a]) == []


async def test_find_gaps_ignores_pair_already_bridged(store):
    a, b = await _gap_pair(store, 0.80)
    p = await store.insert_node("domain", "proposal", "bridge", "s", unit(40), prov())
    await store.upsert_edge(p, a, "domain", "BRIDGES_GAP", prov())
    await store.upsert_edge(p, b, "domain", "BRIDGES_GAP", prov())
    assert await store.find_gaps([a]) == []


async def test_find_gaps_ignores_proposals_and_persona(store):
    a, _ = await store.upsert_node("domain", "concept", "A", "a", unit(0), prov(1))
    await store.insert_node("domain", "proposal", "P", "p", emb(0.8), prov())
    await store.upsert_node(
        "persona", "goal", "G", "g", emb(0.8, 3), prov(), user_id="u"
    )
    assert await store.find_gaps([a]) == []
    assert await store.find_gaps([]) == []


async def test_missing_embeddings_backfill(store, db_manager):
    async with db_manager.get_session() as s:
        nid = (
            await s.execute(
                text(
                    "INSERT INTO kg_nodes (namespace, node_type, label) "
                    "VALUES ('domain', 'concept', 'legacy') RETURNING id"
                )
            )
        ).scalar_one()
    await store.get_or_create_user_anchor("alice")  # anchors are never "missing"
    missing = await store.nodes_missing_embeddings(10)
    assert [m["id"] for m in missing] == [nid]
    await store.set_embedding(nid, unit(0))
    assert await store.nodes_missing_embeddings(10) == []
    assert (await store.find_similar("domain", unit(0)))[0]["id"] == nid


async def test_session_param_shares_one_transaction(store, db_manager):
    with pytest.raises(RuntimeError):
        async with store.session() as s:
            await store.upsert_node(
                "domain", "concept", "A", "s", unit(0), prov(), session=s
            )
            raise RuntimeError("rollback")
    assert await count(db_manager) == 0
