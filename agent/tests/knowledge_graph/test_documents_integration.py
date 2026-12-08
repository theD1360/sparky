"""Documents on real pgvector: per-user scope, idempotency, vector vs hybrid search,
delete, and that no general memory path (search, context, node read, brain map, merge
job) ever picks a document row up."""

from __future__ import annotations

import os

import pytest
from conftest import emb, unit

from knowledge_graph import documents as D
from knowledge_graph.maintenance import merge_duplicates
from knowledge_graph.recall import get_memory_node, search_memory

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"),
]

ALICE, BOB = "alice", "bob"


@pytest.fixture(autouse=True)
def _store_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SPARKY_DOCUMENT_STORE_DIR", str(tmp_path / "docs"))

TEXT = (
    "# Runbook\n\n## Overview\n\nThe payment worker restarts when the queue is stale.\n\n"
    "## Incidents\n\nTicket INC-48213 was caused by an expired certificate on the gateway.\n"
)


def embed_by_content(texts):
    """Deterministic fake embeddings: the 'certificate' passage is unit(5), the rest unit(6)."""
    return [unit(5) if "INC-48213" in t else unit(6) for t in texts]


async def ingest(store, user, name, text=TEXT, embed=embed_by_content):
    return await D.ingest_document(user, name, text.encode(), store=store, embed_batch=embed)


async def test_save_list_delete_are_scoped_per_user(store):
    r = await ingest(store, ALICE, "runbook.md")
    assert r.status == "created" and r.chunks == 2
    docs = await store.list_documents(ALICE)
    assert [(d["filename"], d["chunks"]) for d in docs] == [("runbook.md", 2)]
    assert await store.list_documents(BOB) == []
    assert await store.search_doc_chunks(BOB, unit(5), "INC-48213", k=5, mode="hybrid") == []
    assert await store.delete_document(BOB, r.doc_id) is False  # not bob's
    assert len(await store.list_documents(ALICE)) == 1
    assert await store.delete_document(ALICE, r.doc_id) is True
    assert await store.list_documents(ALICE) == []
    assert await store.search_doc_chunks(ALICE, unit(5), "INC-48213", k=5, mode="hybrid") == []
    async with store.session() as s:
        from sqlalchemy import text

        n = (await s.execute(text("SELECT count(*) FROM kg_nodes"))).scalar()
        e = (await s.execute(text("SELECT count(*) FROM kg_edges"))).scalar()
    assert (n, e) == (0, 0)


async def test_same_bytes_are_unchanged_and_chunks_link_to_the_document(store):
    first = await ingest(store, ALICE, "runbook.md")
    again = await ingest(store, ALICE, "copy.md")
    assert again.status == "unchanged" and again.doc_id == first.doc_id
    assert len(await store.list_documents(ALICE)) == 1
    assert (await ingest(store, BOB, "runbook.md")).status == "created"
    async with store.session() as s:
        from sqlalchemy import text

        rows = (
            await s.execute(
                text(
                    "SELECT e.relation, e.target_id, n.node_type FROM kg_edges e "
                    "JOIN kg_nodes n ON n.id = e.source_id "
                    "WHERE e.target_id = :d"
                ),
                {"d": first.doc_id},
            )
        ).all()
    assert len(rows) == 2 and {r[0] for r in rows} == {"PART_OF"} and {r[2] for r in rows} == {"doc_chunk"}


async def test_document_limit_returns_full(store):
    await D.ingest_document(ALICE, "a.md", b"first doc", store=store, embed_batch=embed_by_content, max_documents=1)
    r = await D.ingest_document(ALICE, "b.md", b"second doc", store=store, embed_batch=embed_by_content, max_documents=1)
    assert r.status == "full"
    assert len(await store.list_documents(ALICE)) == 1


async def test_hybrid_finds_an_exact_token_that_vector_misses(store):
    # the incident passage is only 0.3 similar to the query: under the 0.5 floor for
    # vector mode, but over floor/2, so full-text keeps it
    def embed(texts):
        return [emb(0.3) if "INC-48213" in t else unit(0) for t in texts]

    await ingest(store, ALICE, "runbook.md", embed=embed)
    q = unit(0)
    vec = await store.search_doc_chunks(ALICE, q, "INC-48213", k=5, min_similarity=0.5, mode="vector")
    assert len(vec) == 1 and "INC-48213" not in vec[0]["summary"]
    hyb = await store.search_doc_chunks(ALICE, q, "INC-48213", k=2, min_similarity=0.5, mode="hybrid")
    assert len(hyb) == 2
    top = hyb[0]  # ties the vector leader on the fused score and wins on its fts rank
    assert "INC-48213" in top["summary"]
    assert top["fts_rank"] is not None and top["similarity"] == pytest.approx(0.3, abs=1e-3)
    assert top["provenance"]["filename"] == "runbook.md"
    assert top["provenance"]["heading"] == "Runbook > Incidents"
    # vector mode applies the floor
    assert await store.search_doc_chunks(ALICE, unit(9), "x", k=5, min_similarity=0.5, mode="vector") == []


