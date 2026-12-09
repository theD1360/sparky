"""Team documents on real Postgres: a collection with a team belongs to the team.

Every member reads, searches, cites and downloads its documents; ``team.documents.write`` changes
them; a removed member loses access with their next query; deleting a team removes its documents
and originals. Personal collections are unchanged (see test_documents_integration.py).
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from conftest import unit
from sqlalchemy import text

from knowledge_graph import document_files as F
from knowledge_graph import documents as D

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"),
]

ALICE, BOB, CAROL = "tdoc-alice", "tdoc-bob", "tdoc-carol"  # writer, reader, outsider
TEAM = "tdoc-team"
BODY = "# Handbook\n\n## Rules\n\nThe release freeze starts on Friday at noon.\n"


def embed(texts):
    return [unit(0) for _ in texts]


@pytest.fixture(autouse=True)
def _store_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SPARKY_DOCUMENT_STORE_DIR", str(tmp_path / "docs"))


@pytest_asyncio.fixture
async def world(db_manager, store, monkeypatch):
    """Users alice (writer), bob (reader, no permissions), carol (not in the team); team 'Eng'."""
    monkeypatch.setattr("database.database.get_database_manager", lambda *a, **k: db_manager)

    async def no_event(*a, **k):
        pass

    monkeypatch.setattr("events.resource_events.emit_resource_event", no_event)
    monkeypatch.setattr("services.team_events.emit_resource_event", no_event)
    reader_role = str(uuid.uuid4())
    async with db_manager.get_session() as s:
        for uid in (ALICE, BOB, CAROL):
            await s.execute(
                text("INSERT INTO users (id, username, email, password_hash, is_active, created_at, updated_at) "
                     "VALUES (:i, :i, :e, 'x', true, now(), now())"),
                {"i": uid, "e": f"{uid}@t.example"},
            )
        await s.execute(
            text("INSERT INTO teams (id, name, slug) VALUES (:i, 'Eng', 'tdoc-eng')"), {"i": TEAM}
        )
        await s.execute(
            text("INSERT INTO roles (id, name, description, scope, builtin, permissions) "
                 "VALUES (:i, :n, '', 'team', false, CAST('[]' AS JSON))"),
            {"i": reader_role, "n": f"tt-{reader_role[:6]}"},
        )
        member = (await s.execute(text("SELECT id FROM roles WHERE scope='team' AND name='member'"))).scalar_one()
        await s.execute(text("INSERT INTO team_members (team_id, user_id, role_id) VALUES (:t, :u, :r)"),
                        {"t": TEAM, "u": ALICE, "r": member})
        await s.execute(text("INSERT INTO team_members (team_id, user_id, role_id) VALUES (:t, :u, :r)"),
                        {"t": TEAM, "u": BOB, "r": reader_role})
    try:
        yield SimpleNamespace(db=db_manager, reader_role=reader_role)
    finally:
        async with db_manager.get_session() as s:
            await s.execute(text("DELETE FROM teams WHERE id = :t"), {"t": TEAM})
            await s.execute(text("DELETE FROM users WHERE id = ANY(:u)"), {"u": [ALICE, BOB, CAROL]})
            await s.execute(text("DELETE FROM roles WHERE id = :r"), {"r": reader_role})


@pytest.fixture
def client(store, monkeypatch, world):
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
    return c


async def call(client, method, url, as_user=None, **kw):
    if as_user:
        client.who["id"] = as_user
    return await asyncio.to_thread(lambda: getattr(client, method)(url, **kw))


async def team_collection(client, name="Handbook"):
    r = await call(client, "post", "/api/documents/collections", ALICE, json={"name": name, "team_id": TEAM})
    assert r.status_code == 200, r.text
    return r.json()


async def upload(client, user, collection_id, name="handbook.md", body=BODY):
    return await call(
        client, "post", "/api/documents", user,
        files={"file": (name, body.encode(), "text/markdown")},
        data={"collection_id": collection_id} if collection_id else {},
    )


async def test_member_reads_searches_and_downloads_a_team_document_outsider_does_not(client, store):
    coll = await team_collection(client)
    assert coll["team_id"] == TEAM and coll["team_name"] == "Eng"
    up = await upload(client, ALICE, coll["id"])
    assert up.status_code == 200 and up.json()["status"] == "created"
    doc = up.json()["id"]

    for user in (ALICE, BOB):  # a reader sees it like the uploader
        listed = await call(client, "get", "/api/documents", user, params={"collection_id": coll["id"]})
        assert [d["filename"] for d in listed.json()] == ["handbook.md"], user
        assert listed.json()[0]["team_name"] == "Eng" and listed.json()[0]["uploader"] == ALICE
        got = await call(client, "get", f"/api/documents/{doc}", user)
        assert got.status_code == 200 and got.json()["passages"], user
        hits = (await call(client, "get", "/api/documents/search", user, params={"q": "release freeze"})).json()
        assert hits and hits[0]["team_name"] == "Eng" and hits[0]["doc_id"] == doc
        file = await call(client, "get", f"/api/documents/{doc}/file", user)
        assert file.status_code == 200 and file.content == BODY.encode()
        cols = (await call(client, "get", "/api/documents/collections", user)).json()
        assert [(c["name"], c["team_name"], c["documents"]) for c in cols] == [("Handbook", "Eng", 1)]

    # carol is not in the team: nothing, on every read path (vector and full-text)
    assert (await call(client, "get", "/api/documents", CAROL)).json() == []
    assert (await call(client, "get", f"/api/documents/{doc}", CAROL)).status_code == 404
    assert (await call(client, "get", f"/api/documents/{doc}/file", CAROL)).status_code == 404
    assert (await call(client, "get", "/api/documents/collections", CAROL)).json() == []
    for mode in ("hybrid", "vector"):
        assert (await call(client, "get", "/api/documents/search", CAROL, params={"q": "release freeze", "mode": mode})).json() == []
    assert (await call(client, "get", "/api/documents", CAROL, params={"collection_id": coll["id"]})).status_code == 404
    assert await store.search_doc_chunks(CAROL, unit(0), "release freeze", k=5, mode="hybrid") == []


async def test_removed_member_loses_access_immediately(client, store, world):
    coll = await team_collection(client)
    doc = (await upload(client, ALICE, coll["id"])).json()["id"]
    assert (await call(client, "get", f"/api/documents/{doc}", BOB)).status_code == 200
    async with world.db.get_session() as s:
        await s.execute(text("DELETE FROM team_members WHERE team_id = :t AND user_id = :u"), {"t": TEAM, "u": BOB})
    assert (await call(client, "get", f"/api/documents/{doc}", BOB)).status_code == 404
    assert (await call(client, "get", f"/api/documents/{doc}/file", BOB)).status_code == 404
    assert (await call(client, "get", "/api/documents/search", BOB, params={"q": "release freeze"})).json() == []
    assert await store.list_documents(BOB) == []
    assert await store.list_doc_chunks(BOB, uuid.UUID(doc)) == []
    # the uploader who leaves loses it too: it belongs to the team now
    async with world.db.get_session() as s:
        await s.execute(text("DELETE FROM team_members WHERE team_id = :t AND user_id = :u"), {"t": TEAM, "u": ALICE})
    assert (await call(client, "get", f"/api/documents/{doc}", ALICE)).status_code == 404
    assert await store.list_documents(ALICE) == []


async def test_writing_needs_team_documents_write(client, store):
    coll = await team_collection(client)
    doc = (await upload(client, ALICE, coll["id"])).json()["id"]
    # bob can read but holds no permission
    assert (await upload(client, BOB, coll["id"], "b.md", BODY + "more")).status_code == 403
    assert (await call(client, "post", "/api/documents/collections", BOB, json={"name": "X", "team_id": TEAM})).status_code == 403
    assert (await call(client, "patch", f"/api/documents/collections/{coll['id']}", BOB, json={"name": "Y"})).status_code == 403
    assert (await call(client, "delete", f"/api/documents/collections/{coll['id']}", BOB)).status_code == 403
    assert (await call(client, "delete", f"/api/documents/{doc}", BOB)).status_code == 403
    assert (await call(client, "patch", f"/api/documents/{doc}", BOB, json={"collection_id": None})).status_code == 403
    # an outsider cannot even see the team
    assert (await call(client, "post", "/api/documents/collections", CAROL, json={"name": "X", "team_id": TEAM})).status_code == 404
    assert (await upload(client, CAROL, coll["id"], "c.md", BODY + "x")).status_code == 404
    assert (await call(client, "get", "/api/documents", ALICE)).json()[0]["id"] == doc  # untouched


async def test_a_writer_edits_a_teammates_document_and_the_uploader_stays_recorded(client, store, world):
    carol_role = (await _role(world, "member"))
    async with world.db.get_session() as s:
        await s.execute(text("INSERT INTO team_members (team_id, user_id, role_id) VALUES (:t, :u, :r)"),
                        {"t": TEAM, "u": CAROL, "r": carol_role})
    coll = await team_collection(client)
    doc = (await upload(client, ALICE, coll["id"])).json()["id"]
    detail = (await call(client, "get", f"/api/documents/{doc}", CAROL)).json()
    assert detail["uploader"] == ALICE and detail["owner_id"] == ALICE
    other = await call(client, "post", "/api/documents/collections", CAROL, json={"name": "Archive", "team_id": TEAM})
    # carol (writer, not the uploader) moves it to another team collection, then deletes it
    moved = await call(client, "patch", f"/api/documents/{doc}", CAROL, json={"collection_id": other.json()["id"]})
    assert moved.status_code == 200 and moved.json()["collection_id"] == other.json()["id"] and moved.json()["uploader"] == ALICE
    # ... but cannot take it into her own collections (it would leave the team without her owning it)
    mine = await call(client, "post", "/api/documents/collections", CAROL, json={"name": "Mine"})
    back = await call(client, "patch", f"/api/documents/{doc}", CAROL, json={"collection_id": mine.json()["id"]})
    assert back.status_code == 409
    assert (await call(client, "delete", f"/api/documents/{doc}", CAROL)).status_code == 200
    assert await store.list_documents(ALICE) == []
    assert not F.has_original(ALICE, __import__("hashlib").sha256(BODY.encode()).hexdigest())


async def _role(world, name):
    async with world.db.get_session() as s:
        return (await s.execute(text("SELECT id FROM roles WHERE scope='team' AND name=:n"), {"n": name})).scalar_one()


async def test_moving_a_personal_document_into_a_team_shares_it_and_out_unshares_it(client, store):
    mine = (await call(client, "post", "/api/documents/collections", ALICE, json={"name": "Mine"})).json()
    doc = (await upload(client, ALICE, mine["id"])).json()["id"]
    assert (await call(client, "get", f"/api/documents/{doc}", BOB)).status_code == 404  # private
    coll = await team_collection(client)
    assert (await call(client, "patch", f"/api/documents/{doc}", ALICE, json={"collection_id": coll["id"]})).status_code == 200
    assert (await call(client, "get", f"/api/documents/{doc}", BOB)).status_code == 200  # shared
    assert (await call(client, "patch", f"/api/documents/{doc}", ALICE, json={"collection_id": mine["id"]})).status_code == 200
    assert (await call(client, "get", f"/api/documents/{doc}", BOB)).status_code == 404  # private again
    assert (await call(client, "get", f"/api/documents/{doc}", ALICE)).status_code == 200
    # bob cannot move his way into the team either
    bobs = (await call(client, "post", "/api/documents/collections", BOB, json={"name": "Bobs"})).json()
    bdoc = (await upload(client, BOB, bobs["id"], "bob.md", BODY + "bob")).json()["id"]
    assert (await call(client, "patch", f"/api/documents/{bdoc}", BOB, json={"collection_id": coll["id"]})).status_code == 403


async def test_collection_names_are_unique_per_team_and_personal_ones_do_not_clash(client):
    await team_collection(client, "Docs")
    assert (await call(client, "post", "/api/documents/collections", ALICE, json={"name": "docs", "team_id": TEAM})).status_code == 409
    mine = await call(client, "post", "/api/documents/collections", ALICE, json={"name": "Docs"})
    assert mine.status_code == 200 and mine.json()["team_id"] is None


async def test_deleting_a_team_collection_deletes_its_documents_and_originals(client, store):
    import hashlib

    coll = await team_collection(client)
    await upload(client, ALICE, coll["id"])
    h = hashlib.sha256(BODY.encode()).hexdigest()
    assert F.has_original(ALICE, h)
    r = await call(client, "delete", f"/api/documents/collections/{coll['id']}", ALICE)
    assert r.status_code == 200 and r.json()["documents_deleted"] == 1
    assert await store.list_documents(ALICE) == [] and not F.has_original(ALICE, h)
    async with store.session() as s:
        assert (await s.execute(text("SELECT count(*) FROM kg_nodes"))).scalar() == 0


async def test_team_delete_removes_collections_documents_and_originals(client, store, world):
    import hashlib

    from services import team_sync

    c1, c2 = await team_collection(client, "One"), await team_collection(client, "Two")
    await upload(client, ALICE, c1["id"])
    await upload(client, ALICE, c2["id"], "b.md", BODY + "two")
    personal = (await call(client, "post", "/api/documents/collections", ALICE, json={"name": "Mine"})).json()
    await upload(client, ALICE, personal["id"], "keep.md", BODY + "mine")
    assert await store.team_document_stats(TEAM) == {"collections": 2, "documents": 2}
    removed = await team_sync.delete_team_content(TEAM)
    assert removed == {"collections": 2, "documents": 2}
    assert [d["filename"] for d in await store.list_documents(ALICE)] == ["keep.md"]  # personal untouched
    assert not F.has_original(ALICE, hashlib.sha256(BODY.encode()).hexdigest())
    assert await store.team_document_stats(TEAM) == {"collections": 0, "documents": 0}
    async with store.session() as s:
        assert (await s.execute(text("SELECT count(*) FROM document_collections WHERE team_id IS NOT NULL"))).scalar() == 0


async def test_agent_tool_saves_to_a_team_collection_only_with_write_permission(store, world, client):
    from knowledge_graph import document_tools

    coll = await team_collection(client)

    async def save(user, **kw):
        return await D.save_generated_document(
            "Notes", "Some notes about the freeze.", "Eng / Handbook",
            user_id=user, thread_id="chat-1", store=store, embed_batch=embed, **kw,
        )

    writer = await save(ALICE)
    assert writer.startswith("Saved") and "Eng / Handbook" in writer
    reader = await save(BOB)
    assert reader.startswith("Error") and "permission" in reader
    outsider = await save(CAROL)
    assert outsider.startswith("Error") and "no collection named" in outsider
    # a delegate chat never writes, team collection or not
    delegate = await save(ALICE, delegate=True)
    assert delegate.startswith("Error") and "delegate" in delegate
    docs = await store.list_documents(ALICE)
    assert [d["filename"] for d in docs] == ["notes.md"] and docs[0]["team_name"] == "Eng"
    # the agent tool cannot delete a team's document
    out = await document_tools.delete_document_text(
        "notes.md", "tidy up", user_id=ALICE, store=store, chat_id="chat-1", allowed=True
    )
    assert "belongs to the team" in out and len(await store.list_documents(ALICE)) == 1


async def test_search_tool_cites_the_team_and_respects_membership(store, world, client):
    coll = await team_collection(client)
    await upload(client, ALICE, coll["id"])
    # unreviewed generated docs stay out; uploads are searchable at once
    out = await D.search_documents("release freeze", user_id=BOB, store=store, embedder=lambda t: unit(0))
    assert "Eng / Handbook" in out and "handbook.md" in out
    scoped = await D.search_documents("release freeze", user_id=BOB, store=store, embedder=lambda t: unit(0), collection="Handbook")
    assert "handbook.md" in scoped
    assert D.NO_MATCH in await D.search_documents("release freeze", user_id=CAROL, store=store, embedder=lambda t: unit(0))


async def test_the_document_catalog_lists_team_documents_for_members_only(store, world, client):
    from knowledge_graph import document_catalog as C

    coll = await team_collection(client)
    await upload(client, ALICE, coll["id"])
    rows = C.catalog_rows(await store.list_documents(BOB), await store.list_collections(BOB))
    assert list(rows["collections"].values()) == ["Eng / Handbook"] and len(rows["docs"]) == 1
    rows = C.catalog_rows(await store.list_documents(CAROL), await store.list_collections(CAROL))
    assert rows["docs"] == [] and rows["collections"] == {}


async def test_plans_and_attachments_cannot_be_shared(client, store):
    coll = await team_collection(client)
    mine = (await call(client, "post", "/api/documents/collections", ALICE, json={"name": "Mine"})).json()
    doc = (await upload(client, ALICE, mine["id"])).json()["id"]
    async with store.session() as s:  # make it a chat attachment
        await s.execute(
            text("UPDATE kg_nodes SET provenance = provenance || '{\"source\": \"chat_upload\"}'::jsonb WHERE id = CAST(:i AS uuid)"),
            {"i": doc},
        )
    r = await call(client, "patch", f"/api/documents/{doc}", ALICE, json={"collection_id": coll["id"]})
    assert r.status_code in (404, 422)


@pytest.mark.asyncio
async def test_deleting_a_user_keeps_their_team_documents_and_originals(client, store, world):
    coll = await team_collection(client)
    personal = (await upload(client, ALICE, None, "mine.md", "# Mine\n\n## Secret\n\nAlice private lunch plans.\n")).json()["id"]
    shared = (await upload(client, ALICE, coll["id"])).json()["id"]

    # what the user-deletion path does (retention.py): rows, then files, then the account
    hashes = await store.team_doc_hashes_for_user(ALICE)
    assert len(hashes) == 1
    assert await store.delete_documents_for_user(ALICE) >= 2  # personal document and its passages
    assert F.delete_user_files(ALICE, hashes) >= 1
    async with world.db.get_session() as s:
        await s.execute(text("DELETE FROM team_members WHERE user_id = :u"), {"u": ALICE})
        await s.execute(text("DELETE FROM users WHERE id = :u"), {"u": ALICE})

    assert await store.get_document(ALICE, personal) is None
    listed = (await call(client, "get", "/api/documents", BOB)).json()
    assert [d["id"] for d in listed] == [shared]
    assert listed[0]["uploader"] is None and listed[0]["owner_id"] == ALICE  # the UI says "deleted user"
    got = await call(client, "get", f"/api/documents/{shared}", BOB)
    assert got.status_code == 200 and got.json()["passages"]
    hits = (await call(client, "get", "/api/documents/search", BOB, params={"q": "release freeze"})).json()
    assert hits and hits[0]["doc_id"] == shared
    others = (await call(client, "get", "/api/documents/search", BOB, params={"q": "lunch plans"})).json()
    assert personal not in [h["doc_id"] for h in others]  # (every embedding is alike here, so a hit of the team doc is fine)
    file = await call(client, "get", f"/api/documents/{shared}/file", BOB)
    assert file.status_code == 200 and file.content == BODY.encode()


@pytest.mark.asyncio
async def test_filing_in_a_team_collection_is_decided_server_side_only(client, store, world):
    coll = await team_collection(client)
    # ingest refuses a team collection unless the caller has checked team.documents.write
    with pytest.raises(D.CollectionNotFound):
        await D.ingest_document(BOB, "x.md", BODY.encode(), store=store, embed_batch=embed, collection_id=coll["id"])
    with pytest.raises(D.CollectionNotFound):  # carol cannot even see it
        await D.ingest_document(CAROL, "x.md", BODY.encode(), store=store, embed_batch=embed,
                                collection_id=coll["id"], team_write_ok=True)
    # a caller's extra provenance cannot file or relabel a document
    r = await D.ingest_document(BOB, "y.md", b"# Y\n\n## Y\n\nplain text of bob\n", store=store, embed_batch=embed,
                                extra_provenance={"collection_id": coll["id"], "source": "generated", "note": "ok"})
    doc = await store.get_document(BOB, r.doc_id)
    assert doc["collection_id"] is None and doc["source"] == "uploaded"
    # the HTTP routes: a reader (no write permission) cannot upload or move into it
    assert (await upload(client, BOB, coll["id"])).status_code == 403
    assert (await call(client, "patch", f"/api/documents/{r.doc_id}", BOB, json={"collection_id": coll["id"]})).status_code == 403
    assert (await upload(client, CAROL, coll["id"])).status_code == 404


async def test_list_documents_tool_marks_team_documents_and_their_uploader(store, world, client):
    from knowledge_graph import document_tools

    coll = await team_collection(client)
    await upload(client, ALICE, coll["id"])
    await upload(client, BOB, None, name="mine.md")
    out = await document_tools.list_documents_text(user_id=BOB, store=store)
    team_line = next(l for l in out.splitlines() if "handbook.md" in l)
    own_line = next(l for l in out.splitlines() if "mine.md" in l)
    assert team_line.endswith(f"| team Eng, uploaded by {ALICE}") and "Eng / Handbook" in team_line
    assert "team " not in own_line.split("|")[-1]
    assert "is shared with that team" in out
