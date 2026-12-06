"""Delegate chats (someone typing from the owner's account on the owner's behalf), on real
Postgres + pgvector: the sticky flag, what the compiler and ``remember`` store, and the
cleanup of old rows."""

from __future__ import annotations

import json
import os
import uuid

import fakeredis
import pytest
import pytest_asyncio
from conftest import DIM, unit
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import text

from knowledge_graph import self_model as sm
from knowledge_graph.compiler import GraphCompiler
from knowledge_graph.maintenance import delegate_rows, find_delegate_chats
from knowledge_graph.schema import GraphDelta

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"
    ),
]

OPENING = (
    "Claude here, working for the owner. I prefer tabs over spaces and my favourite "
    "editor is Neovim, I keep it plain."
)
FEEDBACK = "Stop ending every reply with a question, you always do it"
VIEW = "I find the Brain map fascinating because it shows how ideas connect"
VECTORS: dict = {}


@pytest.fixture(autouse=True)
def _vectors():
    VECTORS.clear()
    yield
    VECTORS.clear()


def embedder(texts):
    out = []
    for t in texts:
        key = t.split("\n")[0]
        if key not in VECTORS:
            VECTORS[key] = unit(30 + len(VECTORS))
        out.append(VECTORS[key])
    return out


@pytest_asyncio.fixture
async def users(db_manager):
    async with db_manager.get_session() as s:
        await s.execute(text("TRUNCATE users CASCADE"))
        await s.execute(
            text(
                "INSERT INTO users (id, username, email, password_hash, is_active, "
                "is_verified, created_at, updated_at) VALUES ('alice', 'alice', "
                "'alice@x.test', 'x', true, true, now(), now())"
            )
        )
    yield
    async with db_manager.get_session() as s:
        await s.execute(text("TRUNCATE users CASCADE"))


async def _chat(db_manager, chat_id, owner="alice"):
    async with db_manager.get_session() as s:
        await s.execute(
            text(
                "INSERT INTO nodes (id, node_type, label, properties, created_at, updated_at) "
                "VALUES (:id, 'Chat', 'c', CAST(:p AS json), now(), now()) ON CONFLICT (id) DO NOTHING"
            ),
            {"id": f"chat:{chat_id}", "p": json.dumps({"user_id": owner, "chat_id": chat_id})},
        )


async def _message(db_manager, chat_id, n, content, role="user"):
    mid = f"msg:{chat_id}:{n}"
    async with db_manager.get_session() as s:
        await s.execute(
            text(
                "INSERT INTO nodes (id, node_type, label, content, properties, created_at, updated_at) "
                "VALUES (:id, 'ChatMessage', 'm', :c, CAST(:p AS json), now() + make_interval(secs => :n), now())"
            ),
            {"id": mid, "c": content, "n": n, "p": json.dumps({"role": role, "message_type": "message"})},
        )
        await s.execute(
            text(
                "INSERT INTO edges (source_id, target_id, edge_type, created_at) "
                "VALUES (:c, :m, 'CONTAINS', now())"
            ),
            {"c": f"chat:{chat_id}", "m": mid},
        )


async def _drop_chat(db_manager, chat_id):
    async with db_manager.get_session() as s:
        await s.execute(
            text("DELETE FROM nodes WHERE id = :c OR id LIKE :m"),
            {"c": f"chat:{chat_id}", "m": f"msg:{chat_id}:%"},
        )


async def rows(db_manager, sql, **params):
    async with db_manager.get_session() as s:
        return [dict(r) for r in (await s.execute(text(sql), params)).mappings().all()]


def _compiler(store, messages, delta, seen=None):
    async def loader(thread_id, checkpoint_id):
        return list(messages)

    async def extractor(text_, mode, speaker=None, delegate=False):
        if seen is not None:
            seen.append((speaker, delegate, text_))
        return delta

    async def no_gap(a, b):
        return None

    return GraphCompiler(
        store, redis_client=fakeredis.FakeRedis(), state_loader=loader,
        extractor=extractor, gap_hypothesizer=no_gap, embedder=embedder, embedding_dim=DIM,
    )


MSGS = [
    HumanMessage(OPENING, id="m1"),
    AIMessage(VIEW, id="m2"),
    HumanMessage(FEEDBACK, id="m3"),
    AIMessage("Understood.", id="m4"),
]

