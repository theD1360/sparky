"""Persona statements about somebody other than the account owner.

A statement about a third party ("Christopher Walken says he prefers tea", "my
sister likes jazz") must never become a fact about the owner: no anchor edge, never
explicit about the owner, never in the owner's active persona or prompt block, and
never merged into an owner node. Schema/unit tests first, then real Postgres.
"""

from __future__ import annotations

import json
import os
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import fakeredis
import httpx
import pytest
import pytest_asyncio
from conftest import DIM, emb, unit
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import text

from knowledge_graph import brain
from knowledge_graph.compiler import GraphCompiler
from knowledge_graph.recall import (
    CURRENT_USER_ID,
    CURRENT_USER_TEXT,
    build_memory_tools,
    search_memory,
)
from knowledge_graph.schema import (
    GraphDelta,
    NodeCandidate,
    normalize_subject,
    subject_is_owner,
)
from knowledge_graph.store import persona_min_evidence

# --------------------------------------------------------------------------- unit


def test_normalize_subject_strips_case_punctuation_and_possessive():
    assert normalize_subject("  “Christopher Walken’s” ") == "christopher walken"
    assert normalize_subject("User's") == "user"
    assert normalize_subject("ＭＥ.") == "me"
    assert normalize_subject(None) == ""


@pytest.mark.parametrize("name", ["", "  ", "user", "The User", "me", "I", "Myself", "me!"])
def test_generic_self_references_are_the_owner(name):
    assert subject_is_owner(name)


@pytest.mark.parametrize(
    "name", ["my sister", "Christopher Walken", "Alice Smyth", "they", "assistant"]
)
def test_any_other_name_is_not_the_owner(name):
    assert not subject_is_owner(name, ["alice", "Alice Smith", "Ally"])


def test_owner_username_display_name_and_alias_count_but_similar_names_do_not():
    owner = ["alice", "Alice Smith", "Ally"]
    for name in ("alice", "ALICE", "Alice Smith", "Alice Smith's", "ally"):
        assert subject_is_owner(name, owner), name
    for name in ("alicia", "Alice Smyth", "Alice", "Al"):
        assert (name == "Alice") or not subject_is_owner(name, owner), name
    assert not subject_is_owner("Alice", ["alice smith"])


def test_node_candidate_defaults_and_malformed_values():
    n = NodeCandidate(key="a", node_type="fact", label="x")
    assert (n.speaker, n.subject_name) == ("user", "")
    assert NodeCandidate(speaker="OTHER ").speaker == "other"
    for bad in ("robot", "", 7, ["user"], {"a": 1}, True):
        assert NodeCandidate(speaker=bad).speaker == "unclear", bad
    assert NodeCandidate(speaker=None).speaker == "user"
    assert NodeCandidate(subject_name=None).subject_name == ""
    assert NodeCandidate(subject_name=["a", "b"]).subject_name == "a b"
    assert len(NodeCandidate(subject_name="x" * 500).subject_name) <= 80


def test_clean_nodes_keeps_speaker_and_subject_name():
    delta = GraphDelta.model_validate(
        {
            "persona_nodes": [
                {
                    "key": "a",
                    "node_type": "preference",
                    "label": "Tea",
                    "subject_name": "  <b>Christopher Walken</b> ",
                    "speaker": "other",
                },
                {"key": "b", "node_type": "preference", "label": "Coffee", "speaker": "??"},
            ]
        }
    ).normalized()
    a, b = delta.persona_nodes
    assert (a.subject_name, a.speaker) == ("Christopher Walken", "other")
    assert (b.subject_name, b.speaker) == ("", "unclear")


def test_in_delta_dedup_includes_the_subject():
    delta = GraphDelta.model_validate(
        {
            "persona_nodes": [
                {"key": "a", "node_type": "preference", "label": "Likes jazz"},
                {"key": "b", "node_type": "preference", "label": "likes jazz",
                 "subject_name": "my sister"},
                {"key": "c", "node_type": "preference", "label": "Likes Jazz",
                 "subject_name": "My Sister's"},
                {"key": "d", "node_type": "preference", "label": "Likes jazz",
                 "subject_name": "me"},
            ]
        }
    ).normalized()
    assert [n.key for n in delta.persona_nodes] == ["a", "b"]


