"""Alembic environment configuration for knowledge base migrations."""

import logging
import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# Import Base directly using importlib to avoid circular imports
import importlib.util

database_dir = Path(__file__).parent.parent
models_path = database_dir / "models.py"
auth_models_path = database_dir / "auth_models.py"
kg_models_path = database_dir / "kg_models.py"

# Load models first
spec = importlib.util.spec_from_file_location("db_models", models_path)
db_models = importlib.util.module_from_spec(spec)
spec.loader.exec_module(db_models)

Base = db_models.Base

# Import auth_models to register the tables with Base.metadata
# Inject Base into the module globals before loading to avoid relative import issues
spec_auth = importlib.util.spec_from_file_location("auth_models", auth_models_path)
auth_models = importlib.util.module_from_spec(spec_auth)
# Pre-populate the module with Base so relative import can work
auth_models.__dict__['Base'] = Base
# Create a mock models module for the relative import
import types
mock_models = types.ModuleType('models')
mock_models.Base = Base
auth_models.__dict__['models'] = mock_models
spec_auth.loader.exec_module(auth_models)

# Import kg_models (knowledge graph v2) the same way to register its tables
spec_kg = importlib.util.spec_from_file_location("kg_models", kg_models_path)
kg_models = importlib.util.module_from_spec(spec_kg)
kg_models.__dict__['Base'] = Base
kg_models.__dict__['models'] = mock_models
spec_kg.loader.exec_module(kg_models)

# Register the OAuth / MCP audit tables the same way.
oauth_models_path = database_dir / "oauth_models.py"
spec_oauth = importlib.util.spec_from_file_location("oauth_models", oauth_models_path)
oauth_models = importlib.util.module_from_spec(spec_oauth)
oauth_models.__dict__['Base'] = Base
oauth_models.__dict__['models'] = mock_models
spec_oauth.loader.exec_module(oauth_models)

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    # Keep application loggers alive: the default disables every existing logger,
    # which silences the app (and the migrations' own log lines) after a migrate.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# add your model's MetaData object here
# for 'autogenerate' support
target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def _normalize_db_url(db_url: str) -> str:
    """Use psycopg v3 driver (project dependency) instead of default psycopg2."""
    if db_url.startswith("postgresql://") and not db_url.startswith(
        "postgresql+psycopg://"
    ):
        return db_url.replace("postgresql://", "postgresql+psycopg://", 1)
    if db_url.startswith("postgresql+asyncpg://"):
        return db_url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
    if db_url.startswith("postgresql+psycopg2://"):
        return db_url.replace("postgresql+psycopg2://", "postgresql+psycopg://", 1)
    return db_url


def get_url():
    """Get database URL from environment or config."""
    # Try to get from environment first (highest priority)
    db_url = os.getenv("SPARKY_DB_URL")
    if db_url:
        db_url = _normalize_db_url(db_url)
        # Mask password in log
        safe_url = db_url.split("@")[-1] if "@" in db_url else db_url[:30]
        logging.info(
            f"Using database URL from SPARKY_DB_URL environment variable: ...@{safe_url}"
        )
        return db_url

    # Fall back to config file
    config_url = config.get_main_option("sqlalchemy.url")
    if config_url and config_url.strip():
        config_url = _normalize_db_url(config_url)
        logging.info(f"Using database URL from alembic.ini: {config_url[:30]}...")
        return config_url

    # Final fallback: SQLite for local development
    default_path = Path(__file__).parent.parent.parent.parent / "knowledge_graph.db"
    default_url = f"sqlite:///{default_path}"
    logging.warning(
        f"No database URL found in SPARKY_DB_URL environment variable or alembic.ini config. "
        f"Falling back to SQLite: {default_url}"
    )
    logging.warning(
        "To use PostgreSQL, set SPARKY_DB_URL environment variable before running migrations."
    )
    return default_url


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.
    """
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.
    """
    configuration = config.get_section(config.config_ini_section)
    configuration["sqlalchemy.url"] = get_url()

    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