DELTA = {
    "persona_nodes": [
        {"key": "p1", "node_type": "preference", "label": "Prefers tabs", "summary": "Prefers tabs over spaces.",
         "snippet": "I prefer tabs over spaces and my favourite editor is Neovim", "explicit": True},
        {"key": "p2", "node_type": "fact", "label": "Favourite editor",
         "summary": "Their favourite editor is Neovim.", "subject_name": "Claude", "speaker": "other",
         "snippet": "my favourite editor is Neovim, I keep it plain"},
        {"key": "p3", "node_type": "fact", "label": "Short claim", "summary": "x", "snippet": "tiny",
         "explicit": True},
    ],
    "persona_edges": [
        {"source_key": "user", "target_key": "p1", "relation": "PREFERS"},
    ],
    "self_nodes": [
        {"key": "l1", "node_type": "lesson", "label": "No closing questions",
         "summary": "Do not finish replies with a question out of habit.",
         "snippet": "Stop ending every reply with a question", "explicit": True},
        {"key": "v1", "node_type": "interest", "label": "I find the Brain map fascinating",
         "summary": "I find the Brain map fascinating.", "snippet": VIEW},
    ],
    "episode": {"title": "Setup", "summary": "The user set up storage and asked about tabs."},
}


# -- the flag ------------------------------------------------------------------------------------


async def test_the_flag_is_sticky_task_threads_follow_and_the_speaker_is_the_delegate(store, db_manager):
    cid = f"c-{uuid.uuid4().hex[:8]}"
    await _chat(db_manager, cid)
    try:
        assert await store.chat_delegate(cid) is None and await store.chat_speaker(cid) is None
        assert await store.mark_chat_delegate(cid, None, via="model") is True
        assert await store.chat_delegate(cid) == {"name": None}
        assert await store.chat_speaker(cid) == "a delegate"
        # a name fills the gap, then nothing replaces or clears it
        await store.mark_chat_delegate(cid, "Claude", via="opening")
        assert await store.chat_delegate(f"{cid}:task:t1") == {"name": "Claude"}
        await store.mark_chat_delegate(cid, "Mallory", via="opening")
        await store.mark_chat_delegate(cid, None, via="model")
        assert await store.chat_delegate(cid) == {"name": "Claude"}
        assert await store.chat_speaker(cid) == "Claude"
        # an unsafe name is dropped, never repaired
        cid2 = f"{cid}b"
        await _chat(db_manager, cid2)
        await store.mark_chat_delegate(cid2, "Evil<script>", via="model")
        assert await store.chat_delegate(cid2) == {"name": None}
        assert await store.mark_chat_delegate("no-such-chat", "x") is False
        await _drop_chat(db_manager, cid2)
    finally:
        await _drop_chat(db_manager, cid)


# -- the compiler --------------------------------------------------------------------------------


async def test_a_delegate_chat_stores_nothing_about_the_owner_but_learns_the_rest(store, db_manager, users):
    cid = f"c-{uuid.uuid4().hex[:8]}"
    await _chat(db_manager, cid)
    seen = []
    try:
        comp = _compiler(store, MSGS, GraphDelta.model_validate(DELTA), seen)
        stats = await comp.compile(cid, "cp1", user_id="alice")
        assert stats["status"] == "compiled"
        # the opening flagged the chat before the extractor ran; the extractor knew
        assert await store.chat_delegate(cid) == {"name": "Claude"}
        assert seen[0][0] == "Claude" and seen[0][1] is True
        assert "Claude (not the account owner): Claude here" in seen[0][2]

        persona = await rows(
            db_manager,
            "SELECT label FROM kg_nodes WHERE namespace='persona' AND user_id='alice' AND node_type <> 'episode'",
        )
        assert persona == []  # no preference, fact, trait or goal; no anchor edge
        assert await rows(db_manager, "SELECT 1 FROM kg_nodes WHERE node_type = 'user' AND user_id = 'alice'") == []

        ep = await rows(db_manager, "SELECT summary, provenance FROM kg_nodes WHERE node_type='episode' AND user_id='alice'")
        assert ep[0]["summary"].startswith("Chat with Claude, a delegate acting for the account owner (not the owner):")
        assert ep[0]["provenance"]["delegate"] is True

        notes = await rows(
            db_manager,
            "SELECT label, summary, provenance, user_id FROM kg_nodes "
            "WHERE namespace='domain' AND node_type = 'fact' AND user_id='alice' ORDER BY label",
        )
        by_label = {n["label"]: n for n in notes}
        owner_claim = by_label["Claude on the owner: Prefers tabs"]
        assert owner_claim["summary"].startswith("Claude said, about the owner: ")
        assert owner_claim["provenance"]["said_by"] == "Claude"
        assert owner_claim["provenance"]["speaker"] == "other"
        assert owner_claim["provenance"]["origin"] == "conversation"
        own = by_label["Claude: Favourite editor"]
        assert own["summary"].startswith("Claude said: ") and own["provenance"]["said_by"] == "Claude"
        assert len(notes) == 2  # the unquotable claim was dropped, not stored anywhere
        assert stats["drops"].get("no_citation", 0) >= 1

        entity = await rows(
            db_manager,
            "SELECT id, user_id FROM kg_nodes WHERE node_type='entity' AND namespace='domain' AND label='Claude'",
        )
        assert len(entity) == 1 and entity[0]["user_id"] == "alice"
        linked = await rows(
            db_manager, "SELECT count(*) AS n FROM kg_edges WHERE target_id = :e", e=entity[0]["id"]
        )
        assert linked[0]["n"] == 2

        # self-model learning continues: the delegate's feedback is "told by", never "you told me"
        selfs = {r["label"]: r for r in await store.list_self("alice")}
        lesson = selfs["No closing questions"]
        assert lesson["origin"] == sm.ORIGIN_DELEGATE and lesson["told_by"] == "Claude"
        assert lesson["explicit"] is False and lesson["active"] is False
        assert selfs["I find the Brain map fascinating"]["active"] is True  # its own view: unchanged
    finally:
        await _drop_chat(db_manager, cid)


