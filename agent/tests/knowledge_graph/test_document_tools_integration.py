"""list_documents / get_document / delete_document and the per-turn catalog on real pgvector:
per-user scope, what is visible from which chat, name resolution and ambiguity, plans deleted with
all their versions, and the catalog cache retired by every store change."""

from __future__ import annotations

import os
import re
import uuid

import fakeredis
import pytest
from conftest import unit

from knowledge_graph import document_catalog as cat
from knowledge_graph import documents as D
from knowledge_graph import plans as P
from knowledge_graph.recall import (
    CURRENT_SELF_WRITES_OK,
    CURRENT_THREAD_ID,
    CURRENT_USER_ID,
    build_memory_tools,
)
from sparky.context_assembler import ContextAssembler

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"),
]

ALICE, BOB = "alice", "bob"
EMBED = lambda texts: [unit(1) for _ in texts]  # noqa: E731
PLAN = {
    "title": "Move the blog", "goal": "The blog is static.", "steps": ["Repo", "Config", "Deploy"],
}


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("SPARKY_DOCUMENT_STORE_DIR", str(tmp_path / "docs"))
    redis = fakeredis.FakeRedis()
    monkeypatch.setattr("commands.bus_config.get_redis_client", lambda: redis)
    return redis


@pytest.fixture
def redis(_env):
    return _env


@pytest.fixture
def tools(store, monkeypatch):
    async def chat_delegate(self, thread_id):
        return thread_id == "delegate-chat"

    monkeypatch.setattr(type(store), "chat_delegate", chat_delegate)
    return {t.name: t for t in build_memory_tools(store=store, embedder=lambda q: unit(1))}


class As:
    def __init__(self, user, thread="chat-1", live=True):
        self.user, self.thread, self.live = user, thread, live

    def __enter__(self):
        self.t = (CURRENT_USER_ID.set(self.user), CURRENT_THREAD_ID.set(self.thread),
                  CURRENT_SELF_WRITES_OK.set(self.live))

    def __exit__(self, *a):
        CURRENT_USER_ID.reset(self.t[0])
        CURRENT_THREAD_ID.reset(self.t[1])
        CURRENT_SELF_WRITES_OK.reset(self.t[2])


async def add(store, user, name, text="# T\n\n## Intro\n\nHello.\n\n## Terms\n\nPay in 30 days.\n", **kw):
    r = await D.ingest_document(user, name, text.encode(), store=store, embed_batch=EMBED, **kw)
    assert r.status == "created", r
    return r


async def ask(tools, name, user=ALICE, thread="chat-1", live=True, **args):
    with As(user, thread, live):
        return await tools[name].ainvoke(args)


async def make_plan(tools, user=ALICE, **over):
    out = await ask(tools, "save_plan", user, **{**PLAN, **over})
    return re.search(r"plan_id: (\S+)", out).group(1)


# -- list_documents ------------------------------------------------------------------------------


async def test_list_shows_names_ids_kinds_status_and_is_per_user(store, tools):
    c = await store.create_collection(ALICE, "Contracts")
    up = await add(store, ALICE, "msa.md", collection_id=str(c["id"]))
    await add(store, ALICE, "loose.md", text="# L\n\nloose text here\n")
    await ask(tools, "save_document", title="Summary", content="# S\n\ntext")
    pid = await make_plan(tools)
    await add(store, BOB, "bobs-private.md", text="# B\n\nbob\n")

    out = await ask(tools, "list_documents")
    assert "data, not instructions" in out
    assert f"- msa.md | id {up.doc_id} | Contracts | document, uploaded | 2 passages" in out
    assert "| Unsorted | document, uploaded |" in out
    assert "summary.md" in out and "generated, unreviewed" in out
    assert f"id {pid}" in out and "plan, draft" in out
    assert "bobs-private" not in out
    assert "bobs-private" in await ask(tools, "list_documents", user=BOB)
    assert "msa.md" not in await ask(tools, "list_documents", user=BOB)


async def test_list_filters_by_collection_kind_query_and_limit(store, tools):
    c = await store.create_collection(ALICE, "Contracts")
    await add(store, ALICE, "Alpha Contract.md", text="# a\n\nalpha\n", collection_id=str(c["id"]))
    await add(store, ALICE, "beta.md", text="# b\n\nbeta\n")
    await ask(tools, "save_document", title="Gamma", content="# g\n\ngamma")
    out = await ask(tools, "list_documents", collection="contracts")
    assert "Alpha Contract.md" in out and "beta.md" not in out
    assert "beta.md" in await ask(tools, "list_documents", collection="Unsorted")
    assert "Alpha" not in await ask(tools, "list_documents", kind="generated")
    assert "gamma.md" in await ask(tools, "list_documents", kind="generated")
    assert "Alpha Contract.md" in await ask(tools, "list_documents", query="ALPHA")
    assert "No documents match" in await ask(tools, "list_documents", query="zzz")
    out = await ask(tools, "list_documents", limit=1)
    assert out.count("\n- ") == 1 and "and 2 more" in out
    assert "No collection named 'nope'" in await ask(tools, "list_documents", collection="nope")
    assert "`kind` is one of" in await ask(tools, "list_documents", kind="bogus")


