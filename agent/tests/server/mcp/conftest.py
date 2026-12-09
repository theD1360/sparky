"""Fixtures for the MCP OAuth server tests (real Postgres via SPARKY_TEST_DB_URL).

The tests build a small FastAPI app with the same OAuth/MCP routes as the chat server
and talk to it in-process with httpx's ASGI transport, so no network port is needed.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pytest
import pytest_asyncio

TEST_DB_URL = os.getenv("SPARKY_TEST_DB_URL")
from mcp_helpers import BASE

pytestmark = pytest.mark.integration


@pytest.fixture(scope="session")
def migrated_db_url():
    if not TEST_DB_URL:
        pytest.skip("SPARKY_TEST_DB_URL not set")
    db_name = urlparse(TEST_DB_URL).path.lstrip("/").split("/")[0]
    if db_name == "sparky_db" or "test" not in db_name.lower():
        pytest.fail(f"refusing to run against non-test database {db_name!r}")

    from alembic import command
    from alembic.config import Config

    db_dir = Path(__file__).resolve().parents[3] / "src" / "database"
    cfg = Config(str(db_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(db_dir / "migrations"))
    previous = os.environ.get("SPARKY_DB_URL")
    os.environ["SPARKY_DB_URL"] = TEST_DB_URL
    try:
        command.upgrade(cfg, "head")
    finally:
        if previous is None:
            os.environ.pop("SPARKY_DB_URL", None)
        else:
            os.environ["SPARKY_DB_URL"] = previous
    return TEST_DB_URL


@pytest_asyncio.fixture
async def db(migrated_db_url, monkeypatch):
    """Point the global database manager at the test database; start with empty OAuth tables."""
    from sqlalchemy import text

    from database import database as database_module
    from database.database import DatabaseManager

    manager = DatabaseManager(db_url=migrated_db_url)
    await manager.connect()
    monkeypatch.setattr(database_module, "_db_manager", manager)
    async with manager.get_session() as s:
        await s.execute(
            text(
                "TRUNCATE oauth_clients, oauth_pending, oauth_codes, oauth_tokens, mcp_audit, mcp_client_trust"
            )
        )
    try:
        yield manager
    finally:
        await manager.close()


@pytest.fixture(autouse=True)
def mcp_env(monkeypatch):
    monkeypatch.setenv("SPARKY_PUBLIC_URL", BASE)
    monkeypatch.setenv("SPARKY_UI_URL", "http://localhost:3000")
    monkeypatch.setenv("SPARKY_MCP_ENABLED", "true")
    monkeypatch.delenv("SPARKY_MCP_ADMIN_TOOLS", raising=False)


@pytest_asyncio.fixture
async def make_user(db):
    """Create a user (+ roles, + the user's graph node); removed again at teardown."""
    from database.auth_models import User, UserRole
    from database.repository import KnowledgeRepository
    from servers.chat.mcp import store

    created: list[str] = []

    async def _make(username: str | None = None, roles=("user",)):
        user_id = str(uuid.uuid4())
        username = username or f"u{user_id[:8]}"
        async with store.session() as s:
            s.add(
                User(
                    id=user_id,
                    username=username,
                    email=f"{username}@example.test",
                    password_hash="x",
                    is_active=True,
                )
            )
            await s.flush()
            for role in roles:
                s.add(UserRole(user_id=user_id, role=role))
        await KnowledgeRepository(db).add_node(
            node_id=f"user:{user_id}", node_type="User", label=username, embed=False
        )
        created.append(user_id)
        return user_id

    yield _make

    from sqlalchemy import text

    async with db.get_session() as s:
        for user_id in created:
            await s.execute(text("DELETE FROM users WHERE id = :i"), {"i": user_id})
    # Chats the tools created for these users (and their messages): other suites count nodes.
    chat_nodes: list[str] = []
    async with db.get_session() as s:
        for user_id in created:
            rows = await s.execute(
                text(
                    "SELECT id FROM nodes WHERE node_type = 'Chat' "
                    "AND properties->>'user_id' = :u"
                ),
                {"u": user_id},
            )
            chat_nodes.extend(r[0] for r in rows)
        if chat_nodes:
            rows = await s.execute(
                text(
                    "SELECT target_id FROM edges WHERE source_id = ANY(:c) "
                    "AND edge_type = 'CONTAINS'"
                ),
                {"c": chat_nodes},
            )
            chat_nodes.extend(r[0] for r in rows)
    await _delete_nodes(db, [f"user:{u}" for u in created] + chat_nodes)


async def _delete_nodes(db, node_ids):
    """Remove graph nodes (and their edges) the tests created; other suites count nodes."""
    from sqlalchemy import text

    if not node_ids:
        return
    async with db.get_session() as s:
        await s.execute(
            text("DELETE FROM edges WHERE source_id = ANY(:ids) OR target_id = ANY(:ids)"),
            {"ids": list(node_ids)},
        )
        await s.execute(text("DELETE FROM nodes WHERE id = ANY(:ids)"), {"ids": list(node_ids)})


@pytest_asyncio.fixture
async def make_chat(db):
    """Create a chat (with messages) for a user; everything is removed at teardown."""
    from database.repository import KnowledgeRepository

    repo = KnowledgeRepository(db)
    nodes: list[str] = []

    async def _make(user_id, name, messages=()):
        chat_id = f"c-{uuid.uuid4().hex[:10]}"
        await repo.create_chat(chat_id=chat_id, chat_name=name, user_id=user_id)
        nodes.append(f"chat:{chat_id}")
        for i, (role, text, kind) in enumerate(messages):
            node_id = f"message:{uuid.uuid4()}"
            await repo.add_node(
                node_id=node_id,
                node_type="ChatMessage",
                label=f"m{i}",
                content=text,
                properties={"role": role, "message_type": kind},
                embed=False,
            )
            await repo.add_edge(
                source_id=f"chat:{chat_id}", target_id=node_id, edge_type="CONTAINS"
            )
            nodes.append(node_id)
        return chat_id

    yield _make
    # Messages a (fake) bot added to these chats during the test go too.
    from sqlalchemy import text as sql_text

    chats = [n for n in nodes if n.startswith("chat:")]
    extra: list[str] = []
    if chats:
        async with db.get_session() as s:
            rows = await s.execute(
                sql_text(
                    "SELECT target_id FROM edges WHERE source_id = ANY(:c) "
                    "AND edge_type = 'CONTAINS'"
                ),
                {"c": chats},
            )
            extra = [r[0] for r in rows]
    await _delete_nodes(db, nodes + extra)


async def _serve(db):
    """A FastAPI app with the OAuth + MCP routes, its MCP runtime running, and a client."""
    from fastapi import FastAPI

    from servers.chat.mcp.app import McpRuntime
    from servers.chat.mcp.ratelimit import RateLimiter
    from servers.chat.routes import oauth_apps_router

    app = FastAPI()
    runtime = McpRuntime(limiter=RateLimiter(10, 3600, "test", use_redis=False))
    app.state.mcp_runtime = runtime
    app.router.routes.extend(runtime.routes())
    app.include_router(oauth_apps_router)
    # The session manager's task group must be entered and exited by the same task, and
    # pytest-asyncio runs fixture setup and teardown in different ones: own it in a task.
    started, stop = asyncio.Event(), asyncio.Event()

    async def _run():
        async with runtime.running():
            started.set()
            await stop.wait()

    runner = asyncio.create_task(_run())
    await started.wait()
    try:
        transport = httpx.ASGITransport(app=app, client=("203.0.113.9", 4000))
        async with httpx.AsyncClient(transport=transport, base_url=BASE) as client:
            client.app = app
            client.runtime = runtime
            yield client
    finally:
        stop.set()
        await runner


@pytest_asyncio.fixture
async def mcp_app(db):
    async for client in _serve(db):
        yield client


@pytest_asyncio.fixture
async def mcp_app_admin(db, monkeypatch):
    """Same, started with SPARKY_MCP_ADMIN_TOOLS=true (read at startup)."""
    monkeypatch.setenv("SPARKY_MCP_ADMIN_TOOLS", "true")
    async for client in _serve(db):
        yield client
