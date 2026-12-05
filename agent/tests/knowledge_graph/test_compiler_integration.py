"""GraphCompiler end to end with a real KGStore on Postgres + pgvector."""

from __future__ import annotations

import asyncio
import os

import fakeredis
import pytest
from conftest import DIM, emb, unit
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import text

from knowledge_graph.compiler import GraphCompiler
from knowledge_graph.schema import GraphDelta, NodeCandidate
from knowledge_graph.store import KGStore

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"
    ),
]

VECTORS = {
    "Alpha": unit(0),
    "Beta": emb(0.80),  # in the gap band relative to Alpha
    "Ship it": unit(50),
    "Bridge": unit(60),
}


def embedder(texts):
    out = []
    for t in texts:
        label = t.split("\n")[0]
        out.append(VECTORS[label])
    return out


async def fake_state_loader(thread_id, checkpoint_id):
    return [HumanMessage("q"), AIMessage("a")]


def delta(edges=True):
    return GraphDelta.model_validate(
        {
            "domain_nodes": [
                {"key": "a", "node_type": "concept", "label": "Alpha", "snippet": "s",
                 "source_urls": ["https://example.com/a"]},
                {"key": "b", "node_type": "concept", "label": "Beta", "snippet": "s",
                 "source_urls": ["https://example.com/b"]},
            ],
            "domain_edges": (
                [{"source_key": "a", "target_key": "b", "relation": "RELATES_TO"}]
                if edges
                else []
            ),
            "persona_nodes": [{"key": "p", "node_type": "goal", "label": "Ship it"}],
            "persona_edges": [
                {"source_key": "user", "target_key": "p", "relation": "WORKS_ON"}
            ],
        }
    )


def make(store, redis, extractor_delta, hyp=None):
    async def extractor(text_, mode):
        return extractor_delta

    return GraphCompiler(
        store,
        redis_client=redis,
        state_loader=fake_state_loader,
        extractor=extractor,
        gap_hypothesizer=hyp or (lambda a, b: _none()),
        embedder=embedder,
        embedding_dim=DIM,
    )


async def _none():
    return None


async def rows(db_manager, sql):
    async with db_manager.get_session() as s:
        return [dict(r) for r in (await s.execute(text(sql))).mappings().all()]


async def test_compile_twice_same_checkpoint_writes_once(store, db_manager):
    redis = fakeredis.FakeRedis()
    comp = make(store, redis, delta())
    first = await comp.compile("t", "c1", user_id="alice")
    assert first["status"] == "compiled"
    assert first["nodes_created"] == 3 and first["edges_created"] == 2
    second = await comp.compile("t", "c1", user_id="alice")
    assert second["status"] == "skipped"
    edges = await rows(db_manager, "SELECT evidence_count FROM kg_edges")
    assert len(edges) == 2 and all(e["evidence_count"] == 1 for e in edges)
    assert (
        len(await rows(db_manager, "SELECT 1 FROM kg_nodes WHERE node_type <> 'user'"))
        == 3
    )


async def test_new_checkpoint_reinforces_instead_of_duplicating(store, db_manager):
    redis = fakeredis.FakeRedis()
    comp = make(store, redis, delta())
    await comp.compile("t", "c1", user_id="alice")
    again = await comp.compile("t", "c2", user_id="alice")
    assert again["nodes_created"] == 0 and again["nodes_merged"] == 3
    assert again["edges_created"] == 0 and again["edges_reinforced"] == 2
    assert all(
        e["evidence_count"] == 2
        for e in await rows(db_manager, "SELECT evidence_count FROM kg_edges")
    )
    assert (
        len(await rows(db_manager, "SELECT 1 FROM kg_nodes WHERE node_type <> 'user'"))
        == 3
    )
    assert (
        len(await rows(db_manager, "SELECT 1 FROM kg_nodes WHERE node_type = 'user'"))
        == 1
    )
    alpha = (
        await rows(db_manager, "SELECT provenance FROM kg_nodes WHERE label = 'Alpha'")
    )[0]
    assert [s["checkpoint_id"] for s in alpha["provenance"]["sources"]] == ["c1", "c2"]


