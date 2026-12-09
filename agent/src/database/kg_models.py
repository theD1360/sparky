"""SQLAlchemy models for the three-namespace knowledge graph (kg_nodes, kg_edges)."""

# Import Base - handle both package import and migrations/env.py importlib loading.
# When loaded via importlib (migrations), Base is injected into module __dict__ by env.py.
import os
import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped, mapped_column

# env.py loads this file via module_from_spec without registering it in
# sys.modules, so look at our own globals() for the injected Base first.
if "Base" in globals():
    pass  # injected by migrations/env.py
else:
    try:
        from .models import Base
    except (ImportError, ValueError, SystemError):
        from pathlib import Path
        import importlib.util

        _models_path = Path(__file__).parent / "models.py"
        _spec = importlib.util.spec_from_file_location("models", _models_path)
        _models_module = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_models_module)
        Base = _models_module.Base

try:
    from pgvector.sqlalchemy import Vector

    PGVECTOR_AVAILABLE = True
except ImportError:
    PGVECTOR_AVAILABLE = False

KG_NAMESPACES = ("domain", "persona", "self")

EMBEDDING_DIM = int(os.getenv("SPARKY_EMBEDDING_DIM") or 768)

_JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _namespace_enum() -> sa.Enum:
    return sa.Enum(*KG_NAMESPACES, name="kg_namespace")


class KGNode(Base):
    """A knowledge graph node in the 'domain', 'persona' or 'self' namespace."""

    __tablename__ = "kg_nodes"

    id = sa.Column(sa.Uuid, primary_key=True, default=uuid.uuid4)
    namespace = sa.Column(_namespace_enum(), nullable=False)
    node_type = sa.Column(sa.String(64), nullable=False)
    label = sa.Column(sa.Text, nullable=False)
    summary = sa.Column(sa.Text, nullable=True)
    provenance = sa.Column(
        _JSON, nullable=False, default=dict, server_default=sa.text("'{}'")
    )
    user_id = sa.Column(sa.String(255), nullable=True)
    # Migration 031: set only on a TEAM NOTE (domain, user_id = 'team:<team_id>').
    team_id = sa.Column(sa.String, nullable=True)
    created_at = sa.Column(
        sa.DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=sa.func.now(),
    )
    updated_at = sa.Column(
        sa.DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=sa.func.now(),
    )

    if PGVECTOR_AVAILABLE:
        embedding = sa.Column(Vector(EMBEDDING_DIM), nullable=True)

    __table_args__ = (
        sa.Index("idx_kg_nodes_namespace", "namespace"),
        sa.Index("idx_kg_nodes_namespace_user", "namespace", "user_id"),
        sa.Index("idx_kg_nodes_type", "node_type"),
    )


class KGEdge(Base):
    """A weighted, namespaced relation between two KGNode rows."""

    __tablename__ = "kg_edges"

    id = sa.Column(sa.Uuid, primary_key=True, default=uuid.uuid4)
    source_id = sa.Column(
        sa.Uuid, sa.ForeignKey("kg_nodes.id", ondelete="CASCADE"), nullable=False
    )
    target_id = sa.Column(
        sa.Uuid, sa.ForeignKey("kg_nodes.id", ondelete="CASCADE"), nullable=False
    )
    namespace = sa.Column(_namespace_enum(), nullable=False)
    relation = sa.Column(sa.String(64), nullable=False)
    weight = sa.Column(sa.Float, nullable=False, default=1.0, server_default="1.0")
    evidence_count = sa.Column(
        sa.Integer, nullable=False, default=1, server_default="1"
    )
    last_reinforced_at = sa.Column(
        sa.DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=sa.func.now(),
    )
    provenance = sa.Column(
        _JSON, nullable=False, default=dict, server_default=sa.text("'{}'")
    )
    created_at = sa.Column(
        sa.DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=sa.func.now(),
    )

    __table_args__ = (
        sa.UniqueConstraint("source_id", "target_id", "relation", name="uq_kg_edge_unique"),
        sa.Index("idx_kg_edges_source", "source_id"),
        sa.Index("idx_kg_edges_target", "target_id"),
        sa.Index("idx_kg_edges_namespace", "namespace"),
    )
