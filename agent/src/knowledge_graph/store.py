"""SQL access layer for the two-namespace knowledge graph (kg_nodes / kg_edges).

All SQL uses bound parameters. Every method accepts an optional ``session`` so a
caller (the compiler) can run many operations in ONE transaction; with
``session=None`` the method opens, commits and closes its own.
"""

from __future__ import annotations

import json
import logging
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text

from knowledge_graph.schema import DOMAIN_NODE_TYPES, PERSONA_NODE_TYPES

logger = logging.getLogger(__name__)

SUMMARY_CAP = 2000
SOURCES_CAP = 20
EDGE_WEIGHT_STEP = 0.25
EDGE_WEIGHT_MAX = 5.0

# Node types a new node may be merged into (never generated proposals).
_MERGEABLE_TYPES = [t for t in DOMAIN_NODE_TYPES if t != "proposal"] + list(
    PERSONA_NODE_TYPES
)


def vector_literal(embedding: Sequence[float]) -> str:
    """Format an embedding as a pgvector text literal, e.g. ``[0.1,0.2]``."""
    return "[" + ",".join(repr(float(x)) for x in embedding) + "]"


def _source_entry(provenance: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "thread_id": provenance.get("thread_id"),
        "checkpoint_id": provenance.get("checkpoint_id"),
        "source_urls": list(provenance.get("source_urls") or []),
        "snippet": provenance.get("snippet") or "",
    }


def merge_node_provenance(
    existing: Optional[Dict[str, Any]], new: Dict[str, Any]
) -> Dict[str, Any]:
    """Merge a new sighting into a node's provenance (see module docs for shape)."""
    entry = _source_entry(new)
    if not existing:
        return {**entry, "sources": [dict(entry)]}
    merged = dict(existing)
    sources = [dict(s) for s in (existing.get("sources") or [])]
    urls = list(existing.get("source_urls") or [])
    for url in entry["source_urls"]:
        if url not in urls:
            urls.append(url)
    merged["source_urls"] = urls
    if not sources or sources[-1] != entry:
        sources.append(entry)
    merged["sources"] = sources[-SOURCES_CAP:]
    return merged


def _merge_summary(existing: Optional[str], new: Optional[str]) -> str:
    existing = (existing or "").strip()
    new = (new or "").strip()
    if not new or new in existing:
        return existing
    if not existing:
        return new[:SUMMARY_CAP]
    return (existing + "\n" + new)[:SUMMARY_CAP]


def _check_scope(namespace: str, user_id: Optional[str]) -> None:
    """Domain nodes are global (no user); persona nodes need an owner."""
    if namespace == "persona":
        if not user_id:
            raise ValueError("persona namespace requires a user_id")
    elif namespace == "domain":
        if user_id is not None:
            raise ValueError("domain namespace must not have a user_id")
    else:
        raise ValueError(f"unknown namespace: {namespace!r}")


