"""Owner first/last name counts as the owner; exact-label persona duplicates merge.

Real Postgres + pgvector (``SPARKY_TEST_DB_URL``), like the other integration
tests. Diagnosis behind the label rule: two notes called "realtypad.ai project"
with different summaries embed 0.79-0.87 apart, below the 0.88 merge threshold,
so they never accumulated evidence toward the gate.
"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import fakeredis
import pytest
import pytest_asyncio
from conftest import DIM, unit
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import text

from knowledge_graph.compiler import GraphCompiler
from knowledge_graph.maintenance import merge_persona_duplicates
from knowledge_graph.schema import GraphDelta, normalize_label, subject_is_owner
from knowledge_graph.store import EDGE_WEIGHT_MAX, KGStore

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"
    ),
]

DIEGO = "u-diego"
OTHER = "u-other"


@pytest.fixture(autouse=True)
def _guards_off(monkeypatch):
    monkeypatch.setenv("SPARKY_COMPILE_MIN_USER_CHARS", "0")


def store(db_manager):
    return KGStore(db_manager)


@pytest_asyncio.fixture
async def users(db_manager):
    async with db_manager.get_session() as s:
        await s.execute(text("TRUNCATE users CASCADE"))
        for uid, username, extra in (
            (DIEGO, "diego alejos", {"display_name": "Dr. Diego A. Alejos",
                                      "aliases": ["Dee", "D"]}),
            (OTHER, "robin", {}),
        ):
            await s.execute(
                text(
                    "INSERT INTO users (id, username, email, password_hash, is_active, "
                    "is_verified, created_at, updated_at, extradata) VALUES "
                    "(:id, :u, :e, 'x', true, true, now(), now(), CAST(:x AS json))"
                ),
                {"id": uid, "u": username, "e": f"{uid}@x.test", "x": json.dumps(extra)},
            )
    yield
    async with db_manager.get_session() as s:
        await s.execute(text("TRUNCATE users CASCADE"))


PROV = {"thread_id": "t1", "checkpoint_id": "c1", "source_urls": [], "snippet": "s"}


# ----------------------------------------------------------------- FIX 1: owner names


async def test_owner_names_are_full_names_plus_the_first_name_only(store, users):
    names = await store.owner_names(DIEGO)
    keys = {n.casefold() for n in names}
    assert {"diego alejos", "diego", "dee"} <= keys
    assert "alejos" not in keys  # the LAST name alone is somebody else
    assert "dr" not in keys and "dr." not in keys  # a title is not a name
    assert "a" not in keys and "a." not in keys  # a one-letter word is no name
    assert "d" in keys  # (an alias is kept whole, as before)
    assert subject_is_owner("Diego", names)  # first name = owner
    assert subject_is_owner("Diego Alejos", names)
    assert subject_is_owner("Diego's", names)
    assert not subject_is_owner("ALEJOS", names)  # a spouse / relative
    assert not subject_is_owner("Maria Alejos", names)
    assert not subject_is_owner("Diego Smith Jr", names)
    assert not subject_is_owner("Dieguito", names)
    assert await store.owner_names(OTHER) == ["robin"]
    assert await store.owner_names(None) == []


def _compiler(store, delta, user_text):
    async def extractor(text_, mode):
        return delta

    async def loader(thread_id, checkpoint_id):
        return [HumanMessage(user_text), AIMessage("ok")]

    return GraphCompiler(
        store,
        redis_client=fakeredis.FakeRedis(),
        state_loader=loader,
        extractor=extractor,
        embedder=lambda texts: [unit(40) for _ in texts],
        embedding_dim=DIM,
    )


def _persona(label, *, subject="", summary="s", node_type="preference",
             snippet="", explicit=False):
    return {"key": "n", "node_type": node_type, "label": label, "summary": summary,
            "subject_name": subject, "snippet": snippet, "explicit": explicit}


async def _persona_rows(db_manager):
    async with db_manager.get_session() as s:
        return (await s.execute(text(
            "SELECT id, node_type, label, summary, provenance, "
            "(SELECT max(evidence_count) FROM kg_edges e WHERE e.target_id = n.id) AS ev "
            "FROM kg_nodes n WHERE namespace = 'persona' "
            "AND node_type NOT IN ('user', 'episode') ORDER BY created_at, label"
        ))).mappings().all()


async def test_first_name_alone_is_the_owner_not_a_third_party(store, users, db_manager):
    delta = GraphDelta.model_validate({"persona_nodes": [
        _persona("Prefers dark mode", subject="Diego",
                 snippet="diego prefers dark mode", explicit=True)]}).normalized()
    await _compiler(store, delta, "Diego prefers dark mode").compile(
        "c1", "k1", user_id=DIEGO)
    (row,) = await _persona_rows(db_manager)
    assert "subject" not in row["provenance"]  # not a third-party note
    assert row["ev"] and row["ev"] >= 1  # anchored
    assert [i["label"] for i in await store.active_persona(DIEGO)] == ["Prefers dark mode"]


async def test_other_names_stay_third_parties(store, users, db_manager):
    delta = GraphDelta.model_validate({"persona_nodes": [
        _persona("Prefers tea", subject="Tobias")]}).normalized()
    await _compiler(store, delta, "Tobias likes tea").compile("c1", "k1", user_id=DIEGO)
    (row,) = await _persona_rows(db_manager)
    assert row["provenance"]["subject"]["key"] == "tobias"
    assert row["ev"] is None  # no anchor edge


# ------------------------------------------------------------ FIX 2: exact label merge


async def _upsert(store, node_type, label, summary, vec, user=DIEGO, subject=None):
    prov = dict(PROV)
    if subject:
        prov["subject"] = {"name": subject, "key": subject.casefold()}
    return await store.upsert_node(
        "persona", node_type, label, summary, vec, prov, user_id=user)


async def test_same_label_merges_even_when_embeddings_are_far_apart(store, db_manager):
    a, created_a = await _upsert(store, "fact", "realtypad.ai project", "Built it.", unit(1))
    b, created_b = await _upsert(
        store, "fact", "  Realtypad.AI   Project ", "A research platform.", unit(2))
    assert created_a and not created_b and a == b
    (row,) = await _persona_rows(db_manager)
    assert row["summary"] == "Built it.\nA research platform."
    assert len(row["provenance"]["sources"]) == 1  # same sighting: not duplicated


async def test_label_merge_respects_type_subject_and_owner(store, db_manager):
    base, _ = await _upsert(store, "fact", "Sparky project", "x", unit(1))
    other_type, c1 = await _upsert(store, "goal", "Sparky project", "x", unit(2))
    other_subject, c2 = await _upsert(
        store, "fact", "Sparky project", "x", unit(3), subject="Tobias")
    other_owner, c3 = await _upsert(
        store, "fact", "Sparky project", "x", unit(4), user=OTHER)
    assert c1 and c2 and c3
    assert len({base, other_type, other_subject, other_owner}) == 4
    # the same third party's note does merge on its label
    again, c4 = await _upsert(
        store, "fact", "sparky PROJECT", "y", unit(5), subject="TOBIAS")
    assert not c4 and again == other_subject


async def test_evidence_accumulates_on_the_anchor_edge_across_compiles(
    store, users, db_manager
):
    for i, summary in enumerate(["Built it.", "A platform.", "Real estate."]):
        delta = GraphDelta.model_validate({"persona_nodes": [
            _persona("realtypad.ai project", summary=summary, node_type="fact")]}).normalized()
        comp = _compiler(store, delta, "I built realtypad.ai")
        # embeddings differ per sighting: only the label can merge them
        comp.embedder = lambda texts, i=i: [unit(50 + i) for _ in texts]
        await comp.compile(f"chat-{i}", f"k{i}", user_id=DIEGO)
    (row,) = await _persona_rows(db_manager)
    assert row["ev"] == 3  # reinforced thrice on ONE anchor edge
    assert [i["label"] for i in await store.active_persona(DIEGO)] == ["realtypad.ai project"]


# --------------------------------------------------------- maintenance merge function


async def _seed_duplicates(store):
    """Three 'realtypad' facts (oldest first) and two 'Sparky project' goals, each
    anchored with its own evidence, plus a lookalike that must stay."""
    anchor = await store.get_or_create_user_anchor(DIEGO)
    ids = {}
    spec = [
        ("r1", "fact", "realtypad.ai project", "Built it.", "t1", 3),
        ("r2", "fact", "Realtypad.ai  project", "A platform.", "t2", 3),
        ("r3", "fact", "realtypad.ai project", "Real estate.", "t3", 1),
        ("s1", "goal", "Sparky project", "Builds Sparky.", "t4", 3),
        ("s2", "goal", "Sparky project", "Personal pet project.", "t5", 1),
        ("lone", "fact", "Sparky project", "different type: stays", "t6", 3),
    ]
    for key, node_type, label, summary, thread, evidence in spec:
        vec = unit(10 + len(ids))
        prov = {**PROV, "thread_id": thread, "source_urls": [f"https://x.test/{key}"]}
        nid = await store.insert_node(
            "persona", node_type, label, summary, vec,
            {**prov, "sources": [dict(prov)]}, user_id=DIEGO)
        await store.upsert_edge(
            anchor, nid, "persona",
            {"fact": "HAS_FACT", "goal": "WORKS_ON"}[node_type], prov,
            initial_evidence=evidence)
        ids[key] = nid
    # the other user's identical label must never be touched
    ids["theirs"] = await store.insert_node(
        "persona", "fact", "realtypad.ai project", "theirs", unit(99), PROV,
        user_id=OTHER)
    return ids


async def test_merge_duplicates_keeps_oldest_unions_sums_and_is_idempotent(
    store, db_manager
):
    ids = await _seed_duplicates(store)
    calls = []
    compiler = SimpleNamespace(persona_changed=_record(calls))

    dry = await merge_persona_duplicates(store, DIEGO, dry_run=True, compiler=compiler)
    assert dry["removed"] == 3 and not calls and len(await _persona_rows(db_manager)) == 7

    report = await merge_persona_duplicates(store, DIEGO, compiler=compiler)
    assert report["removed"] == 3 and len(report["groups"]) == 2
    assert calls == [DIEGO]  # persona + brain caches invalidated once

    rows = {r["id"]: r for r in await _persona_rows(db_manager)}
    assert set(rows) == {ids["r1"], ids["s1"], ids["lone"], ids["theirs"]}
    real = rows[ids["r1"]]
    assert real["ev"] == 7  # 3 + 3 + 1
    assert real["summary"] == "Built it.\nA platform.\nReal estate."
    assert {s["thread_id"] for s in real["provenance"]["sources"]} == {"t1", "t2", "t3"}
    assert set(real["provenance"]["source_urls"]) == {
        "https://x.test/r1", "https://x.test/r2", "https://x.test/r3"}
    sparky = rows[ids["s1"]]
    assert sparky["ev"] == 4 and sparky["summary"].count("\n") == 1
    assert rows[ids["lone"]]["ev"] == 3 and rows[ids["theirs"]]["summary"] == "theirs"

    async with db_manager.get_session() as s:
        edges = (await s.execute(text(
            "SELECT target_id, count(*) AS n, max(weight) AS w FROM kg_edges "
            "WHERE relation IN ('HAS_FACT', 'WORKS_ON') GROUP BY target_id"))).mappings().all()
    assert all(e["n"] == 1 for e in edges)  # one anchor edge per surviving node
    assert max(e["w"] for e in edges) <= EDGE_WEIGHT_MAX

    again = await merge_persona_duplicates(store, DIEGO, compiler=compiler)
    assert again == {"groups": [], "removed": 0} and calls == [DIEGO]  # idempotent


def _record(calls):
    async def persona_changed(user_id):
        calls.append(user_id)

    return persona_changed


async def test_merge_weight_is_capped_like_the_store_caps_it(store, db_manager):
    anchor = await store.get_or_create_user_anchor(DIEGO)
    for i in range(3):
        nid = await store.insert_node(
            "persona", "fact", "Big", f"s{i}", unit(i + 1), PROV, user_id=DIEGO)
        await store.upsert_edge(anchor, nid, "persona", "HAS_FACT", PROV,
                                initial_evidence=10)
    await merge_persona_duplicates(store, DIEGO, compiler=SimpleNamespace(
        persona_changed=_record([])))
    (row,) = await _persona_rows(db_manager)
    assert row["ev"] == 30
    async with db_manager.get_session() as s:
        weight = (await s.execute(text(
            "SELECT weight FROM kg_edges WHERE target_id = :id"), {"id": row["id"]})
        ).scalar_one()
    assert weight == EDGE_WEIGHT_MAX


async def test_merge_keeps_subject_speaker_and_self_flags_of_the_anchor(store, db_manager):
    subject = {"name": "Tobias", "key": "tobias"}
    ids = []
    for i, speaker in enumerate(("other", "user")):
        prov = {**PROV, "thread_id": f"t{i}", "subject": subject, "speaker": speaker,
                "source_urls": [f"https://x.test/{i}"]}
        if i == 1:
            prov["self"] = {"claims": [{"text": "c", "explicit": True}]}
        ids.append(await store.insert_node(
            "persona", "fact", "Likes tea", f"s{i}", unit(i + 1),
            {**prov, "sources": [dict(prov)]}, user_id=DIEGO))
    await merge_persona_duplicates(store, DIEGO, compiler=SimpleNamespace(
        persona_changed=_record([])))
    (row,) = await _persona_rows(db_manager)
    prov = row["provenance"]
    assert row["id"] == ids[0]
    assert prov["subject"] == subject and prov["speaker"] == "other"
    assert {x["thread_id"] for x in prov["sources"]} == {"t0", "t1"}
    assert "self" in prov  # the removed duplicate's self evidence is carried over
    assert set(prov["source_urls"]) == {"https://x.test/0", "https://x.test/1"}


def test_normalize_label_collapses_case_and_whitespace():
    assert normalize_label("  Realtypad.AI \t Project\n") == "realtypad.ai project"
    assert normalize_label(None) == ""
