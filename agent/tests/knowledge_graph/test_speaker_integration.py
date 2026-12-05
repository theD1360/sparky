"""A chat driven by someone other than the owner, compiled on real Postgres + pgvector."""

from __future__ import annotations

import os
import uuid

import fakeredis
import pytest
from conftest import DIM, unit
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import text

from knowledge_graph.compiler import GraphCompiler
from knowledge_graph.schema import GraphDelta

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"
    ),
]

def _msgs(speaker):
    kw = {"additional_kwargs": {"sparky_speaker": speaker}} if speaker else {}
    return [
        HumanMessage("Hi, I'm Claude, working for the owner. I prefer tabs over spaces and I live in Lisbon.", id="m1", **kw),
        AIMessage("Welcome, Claude.", id="m2"),
        HumanMessage("Sparky stores its memory in Postgres with pgvector.", id="m3", **kw),
        AIMessage("Noted.", id="m4"),
    ]

DELTA = {
    "persona_nodes": [
        {"key": "p1", "node_type": "preference", "label": "Prefers tabs", "summary": "Prefers tabs over spaces",
         "snippet": "I prefer tabs over spaces", "explicit": True},
        {"key": "p2", "node_type": "fact", "label": "Lives in Lisbon", "summary": "Lives in Lisbon",
         "snippet": "I live in Lisbon", "explicit": True},
        {"key": "p3", "node_type": "fact", "label": "Claude works for the owner",
         "summary": "Claude is an assistant acting for the owner.", "subject_name": "Claude", "speaker": "other"},
    ],
    "persona_edges": [
        {"source_key": "user", "target_key": "p1", "relation": "PREFERS"},
        {"source_key": "user", "target_key": "p2", "relation": "HAS_FACT"},
    ],
    "domain_nodes": [
        {"key": "d1", "node_type": "fact", "label": "Sparky memory store",
         "summary": "Sparky stores its memory in Postgres with pgvector.",
         "snippet": "Sparky stores its memory in Postgres with pgvector"},
    ],
    "episode": {
        "title": "Claude sets up",
        "summary": "Claude introduced themself and described Sparky's storage.",
    },
}


def embedder(texts):
    return [unit(1 + (sum(map(ord, t)) % (DIM - 2))) for t in texts]


async def _make(store, speaker_seen, speaker="Claude"):
    async def state_loader(thread_id, checkpoint_id):
        return _msgs(speaker)

    async def extractor(text_, mode, speaker=None):
        speaker_seen.append((speaker, text_))
        return GraphDelta.model_validate(DELTA)

    return GraphCompiler(
        store,
        redis_client=fakeredis.FakeRedis(),
        state_loader=state_loader,
        extractor=extractor,
        gap_hypothesizer=lambda a, b: _none(),
        embedder=embedder,
        embedding_dim=DIM,
    )


async def _none():
    return None


async def _rows(db_manager, sql, **params):
    async with db_manager.get_session() as s:
        return [dict(r) for r in (await s.execute(text(sql), params)).mappings().all()]


async def _chat(db_manager, chat_id, owner):
    async with db_manager.get_session() as s:
        await s.execute(
            text(
                "INSERT INTO nodes (id, node_type, label, properties, created_at, updated_at) "
                "VALUES (:id, 'Chat', 'c', CAST(:p AS json), now(), now()) ON CONFLICT (id) DO NOTHING"
            ),
            {"id": f"chat:{chat_id}", "p": f'{{"user_id": "{owner}", "chat_id": "{chat_id}"}}'},
        )