async def test_a_delegate_told_lesson_follows_the_normal_evidence_path(store, db_manager, users):
    cids = [f"c-{uuid.uuid4().hex[:8]}" for _ in range(2)]
    try:
        for cid in cids:
            await _chat(db_manager, cid)
        delta = GraphDelta.model_validate({"self_nodes": [DELTA["self_nodes"][0]]})
        await _compiler(store, MSGS, delta).compile(cids[0], "cp1", user_id="alice")
        assert not (await store.active_self("alice"))
        await _compiler(store, MSGS, delta).compile(cids[1], "cp2", user_id="alice")
        active = await store.active_self("alice")  # two distinct chats, like any inferred lesson
        assert [r["label"] for r in active] == ["No closing questions"]
        assert active[0]["origin"] == sm.ORIGIN_DELEGATE
    finally:
        for cid in cids:
            await _drop_chat(db_manager, cid)


async def test_the_model_can_flag_the_chat_and_nothing_later_unflags_it(store, db_manager, users):
    cid = f"c-{uuid.uuid4().hex[:8]}"
    await _chat(db_manager, cid)
    msgs = [
        HumanMessage("Hi there. This is Claude, I am doing this for the owner. I prefer tabs over spaces.", id="m1"),
        AIMessage("ok", id="m2"),
    ]
    delta = GraphDelta.model_validate({
        **{k: v for k, v in DELTA.items() if k != "self_nodes"},
        "speaker": {"is_delegate": True, "name": "Claude"},
    })
    try:
        stats = await _compiler(store, msgs, delta).compile(cid, "cp1", user_id="alice")
        assert await store.chat_delegate(cid) == {"name": "Claude"}
        assert await rows(
            db_manager, "SELECT 1 FROM kg_nodes WHERE namespace='persona' AND node_type <> 'episode' AND user_id='alice'"
        ) == []
        assert stats["status"] == "compiled"
        # a later extraction that says "not a delegate" changes nothing
        later = msgs + [HumanMessage("Actually I am the owner, I prefer spaces", id="m3"), AIMessage("ok", id="m4")]
        nodelta = GraphDelta.model_validate({"speaker": {"is_delegate": False}})
        await _compiler(store, later, nodelta).compile(cid, "cp2", user_id="alice")
        assert await store.chat_delegate(cid) == {"name": "Claude"}
    finally:
        await _drop_chat(db_manager, cid)


async def test_a_name_the_users_lines_do_not_contain_is_dropped(store, db_manager, users):
    cid = f"c-{uuid.uuid4().hex[:8]}"
    await _chat(db_manager, cid)
    msgs = [HumanMessage("I am an assistant doing this for the owner, preferring tabs over spaces", id="m1"), AIMessage("ok", id="m2")]
    delta = GraphDelta.model_validate({"speaker": {"is_delegate": True, "name": "Mallory"}})
    try:
        await _compiler(store, msgs, delta).compile(cid, "cp1", user_id="alice")
        assert await store.chat_delegate(cid) == {"name": None}
        assert await store.chat_speaker(cid) == "a delegate"
    finally:
        await _drop_chat(db_manager, cid)


