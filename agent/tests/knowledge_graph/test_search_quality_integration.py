"""search_knowledge quality: owner notes under an entity, no repeats, a relevance floor,
no empty legacy concepts, one clean summary (real Postgres + pgvector)."""

from __future__ import annotations

import os

import pytest
from conftest import unit
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import text
from test_entities_integration import (  # noqa: F401
    A,
    B,
    Judge,
    _guards_off,
    about_edges,
    compiler,
    delta,
    embedder_for,
    entities,
    pnode,
    rows,
    run,
    store,
    users,
)

from knowledge_graph import brain
from knowledge_graph.entities import entity_info
from knowledge_graph.entity_backfill import backfill_entities
from knowledge_graph.maintenance import merge_duplicates, remove_empty_legacy_nodes
from knowledge_graph.recall import get_memory_node, search_memory
from knowledge_graph.schema import AboutMention

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"),
]

MSG = [HumanMessage("realtypad.ai is my real estate deal research platform"), AIMessage("ok")]


async def _owner_note(store, users):
    d = delta(persona=[pnode("realtypad.ai project", node_type="fact", explicit=True,
                             about=[("realtypad.ai", "project")],
                             snippet="realtypad.ai is my real estate deal research platform",
                             summary="The user built realtypad.ai.")])
    await run(store, A, d, MSG, overrides={"realtypad.ai project": unit(7)})


async def test_owner_persona_note_is_listed_under_its_entity_not_twice(store, users, db_manager):
    await _owner_note(store, users)
    (ent,) = await entities(db_manager)
    assert entity_info(ent)["kind"] == "project"
    out = await search_memory("realtypad.ai", user_id=A, store=store, embedder=lambda q: unit(7))
    assert "(no notes linked yet)" not in out
    assert out.count("realtypad.ai project") == 1  # under the entity, not again under the user
    assert "about the user" in out and "About the user" not in out
    detail = await get_memory_node(str(ent["id"]), user_id=A, store=store)
    assert "notes about it (1)" in detail and "realtypad.ai project" in detail
    # and the brain map lists it as a neighbour of the entity
    node = await brain.get_node_detail(store, A, False, str(ent["id"]))
    assert "realtypad.ai project" in [n["label"] for n in node["neighbors"]]


async def test_owner_persona_notes_only_with_the_flag_and_the_persona_gate(store, users, db_manager):
    await _owner_note(store, users)
    (ent,) = await entities(db_manager)
    assert await store.entity_notes([ent["id"]], user_id=A) == {}  # prompts: persona gate decides
    got = await store.entity_notes([ent["id"]], user_id=A, include_owner_persona=True)
    assert [n["label"] for n in got[ent["id"]]] == ["realtypad.ai project"]
    # never another user's, never shared scope
    for uid in (B, None):
        assert await store.entity_notes([ent["id"]], user_id=uid, include_owner_persona=True) == {}
    # an inferred note below the evidence gate stays hidden
    d = delta(persona=[pnode("Likes tabs", node_type="preference", about=[("realtypad.ai", "project")],
                             snippet="realtypad.ai uses tabs")])
    await run(store, A, d, [HumanMessage("realtypad.ai uses tabs"), AIMessage("ok")])
    got = await store.entity_notes([ent["id"]], user_id=A, include_owner_persona=True)
    assert [n["label"] for n in got[ent["id"]]] == ["realtypad.ai project"]


async def test_backfill_links_the_owners_persona_notes(store, users, db_manager):
    anchor = await store.get_or_create_user_anchor(A)
    prov = {"thread_id": "t1", "source_urls": [], "snippet": "x",
            "sources": [{"thread_id": "t1", "snippet": "realtypad.ai is my platform"}]}
    nid = await store.insert_node("persona", "fact", "My platform", "The user runs realtypad.ai.",
                                  unit(3), prov, user_id=A)
    await store.upsert_edge(anchor, nid, "persona", "HAS_FACT", prov, initial_evidence=3)

    async def proposer(batch):
        return {b["index"]: [AboutMention(name="realtypad.ai", kind="project")] for b in batch}

    comp = compiler(store, delta(), [])
    dry = await backfill_entities(store, A, dry_run=True, proposer=proposer,
                                  embedder=embedder_for(), compiler=comp)
    assert dry["notes"] == 1 and dry["links_created"] == 1 and await about_edges(db_manager) == []
    await backfill_entities(store, A, proposer=proposer, embedder=embedder_for(), compiler=comp)
    (edge,) = await about_edges(db_manager)
    assert edge["note"] == "My platform" and edge["entity"] == "realtypad.ai"
    (note,) = [r for r in await rows(db_manager, "SELECT namespace FROM kg_nodes WHERE id = :i", i=nid)]
    assert note["namespace"] == "persona"  # still a persona note
    (ent,) = await entities(db_manager)
    assert [n["label"] for n in (await store.entity_notes(
        [ent["id"]], user_id=A, include_owner_persona=True))[ent["id"]]] == ["My platform"]


async def _shared(store, label, summary, vec, **extra):
    return await store.insert_node("domain", "concept", label, summary, vec, {"sources": [], **extra})


async def test_floor_blank_summaries_and_repeats(store, users, db_manager):
    await _shared(store, "Close match", "Postgres tuning notes.", unit(0))
    await _shared(store, "Empty File", "", unit(0))  # blank summary: dropped
    await _shared(store, "Weak match", "Unrelated stuff.", unit(1))  # cosine 0: below the floor
    out = await search_memory("tuning", user_id=A, store=store, embedder=lambda q: unit(0))
    assert "Close match" in out and "strong" in out
    assert "Empty File" not in out and "Weak match" not in out
    none = await search_memory("zzz", user_id=A, store=store, embedder=lambda q: unit(5))
    assert none.startswith("Nothing relevant found for 'zzz'")


