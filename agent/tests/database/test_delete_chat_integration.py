"""Deleting a chat removes the chat node and its messages (real Postgres)."""

import os
from urllib.parse import urlparse

import pytest

TEST_DB_URL = os.getenv("SPARKY_TEST_DB_URL", "")
_db_name = urlparse(TEST_DB_URL).path.lstrip("/") if TEST_DB_URL else ""

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not TEST_DB_URL or "test" not in _db_name or _db_name == "sparky_db",
        reason="needs SPARKY_TEST_DB_URL naming a database that contains 'test'",
    ),
]


IDS = ["chat:del-a", "chat:del-b", "message:del-1", "message:del-2", "message:del-3",
       "message:del-orphan", "message:del-att", "file:del-f", "file:del-shared",
       "file:del-msg", "file:del-other", "user:del-u", "task:del-t"]


@pytest.fixture
async def repository():
    from database.database import DatabaseManager
    from database.repository import KnowledgeRepository

    manager = DatabaseManager(db_url=TEST_DB_URL)
    await manager.connect()
    repo = KnowledgeRepository(manager)
    yield repo
    for node_id in IDS + [f"message:del-bulk-{i}" for i in range(1, 6)]:
        await repo.delete_node(node_id)
    await manager.close()


async def _seed(repo):
    await repo.add_node("user:del-u", "User", "u", embed=False)
    await repo.add_node("chat:del-a", "Chat", "a", properties={"user_id": "del-u"}, embed=False)
    await repo.add_node("chat:del-b", "Chat", "b", properties={"user_id": "del-u"}, embed=False)
    for i in (1, 2):
        await repo.add_node(f"message:del-{i}", "ChatMessage", f"m{i}", content="x",
                            properties={"chat_id": "del-a"}, embed=False)
        await repo.add_edge("chat:del-a", f"message:del-{i}", "CONTAINS")
    # message of chat a that has no CONTAINS edge, only properties.chat_id
    await repo.add_node("message:del-orphan", "ChatMessage", "orphan", content="x",
                        properties={"chat_id": "del-a"}, embed=False)
    await repo.add_node("message:del-3", "ChatMessage", "m3", content="x",
                        properties={"chat_id": "del-b"}, embed=False)
    await repo.add_edge("chat:del-b", "message:del-3", "CONTAINS")
    # file only chat a references (directly) -> removed, path returned
    await repo.add_node("file:del-f", "File", "f", properties={"storage_path": "uploads/del-f.txt"},
                        embed=False)
    await repo.add_edge("chat:del-a", "file:del-f", "CONTAINS")
    await repo.add_edge("chat:del-a", "file:del-f", "HAS_FILE")
    await repo.add_edge("user:del-u", "file:del-f", "UPLOADED")
    # file attached to one of chat a's messages only -> removed
    await repo.add_node("file:del-msg", "File", "fm",
                        properties={"storage_path": "uploads/del-msg.txt"}, embed=False)
    await repo.add_edge("message:del-1", "file:del-msg", "HAS_ATTACHMENT")
    # file chat a and chat b both reference -> survives
    await repo.add_node("file:del-shared", "File", "fs",
                        properties={"storage_path": "uploads/del-shared.txt"}, embed=False)
    await repo.add_edge("chat:del-a", "file:del-shared", "CONTAINS")
    await repo.add_edge("chat:del-b", "file:del-shared", "HAS_FILE")
    # file chat a's message shares with a message of chat b -> survives
    await repo.add_node("file:del-other", "File", "fo",
                        properties={"storage_path": "uploads/del-other.txt"}, embed=False)
    await repo.add_edge("message:del-2", "file:del-other", "HAS_ATTACHMENT")
    await repo.add_edge("message:del-3", "file:del-other", "HAS_ATTACHMENT")
    await repo.add_node("task:del-t", "Task", "t", embed=False)
    await repo.add_edge("chat:del-a", "user:del-u", "BELONGS_TO")
    await repo.add_edge("chat:del-a", "task:del-t", "CONTAINS")


async def test_delete_chat_removes_chat_messages_and_exclusive_files(repository):
    await _seed(repository)

    paths = await repository.delete_chat("del-a")

    assert paths == ["uploads/del-f.txt", "uploads/del-msg.txt"]
    for node_id in ("chat:del-a", "message:del-1", "message:del-2", "message:del-orphan",
                    "file:del-f", "file:del-msg"):
        assert await repository.get_node(node_id) is None, node_id
    # Another chat, its message, the user, a task and files another chat references stay.
    for node_id in ("chat:del-b", "message:del-3", "user:del-u", "task:del-t",
                    "file:del-shared", "file:del-other"):
        assert await repository.get_node(node_id) is not None, node_id


async def test_delete_chat_returns_empty_list_when_no_files(repository):
    await repository.add_node("chat:del-a", "Chat", "a", embed=False)
    assert await repository.delete_chat("del-a") == []


async def test_delete_chat_handles_more_than_1000_messages(repository):
    from database.models import Node
    from sqlalchemy import func, select

    await repository.add_node("chat:del-a", "Chat", "a", embed=False)
    await repository.add_node("chat:del-b", "Chat", "b", embed=False)
    async with repository.db_manager.get_session() as session:
        session.add_all(
            Node(id=f"message:del-bulk-a{i}", node_type="ChatMessage", label="m",
                 properties={"chat_id": "del-a"})
            for i in range(2300)
        )
        session.add(Node(id="message:del-bulk-1", node_type="ChatMessage", label="keep",
                         properties={"chat_id": "del-b"}))
        await session.commit()
    try:
        assert await repository.delete_chat("del-a") == []
        async with repository.db_manager.get_session() as session:
            left = (await session.execute(
                select(func.count()).select_from(Node).filter(
                    Node.id.like("message:del-bulk-a%"))
            )).scalar_one()
        assert left == 0
        assert await repository.get_node("message:del-bulk-1") is not None
    finally:
        async with repository.db_manager.get_session() as session:
            from sqlalchemy import delete
            await session.execute(delete(Node).where(Node.id.like("message:del-bulk-a%")))
            await session.commit()


async def test_delete_missing_chat_returns_none(repository):
    assert await repository.delete_chat("does-not-exist") is None
