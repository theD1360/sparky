"""ChatService.get_or_create_chat must not hand one user's chat to another."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from services.chat_service import ChatService


class FakeRepo:
    def __init__(self, chat=None, edge_targets=()):
        self.chat = chat
        self.created = []
        self.edge_targets = list(edge_targets)
        outer = self

        class _Result:
            def all(self_inner):
                return [(t,) for t in outer.edge_targets]

        class _Session:
            async def execute(self_inner, stmt):
                return _Result()

        @asynccontextmanager
        async def get_session():
            yield _Session()

        self.db_manager = SimpleNamespace(get_session=get_session)

    async def get_chat(self, chat_id):
        return self.chat

    async def create_chat(self, chat_id, chat_name, user_id):
        self.created.append((chat_id, user_id))
        return SimpleNamespace(id=f"chat:{chat_id}", properties={"user_id": user_id})


def chat(props):
    return SimpleNamespace(id="chat:c1", properties=props)


async def test_other_users_chat_raises_permission_error():
    svc = ChatService(FakeRepo(chat({"user_id": "alice"})))
    with pytest.raises(PermissionError):
        await svc.get_or_create_chat("c1", "n", "bob")


async def test_owner_gets_existing_chat_back():
    node = chat({"user_id": "alice"})
    repo = FakeRepo(node)
    assert await ChatService(repo).get_or_create_chat("c1", "n", "alice") is node
    assert repo.created == []


async def test_new_chat_is_created():
    repo = FakeRepo(None)
    node = await ChatService(repo).get_or_create_chat("c1", "n", "bob")
    assert repo.created == [("c1", "bob")] and node is not None


async def test_legacy_chat_without_owner_is_still_accessible():
    node = chat({})
    assert (
        await ChatService(FakeRepo(node)).get_or_create_chat("c1", "n", "bob") is node
    )
    node = chat(None)
    assert (
        await ChatService(FakeRepo(node)).get_or_create_chat("c1", "n", "bob") is node
    )


async def test_belongs_to_edge_is_used_when_property_missing():
    node = chat({})
    other = ChatService(FakeRepo(node, edge_targets=["user:alice"]))
    with pytest.raises(PermissionError):
        await other.get_or_create_chat("c1", "n", "bob")
    mine = ChatService(FakeRepo(node, edge_targets=["user:alice", "user:bob"]))
    assert await mine.get_or_create_chat("c1", "n", "bob") is node


async def test_worker_synthetic_user_keeps_working():
    # Scheduled-task chats are created and reused under the synthetic "agent" user.
    node = chat({"user_id": "agent"})
    assert (
        await ChatService(FakeRepo(node)).get_or_create_chat("c1", "n", "agent") is node
    )
    # A task inside a real user's chat runs as that chat's owner (executor reads
    # properties["user_id"]), so it passes the check too.
    owned = chat({"user_id": "alice"})
    assert (
        await ChatService(FakeRepo(owned)).get_or_create_chat("c1", "n", "alice")
        is owned
    )


async def test_ownership_lookup_errors_are_still_swallowed_to_none():
    repo = FakeRepo(chat({}))

    def boom():
        raise RuntimeError("db down")

    repo.db_manager = SimpleNamespace(get_session=boom)
    assert await ChatService(repo).get_or_create_chat("c1", "n", "bob") is None


async def test_user_owns_chat_helper():
    svc = ChatService(FakeRepo(chat({"user_id": "alice"})))
    assert await svc.user_owns_chat("c1", "alice") is True
    assert await svc.user_owns_chat("c1", "bob") is False
    assert await ChatService(FakeRepo(None)).user_owns_chat("c1", "bob") is None
    assert await ChatService(FakeRepo(chat({}))).user_owns_chat("c1", "bob") is True
