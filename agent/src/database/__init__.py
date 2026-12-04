"""Knowledge Base Module for BadRobot.

This module provides SQLAlchemy-based database management for the knowledge graph
with Alembic migrations and automatic bot identity initialization.
"""

from .database import DatabaseManager, get_session
from .embeddings import (
    EmbeddingManager,
    EmbeddingProvider,
    GeminiEmbeddingProvider,
    LangChainEmbeddingProvider,
)
from .install import run_migrations
from .kg_models import KGEdge, KGNode
from .models import Edge, Node
from .repository import KnowledgeRepository

__all__ = [
    "DatabaseManager",
    "get_session",
    "Node",
    "Edge",
    "KGNode",
    "KGEdge",
    "KnowledgeRepository",
    "run_migrations",
    "EmbeddingManager",
    "EmbeddingProvider",
    "GeminiEmbeddingProvider",
    "LangChainEmbeddingProvider",
]