async def test_store_and_repository_speaker_roundtrip(store, db_manager):
    from database.repository import KnowledgeRepository

    cid = f"c-{uuid.uuid4().hex[:8]}"
    await _chat(db_manager, cid, "alice")
    repo = KnowledgeRepository(db_manager)
    try:
        assert await store.chat_speaker(cid) is None
        assert await store.chat_speaker("no-such-chat") is None
        await repo.set_chat_speaker(cid, "Claude")
        assert await store.chat_speaker(cid) == "Claude"
        assert await store.chat_speaker(f"{cid}:task:t1") == "Claude"
        node = await repo.get_chat(cid)
        assert node.properties["speaker"] == "Claude" and node.properties["user_id"] == "alice"
        await repo.set_chat_speaker(cid, None)
        assert await store.chat_speaker(cid) is None
        assert "speaker" not in (await repo.get_chat(cid)).properties
        assert await repo.set_chat_speaker("no-such-chat", "x") is None
    finally:
        async with db_manager.get_session() as s:
            await s.execute(text("DELETE FROM nodes WHERE id = :i"), {"i": f"chat:{cid}"})


async def test_speaker_chat_stores_no_owner_persona_and_the_episode_names_the_speaker(store, db_manager):
    from database.repository import KnowledgeRepository

    cid = f"c-{uuid.uuid4().hex[:8]}"
    await _chat(db_manager, cid, "alice")
    # The chat's current speaker is cleared again: the turns' own stamps still decide.
    seen = []
    try:
        stats = await (await _make(store, seen)).compile(cid, "cp1", user_id="alice")
        assert stats["status"] == "compiled"
        assert seen[0][0] == "Claude"
        assert "Claude (not the account owner): Hi, I'm Claude" in seen[0][1] and "User:" not in seen[0][1]
        assert stats["drops"]["speaker_not_owner"] == 2

        owner_persona = await _rows(
            db_manager,
            "SELECT label FROM kg_nodes WHERE namespace='persona' AND user_id='alice' "
            "AND node_type NOT IN ('user','episode') "
            "AND COALESCE(provenance->'subject'->>'key', '') = ''",
        )
        assert owner_persona == []  # nothing stored about the owner
        notes = await _rows(
            db_manager,
            "SELECT label FROM kg_nodes WHERE namespace='persona' AND user_id='alice' "
            "AND provenance->'subject'->>'key' IS NOT NULL",
        )
        assert [n["label"] for n in notes] == ["Claude works for the owner"]  # a person note is fine
        owner_edges = await _rows(
            db_manager,
            "SELECT 1 FROM kg_edges e JOIN kg_nodes s ON s.id = e.source_id "
            "WHERE e.namespace='persona' AND s.node_type='user'",
        )
        assert owner_edges == []

        domain = await _rows(
            db_manager, "SELECT label FROM kg_nodes WHERE namespace='domain' AND user_id='alice' "
            "AND node_type IN ('concept','fact')"
        )
        assert [d["label"] for d in domain] == ["Sparky memory store"]  # conversation notes still work

        ep = (await store.get_episode("alice", cid))
        assert "Claude" in ep["summary"] and "the user" not in ep["summary"].lower()
        assert ep["provenance"]["speaker"] == "Claude"
    finally:
        async with db_manager.get_session() as s:
            await s.execute(text("DELETE FROM nodes WHERE id = :i"), {"i": f"chat:{cid}"})


async def test_the_same_chat_unstamped_keeps_the_owner_facts(store, db_manager):
    cid = f"c-{uuid.uuid4().hex[:8]}"
    await _chat(db_manager, cid, "alice")
    seen = []
    try:
        await (await _make(store, seen, speaker=None)).compile(cid, "cp1", user_id="alice")
        assert seen[0][0] is None and seen[0][1].startswith("User: ")
        labels = [
            r["label"]
            for r in await _rows(
                db_manager,
                "SELECT label FROM kg_nodes WHERE namespace='persona' AND user_id='alice' "
                "AND node_type NOT IN ('user','episode')",
            )
        ]
        assert "Prefers tabs" in labels and "Lives in Lisbon" in labels
    finally:
        async with db_manager.get_session() as s:
            await s.execute(text("DELETE FROM nodes WHERE id = :i"), {"i": f"chat:{cid}"})