async def test_merged_summary_renders_once(store, users, db_manager):
    s = ("The user built realtypad.ai.\n"
         "The user built realtypad.ai, an AI-first real estate research platform.\n"
         "The user's cat is called Biscuit.")
    await store.insert_node("persona", "fact", "Platform", s, unit(9), {"sources": []}, user_id=A)
    anchor = await store.get_or_create_user_anchor(A)
    (n,) = await rows(db_manager, "SELECT id FROM kg_nodes WHERE label = 'Platform'")
    await store.upsert_edge(anchor, n["id"], "persona", "HAS_FACT", {}, initial_evidence=3)
    out = await search_memory("platform", user_id=A, store=store, embedder=lambda q: unit(9))
    assert out.count("realtypad.ai") == 1 and "Biscuit" in out
    # the cleanup rewrites the stored text; a dry run does not
    dry = await merge_duplicates(store, A, dry_run=True, judge=Judge(False))
    assert dry["summaries_cleaned"] == 1
    assert (await rows(db_manager, "SELECT summary FROM kg_nodes WHERE label='Platform'"))[0]["summary"] == s
    report_only = await merge_duplicates(store, A, judge=Judge(False))  # no --apply
    assert report_only["summaries_cleaned"] == 1
    assert (await rows(db_manager, "SELECT summary FROM kg_nodes WHERE label='Platform'"))[0]["summary"] == s
    rep = await merge_duplicates(store, A, judge=Judge(False), apply_summaries=True)
    assert rep["summaries_cleaned"] == 1
    (row,) = await rows(db_manager, "SELECT summary FROM kg_nodes WHERE label='Platform'")
    assert row["summary"].count("realtypad.ai") == 1 and "Biscuit" in row["summary"]
    assert (await merge_duplicates(store, A, judge=Judge(False), apply_summaries=True))["summaries_cleaned"] == 0


async def test_store_merge_does_not_glue_rephrasings_together():
    from knowledge_graph.store import _merge_summary

    a = "The user is building the Sparky assistant system."
    assert _merge_summary(a, "The user is building the Sparky assistant.") == a
    assert "Postgres" in _merge_summary(a, "It runs on Postgres with pgvector.")


async def test_empty_legacy_nodes_are_removed_only_when_nothing_links_to_them(store, users, db_manager):
    legacy = {"migrated": True, "legacy_node_id": "concept:file"}
    empty = await store.insert_node("domain", "concept", "File", "", None, dict(legacy))
    linked = await store.insert_node("domain", "concept", "Tool Usage", "", None,
                                     {**legacy, "legacy_node_id": "concept:tool_usage"})
    other = await store.insert_node("domain", "concept", "Real", "Has text.", None,
                                    {"legacy_node_id": "concept:real", "migrated": True})
    sourced = await store.insert_node("domain", "concept", "Sourced", "", None,
                                      {"legacy_node_id": "concept:s", "sources": [{"thread_id": "t"}]})
    await store.upsert_edge(linked, other, "domain", "RELATES_TO", {})
    mine = await store.insert_node("domain", "fact", "Private", "", None, {"legacy_node_id": "x"},
                                   user_id=A, private=True)
    dry = await remove_empty_legacy_nodes(store, dry_run=True)
    assert [r["label"] for r in dry] == ["File"]
    assert len(await rows(db_manager, "SELECT 1 FROM kg_nodes WHERE label = 'File'")) == 1
    assert [r["label"] for r in await remove_empty_legacy_nodes(store)] == ["File"]
    left = {r["label"] for r in await rows(db_manager, "SELECT label FROM kg_nodes")}
    assert "File" not in left and {"Tool Usage", "Real", "Sourced", "Private"} <= left
    assert await remove_empty_legacy_nodes(store) == []


async def test_remembered_owner_note_shows_under_its_entity_below_the_evidence_gate(store, users, db_manager):
    anchor = await store.get_or_create_user_anchor(A)
    ent_id, _ = await store.upsert_node(
        "domain", "entity", "Acme", "", unit(4),
        {"entity": {"key": "acme", "kind": "project", "aliases": [], "canonical": "Acme"},
         "origin": "conversation", "sources": []}, user_id=A, private=True,
    ) if hasattr(store, "upsert_node") else (None, None)
    if ent_id is None:
        pytest.skip("no upsert_node")
    for label, srcs in (("Told me", [{"thread_id": "t", "source": "remember"}]), ("Inferred", [{"thread_id": "t"}])):
        nid = await store.insert_node("persona", "fact", label, f"{label} about Acme.", unit(5),
                                      {"sources": srcs}, user_id=A)
        await store.upsert_edge(anchor, nid, "persona", "HAS_FACT", {})  # evidence 1: below the gate
        await store.link_about(nid, ent_id, {"sources": srcs})
    got = await store.entity_notes([ent_id], user_id=A, include_owner_persona=True)
    assert [n["label"] for n in got[ent_id]] == ["Told me"]


async def test_legacy_delete_repeats_the_whole_predicate(store, users, db_manager):
    legacy = {"migrated": True, "legacy_node_id": "concept:file"}
    nid = await store.insert_node("domain", "concept", "File", "", None, dict(legacy))
    other = await store.insert_node("domain", "concept", "Real", "Text.", None, {"legacy_node_id": "r"})
    # an edge appears after the dry-run listing: the real run must keep the node
    dry = await remove_empty_legacy_nodes(store, dry_run=True)
    assert [r["label"] for r in dry] == ["File"]
    await store.upsert_edge(nid, other, "domain", "RELATES_TO", {})
    assert await remove_empty_legacy_nodes(store) == []
    assert len(await rows(db_manager, "SELECT 1 FROM kg_nodes WHERE label = 'File'")) == 1