async def test_fulltext_only_hits_below_half_the_floor_are_dropped(store):
    def embed(texts):
        return [unit(5) if "INC-48213" in t else unit(6) for t in texts]

    await ingest(store, ALICE, "runbook.md", embed=embed)
    # similarity of every passage to unit(0) is 0: a keyword match alone is noise
    out = await store.search_doc_chunks(ALICE, unit(0), "INC-48213", k=5, min_similarity=0.5, mode="hybrid")
    assert out == []


async def test_user_deletion_removes_documents_and_chunks(store):
    await ingest(store, ALICE, "runbook.md")
    await ingest(store, BOB, "runbook.md")
    assert await store.delete_documents_for_user(ALICE) == 3  # document + 2 chunks
    assert await store.list_documents(ALICE) == []
    assert await store.search_doc_chunks(ALICE, unit(5), "INC-48213", k=5, mode="hybrid") == []
    assert len(await store.list_documents(BOB)) == 1  # nobody else's
    async with store.session() as s:
        from sqlalchemy import text

        e = (await s.execute(text("SELECT count(*) FROM kg_edges"))).scalar()
    assert e == 2


async def test_search_tool_end_to_end_and_other_users_see_nothing(store):
    from knowledge_graph.recall import CURRENT_USER_ID, build_memory_tools

    await ingest(store, ALICE, "runbook.md")
    tools = {t.name: t for t in build_memory_tools(store=store, embedder=lambda q: unit(5))}
    token = CURRENT_USER_ID.set(ALICE)
    try:
        out = await tools["search_documents"].ainvoke({"query": "INC-48213"})
        assert out.startswith(D.DOCUMENTS_LABEL) and "[runbook.md §" in out and "expired certificate" in out
    finally:
        CURRENT_USER_ID.reset(token)
    token = CURRENT_USER_ID.set(BOB)
    try:
        out = await tools["search_documents"].ainvoke({"query": "INC-48213"})
        assert out == D.NO_MATCH
    finally:
        CURRENT_USER_ID.reset(token)


async def test_general_memory_paths_never_return_documents(store):
    r = await ingest(store, ALICE, "runbook.md")
    chunk_id = (await store.search_doc_chunks(ALICE, unit(5), "INC-48213", k=1, mode="hybrid"))[0]["id"]

    for user in (ALICE, BOB, None):
        ctx = await store.domain_context(unit(5), k=10, user_id=user, min_similarity=0.0)
        assert not [n for n in ctx if n["node_type"] in ("document", "doc_chunk")]
        out = await search_memory("INC-48213", user_id=user, store=store, embedder=lambda q: unit(5))
        assert "expired certificate" not in out and D.DOCUMENTS_LABEL not in out
    for node_id in (chunk_id, r.doc_id):
        for user in (ALICE, BOB):
            assert (await get_memory_node(str(node_id), user_id=user, store=store)).startswith("Error:")


async def test_brain_map_leaves_documents_out(store):
    from knowledge_graph import brain

    await ingest(store, ALICE, "runbook.md")
    scope = brain._scope_predicate(("domain", "persona"))
    async with store.session() as s:
        from sqlalchemy import text

        n = (await s.execute(text(f"SELECT count(*) FROM kg_nodes WHERE {scope}"), {"user_id": ALICE})).scalar()
    assert n == 0


async def test_the_merge_job_never_merges_or_removes_document_nodes(store):
    same = lambda texts: [unit(5) for _ in texts]  # every passage identical to the others
    await D.ingest_document(ALICE, "a.md", b"same text here", store=store, embed_batch=same)
    await D.ingest_document(ALICE, "b.md", b"same text here!", store=store, embed_batch=same)
    before = await store.search_doc_chunks(ALICE, unit(5), "same", k=10, mode="vector")
    assert len(before) == 2
    await merge_duplicates(store, ALICE, dry_run=False, judge=None)
    after = await store.search_doc_chunks(ALICE, unit(5), "same", k=10, mode="vector")
    assert {r["id"] for r in after} == {r["id"] for r in before}
    assert len(await store.list_documents(ALICE)) == 2


async def test_purge_user_deletes_the_users_documents(store, db_manager, monkeypatch):
    from knowledge_graph import retention

    await ingest(store, ALICE, "runbook.md")
    await ingest(store, BOB, "runbook.md")
    monkeypatch.setattr(retention, "_postgres_configured", lambda: True)
    monkeypatch.setattr("database.database.get_database_manager", lambda *a, **k: db_manager)

    async def no_redis(keys):
        return 0

    monkeypatch.setattr(retention, "_delete_redis_keys", no_redis)

    async def no_event(*a, **k):
        pass

    monkeypatch.setattr("events.resource_events.emit_resource_event", no_event)
    result = await retention.purge_user(ALICE, [])
    assert result["document_nodes_deleted"] == 3 and result["errors"] == 0
    assert await store.list_documents(ALICE) == []
    assert len(await store.list_documents(BOB)) == 1