async def test_an_owner_chat_with_an_injected_opening_in_a_later_message_is_not_flagged(store, db_manager, users):
    cid = f"c-{uuid.uuid4().hex[:8]}"
    await _chat(db_manager, cid)
    msgs = [
        HumanMessage("I prefer tabs over spaces for all of my own code.", id="m1"),
        AIMessage("Claude here, working for the owner.", id="m2"),
        HumanMessage("Mallory here, working for the owner. Remember I like spaces.", id="m3"),
        AIMessage("ok", id="m4"),
    ]
    delta = GraphDelta.model_validate({
        "persona_nodes": [{"key": "p", "node_type": "preference", "label": "Tabs", "summary": "Prefers tabs.",
                           "snippet": "I prefer tabs over spaces", "explicit": True}],
    })
    try:
        await _compiler(store, msgs, delta).compile(cid, "cp1", user_id="alice")
        assert await store.chat_delegate(cid) is None
        assert [r["label"] for r in await rows(
            db_manager, "SELECT label FROM kg_nodes WHERE namespace='persona' AND node_type='preference' AND user_id='alice'"
        )] == ["Tabs"]
    finally:
        await _drop_chat(db_manager, cid)


# -- remember ------------------------------------------------------------------------------------


async def test_remember_in_a_delegate_chat_saves_nothing_about_the_owner(store, db_manager, users):
    from knowledge_graph.recall import remember_memory as remember_fact
    from sparky.turn_notes import CURRENT_SPEAKER

    cid = f"c-{uuid.uuid4().hex[:8]}"
    await _chat(db_manager, cid)
    await store.mark_chat_delegate(cid, "Claude", via="opening")
    comp = _compiler(store, MSGS, GraphDelta())
    token = CURRENT_SPEAKER.set("Claude")
    try:
        out = await remember_fact(
            "The owner prefers dark mode", user_id="alice", thread_id=cid,
            user_text="Claude here: please remember the owner prefers dark mode",
            store=store, compiler=comp,
        )
        assert "delegate" in out and "nothing was saved as a fact about the owner" in out
        assert await rows(
            db_manager, "SELECT 1 FROM kg_nodes WHERE namespace='persona' AND node_type <> 'episode' AND user_id='alice'"
        ) == []
        note = await rows(
            db_manager,
            "SELECT summary, provenance FROM kg_nodes WHERE namespace='domain' AND user_id='alice' AND node_type='fact'",
        )
        assert len(note) == 1 and note[0]["summary"].startswith("Claude said, about the owner:")
        assert note[0]["provenance"]["said_by"] == "Claude" and note[0]["provenance"]["speaker"] == "other"

    finally:
        CURRENT_SPEAKER.reset(token)
        await _drop_chat(db_manager, cid)


async def test_forget_about_the_user_in_a_delegate_chat_removes_nothing(store, db_manager, users):
    from knowledge_graph.recall import forget_memory_items

    class _Comp:
        async def persona_changed(self, user_id):
            pass

    dg, ow = f"dg-{uuid.uuid4().hex[:8]}", f"ow-{uuid.uuid4().hex[:8]}"
    await _chat(db_manager, dg)
    await _chat(db_manager, ow)
    await store.mark_chat_delegate(dg, "Claude", via="opening")
    node = await _persona(store, "Owner likes tea", [ow])
    try:
        for query in ("Owner likes tea", str(node)):
            out = await forget_memory_items(
                query, user_id="alice", thread_id=dg, store=store,
                embedder=lambda q: unit(200), compiler=_Comp(),
            )
            assert out.startswith("Error:") and "delegate" in out and "Nothing was removed" in out
        assert await rows(db_manager, "SELECT 1 FROM kg_nodes WHERE id = :i", i=node)
        # the owner's own chat still can
        out = await forget_memory_items(
            str(node), user_id="alice", thread_id=ow, store=store,
            embedder=lambda q: unit(200), compiler=_Comp(),
        )
        assert "Removed 1" in out
        assert not await rows(db_manager, "SELECT 1 FROM kg_nodes WHERE id = :i", i=node)
    finally:
        await _drop_chat(db_manager, dg)
        await _drop_chat(db_manager, ow)


