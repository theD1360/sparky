"""Embed knowledge-graph nodes that were inserted without an embedding.

Migration 010 copies legacy rows into ``kg_nodes`` with ``embedding NULL``;
until they are embedded they are invisible to similarity search and to the
compiler's dedup. ``backfill_embeddings`` fills them in, a batch at a time. It
runs best-effort after each successful compile and from the CLI
(``sparky db backfill-embeddings``).

Caveat: a backfilled row can end up a near-duplicate of a node the compiler
inserted in the meantime (the compiler could not see the un-embedded row when
deduplicating). That is accepted; later compiles merge into whichever node
they match.

Persona anchor rows (``node_type = 'user'``) are never embedded.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from knowledge_graph.compiler import (
    Embedder,
    _default_embedder,
    _embed_timeout,
    vectors_valid,
)
from knowledge_graph.store import KGStore

logger = logging.getLogger(__name__)


async def _embed(embedder: Embedder, texts: List[str], dim: int) -> Optional[list]:
    """Embed ``texts``; None on timeout, error or invalid vectors."""
    try:
        vectors = await asyncio.wait_for(
            asyncio.to_thread(embedder, texts), _embed_timeout()
        )
    except Exception as e:  # includes asyncio.TimeoutError
        logger.warning("Backfill embedding call failed: %s", type(e).__name__)
        return None
    return vectors if vectors_valid(vectors, len(texts), dim) else None


async def backfill_embeddings(
    store: KGStore,
    *,
    limit: int = 50,
    embedder: Optional[Embedder] = None,
    embedding_dim: Optional[int] = None,
) -> Dict[str, int]:
    """Embed up to ``limit`` domain/persona nodes whose embedding is NULL.

    Never raises. Returns ``{"embedded", "failed", "remaining"}``;
    ``remaining`` is -1 when it could not be determined.
    """
    counts = {"embedded": 0, "failed": 0, "remaining": -1}
    try:
        rows = await store.nodes_missing_embeddings(limit=max(int(limit), 0))
        rows = [r for r in rows if r.get("node_type") != "user"]
        if rows:
            embedder = embedder or _default_embedder
            dim = embedding_dim
            if dim is None:

                def _resolve() -> int:
                    from database.embeddings import EmbeddingManager

                    return EmbeddingManager.get_instance().get_dimension()

                dim = await asyncio.to_thread(_resolve)
            texts = [f"{r['label']}\n{r.get('summary') or ''}".strip() for r in rows]
            vectors = await _embed(embedder, texts, dim)
            if vectors is None and len(rows) > 1:
                # One bad row must not block the whole batch: retry one by one.
                vectors = []
                for text in texts:
                    single = await _embed(embedder, [text], dim)
                    vectors.append(single[0] if single else None)
            elif vectors is None:
                vectors = [None]
            for row, vec in zip(rows, vectors):
                if vec is None:
                    counts["failed"] += 1
                    continue
                try:
                    await store.set_embedding(row["id"], vec)
                    counts["embedded"] += 1
                except Exception:
                    logger.warning(
                        "Backfill could not store embedding for node %s",
                        row.get("id"),
                        exc_info=True,
                    )
                    counts["failed"] += 1
    except Exception:
        logger.warning("Embedding backfill failed", exc_info=True)
    try:
        counts["remaining"] = await store.count_missing_embeddings()
    except Exception:
        logger.warning("Could not count nodes missing embeddings", exc_info=True)
    return counts