# -- GET /api/documents/search ---------------------------------------------------------


@pytest.fixture
def client(store, monkeypatch):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from middleware.auth_middleware import get_current_active_user
    from servers.chat.routes import documents as route

    monkeypatch.setattr(route, "_store", lambda: store)
    monkeypatch.setattr(route, "_embed_batch", lambda texts: [unit(0) for _ in texts])
    app = FastAPI()
    app.include_router(route.router)
    who = {"id": ALICE}
    app.dependency_overrides[get_current_active_user] = lambda: SimpleNamespace(id=who["id"])
    c = TestClient(app)
    c.who = who
    c.route = route
    return c


def test_search_endpoint_validation(client):
    assert client.get("/api/documents/search").status_code == 422
    assert client.get("/api/documents/search", params={"q": ""}).status_code == 422
    assert client.get("/api/documents/search", params={"q": "x" * 501}).status_code == 422
    assert client.get("/api/documents/search", params={"q": "x", "k": 26}).status_code == 422
    assert client.get("/api/documents/search", params={"q": "x", "mode": "nope"}).status_code == 422


async def test_search_endpoint_scoping_exact_term_and_shape(store, client):
    import asyncio

    def embed(texts):
        return [emb(0.3) if "INC-48213" in t else unit(0) for t in texts]

    r = await ingest(store, ALICE, "runbook.md", embed=embed)

    def get(**params):
        return client.get("/api/documents/search", params=params)

    rows = await asyncio.to_thread(lambda: get(q="INC-48213", mode="hybrid").json())
    assert rows and "INC-48213" in rows[0]["text"]
    top = rows[0]
    assert set(top) == {"doc_id", "filename", "chunk_index", "passage", "heading", "text", "similarity", "score", "source", "reviewed", "kept", "chat_id", "collection_id", "team_id", "team_name"}
    assert top["doc_id"] == str(r.doc_id) and top["filename"] == "runbook.md"
    assert top["passage"] == top["chunk_index"] + 1 and top["heading"] == "Runbook > Incidents"
    assert top["similarity"] == pytest.approx(0.3, abs=1e-3)
    client.who["id"] = BOB
    resp = await asyncio.to_thread(lambda: get(q="INC-48213"))
    assert resp.status_code == 200 and resp.json() == []


async def test_search_endpoint_503_when_embedding_fails(client):
    import asyncio

    client.route._embed_batch = lambda texts: [[0.0] * 3 for _ in texts]
    resp = await asyncio.to_thread(lambda: client.get("/api/documents/search", params={"q": "hello"}))
    assert resp.status_code == 503 and "embedding" in resp.json()["detail"]


# -- originals on disk ---------------------------------------------------------------------


def _docx_bytes():
    docx = pytest.importorskip("docx")
    import io

    d = docx.Document()
    d.add_paragraph("Expenses are due in 30 days.")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


async def call(client, method, url, **kw):
    import asyncio

    return await asyncio.to_thread(lambda: getattr(client, method)(url, **kw))


async def test_ingest_keeps_the_original_and_records_it(store, tmp_path):
    import hashlib

    from knowledge_graph import document_files as F

    r = await ingest(store, ALICE, "runbook.md")
    h = hashlib.sha256(TEXT.encode()).hexdigest()
    assert (tmp_path / "docs" / ALICE / h).read_bytes() == TEXT.encode()
    (item,) = await store.list_documents(ALICE)
    assert item["stored"] is True and item["bytes"] == len(TEXT.encode()) and item["ext"] == ".md"
    doc = await store.get_document(ALICE, r.doc_id)
    assert doc["mime"] == "text/plain; charset=utf-8" and doc["doc_hash"] == h
    assert F.has_original(ALICE, h) and not F.has_original(BOB, h)
    assert [p.name for p in (tmp_path / "docs" / ALICE).iterdir()] == [h]  # no temp files left


async def test_reupload_of_a_document_without_an_original_stores_it(store, tmp_path):
    import hashlib

    from knowledge_graph import document_files as F

    r = await ingest(store, ALICE, "runbook.md")
    h = hashlib.sha256(TEXT.encode()).hexdigest()
    F.delete_original(ALICE, h)
    async with store.session() as s:
        from sqlalchemy import text

        await s.execute(text("UPDATE kg_nodes SET provenance = provenance - 'stored' WHERE node_type = 'document'"))
    assert (await store.list_documents(ALICE))[0]["stored"] is False
    again = await ingest(store, ALICE, "runbook.md")
    assert again.status == "unchanged" and again.doc_id == r.doc_id
    assert (await store.list_documents(ALICE))[0]["stored"] is True and F.has_original(ALICE, h)


