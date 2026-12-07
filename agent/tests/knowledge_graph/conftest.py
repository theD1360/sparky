"""Fixtures for knowledge-graph integration tests (real Postgres + pgvector)."""

from __future__ import annotations

import math
import os
from pathlib import Path
from urllib.parse import urlparse

import pytest
import pytest_asyncio

DIM = 768
TEST_DB_URL = os.getenv("SPARKY_TEST_DB_URL")


def unit(index: int) -> list[float]:
    vec = [0.0] * DIM
    vec[index] = 1.0
    return vec


def emb(cosine: float, other: int = 1) -> list[float]:
    """Vector with the given cosine similarity to ``unit(0)`` (``e1``)."""
    vec = [0.0] * DIM
    vec[0] = cosine
    vec[other] = math.sqrt(max(0.0, 1.0 - cosine * cosine))
    return vec


@pytest.fixture(scope="session")
def migrated_db_url():
    """Run the Alembic migrations once per session against SPARKY_TEST_DB_URL."""
    if not TEST_DB_URL:
        pytest.skip("SPARKY_TEST_DB_URL not set")
    db_name = urlparse(TEST_DB_URL).path.lstrip("/").split("/")[0]
    if db_name == "sparky_db":
        pytest.fail("refusing to run integration tests against sparky_db")
    if "test" not in db_name.lower():
        pytest.fail(
            f"refusing to run integration tests: database {db_name!r} does not "
            "look like a test database (name must contain 'test')"
        )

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
async def db_manager(migrated_db_url):
    from sqlalchemy import text

    from database.database import DatabaseManager

    manager = DatabaseManager(db_url=migrated_db_url)
    await manager.connect()
    async with manager.get_session() as session:
        await session.execute(text("TRUNCATE kg_edges, kg_nodes, document_collections CASCADE"))
    try:
        yield manager
    finally:
        await manager.close()


@pytest.fixture
def store(db_manager):
    import fakeredis

    from knowledge_graph.store import KGStore

    # A fake Redis for the read-time taint fallback (no real Redis in tests).
    return KGStore(db_manager, redis_client=fakeredis.FakeRedis())


@pytest.fixture(autouse=True)
def _compiler_cost_guards_off(monkeypatch):
    """Tests use tiny messages: switch off the minimum-content guard (the cap per
    hour is high enough already); tests of the guards set their own values."""
    monkeypatch.setenv("SPARKY_COMPILE_MIN_USER_CHARS", "0")
