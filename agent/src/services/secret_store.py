"""Resolve the JWT signing secret without ever using a public default.

``JWT_SECRET_KEY`` is used as is when it is set to a real value. When it is
unset, too short, or still one of the placeholder strings that shipped in the
public repository, a random secret is generated once and stored in the
database (table ``app_secrets``). Every process and every restart reads the
same row, and concurrent first starters converge on one value through an
atomic insert-if-absent.

The database is the store because the server and its workers already share it.
The table is created here if missing (``CREATE TABLE IF NOT EXISTS``) because
the secret is needed at import time, which can be before migrations ran;
migration 016 creates the same table.
"""

import logging
import os
import secrets
import time
from pathlib import Path
from typing import Optional

from sqlalchemy import create_engine, text

logger = logging.getLogger(__name__)

MIN_SECRET_LENGTH = 32
JWT_SECRET_NAME = "jwt_secret_key"

# Placeholders that were (or are) public: treated as "not set".
PUBLIC_DEFAULT_SECRETS = frozenset(
    {
        "your-secret-key-change-in-production",  # auth_service.py default
        "change-this-secret-key-in-production",  # docker-compose.yml default
    }
)

_cached: Optional[str] = None


def _sync_db_url() -> str:
    url = os.getenv("SPARKY_DB_URL")
    if url:
        for old in ("postgresql+asyncpg://", "postgresql+psycopg2://", "postgresql://"):
            if url.startswith(old):
                return "postgresql+psycopg://" + url[len(old) :]
        return url.replace("sqlite+aiosqlite://", "sqlite://", 1)
    path = Path(os.getenv("DATABASE_PATH") or "knowledge_graph.db")
    return f"sqlite:///{path}"


def _usable(value: Optional[str]) -> bool:
    value = (value or "").strip()
    return len(value) >= MIN_SECRET_LENGTH and value not in PUBLIC_DEFAULT_SECRETS


def _load_or_create(name: str) -> str:
    engine = create_engine(_sync_db_url())
    try:
        with engine.begin() as conn:
            if conn.dialect.name == "postgresql":
                # Concurrent CREATE TABLE IF NOT EXISTS can still collide in
                # pg_type; serialise first starters.
                conn.execute(text("SELECT pg_advisory_xact_lock(7420613)"))
            conn.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS app_secrets ("
                    "name TEXT PRIMARY KEY, value TEXT NOT NULL, "
                    "created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO app_secrets (name, value) VALUES (:n, :v) "
                    "ON CONFLICT (name) DO NOTHING"
                ),
                {"n": name, "v": secrets.token_urlsafe(48)},
            )
            return conn.execute(
                text("SELECT value FROM app_secrets WHERE name = :n"), {"n": name}
            ).scalar_one()
    finally:
        engine.dispose()


def get_jwt_secret() -> str:
    """Return the JWT signing secret (env value, else the stored generated one)."""
    global _cached
    if _cached is not None:
        return _cached
    configured = os.getenv("JWT_SECRET_KEY")
    if _usable(configured):
        _cached = configured.strip()
        return _cached
    last: Optional[Exception] = None
    for attempt in range(5):
        try:
            _cached = _load_or_create(JWT_SECRET_NAME)
            break
        except Exception as exc:  # DB may still be starting
            last = exc
            time.sleep(min(2**attempt, 5) * 0.5)
    if _cached is None:
        raise RuntimeError(
            "JWT_SECRET_KEY is unset (or a known public placeholder / shorter than "
            f"{MIN_SECRET_LENGTH} characters) and no generated secret could be "
            f"stored in the database ({type(last).__name__}). Set JWT_SECRET_KEY to "
            "a long random value."
        ) from last
    logger.warning(
        "JWT_SECRET_KEY is unset, a known placeholder or shorter than %d characters; "
        "using a generated secret stored in the database (app_secrets). Set "
        "JWT_SECRET_KEY explicitly to control it.",
        MIN_SECRET_LENGTH,
    )
    return _cached


def reset_cache() -> None:
    """Forget the cached secret (tests, and simulating a new process)."""
    global _cached
    _cached = None
