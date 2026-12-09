"""Re-extracting a stored document keeps its id and filing and rebuilds only its passages."""

from __future__ import annotations

import os

import pytest
from conftest import unit
from sqlalchemy import text

from knowledge_graph import document_files as files
from knowledge_graph import documents as D
from knowledge_graph import document_reextract as R

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"),
]

ALICE, BOB = "alice", "bob"
OLD = "# Old\n\nThe first extraction saw this.\n"
NEW = "# New\n\n## One\n\nBetter text for passage one.\n\n## Two\n\nBetter text for passage two.\n\n## Three\n\nAnd a third.\n"


@pytest.fixture(autouse=True)
def _store_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SPARKY_DOCUMENT_STORE_DIR", str(tmp_path / "docs"))


def embed(texts):
    return [unit(5) for _ in texts]


async def add(store, user, name, body=OLD, **kw):
    return await D.ingest_document(user, name, body.encode(), store=store, embed_batch=embed, **kw)


async def chunk_rows(store, doc_id):
    async with store.session() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT n.summary, n.provenance->>'doc_id' AS d FROM kg_edges e "
                    "JOIN kg_nodes n ON n.id = e.source_id "
                    "WHERE e.target_id = :d AND e.relation = 'PART_OF' AND n.node_type = 'doc_chunk'"
                ),
                {"d": doc_id},
            )
        ).all()
        total = (await s.execute(text("SELECT count(*) FROM kg_nodes WHERE node_type = 'doc_chunk'"))).scalar()
    return rows, total


@pytest.fixture
def better_parser(monkeypatch):
    """Call it after ingesting: from then on the parser returns richer text."""
    return lambda: monkeypatch.setattr(D, "parse_document", lambda filename, data: NEW)


async def test_reextract_replaces_passages_and_keeps_id_and_filing(store, better_parser):
    coll = await store.create_collection(ALICE, "Policies")
    r = await add(store, ALICE, "a.md", collection_id=str(coll["id"]))
    before = (await store.list_documents(ALICE))[0]
    assert before["chunks"] == 1
    better_parser()
    rows = await store.list_document_rows(user_id=ALICE)
    out = await R.reextract_document(store, ALICE, rows[0], embed_batch=embed)
    assert out["status"] == "reextracted" and (out["old_chunks"], out["new_chunks"]) == (1, 3)
    after = (await store.list_documents(ALICE))[0]
    assert after["id"] == r.doc_id and after["chunks"] == 3 and after["chars"] == len(NEW)
    assert after["collection_id"] == before["collection_id"]
    assert after["uploader"] == before["uploader"] and after["team_id"] == before["team_id"]
    assert after["stored"] is True and after["filename"] == "a.md"
    got, total = await chunk_rows(store, r.doc_id)
    assert len(got) == 3 and total == 3
    assert all(d == str(r.doc_id) for _, d in got)
    assert any("passage two" in s for s, _ in got) and not any("first extraction" in s for s, _ in got)
    assert (await store.search_doc_chunks(ALICE, unit(5), "passage two", k=5, mode="hybrid"))


async def test_document_without_original_is_skipped(store, better_parser):
    r = await add(store, ALICE, "a.md")
    better_parser()
    files.delete_original(ALICE, (await store.list_document_rows(user_id=ALICE))[0]["provenance"]["doc_hash"])
    results = await R.reextract_all(store, embed_batch=embed)
    assert [x["status"] for x in results] == ["skipped"]
    assert (await store.list_documents(ALICE))[0]["chunks"] == 1
    got, _ = await chunk_rows(store, r.doc_id)
    assert len(got) == 1
    async with store.session() as s:
        await s.execute(text("UPDATE kg_nodes SET provenance = provenance || '{\"stored\": false}' WHERE id = :i"), {"i": r.doc_id})
    assert (await R.reextract_all(store, embed_batch=embed))[0]["reason"] == "no stored original"


async def test_other_users_document_is_not_touched(store, better_parser):
    mine = await add(store, ALICE, "a.md")
    theirs = await add(store, BOB, "b.md", body="# B\n\nbob text\n")
    better_parser()
    out = await R.reextract_document(store, ALICE, str(theirs.doc_id), embed_batch=embed)
    assert out["status"] == "skipped"
    bob_row = [r for r in await store.list_document_rows(user_id=BOB)][0]
    assert (await R.reextract_document(store, ALICE, bob_row, embed_batch=embed))["status"] == "skipped"
    assert await store.replace_document_text(ALICE, theirs.doc_id, doc_update={"chunks": 9}, chunks=[]) is False
    assert (await store.list_documents(BOB))[0]["chunks"] == 1
    # only alice's document is re-extracted when scoped to her
    results = await R.reextract_all(store, user_id=ALICE, embed_batch=embed)
    assert [x["doc_id"] for x in results] == [mine.doc_id]
    assert (await store.list_documents(BOB))[0]["chunks"] == 1
    assert (await store.list_documents(ALICE))[0]["chunks"] == 3


async def test_dry_run_changes_nothing_and_ext_filters(store, better_parser):
    r = await add(store, ALICE, "a.md")
    better_parser()
    results = await R.reextract_all(store, embed_batch=embed, dry_run=True)
    assert [(x["status"], x["old_chunks"], x["new_chunks"]) for x in results] == [("dry_run", 1, 3)]
    assert (await store.list_documents(ALICE))[0]["chunks"] == 1
    got, _ = await chunk_rows(store, r.doc_id)
    assert len(got) == 1 and "first extraction" in got[0][0]
    assert await R.reextract_all(store, ext=".pdf", embed_batch=embed) == []
    assert len(await R.reextract_all(store, ext="md", embed_batch=embed)) == 1
