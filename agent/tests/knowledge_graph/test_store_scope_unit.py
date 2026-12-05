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


async def test_private_domain_scope_needs_an_explicit_opt_in_and_a_user(store):
    # the opt-in is required for a user on the domain namespace...
    with pytest.raises(ValueError):
        await store.find_similar("domain", VEC, user_id="alice")
    # ...and a private scope without a user is meaningless
    with pytest.raises(ValueError):
        await store.find_similar("domain", VEC, private=True)
    with pytest.raises(ValueError):
        await store.upsert_node("domain", "concept", "A", "s", VEC, {}, private=True)
    with pytest.raises(ValueError):
        await store.lock_scope("domain", None, private=True, session=object())
    # self is per user: it always needs one
    with pytest.raises(ValueError):
        await store.find_similar("self", VEC)
    with pytest.raises(ValueError):
        await store.upsert_node("self", "lesson", "L", "s", VEC, {})
    with pytest.raises(ValueError):
        await store.insert_node("self", "lesson", "L", "s", VEC, {}, user_id="")
    with pytest.raises(ValueError):
        await store.lock_scope("self", None, session=object())