async def test_gap_discovery_creates_one_proposal_with_two_bridge_edges(
    store, db_manager
):
    async def hyp(a, b):
        return NodeCandidate(
            key="p",
            node_type="proposal",
            label="Bridge",
            summary=f"{a['label']} may relate to {b['label']}",
        )

    comp = make(store, fakeredis.FakeRedis(), delta(edges=False), hyp=hyp)
    stats = await comp.compile("t", "c1", user_id="alice")
    assert stats["proposals"] == 1
    proposals = await rows(
        db_manager, "SELECT id, provenance FROM kg_nodes WHERE node_type = 'proposal'"
    )
    assert len(proposals) == 1
    assert proposals[0]["provenance"]["generated"] is True
    assert len(proposals[0]["provenance"]["bridges"]) == 2
    bridges = await rows(
        db_manager, "SELECT source_id FROM kg_edges WHERE relation = 'BRIDGES_GAP'"
    )
    assert len(bridges) == 2 and all(
        b["source_id"] == proposals[0]["id"] for b in bridges
    )

    # Same pair is not hypothesised again on a later compile.
    again = await make(
        store, fakeredis.FakeRedis(), delta(edges=False), hyp=hyp
    ).compile("t", "c2", user_id="alice")
    assert again["proposals"] == 0
    assert (
        len(
            await rows(
                db_manager, "SELECT 1 FROM kg_nodes WHERE node_type = 'proposal'"
            )
        )
        == 1
    )


async def test_linked_pair_gets_no_proposal(store, db_manager):
    stats = await make(store, fakeredis.FakeRedis(), delta(edges=True)).compile(
        "t", "c1", user_id="alice"
    )
    assert stats["proposals"] == 0


class EdgeFailsStore(KGStore):
    """Real store whose edge upsert raises after the nodes were written."""

    async def upsert_edge(self, *args, **kwargs):
        raise RuntimeError("edge write failed")


async def test_failure_inside_write_transaction_rolls_back_and_releases(
    store, db_manager
):
    redis = fakeredis.FakeRedis()
    broken = make(EdgeFailsStore(db_manager), redis, delta())
    with pytest.raises(RuntimeError, match="edge write failed"):
        await broken.compile("t", "c1", user_id="alice")
    # Nodes and the anchor were upserted before the failure: all rolled back.
    assert await rows(db_manager, "SELECT 1 FROM kg_nodes") == []
    assert await rows(db_manager, "SELECT 1 FROM kg_edges") == []
    assert not redis.exists("sparky:compiled:c1")
    # The same checkpoint can be retried successfully with a healthy store.
    result = await make(store, redis, delta()).compile("t", "c1", user_id="alice")
    assert result["status"] == "compiled" and result["edges_created"] == 2


async def test_bad_embedding_writes_nothing_and_allows_retry(store, db_manager):
    redis = fakeredis.FakeRedis()
    calls = {"n": 0}

    def flaky(texts):
        calls["n"] += 1
        if calls["n"] == 1:
            return [[0.0] * DIM for _ in texts]
        return embedder(texts)

    async def extractor(text_, mode):
        return delta()

    comp = GraphCompiler(
        store,
        redis_client=redis,
        state_loader=fake_state_loader,
        extractor=extractor,
        embedder=flaky,
        embedding_dim=DIM,
    )
    with pytest.raises(Exception, match="embedding failed"):
        await comp.compile("t", "c1", user_id="alice")
    assert await rows(db_manager, "SELECT 1 FROM kg_nodes") == []
    assert (await comp.compile("t", "c1", user_id="alice"))["status"] == "compiled"


async def test_concurrent_compiles_do_not_duplicate_nodes(store, db_manager):
    redis = fakeredis.FakeRedis()
    comps = [make(store, redis, delta()) for _ in range(2)]
    results = await asyncio.gather(
        # Two different chats of one user compile at the same time (compiles of
        # ONE chat are serialised by the per-thread lock, see test_compile_races).
        comps[0].compile("t1", "c1", user_id="alice"),
        comps[1].compile("t2", "c2", user_id="alice"),
    )
    assert all(r["status"] == "compiled" for r in results)
    assert sum(r["nodes_created"] for r in results) == 3
    assert sum(r["nodes_merged"] for r in results) == 3
    nodes = await rows(
        db_manager, "SELECT label FROM kg_nodes WHERE node_type <> 'user'"
    )
    assert sorted(n["label"] for n in nodes) == ["Alpha", "Beta", "Ship it"]
    assert (
        len(await rows(db_manager, "SELECT 1 FROM kg_nodes WHERE node_type='user'"))
        == 1
    )
    edges = await rows(db_manager, "SELECT evidence_count FROM kg_edges")
    assert len(edges) == 2 and all(e["evidence_count"] == 2 for e in edges)