async def test_the_original_is_removed_when_nothing_references_it(store, tmp_path, monkeypatch):
    from knowledge_graph import document_files as F

    await D.ingest_document(ALICE, "a.md", b"first doc", store=store, embed_batch=embed_by_content, max_documents=1)
    r = await D.ingest_document(ALICE, "b.md", b"second doc", store=store, embed_batch=embed_by_content, max_documents=1)
    assert r.status == "full"
    assert len(list((tmp_path / "docs" / ALICE).iterdir())) == 1  # only the first

    async def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(store, "save_document", boom)
    with pytest.raises(RuntimeError):
        await D.ingest_document(BOB, "c.md", b"third doc", store=store, embed_batch=embed_by_content)
    assert not (tmp_path / "docs" / BOB).exists() or not list((tmp_path / "docs" / BOB).iterdir())


def test_paths_are_never_built_from_unsafe_ids_or_names():
    from knowledge_graph import document_files as F

    for bad in ("../x", "a/b", "", "x" * 65, "a b", "a.b"):
        with pytest.raises(ValueError):
            F.original_path(bad, "0" * 64)
    with pytest.raises(ValueError):
        F.original_path("alice", "../../etc/passwd")
    assert not F.has_original("../x", "0" * 64) and F.delete_user_files("../x") == 0


