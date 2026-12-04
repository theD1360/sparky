"""Two-namespace (domain / persona) knowledge graph: schema, store, compiler."""

from knowledge_graph.compiler import (
    COMPILE_CURSOR_KEY_PREFIX,
    COMPILED_KEY_PREFIX,
    RESEARCH_QUESTION_TAG,
    CompileError,
    GraphCompiler,
)
from knowledge_graph.backfill import backfill_embeddings
from knowledge_graph.retention import purge_chat, purge_user
from knowledge_graph.schema import (
    DOMAIN_NODE_TYPES,
    DOMAIN_RELATIONS,
    PERSONA_NODE_TYPES,
    PERSONA_RELATIONS,
    USER_ANCHOR_KEY,
    EdgeCandidate,
    GraphDelta,
    NodeCandidate,
)
from knowledge_graph.store import KGStore

__all__ = [
    "COMPILE_CURSOR_KEY_PREFIX",
    "COMPILED_KEY_PREFIX",
    "CompileError",
    "DOMAIN_NODE_TYPES",
    "DOMAIN_RELATIONS",
    "EdgeCandidate",
    "GraphCompiler",
    "GraphDelta",
    "KGStore",
    "NodeCandidate",
    "PERSONA_NODE_TYPES",
    "PERSONA_RELATIONS",
    "RESEARCH_QUESTION_TAG",
    "USER_ANCHOR_KEY",
    "backfill_embeddings",
    "purge_chat",
    "purge_user",
]