class KGStore:
    """Persistence operations for kg_nodes and kg_edges."""

    def __init__(self, db_manager: Any):
        self.db_manager = db_manager

    # -- session handling -------------------------------------------------

    @asynccontextmanager
    async def session(self, session: Any = None) -> AsyncIterator[Any]:
        """Yield ``session`` if given, else a fresh transactional session."""
        if session is not None:
            yield session
            return
        async with self.db_manager.get_session() as own:
            yield own

    async def lock_scope(
        self,
        namespace: str,
        user_id: Optional[str] = None,
        *,
        session: Any,
    ) -> None:
        """Take a transaction-scoped advisory lock for one node scope.

        One lock for the domain namespace, one per user for persona. Callers
        that run find-then-insert / read-modify-write node sequences must hold
        it so concurrent writers serialise. Released at commit/rollback. When
        taking several, take domain first, then persona.
        """
        _check_scope(namespace, user_id)
        scope = "domain" if namespace == "domain" else f"persona:{user_id}"
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
            {"k": f"kg_scope:{scope}"},
        )

    # -- nodes --------------------------------------------------------------

    async def find_similar(
        self,
        namespace: str,
        embedding: Sequence[float],
        *,
        user_id: Optional[str] = None,
        threshold: float = 0.88,
        limit: int = 1,
        node_types: Optional[Sequence[str]] = None,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Nodes in the same namespace/scope with cosine similarity > threshold."""
        _check_scope(namespace, user_id)
        scope = "user_id IS NULL" if namespace == "domain" else "user_id = :user_id"
        type_filter = "AND node_type = ANY(:node_types)" if node_types else ""
        params: Dict[str, Any] = {
            "embedding": vector_literal(embedding),
            "namespace": namespace,
            "threshold": threshold,
            "limit": limit,
        }
        if namespace != "domain":
            params["user_id"] = user_id
        if node_types:
            params["node_types"] = list(node_types)
        sql = text(
            f"""
            SELECT id, node_type, label, summary, provenance,
                   1 - (embedding <=> CAST(:embedding AS vector)) AS similarity
            FROM kg_nodes
            WHERE namespace = CAST(:namespace AS kg_namespace)
              AND embedding IS NOT NULL
              AND {scope}
              {type_filter}
              AND 1 - (embedding <=> CAST(:embedding AS vector)) > :threshold
            ORDER BY similarity DESC
            LIMIT :limit
            """
        )
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def insert_node(
        self,
        namespace: str,
        node_type: str,
        label: str,
        summary: str,
        embedding: Optional[Sequence[float]],
        provenance: Dict[str, Any],
        *,
        user_id: Optional[str] = None,
        session: Any = None,
    ) -> uuid.UUID:
        """Insert a node unconditionally (no similarity merge)."""
        _check_scope(namespace, user_id)
        sql = text(
            """
            INSERT INTO kg_nodes
                (namespace, node_type, label, summary, embedding, provenance, user_id)
            VALUES
                (CAST(:namespace AS kg_namespace), :node_type, :label, :summary,
                 CAST(:embedding AS vector), CAST(:provenance AS jsonb), :user_id)
            RETURNING id
            """
        )
        params = {
            "namespace": namespace,
            "node_type": node_type,
            "label": label,
            "summary": (summary or "")[:SUMMARY_CAP],
            "embedding": vector_literal(embedding) if embedding is not None else None,
            "provenance": json.dumps(provenance),
            "user_id": user_id,
        }
        async with self.session(session) as s:
            return (await s.execute(sql, params)).scalar_one()

    async def upsert_node(
        self,
        namespace: str,
        node_type: str,
        label: str,
        summary: str,
        embedding: Sequence[float],
        provenance: Dict[str, Any],
        *,
        user_id: Optional[str] = None,
        threshold: float = 0.88,
        session: Any = None,
    ) -> Tuple[uuid.UUID, bool]:
        """Insert a node, or merge into a near-duplicate. Returns (id, created).

        The caller must hold ``lock_scope`` for this scope in the same
        transaction, otherwise concurrent writers can duplicate or overwrite.
        """
        _check_scope(namespace, user_id)
        async with self.session(session) as s:
            matches = await self.find_similar(
                namespace,
                embedding,
                user_id=user_id,
                threshold=threshold,
                limit=1,
                node_types=_MERGEABLE_TYPES,
                session=s,
            )
            if matches:
                match = matches[0]
                merged_summary = _merge_summary(match.get("summary"), summary)
                merged_prov = merge_node_provenance(match.get("provenance"), provenance)
                await s.execute(
                    text(
                        """
                        UPDATE kg_nodes
                        SET summary = :summary,
                            provenance = CAST(:provenance AS jsonb),
                            updated_at = now()
                        WHERE id = :id
                        """
                    ),
                    {
                        "summary": merged_summary,
                        "provenance": json.dumps(merged_prov),
                        "id": match["id"],
                    },
                )
                return match["id"], False
            node_id = await self.insert_node(
                namespace,
                node_type,
                label,
                summary,
                embedding,
                merge_node_provenance(None, provenance),
                user_id=user_id,
                session=s,
            )
            return node_id, True

    async def get_or_create_user_anchor(
        self, user_id: str, session: Any = None
    ) -> uuid.UUID:
        """The per-user persona anchor node (exactly one per user)."""
        async with self.session(session) as s:
            # Serialise concurrent creators for the same user within the txn.
            await s.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
                {"k": f"kg_anchor:{user_id}"},
            )
            row = (
                await s.execute(
                    text(
                        """
                        SELECT id FROM kg_nodes
                        WHERE namespace = CAST('persona' AS kg_namespace)
                          AND node_type = 'user' AND user_id = :user_id
                        LIMIT 1
                        """
                    ),
                    {"user_id": user_id},
                )
            ).first()
            if row:
                return row[0]
            return await self.insert_node(
                "persona",
                "user",
                user_id,
                "",
                None,
                {"anchor": True},
                user_id=user_id,
                session=s,
            )

    async def get_node(
        self, node_id: uuid.UUID, session: Any = None
    ) -> Optional[Dict[str, Any]]:
        sql = text(
            """
            SELECT id, namespace, node_type, label, summary, provenance, user_id,
                   created_at, updated_at, embedding IS NOT NULL AS has_embedding
            FROM kg_nodes WHERE id = :id
            """
        )
        async with self.session(session) as s:
            row = (await s.execute(sql, {"id": node_id})).mappings().first()
        return dict(row) if row else None

    async def nodes_missing_embeddings(
        self, limit: int = 100, session: Any = None
    ) -> List[Dict[str, Any]]:
        """Embeddable nodes (not user anchors) whose embedding is NULL."""
        sql = text(
            """
            SELECT id, namespace, node_type, label, summary
            FROM kg_nodes
            WHERE embedding IS NULL AND node_type <> 'user'
            ORDER BY created_at
            LIMIT :limit
            """
        )
        async with self.session(session) as s:
            rows = (await s.execute(sql, {"limit": limit})).mappings().all()
        return [dict(r) for r in rows]

    async def count_missing_embeddings(self, session: Any = None) -> int:
        """Number of embeddable nodes (not user anchors) with a NULL embedding."""
        sql = text(
            "SELECT count(*) FROM kg_nodes "
            "WHERE embedding IS NULL AND node_type <> 'user'"
        )
        async with self.session(session) as s:
            return int((await s.execute(sql)).scalar() or 0)

    async def delete_persona(self, user_id: str, *, session: Any = None) -> int:
        """Delete every persona node of ``user_id`` (anchor included).

        Edges go with their nodes by FK cascade. Domain nodes and other users'
        persona are never touched. Returns the number of nodes deleted.
        """
        if not user_id:
            raise ValueError("delete_persona requires a user_id")
        sql = text(
            """
            DELETE FROM kg_nodes
            WHERE namespace = CAST('persona' AS kg_namespace)
              AND user_id = :user_id
            """
        )
        async with self.session(session) as s:
            result = await s.execute(sql, {"user_id": user_id})
            return int(result.rowcount or 0)

    async def set_embedding(
        self, node_id: uuid.UUID, embedding: Sequence[float], session: Any = None
    ) -> None:
        async with self.session(session) as s:
            await s.execute(
                text(
                    "UPDATE kg_nodes SET embedding = CAST(:embedding AS vector) "
                    "WHERE id = :id"
                ),
                {"embedding": vector_literal(embedding), "id": node_id},
            )

    # -- edges --------------------------------------------------------------

    async def upsert_edge(
        self,
        source_id: uuid.UUID,
        target_id: uuid.UUID,
        namespace: str,
        relation: str,
        provenance: Dict[str, Any],
        *,
        session: Any = None,
    ) -> Dict[str, Any]:
        """Create an edge or reinforce an existing one (weight/evidence)."""
        sql = text(
            """
            INSERT INTO kg_edges
                (source_id, target_id, namespace, relation, provenance)
            VALUES
                (:source_id, :target_id, CAST(:namespace AS kg_namespace), :relation,
                 jsonb_build_object('sources', jsonb_build_array(CAST(:entry AS jsonb)))
                 || CAST(:entry AS jsonb))
            ON CONFLICT (source_id, target_id, relation) DO UPDATE SET
                evidence_count = kg_edges.evidence_count + 1,
                weight = LEAST(kg_edges.weight + :step, :max_weight),
                last_reinforced_at = now(),
                provenance = jsonb_set(
                    kg_edges.provenance,
                    '{sources}',
                    (
                        SELECT COALESCE(jsonb_agg(s.e ORDER BY s.n), '[]'::jsonb)
                        FROM (
                            SELECT t.e, t.n
                            FROM jsonb_array_elements(
                                COALESCE(kg_edges.provenance->'sources', '[]'::jsonb)
                                || jsonb_build_array(CAST(:entry AS jsonb))
                            ) WITH ORDINALITY AS t(e, n)
                            ORDER BY t.n DESC
                            LIMIT :sources_cap
                        ) s
                    )
                )
            RETURNING id, evidence_count, weight, (xmax = 0) AS created
            """
        )
        params = {
            "source_id": source_id,
            "target_id": target_id,
            "namespace": namespace,
            "relation": relation,
            "entry": json.dumps(provenance),
            "step": EDGE_WEIGHT_STEP,
            "max_weight": EDGE_WEIGHT_MAX,
            "sources_cap": SOURCES_CAP,
        }
        async with self.session(session) as s:
            row = (await s.execute(sql, params)).mappings().one()
        return {
            "id": row["id"],
            "created": bool(row["created"]),
            "evidence_count": row["evidence_count"],
            "weight": row["weight"],
        }

    # -- reads for prompts ----------------------------------------------------

    async def active_persona(
        self,
        user_id: str,
        *,
        min_evidence: int = 3,
        limit: int = 20,
        decay_rate: float = 0.05,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Persona nodes the user is linked to with enough evidence, by decayed weight."""
        sql = text(
            """
            SELECT n.node_type, n.label, n.summary, e.relation, e.evidence_count,
                   e.weight * EXP(
                       -1.0 * CAST(:decay_rate AS double precision)
                       * CAST(EXTRACT(EPOCH FROM (now() - e.last_reinforced_at))
                              AS double precision) / 86400.0
                   ) AS score
            FROM kg_edges e
            JOIN kg_nodes a ON a.id = e.source_id
                AND a.namespace = CAST('persona' AS kg_namespace)
                AND a.node_type = 'user'
                AND a.user_id = :user_id
            JOIN kg_nodes n ON n.id = e.target_id
            WHERE e.namespace = CAST('persona' AS kg_namespace)
              AND e.evidence_count >= :min_evidence
            ORDER BY score DESC
            LIMIT :limit
            """
        )
        params = {
            "user_id": user_id,
            "min_evidence": min_evidence,
            "limit": limit,
            "decay_rate": decay_rate,
        }
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def domain_context(
        self,
        embedding: Sequence[float],
        *,
        k: int = 5,
        min_similarity: float = 0.0,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Top-k domain nodes by similarity, each with up to 5 one-hop neighbours."""
        top_sql = text(
            """
            SELECT id, node_type, label, summary, provenance,
                   1 - (embedding <=> CAST(:embedding AS vector)) AS similarity
            FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND user_id IS NULL
              AND embedding IS NOT NULL
              AND 1 - (embedding <=> CAST(:embedding AS vector)) >= :min_similarity
            ORDER BY similarity DESC
            LIMIT :k
            """
        )
        neighbor_sql = text(
            """
            SELECT node_id, relation, direction, node_type, label, summary FROM (
                SELECT u.node_id, u.relation, u.direction, n.node_type, n.label,
                       n.summary,
                       ROW_NUMBER() OVER (
                           PARTITION BY u.node_id
                           ORDER BY u.weight DESC, u.last_reinforced_at DESC, n.label
                       ) AS rn
                FROM (
                    SELECT source_id AS node_id, target_id AS other_id, relation,
                           'out' AS direction, weight, last_reinforced_at
                    FROM kg_edges
                    WHERE namespace = CAST('domain' AS kg_namespace)
                      AND source_id = ANY(CAST(:ids AS uuid[]))
                    UNION ALL
                    SELECT target_id AS node_id, source_id AS other_id, relation,
                           'in' AS direction, weight, last_reinforced_at
                    FROM kg_edges
                    WHERE namespace = CAST('domain' AS kg_namespace)
                      AND target_id = ANY(CAST(:ids AS uuid[]))
                ) u
                JOIN kg_nodes n ON n.id = u.other_id
            ) ranked
            WHERE rn <= 5
            ORDER BY node_id, rn
            """
        )
        async with self.session(session) as s:
            tops = [
                dict(r)
                for r in (
                    await s.execute(
                        top_sql,
                        {
                            "embedding": vector_literal(embedding),
                            "min_similarity": min_similarity,
                            "k": k,
                        },
                    )
                )
                .mappings()
                .all()
            ]
            for node in tops:
                node["neighbors"] = []
            if tops:
                by_id = {n["id"]: n for n in tops}
                rows = (
                    await s.execute(neighbor_sql, {"ids": [str(i) for i in by_id]})
                ).mappings()
                for r in rows:
                    by_id[r["node_id"]]["neighbors"].append(
                        {
                            "relation": r["relation"],
                            "direction": r["direction"],
                            "node_type": r["node_type"],
                            "label": r["label"],
                            "summary": r["summary"],
                        }
                    )
        return tops

    async def find_gaps(
        self,
        node_ids: Sequence[uuid.UUID],
        *,
        low: float = 0.75,
        high: float = 0.88,
        limit: int = 2,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Unlinked, not-yet-bridged domain pairs in the similarity band."""
        if not node_ids:
            return []
        sql = text(
            """
            SELECT * FROM (
                SELECT a.id AS a_id, a.label AS a_label, a.summary AS a_summary,
                       b.id AS b_id, b.label AS b_label, b.summary AS b_summary,
                       1 - (a.embedding <=> b.embedding) AS similarity
                FROM kg_nodes a
                JOIN kg_nodes b ON b.id <> a.id
                WHERE a.id = ANY(CAST(:ids AS uuid[]))
                  AND a.namespace = CAST('domain' AS kg_namespace)
                  AND b.namespace = CAST('domain' AS kg_namespace)
                  AND a.user_id IS NULL AND b.user_id IS NULL
                  AND a.embedding IS NOT NULL AND b.embedding IS NOT NULL
                  AND a.node_type IN ('concept', 'fact')
                  AND b.node_type IN ('concept', 'fact')
                  AND (NOT (b.id = ANY(CAST(:ids AS uuid[]))) OR a.id < b.id)
                  AND NOT EXISTS (
                      SELECT 1 FROM kg_edges e
                      WHERE (e.source_id = a.id AND e.target_id = b.id)
                         OR (e.source_id = b.id AND e.target_id = a.id)
                  )
                  AND NOT EXISTS (
                      SELECT 1
                      FROM kg_edges e1
                      JOIN kg_edges e2 ON e2.source_id = e1.source_id
                      JOIN kg_nodes p ON p.id = e1.source_id
                      WHERE p.node_type = 'proposal'
                        AND e1.relation = 'BRIDGES_GAP'
                        AND e2.relation = 'BRIDGES_GAP'
                        AND e1.target_id = a.id
                        AND e2.target_id = b.id
                  )
            ) pairs
            WHERE similarity BETWEEN :low AND :high
            ORDER BY similarity DESC
            LIMIT :limit
            """
        )
        params = {
            "ids": [str(i) for i in node_ids],
            "low": low,
            "high": high,
            "limit": limit,
        }
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [
            {
                "a": {
                    "id": r["a_id"],
                    "label": r["a_label"],
                    "summary": r["a_summary"],
                },
                "b": {
                    "id": r["b_id"],
                    "label": r["b_label"],
                    "summary": r["b_summary"],
                },
                "similarity": r["similarity"],
            }
            for r in rows
        ]