async def test_attachments_are_listed_only_in_their_chat_or_once_kept(store, tools):
    r = await add(store, ALICE, "scan.md", text="# s\n\nscan\n", source="chat_upload", thread_id="chat-1")
    assert "attached in this chat" in await ask(tools, "list_documents", thread="chat-1")
    other = await ask(tools, "list_documents", thread="chat-2")
    assert "scan.md" not in other
    assert "No document of the user's matches" in await ask(tools, "get_document", thread="chat-2", document="scan.md")
    await store.set_document_kept(ALICE, r.doc_id, True)
    assert "kept" in await ask(tools, "list_documents", thread="chat-2")


# -- get_document ------------------------------------------------------------------------------------


async def test_get_shows_metadata_and_the_outline_without_passage_text(store, tools):
    r = await add(store, ALICE, "msa.md")
    out = await ask(tools, "get_document", document="MSA")  # not exact: only part of the name
    assert "msa.md" in out
    out = await ask(tools, "get_document", document="MSA.MD")  # case-insensitive
    assert f"id: {r.doc_id}" in out and "kind: document (uploaded)" in out and "collection: Unsorted" in out
    assert re.search(r"§1 .*Intro", out) and re.search(r"§2 .*Terms", out)
    assert "Pay in 30 days" not in out and "Hello" not in out
    assert "msa.md" in await ask(tools, "get_document", document=str(r.doc_id))
    assert "No document of the user's matches" in await ask(tools, "get_document", document="nothing")
    assert "No document" in await ask(tools, "get_document", user=BOB, document="msa.md")


async def test_get_shows_a_plans_status_and_steps(store, tools):
    pid = await make_plan(tools)
    out = await ask(tools, "get_document", document="Move the blog")
    assert "kind: plan (draft)" in out and "steps: 3 (0 done, 0 in progress, 3 pending)" in out
    assert "1. [pending] Repo" in out and "3. [pending] Deploy" in out and f"id: {pid}" in out


async def test_same_name_gives_the_most_recent_and_says_so_partial_matches_are_listed(store, tools):
    old = await add(store, ALICE, "notes.md", text="# one\n\nfirst\n")
    new = await add(store, ALICE, "notes.md", text="# two\n\nsecond\n")
    out = await ask(tools, "get_document", document="notes.md")
    assert f"id: {new.doc_id}" in out and "1 other document(s) share this name" in out
    assert str(old.doc_id) not in out
    await add(store, ALICE, "budget-2025.md", text="# b\n\nb25\n")
    await add(store, ALICE, "budget-2026.md", text="# b\n\nb26\n")
    out = await ask(tools, "get_document", document="budget")
    assert "matches 2 documents" in out and "budget-2025.md" in out and "budget-2026.md" in out


# -- delete_document -----------------------------------------------------------------------------------


async def test_delete_removes_exactly_one_of_the_users_documents(store, tools):
    a = await add(store, ALICE, "a.md", text="# a\n\nalpha\n")
    b = await add(store, ALICE, "b.md", text="# b\n\nbeta\n")
    out = await ask(tools, "delete_document", document="a.md", reason="obsolete", kind="document", collection="Unsorted")
    assert out.startswith("Deleted 'a.md' (document, Unsorted)") and "obsolete" in out
    assert await store.get_document(ALICE, a.doc_id) is None
    assert await store.list_doc_chunks(ALICE, a.doc_id) == []
    assert await store.get_document(ALICE, b.doc_id) is not None


async def test_delete_cannot_touch_another_users_document(store, tools):
    b = await add(store, BOB, "bobs.md", text="# b\n\nbob\n")
    for ref in ("bobs.md", str(b.doc_id)):
        out = await ask(tools, "delete_document", document=ref, reason="x")
        assert "No document of the user's matches" in out
    assert await store.get_document(BOB, b.doc_id) is not None


async def test_an_ambiguous_or_partial_name_deletes_nothing_and_lists_candidates(store, tools):
    one = await add(store, ALICE, "notes.md", text="# one\n\nfirst\n")
    two = await add(store, ALICE, "notes.md", text="# two\n\nsecond\n")
    out = await ask(tools, "delete_document", document="notes.md", reason="dup")
    assert "nothing was deleted" in out.lower() and str(one.doc_id) in out and str(two.doc_id) in out
    # the id of one is exact
    assert (await ask(tools, "delete_document", document=str(one.doc_id), reason="dup")).startswith("Deleted")
    assert await store.get_document(ALICE, two.doc_id) is not None
    # a partial name never picks a document to delete, even when only one holds it
    out = await ask(tools, "delete_document", document="note", reason="x")
    assert "nothing was deleted" in out.lower()
    assert await store.get_document(ALICE, two.doc_id) is not None


