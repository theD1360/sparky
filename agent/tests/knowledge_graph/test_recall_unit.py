"""search_knowledge / get_knowledge_node: user scoping, text output, failures."""

from __future__ import annotations

import uuid

import pytest

from knowledge_graph import recall
from knowledge_graph.recall import CURRENT_USER_ID, build_memory_tools


class FakeStore:
    def __init__(self):
        self.calls = []
        self.persona = [
            {
                "id": uuid.uuid4(),
                "node_type": "fact",
                "label": "Dog's name",
                "summary": "The user's dog is named Biscuit.",
                "similarity": 0.71,
            }
        ]
        self.episodes = [
            {
                "id": uuid.uuid4(),
                "label": "Pets chat",
                "summary": "Talked about Biscuit.",
                "provenance": {"thread_id": "t1", "last_at": "2026-12-03T10:00:00+00:00"},
                "similarity": 0.66,
            }
        ]
        self.domain = [
            {
                "id": uuid.uuid4(),
                "node_type": "concept",
                "label": "pgvector",
                "summary": "Postgres vector extension.",
                "similarity": 0.8,
                "provenance": {"source_urls": ["https://x.example"]},
                "neighbors": [{"relation": "RELATES_TO", "label": "HNSW"}],
            }
        ]
        self.nodes = {}

    async def persona_search(self, user_id, embedding, **kw):
        self.calls.append(("persona", user_id, kw))
        return self.persona

    async def search_episodes(self, user_id, embedding=None, **kw):
        self.calls.append(("episodes", user_id, embedding is None, kw))
        return self.episodes

    async def domain_context(self, embedding, **kw):
        self.calls.append(("domain", kw))
        return self.domain

    async def get_node(self, node_id):
        return self.nodes.get(node_id)


def tools(store, embedder=lambda t: [0.1, 0.2]):
    by_name = {t.name: t for t in build_memory_tools(store=store, embedder=embedder)}
    return by_name["search_knowledge"], by_name["get_knowledge_node"]


@pytest.fixture(autouse=True)
def _user():
    token = CURRENT_USER_ID.set("alice")
    yield
    CURRENT_USER_ID.reset(token)


async def test_search_returns_persona_episodes_and_domain_text():
    store = FakeStore()
    search, _ = tools(store)
    out = await search.ainvoke({"query": "my dog"})
    assert "About the user" in out and "[fact] Dog's name:" in out and "Biscuit" in out
    assert "Past conversations:" in out and "[2026-12-03] Pets chat" in out
    assert "Shared knowledge:" in out and "pgvector" in out and "https://x.example" in out
    assert "related: RELATES_TO HNSW" in out
    persona_call = next(c for c in store.calls if c[0] == "persona")
    assert persona_call[1] == "alice" and persona_call[2]["min_similarity"] == 0.62


async def test_without_a_user_only_the_domain_is_searched():
    CURRENT_USER_ID.set(None)
    store = FakeStore()
    search, _ = tools(store)
    out = await search.ainvoke({"query": "my dog"})
    assert "Shared knowledge:" in out
    assert "About the user" not in out and "Past conversations" not in out
    assert [c[0] for c in store.calls] == ["domain"]


async def test_recent_lists_latest_episodes_without_embedding():
    store = FakeStore()
    search, _ = tools(store, embedder=lambda t: pytest.fail("must not embed"))
    out = await search.ainvoke({"query": "", "recent": True})
    assert "Past conversations:" in out
    assert store.calls == [("episodes", "alice", True, {"k": 5})]


async def test_empty_query_without_recent_is_an_error_text():
    search, _ = tools(FakeStore())
    assert (await search.ainvoke({"query": "  "})).startswith("Error:")


async def test_no_matches_says_so():
    store = FakeStore()
    store.persona = store.episodes = store.domain = []
    search, _ = tools(store)
    assert (await search.ainvoke({"query": "zzz"})).startswith("Nothing relevant found for 'zzz'")


async def test_embedding_failure_is_reported_not_raised():
    search, _ = tools(FakeStore(), embedder=lambda t: [0.0, 0.0])
    assert "could not embed" in await search.ainvoke({"query": "x"})


async def test_store_failure_is_reported_not_raised():
    class Boom(FakeStore):
        async def domain_context(self, *a, **k):
            raise RuntimeError("db down")

    search, _ = tools(Boom())
    out = await search.ainvoke({"query": "x"})
    assert out.startswith("Error: memory search failed") and "db down" in out


async def test_top_k_is_clamped():
    store = FakeStore()
    search, _ = tools(store)
    await search.ainvoke({"query": "x", "top_k": 500})
    assert store.calls[0][-1]["k"] == recall.MAX_TOP_K