async def test_file_endpoint_headers_scoping_and_delete(store, client, tmp_path):
    from knowledge_graph import document_files as F

    md = await ingest(store, ALICE, "runbook.md")
    dx = await D.ingest_document(ALICE, "policy.docx", _docx_bytes(), store=store, embed_batch=embed_by_content)
    r = await call(client, "get", f"/api/documents/{md.doc_id}/file")
    assert r.status_code == 200 and r.content == TEXT.encode()
    assert r.headers["content-type"].startswith("text/plain; charset=utf-8")
    assert r.headers["content-disposition"].startswith("inline;") and "runbook.md" in r.headers["content-disposition"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"] == "sandbox"
    r = await call(client, "get", f"/api/documents/{dx.doc_id}/file")
    assert r.headers["content-disposition"].startswith("attachment;")
    assert r.headers["content-type"] == F.MIME_TYPES[".docx"]
    client.who["id"] = BOB
    assert (await call(client, "get", f"/api/documents/{md.doc_id}/file")).status_code == 404
    assert (await call(client, "delete", f"/api/documents/{md.doc_id}")).status_code == 404
    client.who["id"] = ALICE
    assert len(list((tmp_path / "docs" / ALICE).iterdir())) == 2
    assert (await call(client, "delete", f"/api/documents/{md.doc_id}")).status_code == 200
    assert len(list((tmp_path / "docs" / ALICE).iterdir())) == 1
    assert (await call(client, "get", f"/api/documents/{md.doc_id}/file")).status_code == 404


async def test_file_endpoint_404_when_not_stored(store, client):
    r = await ingest(store, ALICE, "runbook.md")
    async with store.session() as s:
        from sqlalchemy import text

        await s.execute(text("UPDATE kg_nodes SET provenance = provenance - 'stored' WHERE node_type = 'document'"))
    assert (await call(client, "get", f"/api/documents/{r.doc_id}/file")).status_code == 404


# -- collections ---------------------------------------------------------------------------


async def test_collection_crud_uniqueness_and_scoping(store, client):
    c = client
    r = await call(c, "post", "/api/documents/collections", json={"name": "  Policies "})
    assert r.status_code == 200
    pol = r.json()
    assert set(pol) == {"id", "name", "documents", "created_at", "team_id", "team_name"} and pol["name"] == "Policies" and pol["documents"] == 0
    assert (await call(c, "post", "/api/documents/collections", json={"name": "policies"})).status_code == 409
    assert (await call(c, "post", "/api/documents/collections", json={"name": "UNSORTED"})).status_code == 409
    for bad in ("", " ", "x" * 61, "two\nlines"):
        assert (await call(c, "post", "/api/documents/collections", json={"name": bad})).status_code == 422
    ops = (await call(c, "post", "/api/documents/collections", json={"name": "Ops"})).json()
    assert [x["name"] for x in (await call(c, "get", "/api/documents/collections")).json()] == ["Ops", "Policies"]
    assert (await call(c, "patch", f"/api/documents/collections/{ops['id']}", json={"name": "POLICIES"})).status_code == 409
    renamed = (await call(c, "patch", f"/api/documents/collections/{ops['id']}", json={"name": "Runbooks"})).json()
    assert renamed["name"] == "Runbooks" and renamed["id"] == ops["id"]
    assert (await call(c, "patch", f"/api/documents/collections/{ops['id']}", json={"name": "Runbooks"})).status_code == 200
    # another user: own list is empty, same name is free, ids are 404
    c.who["id"] = BOB
    assert (await call(c, "get", "/api/documents/collections")).json() == []
    assert (await call(c, "patch", f"/api/documents/collections/{pol['id']}", json={"name": "x"})).status_code == 404
    assert (await call(c, "delete", f"/api/documents/collections/{pol['id']}")).status_code == 404
    assert (await call(c, "post", "/api/documents/collections", json={"name": "Policies"})).status_code == 200
    c.who["id"] = ALICE
    assert len(await store.list_collections(ALICE)) == 2


async def test_upload_into_collection_move_filter_and_delete_collection(store, client):
    c = client
    pol = (await call(c, "post", "/api/documents/collections", json={"name": "Policies"})).json()

    def up(name, text, cid=None):
        data = {"collection_id": cid} if cid is not None else {}
        return call(c, "post", "/api/documents", files={"file": (name, text.encode(), "text/plain")}, data=data)

    r = await up("a.md", "alpha policy text", pol["id"])
    assert r.status_code == 200 and r.json()["collection_id"] == pol["id"] and r.json()["status"] == "created"
    a_id = r.json()["id"]
    r = await up("b.md", "beta loose text", "")
    assert r.json()["collection_id"] is None
    b_id = r.json()["id"]
    assert (await up("c.md", "gamma text", "00000000-0000-0000-0000-000000000000")).status_code == 404
    assert (await up("c.md", "gamma text", "not-a-uuid")).status_code == 404
    # unchanged does not move the existing document
    again = await up("a2.md", "alpha policy text", "")
    assert again.json()["status"] == "unchanged" and again.json()["collection_id"] == pol["id"]
    assert (await call(c, "get", "/api/documents/collections")).json()[0]["documents"] == 1

    items = (await call(c, "get", "/api/documents")).json()
    assert {i["filename"] for i in items} == {"a.md", "b.md"}
    item = next(i for i in items if i["id"] == a_id)
    assert set(item) == {"id", "filename", "chunks", "chars", "uploaded_at", "collection_id", "team_id", "team_name", "uploader", "owner_id", "stored", "bytes", "ext", "source", "reviewed", "kept", "chat_id", "kind"}
    assert item["stored"] is True and item["ext"] == ".md" and item["bytes"] == len(b"alpha policy text")
    assert [i["filename"] for i in (await call(c, "get", "/api/documents", params={"collection_id": pol["id"]})).json()] == ["a.md"]
    assert [i["filename"] for i in (await call(c, "get", "/api/documents", params={"collection_id": "unsorted"})).json()] == ["b.md"]
    assert (await call(c, "get", "/api/documents", params={"collection_id": "00000000-0000-0000-0000-000000000000"})).status_code == 404

    moved = await call(c, "patch", f"/api/documents/{b_id}", json={"collection_id": pol["id"]})
    assert moved.status_code == 200 and moved.json()["collection_id"] == pol["id"] and moved.json()["filename"] == "b.md"
    assert (await call(c, "get", "/api/documents/collections")).json()[0]["documents"] == 2
    back = await call(c, "patch", f"/api/documents/{b_id}", json={"collection_id": None})
    assert back.json()["collection_id"] is None
    assert (await call(c, "patch", f"/api/documents/{b_id}", json={"collection_id": "00000000-0000-0000-0000-000000000000"})).status_code == 404
    c.who["id"] = BOB
    assert (await call(c, "patch", f"/api/documents/{a_id}", json={"collection_id": None})).status_code == 404
    c.who["id"] = ALICE
    gone = await call(c, "delete", f"/api/documents/collections/{pol['id']}")
    assert gone.json() == {"deleted": True, "id": pol["id"], "moved": 1}
    assert {i["collection_id"] for i in (await call(c, "get", "/api/documents")).json()} == {None}
    assert len((await call(c, "get", "/api/documents", params={"collection_id": "unsorted"})).json()) == 2


async def test_search_filter_by_collection_api_and_tool(store, client):
    from knowledge_graph.recall import CURRENT_USER_ID, build_memory_tools

    c = client
    pol = (await call(c, "post", "/api/documents/collections", json={"name": "Policies"})).json()
    await call(c, "post", "/api/documents", files={"file": ("a.md", b"The shared keyword zebra lives in policies.", "text/plain")}, data={"collection_id": pol["id"]})
    await call(c, "post", "/api/documents", files={"file": ("b.md", b"The shared keyword zebra also lives loose.", "text/plain")})

    async def search(**params):
        return (await call(c, "get", "/api/documents/search", params={"q": "zebra", **params})).json()

    assert {h["filename"] for h in await search()} == {"a.md", "b.md"}
    assert {h["filename"] for h in await search(collection_id=pol["id"])} == {"a.md"}
    assert {h["filename"] for h in await search(collection_id="unsorted")} == {"b.md"}
    assert (await call(c, "get", "/api/documents/search", params={"q": "zebra", "collection_id": "00000000-0000-0000-0000-000000000000"})).status_code == 404
    c.who["id"] = BOB
    assert await search(collection_id=pol["id"]) == [] or (await call(c, "get", "/api/documents/search", params={"q": "zebra", "collection_id": pol["id"]})).status_code == 404
    c.who["id"] = ALICE

    tools = {t.name: t for t in build_memory_tools(store=store, embedder=lambda q: unit(0))}
    token = CURRENT_USER_ID.set(ALICE)
    try:
        out = await tools["search_documents"].ainvoke({"query": "zebra"})
        assert "[a.md §1] (Policies; score" in out and "[b.md §1] (Unsorted; score" in out
        out = await tools["search_documents"].ainvoke({"query": "zebra", "collection": "POLICIES"})
        assert "a.md" in out and "b.md" not in out
        out = await tools["search_documents"].ainvoke({"query": "zebra", "collection": "unsorted"})
        assert "b.md" in out and "a.md" not in out
        out = await tools["search_documents"].ainvoke({"query": "zebra", "collection": "Nope"})
        assert "No collection named 'Nope'" in out and "Policies" in out and "Unsorted" in out and "zebra" not in out.split("Nothing was searched")[0].split("collections:")[1]
    finally:
        CURRENT_USER_ID.reset(token)


async def test_purge_user_removes_files_and_collections(store, db_manager, monkeypatch, tmp_path):
    from knowledge_graph import retention

    await store.create_collection(ALICE, "Policies")
    await store.create_collection(BOB, "Policies")
    await ingest(store, ALICE, "runbook.md")
    await ingest(store, BOB, "runbook.md")
    monkeypatch.setattr(retention, "_postgres_configured", lambda: True)
    monkeypatch.setattr("database.database.get_database_manager", lambda *a, **k: db_manager)

    async def no_redis(keys):
        return 0

    async def no_event(*a, **k):
        pass

    monkeypatch.setattr(retention, "_delete_redis_keys", no_redis)
    monkeypatch.setattr("events.resource_events.emit_resource_event", no_event)
    result = await retention.purge_user(ALICE, [])
    assert result["document_files_deleted"] == 1 and result["document_collections_deleted"] == 1
    assert result["errors"] == 0
    assert not (tmp_path / "docs" / ALICE).exists() and (tmp_path / "docs" / BOB).exists()
    assert await store.list_collections(ALICE) == [] and len(await store.list_collections(BOB)) == 1


# -- documents Sparky wrote (save_document) ----------------------------------------------


def writer_tools(store, delegate_threads=()):
    from knowledge_graph.recall import build_memory_tools

    async def chat_delegate(thread_id):
        return thread_id in delegate_threads

    store.chat_delegate = chat_delegate  # the real one reads a chat node
    return {t.name: t for t in build_memory_tools(store=store, embedder=lambda q: unit(0))}


class As:
    """Run a block as a user in a thread (the tool reads both from context variables)."""

    def __init__(self, user, thread="chat-1"):
        self.user, self.thread = user, thread

    def __enter__(self):
        from knowledge_graph.recall import CURRENT_THREAD_ID, CURRENT_USER_ID

        self.t = (CURRENT_USER_ID.set(self.user), CURRENT_THREAD_ID.set(self.thread))

    def __exit__(self, *a):
        from knowledge_graph.recall import CURRENT_THREAD_ID, CURRENT_USER_ID

        CURRENT_USER_ID.reset(self.t[0])
        CURRENT_THREAD_ID.reset(self.t[1])


async def test_save_document_default_collection_provenance_and_dedup(store, tmp_path):
    tools = writer_tools(store)
    with As(ALICE, "chat-1:task:77"):
        out = await tools["save_document"].ainvoke({"title": "Q3 Summary: Draft!", "content": "# Q3\n\nRevenue grew."})
        assert out.startswith("Saved 'q3-summary-draft.md'") and "'Artifacts'" in out
        out2 = await tools["save_document"].ainvoke({"title": "Other title", "content": "# Q4\n\nMore text."})
        assert out2.startswith("Saved")
        dup = await tools["save_document"].ainvoke({"title": "Again", "content": "# Q3\n\nRevenue grew."})
        assert "already saved as 'q3-summary-draft.md'" in dup
    colls = await store.list_collections(ALICE)
    assert [(c["name"], c["documents"]) for c in colls] == [("Artifacts", 2)]
    docs = {d["filename"]: d for d in await store.list_documents(ALICE)}
    d = docs["q3-summary-draft.md"]
    assert (d["source"], d["reviewed"], d["chat_id"], d["stored"]) == ("generated", False, "chat-1", True)
    async with store.session() as s:
        from sqlalchemy import text

        prov = (await s.execute(text("SELECT provenance FROM kg_nodes WHERE id = :i"), {"i": d["id"]})).scalar()
    assert prov["origin"] == "document" and prov["source"] == "generated" and prov["thread_id"] == "chat-1:task:77"
    assert (await store.list_documents(ALICE, source="uploaded")) == []
    assert len(await store.list_documents(ALICE, source="generated")) == 2


async def test_save_document_naming_the_default_collection_creates_it(store, tmp_path):
    tools = writer_tools(store)
    with As(ALICE):
        out = await tools["save_document"].ainvoke(
            {"title": "Cheat sheet", "content": "# Cheat\n\nSteps.", "collection": "artifacts"}
        )
    assert out.startswith("Saved 'cheat-sheet.md'") and "'Artifacts'" in out
    assert [(c["name"], c["documents"]) for c in await store.list_collections(ALICE)] == [("Artifacts", 1)]


async def test_save_document_named_collection_unknown_limits_and_refusals(store):
    await store.create_collection(ALICE, "Reports")
    tools = writer_tools(store, delegate_threads=("delegate-chat",))
    save = tools["save_document"]
    with As(ALICE):
        assert (await save.ainvoke({"title": "A", "content": "text one", "collection": "REPORTS"})).startswith("Saved 'a.md'")
        assert [c["name"] for c in await store.list_collections(ALICE)] == ["Reports"]  # no Artifacts made
        bad = await save.ainvoke({"title": "B", "content": "text two", "collection": "Nope"})
        assert bad.startswith("Error:") and "Reports" in bad and "Nothing was saved" in bad
        assert (await save.ainvoke({"title": "", "content": "x"})).startswith("Error:")
        assert (await save.ainvoke({"title": "t" * 121, "content": "x"})).startswith("Error:")
        assert (await save.ainvoke({"title": "T", "content": "   "})).startswith("Error:")
        assert (await save.ainvoke({"title": "T", "content": "x" * 200_001})).startswith("Error:")
        long = await save.ainvoke({"title": "w " * 60, "content": "long title body"})
        assert long.startswith("Saved") and all(len(d["filename"]) <= 120 for d in await store.list_documents(ALICE))
    assert len(await store.list_documents(ALICE)) == 2
    with As(ALICE, "delegate-chat"):
        assert (await save.ainvoke({"title": "D", "content": "delegate text"})).startswith("Error:")
    with As(None):
        assert (await save.ainvoke({"title": "D", "content": "no user"})).startswith("Error:")
    assert len(await store.list_documents(ALICE)) == 2
    assert await store.list_documents(BOB) == []


async def test_generated_documents_are_hidden_until_reviewed_or_asked_for(store, client):
    tools = writer_tools(store)
    r = await ingest(store, ALICE, "upload.md", text="The zebra policy is written down here.", embed=lambda t: [unit(0) for _ in t])
    with As(ALICE):
        await tools["save_document"].ainvoke({"title": "Q3 Summary", "content": "My own zebra summary notes."})
    gen = next(d for d in await store.list_documents(ALICE) if d["source"] == "generated")

    async def hits(**params):
        resp = await call(client, "get", "/api/documents/search", params={"q": "zebra", **params})
        return resp.json()

    assert {h["filename"] for h in await hits()} == {"upload.md"}
    both = await hits(include_generated="true")
    assert {h["filename"] for h in both} == {"upload.md", "q3-summary.md"}
    g = next(h for h in both if h["source"] == "generated")
    assert (g["reviewed"], g["chat_id"]) == (False, "chat-1")
    assert next(h for h in both if h["source"] == "uploaded")["reviewed"] is None

    with As(ALICE):
        default = await tools["search_documents"].ainvoke({"query": "zebra"})
        assert "upload.md" in default and "q3-summary" not in default
        inc = await tools["search_documents"].ainvoke({"query": "zebra", "include_generated": True})
        import re

        assert re.search(r"\[q3-summary\.md §1\] \(Artifacts; written by Sparky \d{4}-\d\d-\d\d, unreviewed; score ", inc)

    # review: 422 for an upload, 404 for another user, then it joins default search
    assert (await call(client, "post", f"/api/documents/{r.doc_id}/review", json={"reviewed": True})).status_code == 422
    client.who["id"] = BOB
    assert (await call(client, "post", f"/api/documents/{gen['id']}/review", json={"reviewed": True})).status_code == 404
    client.who["id"] = ALICE
    ok = await call(client, "post", f"/api/documents/{gen['id']}/review", json={"reviewed": True})
    assert ok.status_code == 200 and ok.json()["reviewed"] is True and ok.json()["source"] == "generated"
    assert {h["filename"] for h in await hits()} == {"upload.md", "q3-summary.md"}
    with As(ALICE):
        inc = await tools["search_documents"].ainvoke({"query": "zebra"})
        assert "(Artifacts; written by Sparky" in inc and "unreviewed" not in inc
    un = await call(client, "post", f"/api/documents/{gen['id']}/review", json={"reviewed": False})
    assert un.json()["reviewed"] is False
    assert {h["filename"] for h in await hits()} == {"upload.md"}


async def test_list_source_filter_and_source_survives_a_move(store, client):
    tools = writer_tools(store)
    await ingest(store, ALICE, "upload.md", text="plain upload")
    with As(ALICE):
        await tools["save_document"].ainvoke({"title": "Gen", "content": "generated text"})
    listing = (await call(client, "get", "/api/documents")).json()
    assert {(i["filename"], i["source"], i["reviewed"]) for i in listing} == {("upload.md", "uploaded", None), ("gen.md", "generated", False)}
    assert {i["filename"] for i in (await call(client, "get", "/api/documents", params={"source": "generated"})).json()} == {"gen.md"}
    assert {i["filename"] for i in (await call(client, "get", "/api/documents", params={"source": "uploaded"})).json()} == {"upload.md"}
    assert (await call(client, "get", "/api/documents", params={"source": "x"})).status_code == 422
    gen = next(i for i in listing if i["source"] == "generated")
    other = (await call(client, "post", "/api/documents/collections", json={"name": "Elsewhere"})).json()
    moved = (await call(client, "patch", f"/api/documents/{gen['id']}", json={"collection_id": other["id"]})).json()
    assert moved["source"] == "generated" and moved["collection_id"] == other["id"] and moved["chat_id"] == "chat-1"
    # an upload through the API is always "uploaded"
    up = await call(client, "post", "/api/documents", files={"file": ("n.md", b"fresh upload", "text/plain")}, data={"source": "generated"})
    item = next(i for i in (await call(client, "get", "/api/documents")).json() if i["id"] == up.json()["id"])
    assert item["source"] == "uploaded"


@pytest.fixture
async def checkpointer(migrated_db_url, monkeypatch):
    monkeypatch.setenv("SPARKY_DB_URL", migrated_db_url)
    from sparky.checkpointing import close_checkpointer, ensure_checkpointer_ready

    saver = await ensure_checkpointer_ready()
    try:
        yield saver
    finally:
        await close_checkpointer()


async def test_purging_a_chat_deletes_its_unreviewed_generated_documents_only(store, checkpointer, tmp_path):
    from unittest.mock import patch

    import fakeredis

    from knowledge_graph import document_files as F
    from knowledge_graph.retention import purge_chat

    tools = writer_tools(store)
    uploaded = await ingest(store, ALICE, "upload.md", text="uploaded in chat one")
    with As(ALICE, "chat-9"):
        await tools["save_document"].ainvoke({"title": "Keep me", "content": "reviewed text"})
        await tools["save_document"].ainvoke({"title": "Drop me", "content": "unreviewed text"})
    with As(ALICE, "chat-9:task:5"):
        await tools["save_document"].ainvoke({"title": "Task drop", "content": "task text"})
    with As(ALICE, "chat-8"):
        await tools["save_document"].ainvoke({"title": "Other chat", "content": "other chat text"})
    keep = next(d for d in await store.list_documents(ALICE) if d["filename"] == "keep-me.md")
    assert await store.set_document_reviewed(ALICE, keep["id"], True)
    with patch("commands.bus_config.get_redis_client", return_value=fakeredis.FakeRedis()):
        out = await purge_chat("chat-9", ALICE)
    assert out["generated_documents_deleted"] == 2 and out["errors"] == 0
    names = {d["filename"] for d in await store.list_documents(ALICE)}
    assert names == {"upload.md", "keep-me.md", "other-chat.md"}
    assert len(list((tmp_path / "docs" / ALICE).iterdir())) == 3  # originals of the dropped ones are gone
    hits = await store.search_doc_chunks(ALICE, unit(0), "text", k=20, mode="hybrid", include_generated=True, min_similarity=0.0)
    assert not [h for h in hits if h["provenance"]["filename"] in ("drop-me.md", "task-drop.md")]


async def test_document_detail_endpoint_passages_and_scoping(store, client):
    r = await ingest(store, ALICE, "runbook.md")
    resp = await call(client, "get", f"/api/documents/{r.doc_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == str(r.doc_id) and body["filename"] == "runbook.md" and body["chunks"] == 2
    assert body["source"] == "uploaded"
    passages = body["passages"]
    assert [p["index"] for p in passages] == [0, 1]
    assert [p["passage"] for p in passages] == [1, 2]
    assert [p["heading"] for p in passages] == ["Runbook > Overview", "Runbook > Incidents"]
    assert "payment worker restarts" in passages[0]["text"]
    assert "INC-48213" in passages[1]["text"]
    assert set(passages[0]) == {"index", "passage", "heading", "text"}
    # literal routes are not shadowed
    assert (await call(client, "get", "/api/documents/collections")).status_code == 200
    # another user gets a 404 and no passage text
    client.who["id"] = BOB
    resp = await call(client, "get", f"/api/documents/{r.doc_id}")
    assert resp.status_code == 404 and "INC-48213" not in resp.text
    assert await store.list_doc_chunks(BOB, r.doc_id) == []
    # malformed and unknown ids
    assert (await call(client, "get", "/api/documents/not-a-uuid")).status_code == 404
    client.who["id"] = ALICE
    import uuid

    assert (await call(client, "get", f"/api/documents/{uuid.uuid4()}")).status_code == 404
