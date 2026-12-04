"""Scope validation in KGStore (no database needed: checks run before any SQL)."""

from __future__ import annotations

import pytest

from knowledge_graph.store import KGStore

VEC = [1.0, 0.0]


@pytest.fixture
def store():
    return KGStore(db_manager=None)


@pytest.mark.parametrize("user_id", [None, ""])
async def test_persona_without_user_is_rejected(store, user_id):
    with pytest.raises(ValueError):
        await store.find_similar("persona", VEC, user_id=user_id)
    with pytest.raises(ValueError):
        await store.upsert_node("persona", "goal", "G", "s", VEC, {}, user_id=user_id)
    with pytest.raises(ValueError):
        await store.insert_node("persona", "goal", "G", "s", VEC, {}, user_id=user_id)


async def test_domain_with_user_is_rejected(store):
    with pytest.raises(ValueError):
        await store.find_similar("domain", VEC, user_id="alice")
    with pytest.raises(ValueError):
        await store.upsert_node("domain", "concept", "A", "s", VEC, {}, user_id="a")
    with pytest.raises(ValueError):
        await store.insert_node("domain", "concept", "A", "s", VEC, {}, user_id="a")


async def test_unknown_namespace_and_lock_scope_validation(store):
    with pytest.raises(ValueError):
        await store.find_similar("other", VEC)
    with pytest.raises(ValueError):
        await store.lock_scope("persona", None, session=object())
    with pytest.raises(ValueError):
        await store.lock_scope("domain", "alice", session=object())
