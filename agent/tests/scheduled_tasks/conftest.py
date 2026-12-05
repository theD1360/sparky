"""Fixtures for the scheduled-task tests (real Postgres via SPARKY_TEST_DB_URL)."""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest
import pytest_asyncio

TEST_DB_URL = os.getenv("SPARKY_TEST_DB_URL")


@pytest.fixture(scope="session")
def migrated_db_url():
    if not TEST_DB_URL:
        pytest.skip("SPARKY_TEST_DB_URL not set")
    db_name = urlparse(TEST_DB_URL).path.lstrip("/").split("/")[0]
    if db_name == "sparky_db" or "test" not in db_name.lower():
        pytest.fail(f"refusing to run against non-test database {db_name!r}")

    from alembic import command
    from alembic.config import Config

    db_dir = Path(__file__).resolve().parents[2] / "src" / "database"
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
    """The global database manager pointed at the test database, scheduled tables empty."""
    from sqlalchemy import text

    from database import database as database_module
    from database.database import DatabaseManager

    manager = DatabaseManager(db_url=migrated_db_url)
    await manager.connect()
    monkeypatch.setattr(database_module, "_db_manager", manager)
    async with manager.get_session() as s:
        await s.execute(text("TRUNCATE scheduled_task_runs, scheduled_tasks CASCADE"))
    try:
        yield manager
    finally:
        async with manager.get_session() as s:
            await s.execute(text("TRUNCATE scheduled_task_runs, scheduled_tasks CASCADE"))
        await manager.close()


@pytest_asyncio.fixture
async def make_user(db):
    """Create a user (``users`` row + graph node); removed again at teardown."""
    from database.auth_models import User
    from database.repository import KnowledgeRepository

    created: list[str] = []

    async def _make(active: bool = True) -> str:
        user_id = str(uuid.uuid4())
        username = f"sch{user_id[:8]}"
        async with db.get_session() as s:
            s.add(
                User(
                    id=user_id,
                    username=username,
                    email=f"{username}@example.test",
                    password_hash="x",
                    is_active=active,
                )
            )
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
            await s.execute(
                text("DELETE FROM nodes WHERE id = :n OR (node_type = 'Chat' AND properties->>'user_id' = :i)"),
                {"n": f"user:{user_id}", "i": user_id},
            )


@pytest.fixture
def dispatched(monkeypatch):
    """Record the run ids the service would send to the worker (no Redis in tests)."""
    sent: list[str] = []

    async def fake_dispatch(run_id: str) -> bool:
        sent.append(run_id)
        return True

    monkeypatch.setattr("commands.enqueue.dispatch_scheduled_run", fake_dispatch)
    return sent


@pytest.fixture
def svc():
    from services.scheduled_task_service import PostgresScheduledTaskService

    return PostgresScheduledTaskService()