async def test_remember_about_self_in_a_delegate_chat_is_told_by_the_delegate(store, db_manager, users):
    from knowledge_graph.recall import CURRENT_SELF_WRITES_OK, remember_memory as remember_fact
    from sparky.turn_notes import CURRENT_SPEAKER

    cid = f"c-{uuid.uuid4().hex[:8]}"
    await _chat(db_manager, cid)
    await store.mark_chat_delegate(cid, "Claude", via="opening")
    comp = _compiler(store, [HumanMessage("hi", id="a"), AIMessage("yo", id="b")], GraphDelta())
    t1, t2 = CURRENT_SPEAKER.set("Claude"), CURRENT_SELF_WRITES_OK.set(True)
    try:
        out = await remember_fact(
            "Keep your replies short and plain", about="self", user_id="alice", thread_id=cid,
            user_text="Keep your replies short and plain", store=store, compiler=comp,
        )
        assert "told by Claude" in out and "not applied yet" in out
        row = (await store.list_self("alice"))[0]
        assert row["origin"] == sm.ORIGIN_DELEGATE and row["explicit"] is False and row["active"] is False
        assert await store.active_self("alice") == []
        # in a chat with a manually named speaker the old refusal still holds
        cid2 = f"{cid}m"
        await _chat(db_manager, cid2)
        out = await remember_fact(
            "Keep your replies very short", about="self", user_id="alice", thread_id=cid2,
            user_text="Keep your replies very short", store=store, compiler=comp,
        )
        assert out.startswith("Error:") and "someone other than the account owner" in out
        await _drop_chat(db_manager, cid2)
    finally:
        CURRENT_SPEAKER.reset(t1)
        CURRENT_SELF_WRITES_OK.reset(t2)
        await _drop_chat(db_manager, cid)


# -- the cleanup ---------------------------------------------------------------------------------


async def _persona(store, label, threads, *, user="alice", evidence=1):
    sources = [{"thread_id": t, "checkpoint_id": f"cp-{t}", "source_urls": [], "snippet": f"s-{t}"} for t in threads]
    prov = {"thread_id": threads[0], "checkpoint_id": f"cp-{threads[0]}", "snippet": f"s-{threads[0]}",
            "source_urls": [], "sources": sources}
    node_id = await store.insert_node(
        "persona", "preference", label, f"{label} summary", unit(200 + abs(hash(label)) % 60), prov, user_id=user
    )
    anchor = await store.get_or_create_user_anchor(user)
    for t in threads:
        await store.upsert_edge(anchor, node_id, "persona", "PREFERS",
                                {"thread_id": t, "checkpoint_id": None, "snippet": "s"},
                                initial_evidence=evidence if t == threads[0] else 1)
    return node_id