def test_extraction_prompt_asks_for_subject_and_speaker():
    from knowledge_graph.compiler import EXTRACTOR_SYSTEM_PROMPT as P

    assert "subject_name" in P and "speaker" in P and "ABOUT" in P


# ------------------------------------------------------------------ integration

ALICE = "alice"
VEC = {
    "Likes jazz": unit(10),
    "Sister likes jazz": emb(0.97, other=11),  # >0.88 to "Likes jazz" in the owner's graph
    "Prefers tea": unit(12),
    "Prefers tea (Walken)": unit(12),
    "Prefers tea (Smith)": unit(12),
    "Prefers coffee": unit(14),
    "Dog's name": unit(15),
    "msg": unit(12),
}


def embedder(texts):
    return [VEC[t.split("\n")[0]] for t in texts]


@pytest_asyncio.fixture
async def users(db_manager):
    async with db_manager.get_session() as s:
        await s.execute(text("TRUNCATE users CASCADE"))
        await s.execute(
            text(
                "INSERT INTO users (id, username, email, password_hash, is_active, "
                "is_verified, created_at, updated_at, extradata) VALUES "
                "(:id, 'alice', 'alice@x.test', 'x', true, true, now(), now(), "
                "CAST(:extra AS json))"
            ),
            {"id": ALICE, "extra": json.dumps({"display_name": "Alice Smith",
                                                 "aliases": ["Ally"]})},
        )
    yield
    async with db_manager.get_session() as s:
        await s.execute(text("TRUNCATE users CASCADE"))


def compiler(store, delta, messages, *, redis=None):
    async def extractor(text_, mode):
        return delta

    async def loader(thread_id, checkpoint_id):
        return messages

    return GraphCompiler(
        store,
        redis_client=redis or fakeredis.FakeRedis(),
        state_loader=loader,
        extractor=extractor,
        embedder=embedder,
        embedding_dim=DIM,
    )


def node(key="n", label="Prefers tea", *, subject="", speaker="user", explicit=True,
         snippet="walken says he prefers tea", node_type="preference", summary="s"):
    return {
        "key": key, "node_type": node_type, "label": label, "summary": summary,
        "explicit": explicit, "snippet": snippet, "subject_name": subject,
        "speaker": speaker,
    }


def make_delta(*nodes, edges=()):
    return GraphDelta.model_validate(
        {"persona_nodes": list(nodes), "persona_edges": list(edges)}
    ).normalized()


MSG = [HumanMessage("Christopher Walken says he prefers tea"), AIMessage("ok")]


async def all_persona(db_manager):
    async with db_manager.get_session() as s:
        return (
            await s.execute(
                text(
                    "SELECT id, node_type, label, summary, provenance FROM kg_nodes "
                    "WHERE namespace = 'persona' AND node_type <> 'user' "
                    "AND node_type <> 'episode' ORDER BY label"
                )
            )
        ).mappings().all()


