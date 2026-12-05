"""Edge relevance: how much a connection matters right now (read-time, no schema).

    relevance = clamp(cos_sim(source, target), 0, 1) * decayed_strength
    decayed_strength = (ln(1 + weight) / ln(1 + EDGE_WEIGHT_MAX))
                       * (0.5 + 0.5 * exp(-RATE * age_days_since_last_reinforced))

``weight`` is the edge's reinforcement weight (grows with evidence, capped at
``EDGE_WEIGHT_MAX``). The log scale keeps a once-seen edge (weight 1 of 5) at
0.39 instead of 0.2, so a single sighting is not crushed by the max-weight
normalisation. Recency never removes more than half of the strength, like
node weight in ``brain.py``. When either endpoint has no embedding the similarity is
the neutral ``NEUTRAL_SIMILARITY`` and reported as ``None``.

This module is the ONE definition: ``relevance_sql`` is the SQL expression and
``edge_relevance`` its Python twin (a unit test keeps them in agreement).
"""

from __future__ import annotations

import math
import os
from datetime import datetime, timezone
from typing import Any, Optional, Sequence, Tuple

EDGE_WEIGHT_MAX = 5.0  # same value as knowledge_graph.store.EDGE_WEIGHT_MAX
DECAY_RATE = 0.05  # per day, the persona/self/node-weight rate
NEUTRAL_SIMILARITY = 0.5
DEFAULT_MIN_EDGE_RELEVANCE = 0.05
_LOG_MAX = math.log1p(EDGE_WEIGHT_MAX)


# A computed ("similar") link has no stored weight or sightings: it counts like an
# edge seen once, so the same Strong / Moderate / Weak cut-offs apply to both.
SIMILAR_STRENGTH = math.log1p(1.0) / _LOG_MAX


def similar_relevance(similarity: Any) -> float:
    """Relevance (0..1, the scale of ``edge_relevance``) of a computed link that is
    NOT stored: its cosine similarity times the strength of a once-seen edge
    (0.39). A cosine of 0.6 gives 0.23 (Moderate), 0.78 about 0.30 (Strong), 1.0
    gives 0.39: so "similar" links no longer all read Strong."""
    try:
        sim = float(similarity)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, sim)) * SIMILAR_STRENGTH


def min_edge_relevance() -> float:
    """Neighbours below this relevance are dropped from prompt context
    (``SPARKY_KG_MIN_EDGE_RELEVANCE``, default 0.05)."""
    try:
        return max(0.0, float(os.getenv("SPARKY_KG_MIN_EDGE_RELEVANCE") or ""))
    except ValueError:
        return DEFAULT_MIN_EDGE_RELEVANCE


def similarity_sql(src: str = "a", tgt: str = "b") -> str:
    """SQL: clamped cosine similarity of two ``kg_nodes`` aliases, NULL if either
    embedding is NULL."""
    d = f"({src}.embedding <=> {tgt}.embedding)"
    # A zero vector makes pgvector's cosine distance NaN: treat it as "no embedding".
    return (
        f"(CASE WHEN {src}.embedding IS NULL OR {tgt}.embedding IS NULL "
        f"OR {d} = 'NaN'::float8 THEN NULL "
        f"ELSE least(1.0, greatest(0.0, 1.0 - {d})) END)"
    )


def strength_sql(edge: str = "e") -> str:
    """SQL: decayed strength 0..1 of a ``kg_edges`` alias."""
    return (
        f"(least(1.0, ln(1.0 + greatest(0.0, CAST({edge}.weight AS double precision))) / {_LOG_MAX!r})"
        f" * (0.5 + 0.5 * exp(-{DECAY_RATE} * greatest(0.0, CAST(EXTRACT(EPOCH FROM "
        f"(now() - {edge}.last_reinforced_at)) AS double precision) / 86400.0))))"
    )


def relevance_sql(edge: str = "e", src: str = "a", tgt: str = "b") -> str:
    """SQL expression for the relevance of edge ``edge`` between nodes ``src``/``tgt``."""
    return (
        f"(coalesce({similarity_sql(src, tgt)}, {NEUTRAL_SIMILARITY}) * {strength_sql(edge)})"
    )


def _cosine(a: Sequence[float], b: Sequence[float]) -> Optional[float]:
    if len(a) != len(b) or not a:
        return None
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return None
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


def decayed_strength(weight: Any, last_reinforced_at: Any, now: Optional[datetime] = None) -> float:
    age = 0.0
    if isinstance(last_reinforced_at, datetime):
        t = last_reinforced_at
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        age = max(0.0, ((now or datetime.now(timezone.utc)) - t).total_seconds() / 86400.0)
    w = min(1.0, math.log1p(max(0.0, float(weight or 0.0))) / _LOG_MAX)
    return w * (0.5 + 0.5 * math.exp(-DECAY_RATE * age))


def edge_relevance(
    weight: Any,
    last_reinforced_at: Any,
    source_embedding: Optional[Sequence[float]] = None,
    target_embedding: Optional[Sequence[float]] = None,
    now: Optional[datetime] = None,
) -> Tuple[float, Optional[float]]:
    """Python twin of :func:`relevance_sql`: ``(relevance, similarity)``;
    similarity is None (and neutral 0.5 is used) when an embedding is missing."""
    sim: Optional[float] = None
    if source_embedding is not None and target_embedding is not None:
        raw = _cosine(source_embedding, target_embedding)
        if raw is not None:
            sim = max(0.0, min(1.0, raw))
    used = NEUTRAL_SIMILARITY if sim is None else sim
    return used * decayed_strength(weight, last_reinforced_at, now), sim