async def test_get_node_scopes_persona_to_its_owner():
    store = FakeStore()
    mine, theirs, shared = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    base = {"label": "L", "summary": "S", "provenance": {}, "updated_at": None}
    store.nodes = {
        mine: {**base, "namespace": "persona", "node_type": "fact", "user_id": "alice"},
        theirs: {**base, "namespace": "persona", "node_type": "fact", "user_id": "bob"},
        shared: {**base, "namespace": "domain", "node_type": "concept", "user_id": None},
    }
    _, get_node = tools(store)
    assert "persona/fact" in await get_node.ainvoke({"node_id": str(mine)})
    assert "not found" in await get_node.ainvoke({"node_id": str(theirs)})
    assert "domain/concept" in await get_node.ainvoke({"node_id": str(shared)})
    assert "invalid node id" in await get_node.ainvoke({"node_id": "nope"})
    CURRENT_USER_ID.set(None)
    assert "not found" in await get_node.ainvoke({"node_id": str(mine)})


def test_knowledge_tool_name_matching_covers_mcp_prefix():
    assert recall.is_knowledge_tool_name("search_knowledge")
    assert recall.is_knowledge_tool_name("knowledge_get_knowledge_node")
    assert not recall.is_knowledge_tool_name("search_web")


# -- search_knowledge: floor, blank summaries, repeats, one clean line per note -----------


async def test_no_node_is_listed_twice_across_sections_and_blank_ones_are_dropped():
    store = FakeStore()
    dup = {"id": "n-1", "node_type": "fact", "label": "Same note", "summary": "One claim.",
           "similarity": 0.9, "provenance": {}}
    store.persona = [{**dup, "user_id": "alice"}]
    store.domain = [dup, {**dup, "id": "n-2", "label": "Empty", "summary": "  "},
                    {**dup, "id": "n-3", "label": "Twice", "summary": "Fine."},
                    {**dup, "id": "n-3", "label": "Twice", "summary": "Fine."}]
    store.episodes = []
    search, _ = tools(store)
    out = await search.ainvoke({"query": "x"})
    assert out.count("id n-1") == 1 and out.count("id n-3") == 1 and "Empty" not in out


async def test_one_line_per_note_with_type_label_summary_and_strength():
    store = FakeStore()
    store.persona = [{"id": "p1", "node_type": "preference", "label": "Tabs", "summary": "Likes tabs.\nThe user likes tabs.",
                      "similarity": 0.8, "provenance": {}}]
    store.domain, store.episodes = [], []
    search, _ = tools(store)
    out = await search.ainvoke({"query": "x"})
    assert "- [preference] Tabs: The user likes tabs. (strong) [id p1]" in out.splitlines()


async def test_floor_is_the_context_threshold_and_can_be_overridden(monkeypatch):
    store = FakeStore()
    search, _ = tools(store)
    await search.ainvoke({"query": "x"})
    assert all(c[-1].get("min_similarity") == 0.62 for c in store.calls if c[0] in ("persona", "domain"))
    monkeypatch.setenv("SPARKY_CONTEXT_MIN_SIMILARITY", "0.7")
    store.calls.clear()
    await search.ainvoke({"query": "x"})
    assert store.calls[0][-1]["min_similarity"] == 0.7


# -- line formatting: clean cuts, the full id last --------------------------------------


def test_clip_cuts_at_a_sentence_or_word_boundary_never_mid_word():
    text = "First sentence is here. Second sentence goes on and on without any end in sight"
    assert recall._clip(text, 200) == text
    assert recall._clip(text, 40) == "First sentence is here. …"
    cut = recall._clip("alpha beta gamma delta epsilon zeta", 22)
    assert cut == "alpha beta gamma…" and len(cut) <= 22
    assert recall._clip("x" * 50, 10) == "x" * 9 + "…"  # no boundary at all


async def test_long_summary_is_cut_cleanly_and_the_full_id_stays_last_and_intact():
    node_id = uuid.uuid4()
    long = ("The worker restarts because the queue name changed. " * 30).strip()
    store = FakeStore()
    store.persona, store.episodes = [], []
    store.domain = [{"id": node_id, "node_type": "concept", "label": "Queues", "summary": long,
                     "similarity": 0.9, "provenance": {"source_urls": ["https://x.example"]},
                     "neighbors": [{"relation": "RELATES_TO", "label": "HNSW"}]}]
    search, _ = tools(store)
    line = next(l for l in (await search.ainvoke({"query": "x"})).splitlines() if "[concept]" in l)
    assert line.endswith(f"[id {node_id}]")
    assert " …" in line and "changed. …" in line
    assert "sources: https://x.example" in line and line.index("sources:") < line.index("[id ")