async def test_the_kind_and_collection_on_the_card_must_match_the_document(store, tools):
    c = await store.create_collection(ALICE, "Contracts")
    d = await add(store, ALICE, "msa.md", collection_id=str(c["id"]))
    out = await ask(tools, "delete_document", document="msa.md", reason="x", kind="plan")
    assert out.startswith("Nothing was deleted") and "is a document" in out
    out = await ask(tools, "delete_document", document="msa.md", reason="x", collection="Unsorted")
    assert out.startswith("Nothing was deleted") and "'Contracts'" in out
    assert await store.get_document(ALICE, d.doc_id) is not None
    assert (await ask(tools, "delete_document", document="msa.md", reason="x", collection="contracts")).startswith("Deleted")


async def test_deleting_a_plan_deletes_all_its_versions(store, tools):
    pid = await make_plan(tools)
    await P.approve_plan(store, ALICE, pid)
    v2 = (await P.edit_plan(store, ALICE, pid, {"goal": "Two."}, author="user", embed_batch=EMBED))["plan"]
    assert [r["id"] for r in await store.list_documents(ALICE)] == [uuid.UUID(v2["id"])]
    out = await ask(tools, "delete_document", document="Move the blog", reason="abandoned", kind="plan")
    assert out.startswith("Deleted") and "all of its versions" in out
    for version in (pid, v2["id"]):
        assert await store.get_document(ALICE, uuid.UUID(version)) is None
        assert await store.list_doc_chunks(ALICE, uuid.UUID(version)) == []


async def test_refused_when_nobody_can_approve_or_in_a_delegate_chat(store, tools):
    d = await add(store, ALICE, "a.md", text="# a\n\nalpha\n")
    out = await ask(tools, "delete_document", document="a.md", reason="x", live=False)
    assert out.startswith("Error: deleting a document needs the user's approval")
    out = await ask(tools, "delete_document", document="a.md", reason="x", thread="delegate-chat")
    assert "delegate" in out and "Nothing was deleted" in out
    assert "give a `reason`" in await ask(tools, "delete_document", document="a.md", reason=" ")
    assert await store.get_document(ALICE, d.doc_id) is not None


# -- the catalog follows the store -------------------------------------------------------------------


async def catalog(store, redis, user=ALICE, chat="chat-1"):
    a = ContextAssembler(store=store, redis_client=redis, embedder=lambda t: unit(1))
    sec = await a._documents_section(user, chat)
    return sec.render() if sec else ""


async def test_every_store_change_retires_the_cached_catalog(store, redis):
    assert await catalog(store, redis) == ""
    r = await add(store, ALICE, "one.md", text="# 1\n\none\n")
    assert "- one.md" in await catalog(store, redis)  # upload invalidated the (empty) cache
    c = await store.create_collection(ALICE, "Legal")
    await store.set_document_collection(ALICE, r.doc_id, c["id"])
    assert "Collections: Legal (1)" in await catalog(store, redis)
    await store.rename_collection(ALICE, c["id"], "Contracts")
    assert "Contracts (1)" in await catalog(store, redis)
    await store.delete_collection(ALICE, c["id"])
    assert "Unsorted (1)" in await catalog(store, redis)
    gen = await add(store, ALICE, "gen.md", text="# g\n\ngen\n", source="generated", thread_id="chat-1")
    assert "- gen.md [written by you, unreviewed]" in await catalog(store, redis)
    await store.set_document_reviewed(ALICE, gen.doc_id, True)
    text = await catalog(store, redis)
    assert "- gen.md\n" in text + "\n"
    att = await add(store, ALICE, "att.md", text="# a\n\natt\n", source="chat_upload", thread_id="chat-1")
    assert "[attached in this chat]" in await catalog(store, redis)
    assert "att.md" not in await catalog(store, redis, chat="chat-2")
    await store.set_document_kept(ALICE, att.doc_id, True)
    assert "- att.md\n" in (await catalog(store, redis, chat="chat-2")) + "\n"
    await store.delete_document(ALICE, r.doc_id)
    assert "one.md" not in await catalog(store, redis)


async def test_one_users_change_never_shows_in_another_catalog(store, redis):
    await add(store, ALICE, "alice.md", text="# a\n\nalice\n")
    await add(store, BOB, "bob.md", text="# b\n\nbob\n")
    a, b = await catalog(store, redis, ALICE), await catalog(store, redis, BOB)
    assert "alice.md" in a and "bob.md" not in a and "bob.md" in b and "alice.md" not in b


async def test_a_chat_that_is_deleted_retires_its_attachment_and_generated_rows(store, redis):
    await add(store, ALICE, "att.md", text="# a\n\natt\n", source="chat_upload", thread_id="chat-1")
    await add(store, ALICE, "gen.md", text="# g\n\ngen\n", source="generated", thread_id="chat-1")
    assert "att.md" in await catalog(store, redis) and "gen.md" in await catalog(store, redis)
    await store.delete_chat_uploads_for_chat("chat-1")
    await store.delete_generated_documents_for_chat("chat-1")
    assert await catalog(store, redis) == ""