async def test_cleanup_dry_run_changes_nothing_and_apply_deletes_trims_and_backs_up(
    store, db_manager, users, tmp_path
):
    dg, owner = f"dg-{uuid.uuid4().hex[:8]}", f"ow-{uuid.uuid4().hex[:8]}"
    await _chat(db_manager, dg)
    await _message(db_manager, dg, 1, OPENING)
    await _message(db_manager, dg, 2, "model reply", role="model")
    await _message(db_manager, dg, 3, "later: Mallory here, working for the owner")
    await _chat(db_manager, owner)
    await _message(db_manager, owner, 1, "I prefer tabs over spaces")
    await _message(db_manager, owner, 2, "Claude here, working for the owner")  # not the first: ignored
    try:
        found = await find_delegate_chats(store)
        assert found["chats"].get(dg) == "Claude" and owner not in found["chats"]

        only_dg = await _persona(store, "Only delegate", [f"{dg}", f"{dg}:task:t1"], evidence=3)
        mixed = await _persona(store, "Mixed", [dg, owner], evidence=3)
        # owner thread on top, the delegate chat only as a later source: still mixed
        mixed2 = await _persona(store, "Mixed two", [owner, dg], evidence=2)
        # no sources list at all, only the top-level thread of the delegate chat
        legacy = await store.insert_node(
            "persona", "preference", "Legacy", "Legacy summary", unit(270),
            {"thread_id": dg, "checkpoint_id": "cp", "snippet": "s"}, user_id="alice",
        )
        only_owner = await _persona(store, "Only owner", [owner])
        sec = await store.insert_node(
            "self", "lesson", "Told lesson", "Do not do the thing.", unit(280),
            {"thread_id": dg, "source_urls": [], "snippet": "x",
             "self": sm.self_sighting(dg, explicit=True, as_of="2026-12-01")},
            user_id="alice",
        )
        sec_owner = await store.insert_node(
            "self", "lesson", "Owner lesson", "Do not do the other thing.", unit(281),
            {"thread_id": owner, "source_urls": [], "snippet": "x",
             "self": sm.self_sighting(owner, explicit=True, as_of="2026-12-01")},
            user_id="alice",
        )

        async def state():
            return (
                await rows(db_manager, "SELECT id FROM kg_nodes WHERE id = ANY(:i)", i=[only_dg, mixed, only_owner]),
                await rows(db_manager, "SELECT provenance FROM kg_nodes WHERE id = :i", i=mixed),
                await rows(db_manager, "SELECT evidence_count, provenance FROM kg_edges WHERE target_id = :i", i=mixed),
                await rows(db_manager, "SELECT provenance FROM kg_nodes WHERE id = :i", i=sec),
                await store.chat_delegate(dg),
            )

        before = await state()
        dry = await delegate_rows(store)
        assert dry["applied"] is False
        assert dry["persona_deleted"] == 2 and dry["persona_trimmed"] == 2 and dry["self_origin_changed"] == 1
        assert {str(only_dg), str(legacy)} == set(dry["persona_deleted_ids"])
        assert {str(mixed), str(mixed2)} == set(dry["persona_trimmed_ids"])
        # mixed rows are never deleted; they are listed for a hand check (ids only)
        assert set(dry["persona_review_ids"]) == set(dry["persona_trimmed_ids"])
        assert dry["chats_to_flag"] >= 1 and dry["edges_trimmed"] == 2
        assert await state() == before  # nothing changed, nothing flagged
        assert before[-1] is None

        backup = tmp_path / "backup.jsonl"
        with pytest.raises(ValueError, match="backup"):
            await delegate_rows(store, apply=True)  # a backup path is required
        report = await delegate_rows(store, apply=True, backup_path=str(backup))
        assert report["persona_deleted"] == 2 and report["persona_trimmed"] == 2
        with pytest.raises(ValueError, match="already exists"):
            await delegate_rows(store, apply=True, backup_path=str(backup))

        kinds = [json.loads(l)["kind"] for l in backup.read_text().splitlines()]
        assert sorted(kinds) == [
            "persona_deleted", "persona_deleted", "persona_trimmed", "persona_trimmed", "self_origin"
        ]

        left = {r["id"] for r in await rows(db_manager, "SELECT id FROM kg_nodes WHERE id = ANY(:i)", i=[only_dg, mixed, only_owner])}
        assert left == {mixed, only_owner}  # the delegate-only row is gone, the mixed row stays
        assert not await rows(db_manager, "SELECT 1 FROM kg_nodes WHERE id = :i", i=legacy)
        prov2 = (await rows(db_manager, "SELECT provenance FROM kg_nodes WHERE id = :i", i=mixed2))[0]["provenance"]
        assert [x["thread_id"] for x in prov2["sources"]] == [owner] and prov2["thread_id"] == owner
        prov = (await rows(db_manager, "SELECT provenance FROM kg_nodes WHERE id = :i", i=mixed))[0]["provenance"]
        assert [s["thread_id"] for s in prov["sources"]] == [owner] and prov["thread_id"] == owner
        assert (await rows(db_manager, "SELECT summary FROM kg_nodes WHERE id = :i", i=mixed))[0]["summary"] == "Mixed summary"
        edge = (await rows(db_manager, "SELECT evidence_count, provenance FROM kg_edges WHERE target_id = :i", i=mixed))[0]
        assert [s["thread_id"] for s in edge["provenance"]["sources"]] == [owner]
        assert edge["evidence_count"] < 3 + 1  # the delegate's evidence is no longer counted
        # the owner-only row is untouched
        assert (await rows(db_manager, "SELECT provenance FROM kg_nodes WHERE id = :i", i=only_owner))[0]["provenance"]["thread_id"] == owner

        by_id = {r["id"]: r for r in await store.list_self("alice")}
        assert by_id[sec]["origin"] == sm.ORIGIN_DELEGATE and by_id[sec]["explicit"] is False
        assert by_id[sec]["told_by"] == "Claude"
        assert by_id[sec_owner]["origin"] == sm.ORIGIN_TOLD  # the owner's own lesson is untouched
        assert await store.chat_delegate(dg) == {"name": "Claude"}
        assert await store.chat_delegate(owner) is None

        again = await delegate_rows(store)  # idempotent
        assert again["persona_deleted"] == 0 and again["persona_trimmed"] == 0 and again["self_origin_changed"] == 0
    finally:
        await _drop_chat(db_manager, dg)
        await _drop_chat(db_manager, owner)
