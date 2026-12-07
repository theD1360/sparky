import os

# Tests never touch the generated-secret store: use a fixed test-only signing key.
os.environ.setdefault("JWT_SECRET_KEY", "test-only-jwt-secret-key-not-for-production-use-0123456789")

import pytest
from src.database.database import get_database_manager
from src.database.models import Base

@pytest.fixture(scope="session")
def db_manager():
    """Creates a new database manager for a test session."""
    db_url = "sqlite:///:memory:"
    db_manager = get_database_manager(db_url=db_url)
    db_manager.connect()
    Base.metadata.create_all(db_manager.engine)
    yield db_manager
    db_manager.close()

print("conftest loaded")


@pytest.fixture(autouse=True)
def published_resource_events(monkeypatch):
    """Never publish resource events to a real Redis from tests.

    Yields the list of ``ResourceEvent`` objects that would have been published (recorded synchronously at emit time), so a test
    can assert on exactly what a code path emitted.
    """
    try:
        from events import resource_events
    except ImportError:  # pragma: no cover - src not importable in this collection
        yield []
        return
    published = []
    monkeypatch.setattr(resource_events, "_dispatch", published.append)
    # Real-path tests mutate the circuit breaker; never let that leak between tests.
    for name, value in (("_circuit_open_until", 0.0), ("_dropped", 0), ("_backlog", 0)):
        monkeypatch.setattr(resource_events, name, value)
    yield published


@pytest.fixture(autouse=True)
def _restore_global_database_manager():
    """``database.database.get_database_manager()`` caches one process-wide manager from
    whatever ``SPARKY_DB_URL`` is set when it is FIRST called. A test that monkeypatches
    that variable to a dead URL and drives code that calls it (e.g. the orchestrator's
    ``_get_self_store``) would leave that manager behind for every later test (purge_chat
    tests in ``tests/knowledge_graph`` then fail with "port 1 refused"). Put back whatever
    was cached before each test."""
    import sys

    mod = sys.modules.get("database.database")
    before = getattr(mod, "_db_manager", None) if mod else None
    yield
    mod = sys.modules.get("database.database")
    if mod is not None and getattr(mod, "_db_manager", None) is not before:
        mod._db_manager = before