async def edge_count(db_manager):
    async with db_manager.get_session() as s:
        # ABOUT edges (note -> entity) are not anchor edges: the owner's evidence
        # gate only counts the edges that start at the user anchor.
        return (await s.execute(
            text("SELECT count(*) FROM kg_edges WHERE relation <> 'ABOUT'")
        )).scalar_one()


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set")
class TestWithDatabase:
    async def test_owner_statement_stays_explicit(self, store, users, db_manager):
        msg = [HumanMessage("my dog is Biscuit"), AIMessage("nice")]
        d = make_delta(node("d", "Dog's name", snippet="my dog is Biscuit",
                            node_type="fact"))
        await compiler(store, d, msg).compile("c1", "k1", user_id=ALICE)
        (item,) = await store.active_persona(ALICE)
        assert item["label"] == "Dog's name"
        assert item["evidence_count"] == persona_min_evidence()
        (row,) = await all_persona(db_manager)
        assert "subject" not in row["provenance"]

    async def test_third_party_statement_is_never_an_owner_fact(
        self, store, users, db_manager
    ):
        d = make_delta(node(subject="Christopher Walken"))
        res = await compiler(store, d, MSG).compile("c1", "k1", user_id=ALICE)
        assert res["explicit_downgraded"] == 1
        (row,) = await all_persona(db_manager)
        assert row["provenance"]["subject"] == {
            "name": "Christopher Walken", "key": "christopher walken"}
        assert row["provenance"]["speaker"] == "user"
        assert row["node_type"] == "fact"  # coerced: never a preference of the owner
        assert await edge_count(db_manager) == 0  # no anchor edge
        assert await store.active_persona(ALICE) == []
        assert await store.persona_search(ALICE, unit(12), min_similarity=0.0) == []
        # reachable through the tools, labelled with its subject
        text_ = await search_memory(
            "tea", user_id=ALICE, store=store, embedder=lambda q: VEC["msg"]
        )
        assert "About Christopher Walken (said by the user)" in text_
        assert "About the user" not in text_
        node_text = await _node_tool(store, row["id"])
        assert node_text.startswith("About Christopher Walken (said by the user)")
        assert "NOT a fact about the user" in node_text

    async def test_third_party_note_is_not_in_the_prompt_block(
        self, store, users
    ):
        from sparky.context_assembler import ContextAssembler

        d = make_delta(node(subject="Christopher Walken"))
        await compiler(store, d, MSG).compile("c1", "k1", user_id=ALICE)
        block = await ContextAssembler(
            store=store, redis_client=fakeredis.FakeRedis(),
            embedder=lambda t: VEC["msg"],
        ).assemble(ALICE, "what does Walken drink?")
        assert "tea" not in block.lower() and "walken" not in block.lower()

    async def test_repeated_inferred_sightings_never_promote_it(
        self, store, users, db_manager
    ):
        d = make_delta(node(subject="Christopher Walken", explicit=False))
        comp = compiler(store, d, MSG)
        for n in range(1, persona_min_evidence() + 3):
            await comp.compile(f"chat-{n}", f"k{n}", user_id=ALICE)
        (row,) = await all_persona(db_manager)
        assert len(row["provenance"]["sources"]) >= persona_min_evidence()
        assert await edge_count(db_manager) == 0
        assert await store.active_persona(ALICE) == []

    async def test_sisters_note_does_not_merge_into_or_overwrite_owner_node(
        self, store, users, db_manager
    ):
        own = make_delta(node("o", "Likes jazz", snippet="i like jazz",
                              summary="The user likes jazz."))
        await compiler(store, own, [HumanMessage("i like jazz"), AIMessage("ok")]
                       ).compile("c1", "k1", user_id=ALICE)
        sis = make_delta(node("s", "Sister likes jazz", subject="my sister",
                              snippet="my sister likes jazz",
                              summary="The user's sister likes jazz."))
        await compiler(store, sis, [HumanMessage("my sister likes jazz"), AIMessage("ok")]
                       ).compile("c2", "k2", user_id=ALICE)
        rows = await all_persona(db_manager)
        assert [r["label"] for r in rows] == ["Likes jazz", "Sister likes jazz"]
        owner = next(r for r in rows if r["label"] == "Likes jazz")
        assert owner["summary"] == "The user likes jazz."
        assert "subject" not in owner["provenance"]
        assert [i["label"] for i in await store.active_persona(ALICE)] == ["Likes jazz"]

    async def test_owner_alias_and_username_count_as_owner_similar_name_does_not(
        self, store, users, db_manager
    ):
        for i, (subject, owner) in enumerate(
            [("alice", True), ("Alice Smith", True), ("Ally", True), ("Alicia", False),
             ("Alice Smyth", False)]
        ):
            label = f"Prefers tea {i}"
            VEC[label] = unit(30 + i)
            d = make_delta(node("n", label, subject=subject,
                                snippet="walken says he prefers tea"))
            await compiler(store, d, MSG).compile(f"c{i}", f"k{i}", user_id=ALICE)
            row = next(r for r in await all_persona(db_manager) if r["label"] == label)
            assert ("subject" not in row["provenance"]) is owner, subject
            shown = {x["label"] for x in await store.active_persona(ALICE)}
            assert (label in shown) is owner, subject

    async def test_unclear_speaker_with_empty_subject_is_inferred_never_explicit(
        self, store, users, db_manager
    ):
        d = make_delta(node(speaker="unclear"))
        res = await compiler(store, d, MSG).compile("c1", "k1", user_id=ALICE)
        assert res["explicit_downgraded"] == 1
        assert await store.active_persona(ALICE) == []  # one sighting: below the gate
        assert await edge_count(db_manager) == 1  # anchored as an inferred owner item

    async def test_model_saying_speaker_user_with_other_subject_is_not_owner(
        self, store, users, db_manager
    ):
        d = make_delta(node(subject="Tobias", speaker="user"))
        await compiler(store, d, MSG).compile("c1", "k1", user_id=ALICE)
        assert await edge_count(db_manager) == 0
        assert await store.active_persona(ALICE) == []

    async def test_extractor_supplied_anchor_edge_to_third_party_is_dropped(
        self, store, users, db_manager
    ):
        d = make_delta(
            node("t", subject="Tobias"),
            node("o", "Prefers coffee", snippet="christopher walken says"),
            edges=[
                {"source_key": "user", "target_key": "t", "relation": "PREFERS"},
                {"source_key": "o", "target_key": "t", "relation": "PREFERS"},
            ],
        )
        await compiler(store, d, MSG).compile("c1", "k1", user_id=ALICE)
        async with db_manager.get_session() as s:
            targets = [
                r[0] for r in (await s.execute(text(
                    "SELECT n.label FROM kg_edges e JOIN kg_nodes n ON n.id = e.target_id"
                ))).all()
            ]
        assert targets == ["Prefers coffee"]

    async def test_missing_and_malformed_fields_fail_closed(
        self, store, users, db_manager
    ):
        raw = {"key": "x", "node_type": "preference", "label": "Prefers tea",
               "explicit": True, "snippet": "walken says he prefers tea",
               "speaker": 42, "subject_name": None}
        d = GraphDelta.model_validate({"persona_nodes": [raw]}).normalized()
        await compiler(store, d, MSG).compile("c1", "k1", user_id=ALICE)
        assert await store.active_persona(ALICE) == []  # speaker unclear -> inferred

    async def test_two_third_parties_with_similar_notes_do_not_merge(
        self, store, users, db_manager
    ):
        for i, (who, label) in enumerate(
            [("Walken", "Prefers tea (Walken)"), ("Smith", "Prefers tea (Smith)")]
        ):
            d = make_delta(node("n", label, subject=who))
            await compiler(store, d, MSG).compile(f"c{i}", f"k{i}", user_id=ALICE)
        rows = await all_persona(db_manager)
        assert {r["provenance"]["subject"]["key"] for r in rows} == {"walken", "smith"}
        # same subject + similar text does merge
        d = make_delta(node("n", "Prefers tea", subject="WALKEN's"))
        await compiler(store, d, MSG).compile("c9", "k9", user_id=ALICE)
        assert len(await all_persona(db_manager)) == 2

    async def test_store_merge_guard_applies_to_direct_callers(self, store, db_manager):
        prov = {"thread_id": "t", "checkpoint_id": None, "source_urls": [], "snippet": ""}
        a, _ = await store.upsert_node("persona", "fact", "A", "s", unit(1), prov,
                                       user_id=ALICE)
        b, created = await store.upsert_node(
            "persona", "fact", "B", "s", unit(1),
            {**prov, "subject": {"name": "Bo", "key": "bo"}}, user_id=ALICE,
        )
        c, created_c = await store.upsert_node("persona", "fact", "C", "s", unit(1),
                                               prov, user_id=ALICE)
        assert created and a != b and not created_c and c == a

    async def test_old_nodes_without_subject_behave_as_before(
        self, store, users, db_manager
    ):
        prov = {"thread_id": "t", "checkpoint_id": None, "source_urls": [], "snippet": ""}
        old = await store.insert_node("persona", "preference", "Prefers coffee", "old",
                                      VEC["Prefers coffee"], prov, user_id=ALICE)
        anchor = await store.get_or_create_user_anchor(ALICE)
        await store.upsert_edge(anchor, old, "persona", "PREFERS", {},
                                initial_evidence=persona_min_evidence())
        assert [i["label"] for i in await store.active_persona(ALICE)] == ["Prefers coffee"]
        d = make_delta(node("n", "Prefers coffee", snippet="christopher walken says",
                            summary="new"))
        await compiler(store, d, MSG).compile("c1", "k1", user_id=ALICE)
        rows = await all_persona(db_manager)
        assert len(rows) == 1 and rows[0]["id"] == old  # merged into the old node

    # ----- remember ---------------------------------------------------------

    async def test_remember_with_and_without_subject_name(self, store, users, db_manager):
        comp = compiler(store, make_delta(), [])
        VEC["The user's sister likes jazz"] = unit(40)
        VEC["The user likes jazz"] = unit(41)
        tools = {t.name: t for t in build_memory_tools(store=store, embedder=lambda q: unit(40),
                                                      compiler=comp)}
        tok = CURRENT_USER_ID.set(ALICE)
        tok2 = CURRENT_USER_TEXT.set("my sister likes jazz and I like jazz too")
        try:
            out = await tools["remember"].coroutine(
                fact="The user's sister likes jazz.", subject_name="my sister")
            assert "private note about my sister" in out
            assert await edge_count(db_manager) == 0
            assert await store.active_persona(ALICE) == []
            out = await tools["remember"].coroutine(fact="The user likes jazz.")
            assert out.startswith("Remembered:") and "private note" not in out
        finally:
            CURRENT_USER_ID.reset(tok)
            CURRENT_USER_TEXT.reset(tok2)
        assert [i["label"] for i in await store.active_persona(ALICE)] == ["The user likes jazz"]
        sister = [r for r in await all_persona(db_manager) if "sister" in r["label"]]
        assert sister[0]["provenance"]["subject"]["key"] == "my sister"

    async def test_remember_grounding_guard_still_applies_to_third_party(
        self, store, users, db_manager
    ):
        comp = compiler(store, make_delta(), [])
        tools = {t.name: t for t in build_memory_tools(store=store, embedder=lambda q: unit(40),
                                                      compiler=comp)}
        tok = CURRENT_USER_ID.set(ALICE)
        tok2 = CURRENT_USER_TEXT.set("nothing relevant here")
        try:
            out = await tools["remember"].coroutine(
                fact="Walken drinks absinthe nightly.", subject_name="Walken")
        finally:
            CURRENT_USER_ID.reset(tok)
            CURRENT_USER_TEXT.reset(tok2)
        assert out.startswith("Error:") and await all_persona(db_manager) == []

    # ----- delete paths -----------------------------------------------------

    async def test_forget_memory_removes_unanchored_third_party_notes(
        self, store, users, db_manager
    ):
        d = make_delta(node(subject="Christopher Walken"))
        await compiler(store, d, MSG).compile("c1", "k1", user_id=ALICE)
        comp = compiler(store, make_delta(), [])
        tools = {t.name: t for t in build_memory_tools(store=store, embedder=lambda q: VEC["msg"],
                                                      compiler=comp)}
        tok = CURRENT_USER_ID.set(ALICE)
        try:
            out = await tools["forget_memory"].coroutine(query_or_id="Prefers tea")
        finally:
            CURRENT_USER_ID.reset(tok)
        assert "Removed 1 item" in out and await all_persona(db_manager) == []

    async def test_purge_chat_removes_third_party_notes_of_that_chat_only(
        self, store, users, db_manager, migrated_db_url, monkeypatch
    ):
        import commands.bus_config as bc
        import database.database as dbmod
        from knowledge_graph import retention

        monkeypatch.setenv("SPARKY_DB_URL", migrated_db_url)
        monkeypatch.setattr(bc, "get_redis_client", lambda: fakeredis.FakeRedis())
        monkeypatch.setattr(dbmod, "get_database_manager", lambda: db_manager)
        monkeypatch.setattr(retention, "_postgres_configured", lambda: True)
        from sparky import checkpointing

        monkeypatch.setattr(checkpointing, "ensure_checkpointer_ready",
                            AsyncMock(side_effect=RuntimeError("no checkpointer in this test")))
        await compiler(store, make_delta(node("a", "Prefers tea (Walken)",
                                              subject="Walken")), MSG
                       ).compile("chat-1", "k1", user_id=ALICE)
        await compiler(store, make_delta(node("b", "Prefers tea (Smith)", subject="Smith")),
                       MSG).compile("chat-2", "k2", user_id=ALICE)
        res = await retention.purge_chat("chat-1")
        assert res["third_party_notes_deleted"] == 1
        left = await all_persona(db_manager)
        assert [r["label"] for r in left] == ["Prefers tea (Smith)"]

    async def test_user_deletion_removes_third_party_notes(self, store, users, db_manager):
        await compiler(store, make_delta(node(subject="Walken")), MSG
                       ).compile("c1", "k1", user_id=ALICE)
        await store.delete_persona(ALICE)
        assert await all_persona(db_manager) == []

    async def test_other_speaker_with_empty_subject_is_unknown_third_party(
        self, store, users, db_manager
    ):
        d = make_delta(node(speaker="other"))
        res = await compiler(store, d, MSG).compile("c1", "k1", user_id=ALICE)
        assert res["explicit_downgraded"] == 1
        (row,) = await all_persona(db_manager)
        assert row["provenance"]["subject"] == {
            "name": "Unknown speaker", "key": "unknown speaker"}
        assert row["provenance"]["speaker"] == "other"
        assert row["node_type"] == "fact"
        assert await edge_count(db_manager) == 0
        assert await store.active_persona(ALICE) == []

    def test_owner_test_is_shared_for_speaker_other_and_unclear(self):
        from knowledge_graph.schema import subject_provenance

        assert not subject_is_owner("", (), "other")
        assert subject_is_owner("", (), "unclear")
        assert subject_is_owner("", (), "user")
        assert subject_provenance("", (), "other")["key"] == "unknown speaker"
        assert subject_provenance("", (), "unclear") is None

    # ----- third-party deletion rules ----------------------------------------

    @pytest.fixture
    def purge_env(self, db_manager, migrated_db_url, monkeypatch):
        import commands.bus_config as bc
        import database.database as dbmod
        from knowledge_graph import retention
        from sparky import checkpointing

        monkeypatch.setenv("SPARKY_DB_URL", migrated_db_url)
        monkeypatch.setattr(bc, "get_redis_client", lambda: fakeredis.FakeRedis())
        monkeypatch.setattr(dbmod, "get_database_manager", lambda: db_manager)
        monkeypatch.setattr(retention, "_postgres_configured", lambda: True)
        monkeypatch.setattr(checkpointing, "ensure_checkpointer_ready",
                            AsyncMock(side_effect=RuntimeError("no checkpointer")))
        return retention

    async def test_remembered_third_party_note_survives_chat_purge(
        self, store, users, db_manager, purge_env
    ):
        comp = compiler(store, make_delta(), [])
        await comp.remember_fact(ALICE, "Prefers tea", thread_id="chat-1",
                                 subject_name="Walken")
        res = await purge_env.purge_chat("chat-1")
        assert res["third_party_notes_deleted"] == 0
        (row,) = await all_persona(db_manager)
        assert row["provenance"]["subject"]["key"] == "walken"
        assert row["node_type"] == "fact"

    async def test_third_party_note_cited_by_two_chats_needs_both_purged(
        self, store, users, db_manager, purge_env
    ):
        d = make_delta(node(subject="Walken"))
        await compiler(store, d, MSG).compile("chat-1", "k1", user_id=ALICE)
        await compiler(store, d, MSG).compile("chat-2", "k2", user_id=ALICE)
        (row,) = await all_persona(db_manager)
        assert len(row["provenance"]["sources"]) == 2
        assert (await purge_env.purge_chat("chat-1"))["third_party_notes_deleted"] == 0
        assert len(await all_persona(db_manager)) == 1
        assert (await purge_env.purge_chat("chat-2"))["third_party_notes_deleted"] == 1
        assert await all_persona(db_manager) == []

    async def test_other_users_third_party_notes_are_isolated(
        self, store, users, db_manager, purge_env
    ):
        async with db_manager.get_session() as s:
            await s.execute(text(
                "INSERT INTO users (id, username, email, password_hash, is_active, "
                "is_verified, created_at, updated_at) VALUES ('bob', 'bob', 'b@x.test', "
                "'x', true, true, now(), now())"))
        await compiler(store, make_delta(node("a", "Prefers tea", subject="Walken")), MSG
                       ).compile("chat-a", "k1", user_id=ALICE)
        await compiler(store, make_delta(node("b", "Prefers tea", subject="Walken")), MSG
                       ).compile("chat-b", "k2", user_id="bob")
        rows = await all_persona(db_manager)
        assert len(rows) == 2
        await purge_env.purge_chat("chat-a")
        (left,) = await all_persona(db_manager)
        assert "chat-b" in json.dumps(left["provenance"])
        assert await store.third_party_search(ALICE, unit(12)) == []
        assert len(await store.third_party_search("bob", unit(12))) == 1
        text_ = await search_memory(
            "tea", user_id=ALICE, store=store, embedder=lambda q: VEC["msg"]
        )
        assert "Walken" not in text_
        mine = await brain.build_graph(store, ALICE, False, list(brain.NAMESPACES), 100)
        assert str(left["id"]) not in {n["id"] for n in mine["nodes"]}
        theirs = await brain.build_graph(store, "bob", False, list(brain.NAMESPACES), 100)
        assert str(left["id"]) in {n["id"] for n in theirs["nodes"]}

    async def test_forget_memory_labels_third_party_notes(self, store, users):
        await compiler(store, make_delta(node(subject="Christopher Walken")), MSG
                       ).compile("c1", "k1", user_id=ALICE)
        comp = compiler(store, make_delta(), [])
        tools = {t.name: t for t in build_memory_tools(store=store, embedder=lambda q: VEC["msg"],
                                                      compiler=comp)}
        tok = CURRENT_USER_ID.set(ALICE)
        try:
            out = await tools["forget_memory"].coroutine(query_or_id="Prefers tea")
        finally:
            CURRENT_USER_ID.reset(tok)
        assert "About Christopher Walken (said by the user)" in out

    # ----- brain map --------------------------------------------------------

    async def test_brain_graph_shows_third_party_notes_to_owner_only_and_delete_works(
        self, store, users, db_manager, monkeypatch
    ):
        from middleware.auth_middleware import get_current_user, get_db
        from servers.chat.chat_server import app

        async with db_manager.get_session() as s:
            await s.execute(text(
                "INSERT INTO users (id, username, email, password_hash, is_active, "
                "is_verified, created_at, updated_at) VALUES ('bob', 'bob', 'b@x.test', "
                "'x', true, true, now(), now())"))
        await compiler(store, make_delta(node(subject="Christopher Walken")), MSG
                       ).compile("c1", "k1", user_id=ALICE)
        (row,) = await all_persona(db_manager)
        nid = str(row["id"])

        mine = await brain.build_graph(store, ALICE, False, list(brain.NAMESPACES), 100)
        (shown,) = [n for n in mine["nodes"] if n["id"] == nid]
        assert shown["label"].startswith("Christopher Walken") and shown["namespace"] == "persona"
        assert "not you" in shown["summary"]
        # no anchor edge: the only edge is note -> the person entity (ABOUT)
        edges = [l for l in mine["links"] if nid in (l["source"], l["target"])
                 and l["kind"] == "edge"]
        assert [l["relation"] for l in edges] == ["ABOUT"]
        ent = next(n for n in mine["nodes"] if n["id"] == edges[0]["target"])
        assert ent["type"] == "entity" and ent["kind"] == "person"
        assert ent["label"] == "Christopher Walken"
        theirs = await brain.build_graph(store, "bob", False, list(brain.NAMESPACES), 100)
        assert nid not in {n["id"] for n in theirs["nodes"]}
        assert await brain.get_node_detail(store, "bob", False, nid) is None
        detail = await brain.get_node_detail(store, ALICE, False, nid)
        assert detail["can_forget"] is True and "Christopher Walken" in detail["node"]["label"]

        who = {"id": ALICE}

        async def _db():
            yield object()

        async def _admin(user, db):
            return False

        monkeypatch.setattr("servers.chat.routes.brain._store", lambda: store)
        monkeypatch.setattr("servers.chat.routes.brain._is_admin", _admin)
        monkeypatch.setattr("servers.chat.routes.brain.emit_resource_event", AsyncMock())
        monkeypatch.setattr(brain, "_redis", lambda: fakeredis.FakeRedis())
        import commands.bus_config as bc

        monkeypatch.setattr(bc, "get_redis_client", lambda: fakeredis.FakeRedis())
        app.dependency_overrides[get_db] = _db
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
            id=who["id"], is_active=True)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://t"
            ) as client:
                who["id"] = "bob"
                assert (await client.delete(f"/api/brain/node/{nid}")).status_code == 404
                who["id"] = ALICE
                assert (await client.delete(f"/api/brain/node/{nid}")).status_code == 204
        finally:
            app.dependency_overrides.clear()
        assert await all_persona(db_manager) == []


async def _node_tool(store, node_id):
    tools = {t.name: t for t in build_memory_tools(store=store, embedder=lambda q: unit(0))}
    tok = CURRENT_USER_ID.set(ALICE)
    try:
        return await tools["get_knowledge_node"].coroutine(node_id=str(node_id))
    finally:
        CURRENT_USER_ID.reset(tok)