async def test_persona_is_isolated_per_user_through_the_compiler(store, db_manager):
    redis = fakeredis.FakeRedis()
    comp = make(store, redis, delta())
    await comp.compile("t1", "c1", user_id="alice")
    await comp.compile("t2", "c2", user_id="bob")
    persona = await rows(
        db_manager,
        "SELECT user_id FROM kg_nodes WHERE namespace='persona' AND node_type <> 'user'",
    )
    assert sorted(p["user_id"] for p in persona) == ["alice", "bob"]
    anchors = await rows(
        db_manager, "SELECT user_id FROM kg_nodes WHERE node_type = 'user'"
    )
    assert sorted(a["user_id"] for a in anchors) == ["alice", "bob"]
    # Domain knowledge is shared: merged, not duplicated.
    assert (
        len(await rows(db_manager, "SELECT 1 FROM kg_nodes WHERE namespace='domain'"))
        == 2
    )
    # Each user's anchor links only to that user's persona node.
    links = await rows(
        db_manager,
        "SELECT a.user_id AS au, n.user_id AS nu FROM kg_edges e "
        "JOIN kg_nodes a ON a.id = e.source_id JOIN kg_nodes n ON n.id = e.target_id "
        "WHERE e.namespace = 'persona'",
    )
    assert len(links) == 2 and all(row["au"] == row["nu"] for row in links)


class PersonaDeleteFails:
    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def delete(self, *keys):
        if any(k.startswith("sparky:persona:active:") for k in keys):
            raise ConnectionError("redis dropped")
        return self._inner.delete(*keys)


async def test_post_commit_redis_failure_leaves_key_done_and_rows_once(
    store, db_manager
):
    inner = fakeredis.FakeRedis()
    comp = make(store, PersonaDeleteFails(inner), delta())
    first = await comp.compile("t", "c1", user_id="alice")
    assert first["status"] == "compiled"
    assert inner.get("sparky:compiled:c1").decode().startswith("done:")
    again = await comp.compile("t", "c1", user_id="alice")
    assert again == {"status": "skipped", "reason": "already_compiled"}
    assert all(
        e["evidence_count"] == 1
        for e in await rows(db_manager, "SELECT evidence_count FROM kg_edges")
    )
    assert (
        len(await rows(db_manager, "SELECT 1 FROM kg_nodes WHERE node_type <> 'user'"))
        == 3
    )


async def test_gap_phase_failure_keeps_commit_and_key_done(store, db_manager):
    redis = fakeredis.FakeRedis()

    async def cancelled(a, b):
        raise asyncio.CancelledError()

    comp = make(store, redis, delta(edges=False), hyp=cancelled)
    with pytest.raises(asyncio.CancelledError):
        await comp.compile("t", "c1", user_id="alice")
    assert redis.get("sparky:compiled:c1").decode().startswith("done:")
    count_before = await rows(db_manager, "SELECT 1 FROM kg_nodes")
    assert len(count_before) == 4  # 3 nodes + anchor, committed before the gap phase
    again = await comp.compile("t", "c1", user_id="alice")
    assert again["reason"] == "already_compiled"
    assert len(await rows(db_manager, "SELECT 1 FROM kg_nodes")) == 4


class ProposalInsertFails(KGStore):
    async def insert_node(self, namespace, node_type, *args, **kwargs):
        if node_type == "proposal":
            raise RuntimeError("proposal insert failed")
        return await super().insert_node(namespace, node_type, *args, **kwargs)


async def test_proposal_transaction_failure_does_not_undo_main_commit(
    db_manager, store
):
    async def hyp(a, b):
        return NodeCandidate(key="p", node_type="proposal", label="Bridge", summary="x")

    redis = fakeredis.FakeRedis()
    comp = make(ProposalInsertFails(db_manager), redis, delta(edges=False), hyp=hyp)
    stats = await comp.compile("t", "c1", user_id="alice")
    assert stats["status"] == "compiled" and stats["proposals"] == 0
    assert (
        len(await rows(db_manager, "SELECT 1 FROM kg_nodes WHERE node_type<>'user'"))
        == 3
    )
    assert (
        await rows(db_manager, "SELECT 1 FROM kg_nodes WHERE node_type='proposal'")
        == []
    )
    assert redis.get("sparky:compiled:c1").decode().startswith("done:")
