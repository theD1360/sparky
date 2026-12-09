"""The "Brain" map: a user-scoped, read-only view of the knowledge graph.

Backs ``GET /api/brain/graph`` and ``GET /api/brain/node/{id}`` (see
``servers/chat/routes/brain.py`` and the "Brain map API" section of
``docs/knowledge_graph/knowledge_graph.md``).

Visibility (one rule set, enforced here and nowhere else)
    * ``domain`` nodes (``user_id IS NULL``): everyone. Conversation-derived
      domain nodes (``user_id`` set, ``provenance.origin = "conversation"``) are
      PRIVATE: only their owner sees them (``origin: "conversation"`` marks them)
      and only their owner may forget them.
    * ``persona`` nodes: the caller's own only (episodes, the per-chat rolling
      summaries, are not shown).
    * ``self`` nodes: the caller's OWN only, active and pending (``active``
      tells them apart); nobody sees another user's. The self-model gate and
      read-time safety screen are reused through ``KGStore.list_self``; a node
      that fails the screen is never shown. ``ABOUT`` edges from a self view to
      one of the caller's entities and the computed ``similar`` links connect them
      like any other cluster.
    * ``document`` nodes (uploaded files): never drawn by default. With
      ``include_documents=true`` (graph and node detail) the documents the caller may
      read appear as plain nodes: their own personal ones and those in a collection of
      a team they CURRENTLY belong to (``store.doc_visible_sql``, checked on every
      request, so a member who leaves stops seeing them). Label = filename, summary = a
      one-line meta such as "6 passages · Underwriting / Rate Sheets", at most
      ``DOCUMENTS_MAX`` of them, exempt from the score-based limit. They have no stored
      edges on the map, but computed ``similar`` links (from the document row's
      embedding, its first passage) join them to other visible nodes and to each other,
      in the graph and in the node detail. ``doc_chunk`` passages and documents the
      caller may not read are never shown, and passage text never leaves the store.
      The node detail of a document adds a ``document`` object. Responses with
      documents bypass the Redis cache (uploads do not bump it).
    Edges and ``similar`` links only connect two visible nodes, so nothing about
    another user's persona can leak through them. Provenance, user ids, thread
    ids and quotes never leave this module.

Node ``weight`` (0..1, relative to the heaviest visible node)::

    raw     = 1 + ln(1 + evidence) + 0.5 * ln(1 + degree)
    recency = 0.5 + 0.5 * exp(-0.05 * age_days)      # the persona/self decay rate
    weight  = raw * recency / max(raw * recency)

``evidence`` is the largest ``evidence_count`` among the node's edges (persona,
domain) or the number of distinct supporting threads (self); ``degree`` counts
visible edges. Recency never takes more than half the weight away, so old but
well-supported knowledge stays on the map.

The persona anchor node (type ``user``) is stored with the raw user id as its
label; it is always returned as "You".

``stats.total_in_scope`` counts the visible nodes in the requested namespaces
before truncation; ``stats.nodes`` is the number returned. Domain and persona
nodes are ranked and limited in SQL. The node detail response carries no layout
(x/y/z are 0): positions come from the graph response only.

Layout: PCA of the embeddings to 3 axes (numpy when installed, otherwise a
deterministic pure-Python projection + power iteration), centred and uniformly
scaled to [-100, 100]. Nodes without an embedding sit near the centroid of
their embedded neighbours (or the origin) with a jitter derived from their id.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import random
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from sqlalchemy import text

from knowledge_graph import relevance as _relevance
from knowledge_graph.schema import (
    ENTITY_NODE_TYPE,
    ORIGIN_CONVERSATION,
    ORIGIN_TOOL_FINDING,
    PERSONA_NODE_TYPES,
)
from knowledge_graph.self_model import SELF_LINK_RELATIONS, SELF_NAMESPACE
from knowledge_graph.store import EDGE_WEIGHT_MAX, doc_visible_sql, persona_min_evidence

try:  # numpy is a transitive dependency of the stack; keep a fallback anyway
    import numpy as np
except Exception:  # pragma: no cover - exercised by tests through monkeypatching
    np = None

logger = logging.getLogger(__name__)

NAMESPACES = ("domain", "persona", "self")
DEFAULT_LIMIT = 1500
MAX_LIMIT = 5000
SUMMARY_CHARS = 280
MAX_NEIGHBORS = 30
# An entity is a hub: its detail lists every note about it, up to this many.
MAX_ENTITY_NEIGHBORS = 100
SIMILAR_PER_NODE = 3
DEFAULT_SIM_THRESHOLD = 0.6
DEFAULT_CACHE_TTL = 60
DECAY_RATE = 0.05
SCALE = 100.0
MAX_SOURCES = 20
# numpy is installed in the server image; this is only the no-numpy safety net.
# The exact all-pairs similarity is O(n^2 * d) in pure Python (768-d: ~1 s at
# 200 nodes, ~4 s at 400): beyond this many embedded nodes similar links are skipped.
PURE_PYTHON_SIMILAR_MAX = 200
# Documents drawn on the map (include_documents): per-user cap (SPARKY_DOCUMENTS_MAX
# default) and a flat weight: they have no evidence or degree to rank by.
DOCUMENTS_MAX = 200
DOCUMENT_WEIGHT = 0.25
DOCUMENT_NODE_TYPE = "document"
UNSORTED = "Unsorted"

CACHE_PREFIX = "sparky:brain:graph:"
VERSION_PREFIX = "sparky:brain:ver:"
GLOBAL_VERSION_KEY = VERSION_PREFIX + "global"


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name) or "")
    except ValueError:
        return default


def sim_threshold() -> float:
    return _env_float("SPARKY_BRAIN_SIM_THRESHOLD", DEFAULT_SIM_THRESHOLD)


def cache_ttl() -> int:
    try:
        value = int(os.getenv("SPARKY_BRAIN_CACHE_TTL_SECONDS") or "")
    except ValueError:
        return DEFAULT_CACHE_TTL
    return max(0, value)


# -- cache -------------------------------------------------------------------------


def _redis() -> Any:
    from commands.bus_config import get_redis_client

    return get_redis_client()


def invalidate_brain_cache(user_id: Optional[str] = None, redis_client: Any = None) -> bool:
    """Make every cached graph stale (best effort, never raises).

    Cache keys embed two version counters; bumping one retires all keys that
    carry the old value. ``user_id`` retires that user's graphs (persona
    changed); without it every user's graphs go (domain or self changed).
    """
    try:
        client = redis_client or _redis()
        client.incr(f"{VERSION_PREFIX}user:{user_id}" if user_id else GLOBAL_VERSION_KEY)
        return True
    except Exception:
        logger.warning("Failed to invalidate the brain map cache", exc_info=True)
        return False


def _version_part(raw: Any) -> str:
    if isinstance(raw, bytes):
        raw = raw.decode()
    return str(raw or 0)


def _cache_key(
    client: Any, user_id: str, admin: bool, namespaces: Sequence[str], limit: int,
    include_episodes: bool = False, teams: Sequence[str] = (),
) -> str:
    g, u = client.mget(GLOBAL_VERSION_KEY, f"{VERSION_PREFIX}user:{user_id}")
    # The caller's CURRENT teams are part of the key: team notes are cached per team set, so a
    # removed member's next request misses the cache that held them.
    team_part = hashlib.sha1(",".join(sorted(teams)).encode()).hexdigest()[:12] if teams else "-"
    return (
        f"{CACHE_PREFIX}{user_id}:{int(admin)}:{','.join(namespaces)}:{limit}:"
        f"{int(include_episodes)}:{team_part}:"
        f"{_version_part(g)}.{_version_part(u)}"
    )


# -- helpers ----------------------------------------------------------------------


def _iso(value: Any) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value or "")


def _clip(value: Any, limit: int) -> str:
    s = (value or "").strip() if isinstance(value, str) else ""
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _age_days(updated: Any) -> float:
    if not isinstance(updated, datetime):
        return 0.0
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=timezone.utc)
    return max(0.0, (datetime.now(timezone.utc) - updated).total_seconds() / 86400.0)


def _unit(value: Any) -> float:
    return round(max(0.0, min(1.0, float(value or 0.0))), 4)


def _uuid_list(ids: Sequence[str]) -> List[uuid.UUID]:
    return [uuid.UUID(i) for i in ids]


# -- loading ----------------------------------------------------------------------

ANCHOR_LABEL = "You"


def _label(namespace: str, node_type: str, label: Any) -> str:
    """The persona anchor's stored label is the raw user id: never show it."""
    if namespace == "persona" and node_type == "user":
        return ANCHOR_LABEL
    return label or ""


def _third_party(
    label: Any, summary: Any, subject_name: Any
) -> Tuple[str, str]:
    """Label and summary of a private note about somebody else, so the map never
    shows it as a fact about "You"."""
    name = _clip(subject_name, 80)
    return f"{name}: {label or ''}", f"About {name} (not you). {summary or ''}".strip()


def _raw_score(evidence: int, degree: int, updated_at: Any) -> float:
    base = 1.0 + math.log1p(evidence) + 0.5 * math.log1p(degree)
    return base * (0.5 + 0.5 * math.exp(-DECAY_RATE * _age_days(updated_at)))


# The same score as ``_raw_score``, in SQL, so the limit can be applied there.
_SCORE_SQL = """
    (1.0 + ln(1.0 + CAST(coalesce(d.evidence, 0) AS double precision))
         + 0.5 * ln(1.0 + CAST(coalesce(d.degree, 0) AS double precision)))
    * (0.5 + 0.5 * exp(-0.05 * greatest(0.0, CAST(
        EXTRACT(EPOCH FROM (now() - v.updated_at)) AS double precision) / 86400.0)))
"""


def _scope_predicate(
    namespaces: Sequence[str], alias: str = "", include_episodes: bool = False
) -> Optional[str]:
    p = f"{alias}." if alias else ""
    episodes = "" if include_episodes else f" AND {p}node_type <> 'episode'"
    parts = []
    if "domain" in namespaces:
        parts.append(
            f"({p}namespace = CAST('domain' AS kg_namespace) "
            # A team note is a SEPARATE clause on team_id (current membership): it is never
            # reached through user_id, which is the fixed owner 'team:<id>' for team notes.
            f"AND ({p}user_id IS NULL OR {p}user_id = :user_id OR {p}team_id IN "
            f"(SELECT tm.team_id FROM team_members tm WHERE tm.user_id = :user_id)) "
            # uploaded documents and their chunks are searched with search_documents
            # only: never drawn on the map (a file is thousands of rows); passages of
            # past chats (search_chats) likewise
            f"AND {p}node_type NOT IN ('document', 'doc_chunk', 'chat_chunk'))"
        )
    if "persona" in namespaces:
        parts.append(
            f"({p}namespace = CAST('persona' AS kg_namespace) "
            f"AND {p}user_id = :user_id{episodes})"
        )
    return " OR ".join(parts) if parts else None


def _scored_cte(namespaces: Sequence[str], include_episodes: bool = False) -> Optional[str]:
    """CTEs ``vis`` (visible domain/persona nodes, summary cut to 281 chars) and
    ``deg`` (degree and best evidence over edges between visible nodes)."""
    pred = _scope_predicate(namespaces, include_episodes=include_episodes)
    if pred is None:
        return None
    return f"""
        WITH vis AS (
            SELECT id, CAST(namespace AS text) AS namespace, node_type, label,
                   left(summary, {SUMMARY_CHARS + 1}) AS summary, created_at, updated_at,
                   CASE WHEN namespace = CAST('persona' AS kg_namespace)
                        THEN provenance->'subject'->>'name' END AS subject_name,
                   CASE WHEN namespace = CAST('domain' AS kg_namespace)
                             AND user_id IS NOT NULL
                        THEN provenance->>'origin' END AS origin,
                   CASE WHEN node_type = 'entity'
                        THEN provenance->'entity'->>'kind' END AS kind,
                   team_id,
                   (SELECT t.name FROM teams t WHERE t.id = kg_nodes.team_id) AS team_name
            FROM kg_nodes WHERE {pred}
        ), pairs AS (
            SELECT e.source_id, e.target_id, e.evidence_count
            FROM kg_edges e
            JOIN vis a ON a.id = e.source_id JOIN vis b ON b.id = e.target_id
            WHERE e.source_id <> e.target_id
        ), deg AS (
            SELECT nid, count(*) AS degree, max(ev) AS evidence FROM (
                SELECT source_id AS nid, evidence_count AS ev FROM pairs
                UNION ALL
                SELECT target_id AS nid, evidence_count AS ev FROM pairs
            ) x GROUP BY nid
        )
    """


# -- documents (opt-in, include_documents) ---------------------------------------------

def _doc_scope(alias: str = "") -> str:
    """SQL condition: the row (columns prefixed ``alias.``) is a current document the
    caller (``:user_id``) may read: their own personal one, or one in a collection of a
    team they belong to now. Never a passage, an old version or a proposed edit."""
    p = f"{alias}." if alias else ""
    return (
        f"({p}namespace = CAST('domain' AS kg_namespace) AND {p}node_type = 'document' "
        f"AND {doc_visible_sql(p)} "
        f"AND COALESCE({p}provenance->>'superseded_by', '') = '' "
        f"AND COALESCE({p}provenance->>'proposed_for', '') = '')"
    )



_DOC_SQL = """
    SELECT id, label AS filename, created_at, updated_at,
           COALESCE((provenance->>'chunks')::int, 0) AS chunks,
           COALESCE((provenance->>'chars')::int, 0) AS chars,
           COALESCE(provenance->>'uploaded_at', created_at::text) AS uploaded_at,
           COALESCE(provenance->>'source', 'uploaded') AS source,
           CASE WHEN COALESCE(provenance->>'source', 'uploaded') = 'generated'
                THEN COALESCE((provenance->>'reviewed')::boolean, false) END AS reviewed,
           provenance->>'chat_id' AS chat_id,
           CASE WHEN provenance->>'source' = 'chat_upload'
                THEN COALESCE((provenance->>'kept')::boolean, false) END AS kept,
           NULLIF(provenance->>'collection_id', '') AS collection_id,
           provenance->>'ext' AS ext,
           (SELECT tc.team_id FROM document_collections tc
            WHERE CAST(tc.id AS text) = kg_nodes.provenance->>'collection_id') AS team_id,
           (SELECT t.name FROM document_collections tc JOIN teams t ON t.id = tc.team_id
            WHERE CAST(tc.id AS text) = kg_nodes.provenance->>'collection_id') AS team_name
    FROM kg_nodes
    WHERE """ + _doc_scope()



def _documents_cap() -> int:
    try:
        from knowledge_graph.documents import documents_max

        return max(1, min(DOCUMENTS_MAX, int(documents_max()) or DOCUMENTS_MAX))
    except Exception:
        return DOCUMENTS_MAX


async def _collection_names(store: Any, user_id: str) -> Dict[str, str]:
    """Names of the collections the caller can read: their personal ones, and those of
    the teams they belong to as ``Team / Name``."""
    async with store.session() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT c.id, c.name, t.name AS team_name FROM document_collections c "
                    "LEFT JOIN teams t ON t.id = c.team_id "
                    "WHERE (c.team_id IS NULL AND c.user_id = :user_id) OR c.team_id IN "
                    "(SELECT tm.team_id FROM team_members tm WHERE tm.user_id = :user_id)"
                ),
                {"user_id": user_id},
            )
        ).mappings().all()
    return {
        str(r["id"]): (f"{r['team_name']} / {r['name']}" if r["team_name"] else r["name"])
        for r in rows
    }


def _document_summary(r: Dict[str, Any], collection_name: str) -> str:
    n = int(r["chunks"] or 0)
    parts = [f"{n} passage{'' if n == 1 else 's'}", collection_name]
    if r["source"] == "generated" and not r["reviewed"]:
        parts.append("written by Sparky, unreviewed")
    elif r["source"] == "chat_upload" and not r["kept"]:
        parts.append("chat attachment, not kept")
    return " \u00b7 ".join(parts)


def _document_object(r: Dict[str, Any], collection_name: str) -> Dict[str, Any]:
    return {
        "id": str(r["id"]),
        "filename": r["filename"] or "",
        "passages": int(r["chunks"] or 0),
        "chars": int(r["chars"] or 0),
        "collection_id": r["collection_id"],
        "collection_name": collection_name,
        "source": r["source"],
        "reviewed": r["reviewed"],
        "kept": r["kept"],
        "chat_id": r["chat_id"],
        "uploaded_at": str(r["uploaded_at"] or ""),
        "ext": r["ext"],
        "team_id": r.get("team_id"),
        "team_name": r.get("team_name") or None,
    }


def _document_node(r: Dict[str, Any], collection_name: str) -> Dict[str, Any]:
    return {
        "id": str(r["id"]),
        "namespace": "domain",
        "type": DOCUMENT_NODE_TYPE,
        "label": _clip(r["filename"], 200),
        "summary": _document_summary(r, collection_name),
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
        "evidence": 0,
        "active": True,
        "degree": 0,
        "weight": DOCUMENT_WEIGHT,
        "rank": 0.0,
        **({"team_id": r["team_id"], "team_name": r.get("team_name") or ""} if r.get("team_id") else {}),
    }


async def _load_documents(
    store: Any, user_id: str, doc_id: Optional[uuid.UUID] = None
) -> List[Tuple[Dict[str, Any], str]]:
    """The documents the caller may read (``_doc_scope``: their own personal ones and
    their current teams'; never chunks) with the name of their collection; one document
    when ``doc_id`` is given."""
    sql = _DOC_SQL + (" AND id = :id" if doc_id else "") + (
        " ORDER BY created_at DESC, id" + ("" if doc_id else " LIMIT :lim")
    )
    params: Dict[str, Any] = {"user_id": user_id}
    if doc_id:
        params["id"] = doc_id
    else:
        params["lim"] = _documents_cap()
    async with store.session() as s:
        rows = [dict(r) for r in (await s.execute(text(sql), params)).mappings().all()]
    if not rows:
        return []
    names = await _collection_names(store, user_id)
    return [(r, names.get(r["collection_id"] or "", UNSORTED)) for r in rows]


def _self_node(r: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(r["id"]),
        "namespace": SELF_NAMESPACE,
        "type": r["node_type"],
        "label": r.get("label") or "",
        "summary": r.get("summary") or "",
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
        "evidence": int(r.get("evidence_count") or 0),
        "active": bool(r["active"]),
        "retired": bool(r.get("retired")),
        "degree": 0,
    }


async def _visible_self(store: Any, user_id: str) -> Dict[str, Dict[str, Any]]:
    """The caller's own self nodes that pass the safety screen."""
    out: Dict[str, Dict[str, Any]] = {}
    for r in await store.list_self(user_id):
        if not r.get("safe"):
            continue
        out[str(r["id"])] = r
    return out


async def load_visible(
    store: Any,
    user_id: str,
    admin: bool,
    namespaces: Sequence[str] = NAMESPACES,
    limit: Optional[int] = None,
    include_episodes: bool = False,
    include_documents: bool = False,
) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]], int]:
    """The strongest ``limit`` nodes the caller may see in ``namespaces`` (with
    weights), the edges among them, and how many nodes were in scope.

    Domain and persona nodes are ranked and cut in SQL (degree, evidence and
    recency are computed there, summaries are cut to 280 chars there), so a huge
    graph never leaves the database. Self nodes are few and always loaded; the
    caller trims the merged set. Nodes are internal dicts: id, namespace, type,
    label, summary, evidence, active, created_at, updated_at, degree, weight.
    """
    nodes: Dict[str, Dict[str, Any]] = {}
    total = 0
    cte = _scored_cte(namespaces, include_episodes)
    if cte is not None:
        cap = max(1, min(MAX_LIMIT, int(limit))) if limit else MAX_LIMIT
        sql = text(
            cte
            + f"""
            SELECT v.id, v.namespace, v.node_type, v.label, v.summary, v.created_at,
                   v.updated_at, v.subject_name, v.origin, v.kind, v.team_id, v.team_name,
                   coalesce(d.degree, 0) AS degree,
                   coalesce(d.evidence, 0) AS evidence,
                   count(*) OVER () AS total,
                   {_SCORE_SQL} AS score
            FROM vis v LEFT JOIN deg d ON d.nid = v.id
            ORDER BY round(CAST(({_SCORE_SQL}) AS numeric), 3) DESC,
                     CAST(v.id AS text) COLLATE "C"
            LIMIT :lim
            """
        )
        async with store.session() as s:
            rows = (await s.execute(sql, {"user_id": user_id, "lim": cap})).mappings().all()
        for r in rows:
            total = int(r["total"])
            label = _label(r["namespace"], r["node_type"], r["label"])
            summary = r["summary"] or ""
            if r["subject_name"]:
                label, summary = _third_party(label, summary, r["subject_name"])
            nodes[str(r["id"])] = {
                "id": str(r["id"]),
                "namespace": r["namespace"],
                "type": r["node_type"],
                "label": label,
                "summary": summary,
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
                "evidence": int(r["evidence"] or 0),
                "active": True,
                "degree": int(r["degree"] or 0),
            }
            if r["origin"] in (ORIGIN_CONVERSATION, ORIGIN_TOOL_FINDING):
                nodes[str(r["id"])]["origin"] = r["origin"]
            if r["node_type"] == ENTITY_NODE_TYPE:
                nodes[str(r["id"])]["kind"] = r["kind"] or "other"
            if r["team_id"]:
                nodes[str(r["id"])]["team_id"] = r["team_id"]
                nodes[str(r["id"])]["team_name"] = r["team_name"] or ""
    if include_documents and "domain" in namespaces:
        # outside the scored SQL limit (no evidence or degree to rank by); capped per user
        for r, coll in await _load_documents(store, user_id):
            nodes[str(r["id"])] = _document_node(r, coll)
            total += 1
    sql_ids = set(nodes)
    if SELF_NAMESPACE in namespaces:
        for sid, r in (await _visible_self(store, user_id)).items():
            nodes[sid] = _self_node(r)
            total += 1

    edges: List[Dict[str, Any]] = []
    if nodes:
        esql = text(
            f"""
            SELECT e.id, e.source_id, e.target_id, e.relation, e.weight, e.evidence_count,
                   {_relevance.relevance_sql("e", "a", "b")} AS relevance,
                   {_relevance.similarity_sql("a", "b")} AS similarity
            FROM kg_edges e
            JOIN kg_nodes a ON a.id = e.source_id
            JOIN kg_nodes b ON b.id = e.target_id
            WHERE e.source_id = ANY(:ids) AND e.target_id = ANY(:ids)
            """
        )
        async with store.session() as s:
            erows = (await s.execute(esql, {"ids": _uuid_list(list(nodes))})).mappings().all()
        for r in erows:
            a, b = str(r["source_id"]), str(r["target_id"])
            if a == b or a not in nodes or b not in nodes:
                continue
            if (
                r["relation"] in SELF_LINK_RELATIONS
                and nodes[a]["namespace"] == SELF_NAMESPACE
                and nodes[b]["namespace"] == SELF_NAMESPACE
                and not (nodes[a]["active"] and nodes[b]["active"])
            ):
                continue  # a link to a pending, hidden or retired view is not shown
            edges.append(
                {
                    "id": str(r["id"]),
                    "source": a,
                    "target": b,
                    "relation": r["relation"] or "",
                    "weight": max(0.0, min(1.0, float(r["weight"] or 0.0) / EDGE_WEIGHT_MAX)),
                    "evidence": int(r["evidence_count"] or 0),
                    "relevance": _unit(r["relevance"]),
                    "similarity": (
                        None if r["similarity"] is None else _unit(r["similarity"])
                    ),
                }
            )
    # Degree/evidence of domain and persona nodes came from SQL (all visible
    # edges, not only those among the kept nodes); self nodes get theirs here.
    for e in edges:
        for end in (e["source"], e["target"]):
            if end not in sql_ids:
                nodes[end]["degree"] += 1
    need = persona_min_evidence()
    for n in nodes.values():
        if n["namespace"] == "persona" and n["type"] != "user":
            n["active"] = n["evidence"] >= need
    docs = {k: nodes.pop(k) for k in [k for k, v in nodes.items() if v["type"] == DOCUMENT_NODE_TYPE]}
    _assign_weights(nodes)
    nodes.update(docs)  # flat weight, never part of the relative ranking
    edges.sort(key=lambda e: e["id"])
    return nodes, edges, total


def _assign_weights(nodes: Dict[str, Dict[str, Any]]) -> None:
    raw = {nid: _raw_score(n["evidence"], n["degree"], n["updated_at"]) for nid, n in nodes.items()}
    top = max(raw.values(), default=0.0)
    for nid, n in nodes.items():
        n["weight"] = round(raw[nid] / top, 4) if top > 0 else 0.0
        n["rank"] = round(raw[nid], 3)  # same quantisation as the SQL ORDER BY


async def load_embeddings(store: Any, ids: Sequence[str]) -> Dict[str, List[float]]:
    if not ids:
        return {}
    sql = text(
        "SELECT id, CAST(embedding AS text) AS emb FROM kg_nodes "
        "WHERE id = ANY(:ids) AND embedding IS NOT NULL"
    )
    async with store.session() as s:
        rows = (await s.execute(sql, {"ids": _uuid_list(list(ids))})).all()
    out: Dict[str, List[float]] = {}
    for rid, emb in rows:
        try:
            vec = [float(x) for x in emb.strip("[]").split(",")]
        except ValueError:
            continue
        if vec and any(vec):
            out[str(rid)] = vec
    return out


# -- math (runs in a worker thread) ---------------------------------------------------


def _normalize_scale(coords: List[List[float]]) -> List[List[float]]:
    peak = max((abs(c) for row in coords for c in row), default=0.0)
    if peak < 1e-12:
        return [[0.0, 0.0, 0.0] for _ in coords]
    f = SCALE / peak
    return [[c * f for c in row] for row in coords]


def _pca_numpy(vectors: List[List[float]]) -> List[List[float]]:
    X = np.asarray(vectors, dtype=np.float64)
    Xc = X - X.mean(axis=0)
    if X.shape[0] < 2:
        return [[0.0, 0.0, 0.0]]
    # Randomized PCA (seeded, so deterministic): a dense eigendecomposition of
    # the 768x768 covariance takes seconds on some BLAS builds.
    rng = np.random.default_rng(1337)
    d = Xc.shape[1]
    k = min(d, X.shape[0], 10)
    Q = rng.standard_normal((d, k))
    for _ in range(6):
        Q, _r = np.linalg.qr(Xc.T @ (Xc @ Q))
    _u, _s, vt = np.linalg.svd(Xc @ Q, full_matrices=False)
    comps = (Q @ vt.T)[:, :3]
    for i in range(comps.shape[1]):  # fix the arbitrary eigenvector sign
        col = comps[:, i]
        if col[np.argmax(np.abs(col))] < 0:
            comps[:, i] = -col
    coords = Xc @ comps
    if coords.shape[1] < 3:
        coords = np.hstack([coords, np.zeros((coords.shape[0], 3 - coords.shape[1]))])
    return coords.tolist()


def _pca_python(vectors: List[List[float]]) -> List[List[float]]:
    """Deterministic fallback: seeded random projection to 32 dims, then
    power-iteration PCA with deflation."""
    m = len(vectors)
    if m < 2:
        return [[0.0, 0.0, 0.0] for _ in vectors]
    d = len(vectors[0])
    k = min(32, d)
    rng = random.Random(1337)
    proj = [[rng.gauss(0.0, 1.0) for _ in range(k)] for _ in range(d)]
    X = []
    for v in vectors:
        row = [0.0] * k
        for j, x in enumerate(v):
            if x:
                pj = proj[j]
                for t in range(k):
                    row[t] += x * pj[t]
        X.append(row)
    mean = [sum(r[t] for r in X) / m for t in range(k)]
    X = [[r[t] - mean[t] for t in range(k)] for r in X]
    comps: List[List[float]] = []
    for c in range(3):
        v = [math.cos(1.0 + 0.7 * t + c) for t in range(k)]
        for _ in range(60):
            for u in comps:  # deflate against found components
                dot = sum(a * b for a, b in zip(v, u))
                v = [a - dot * b for a, b in zip(v, u)]
            w = [0.0] * k
            for r in X:
                s = sum(a * b for a, b in zip(r, v))
                for t in range(k):
                    w[t] += s * r[t]
            norm = math.sqrt(sum(a * a for a in w))
            if norm < 1e-12:
                break
            v = [a / norm for a in w]
        for u in comps:
            dot = sum(a * b for a, b in zip(v, u))
            v = [a - dot * b for a, b in zip(v, u)]
        norm = math.sqrt(sum(a * a for a in v))
        v = [a / norm for a in v] if norm > 1e-12 else [0.0] * k
        big = max(range(k), key=lambda t: abs(v[t]))
        if v[big] < 0:
            v = [-a for a in v]
        comps.append(v)
    return [[sum(a * b for a, b in zip(r, u)) for u in comps] for r in X]


def _jitter(node_id: str, radius: float) -> List[float]:
    digest = hashlib.sha256(node_id.encode()).digest()
    return [((digest[i] / 255.0) * 2.0 - 1.0) * radius for i in range(3)]


def compute_positions(
    node_ids: Sequence[str],
    embeddings: Dict[str, List[float]],
    edges: Sequence[Dict[str, Any]],
) -> Dict[str, List[float]]:
    """x, y, z in about [-100, 100] for every node, deterministic for equal input."""
    ids = sorted(node_ids)
    dims: Dict[int, int] = {}
    for nid in ids:
        if nid in embeddings:
            dims[len(embeddings[nid])] = dims.get(len(embeddings[nid]), 0) + 1
    dim = max(dims, key=dims.get) if dims else 0
    embedded = [nid for nid in ids if nid in embeddings and len(embeddings[nid]) == dim]
    pos: Dict[str, List[float]] = {}
    if embedded:
        vectors = [embeddings[n] for n in embedded]
        coords = _pca_numpy(vectors) if np is not None else _pca_python(vectors)
        for nid, c in zip(embedded, _normalize_scale(coords)):
            pos[nid] = c
    neighbours: Dict[str, List[str]] = {}
    for e in edges:
        neighbours.setdefault(e["source"], []).append(e["target"])
        neighbours.setdefault(e["target"], []).append(e["source"])
    placed = dict(pos)
    for nid in ids:
        if nid in pos:
            continue
        near = [placed[o] for o in neighbours.get(nid, []) if o in placed]
        if near:
            centre = [sum(p[i] for p in near) / len(near) for i in range(3)]
            radius = 10.0
        else:
            centre, radius = [0.0, 0.0, 0.0], 25.0
        j = _jitter(nid, radius)
        pos[nid] = [max(-SCALE, min(SCALE, centre[i] + j[i])) for i in range(3)]
    return {n: [round(c, 3) for c in p] for n, p in pos.items()}


def compute_similar(
    embeddings: Dict[str, List[float]],
    edge_pairs: set,
    node_count: int,
    threshold: float,
) -> List[Tuple[str, str, float]]:
    """Top-3 neighbours per node (cosine >= threshold), undirected, deduplicated,
    never across an existing edge, at most ``3 * node_count`` links."""
    ids = sorted(embeddings)
    if len(ids) < 2:
        return []
    dim = len(embeddings[ids[0]])
    ids = [i for i in ids if len(embeddings[i]) == dim]
    cap = SIMILAR_PER_NODE * node_count
    eps = 1e-6
    found: Dict[Tuple[str, str], float] = {}
    if np is not None:
        E = np.asarray([embeddings[i] for i in ids], dtype=np.float64)
        norms = np.linalg.norm(E, axis=1, keepdims=True)
        E = E / np.where(norms == 0, 1.0, norms)
        index = {nid: k for k, nid in enumerate(ids)}
        blocked: Dict[int, List[int]] = {}
        for a, b in edge_pairs:
            if a in index and b in index:
                blocked.setdefault(index[a], []).append(index[b])
                blocked.setdefault(index[b], []).append(index[a])
        step = 512
        kk = min(SIMILAR_PER_NODE, len(ids) - 1)
        for start in range(0, len(ids), step):
            sims = E[start : start + step] @ E.T
            for r in range(sims.shape[0]):
                row = start + r
                sims[r, row] = -2.0
                for o in blocked.get(row, ()):
                    sims[r, o] = -2.0
            top = np.argpartition(-sims, kk - 1, axis=1)[:, :kk]
            for r in range(sims.shape[0]):
                row = start + r
                for o in top[r]:
                    s = float(sims[r, o])
                    if s >= threshold - eps:
                        a, b = sorted((ids[row], ids[int(o)]))
                        found[(a, b)] = max(found.get((a, b), -1.0), s)
    elif len(ids) <= PURE_PYTHON_SIMILAR_MAX:
        unit: List[List[float]] = []
        for i in ids:
            v = embeddings[i]
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            unit.append([x / n for x in v])
        for row in range(len(ids)):
            cands = []
            for o in range(len(ids)):
                if o == row:
                    continue
                pair = tuple(sorted((ids[row], ids[o])))
                if pair in edge_pairs:
                    continue
                s = sum(x * y for x, y in zip(unit[row], unit[o]))
                if s >= threshold - eps:
                    cands.append((s, o))
            cands.sort(key=lambda t: (-t[0], ids[t[1]]))
            for s, o in cands[:SIMILAR_PER_NODE]:
                a, b = sorted((ids[row], ids[o]))
                found[(a, b)] = max(found.get((a, b), -1.0), s)
    else:
        logger.warning("brain map: numpy missing, skipping similar links for %d nodes", len(ids))
    ranked = sorted(found.items(), key=lambda kv: (-kv[1], kv[0]))[:cap]
    return [(a, b, s) for (a, b), s in ranked]


# -- the public builders ---------------------------------------------------------------


def _public_node(n: Dict[str, Any], pos: Optional[List[float]]) -> Dict[str, Any]:
    x, y, z = pos or [0.0, 0.0, 0.0]
    out = {
        "id": n["id"],
        "namespace": n["namespace"],
        "type": n["type"],
        "label": n["label"],
        "summary": _clip(n["summary"], SUMMARY_CHARS),
        "weight": n["weight"],
        "evidence": n["evidence"],
        "active": n["active"],
        "updated_at": _iso(n["updated_at"]),
        "x": x,
        "y": y,
        "z": z,
    }
    if n.get("origin") in (ORIGIN_CONVERSATION, ORIGIN_TOOL_FINDING):
        out["origin"] = n["origin"]  # private: learned from a chat / found with tools
    if n.get("kind"):
        out["kind"] = n["kind"]  # entities: person, project, organisation, ...
    if n.get("team_id"):
        out["team_id"] = n["team_id"]  # a note shared by a team the caller belongs to
        out["team_name"] = n.get("team_name") or ""
    if n.get("retired"):
        out["retired"] = True  # a self view Sparky retired (shown like a pending one)
    return out


def _layout_and_links(
    kept: Dict[str, Dict[str, Any]],
    edges: List[Dict[str, Any]],
    embeddings: Dict[str, List[float]],
    threshold: float,
) -> Dict[str, Any]:
    positions = compute_positions(list(kept), embeddings, edges)
    pairs = {tuple(sorted((e["source"], e["target"]))) for e in edges}
    similar = compute_similar(embeddings, pairs, len(kept), threshold)
    links: List[Dict[str, Any]] = [
        {
            "id": e["id"],
            "source": e["source"],
            "target": e["target"],
            "kind": "edge",
            "relation": e["relation"],
            "weight": round(e["weight"], 4),
            "relevance": e["relevance"],
            "similarity": e["similarity"],
        }
        for e in edges
    ]
    links += [
        {
            "id": f"s:{a}:{b}",
            "source": a,
            "target": b,
            "kind": "similar",
            "relation": "",
            # Computed, not stored: relevance from the similarity alone, on the
            # same 0..1 scale as stored edges (see relevance.similar_relevance).
            "weight": round(_relevance.similar_relevance(s), 4),
            "relevance": round(_relevance.similar_relevance(s), 4),
            "similarity": round(max(0.0, min(1.0, s)), 4),
        }
        for a, b, s in similar
    ]
    return {"positions": positions, "links": links}


async def build_graph(
    store: Any, user_id: str, admin: bool, namespaces: Sequence[str], limit: int,
    include_episodes: bool = False,
    include_documents: bool = False,
) -> Dict[str, Any]:
    limit = max(1, min(MAX_LIMIT, int(limit)))
    nodes, edges, total = await load_visible(
        store, user_id, admin, namespaces, limit, include_episodes, include_documents
    )
    doc_ids = {i for i, n in nodes.items() if n["type"] == DOCUMENT_NODE_TYPE}
    ranked = sorted(
        (n for i, n in nodes.items() if i not in doc_ids), key=lambda n: (-n["rank"], n["id"])
    )
    kept = {n["id"]: n for n in ranked[:limit]}
    # documents are exempt from the limit; they get computed similar links like any node
    kept.update({i: nodes[i] for i in doc_ids})
    truncated = total > len(kept)
    kept_edges = [e for e in edges if e["source"] in kept and e["target"] in kept]
    embeddings = await load_embeddings(store, list(kept))
    laid = await asyncio.to_thread(
        _layout_and_links, kept, kept_edges, embeddings, sim_threshold()
    )
    ordered = sorted(kept.values(), key=lambda n: (-n["weight"], n["id"]))
    by_ns = {ns: 0 for ns in namespaces}
    by_type: Dict[str, int] = {}
    for n in ordered:
        by_ns[n["namespace"]] = by_ns.get(n["namespace"], 0) + 1
        by_type[n["type"]] = by_type.get(n["type"], 0) + 1
    return {
        "nodes": [_public_node(n, laid["positions"].get(n["id"])) for n in ordered],
        "links": laid["links"],
        "stats": {
            "nodes": len(ordered),
            "total_in_scope": max(total, len(ordered)),
            "links": len(laid["links"]),
            "by_namespace": by_ns,
            "by_type": by_type,
            "truncated": truncated,
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


async def _team_ids(store: Any, user_id: str) -> List[str]:
    async with store.session() as s:
        rows = await s.execute(
            text("SELECT team_id FROM team_members WHERE user_id = :u"), {"u": user_id}
        )
        return [str(r[0]) for r in rows]


async def get_graph(
    store: Any,
    user_id: str,
    admin: bool,
    namespaces: Sequence[str],
    limit: int,
    redis_client: Any = None,
    include_episodes: bool = False,
    include_documents: bool = False,
) -> Dict[str, Any]:
    """``build_graph`` behind a short per-user Redis cache (never shared across users)."""
    namespaces = [ns for ns in NAMESPACES if ns in set(namespaces)]
    limit = max(1, min(MAX_LIMIT, int(limit)))
    ttl = cache_ttl()
    key = None
    client = None
    if ttl > 0 and not include_documents:  # uploads do not bump the cache version
        try:
            client = redis_client or _redis()
            teams = await _team_ids(store, user_id)
            key = await asyncio.to_thread(
                _cache_key, client, user_id, admin, namespaces, limit, include_episodes, teams
            )
            raw = await asyncio.to_thread(client.get, key)
            if raw:
                return json.loads(raw)
        except Exception:
            logger.warning("brain map cache read failed", exc_info=True)
            key = None
    body = await build_graph(
        store, user_id, admin, namespaces, limit, include_episodes, include_documents
    )
    if key and client is not None:
        try:
            await asyncio.to_thread(client.setex, key, ttl, json.dumps(body))
        except Exception:
            logger.warning("brain map cache write failed", exc_info=True)
    return body


def _sources(provenance: Any) -> List[Dict[str, str]]:
    prov = provenance if isinstance(provenance, dict) else {}
    urls: List[str] = list(prov.get("source_urls") or [])
    for entry in prov.get("sources") or []:
        if isinstance(entry, dict):
            urls += list(entry.get("source_urls") or [])
    out: List[Dict[str, str]] = []
    seen = set()
    for url in urls:
        if not isinstance(url, str) or url in seen:
            continue
        seen.add(url)
        try:
            parts = urlsplit(url)
            host = parts.hostname
        except ValueError:
            continue
        if parts.scheme not in ("http", "https") or not host:
            continue
        out.append({"url": url, "title": host})
        if len(out) >= MAX_SOURCES:
            break
    return out


def can_forget(node: Dict[str, Any], admin: bool) -> bool:
    if node["namespace"] == "persona":  # only the caller's own nodes are loaded
        return node["type"] in PERSONA_NODE_TYPES
    if node["namespace"] == "domain":  # only the caller's own private nodes are loaded
        return node.get("origin") in (ORIGIN_CONVERSATION, ORIGIN_TOOL_FINDING)
    if node["namespace"] == SELF_NAMESPACE:  # only the caller's own nodes are loaded
        return True
    return False


async def _similar_neighbors(
    store: Any, user_id: str, node_id: uuid.UUID, scope: str, self_ids: List[uuid.UUID],
    skip: set, room: int,
) -> List[Dict[str, Any]]:
    """Up to ``room`` nearest visible nodes (``scope`` or a self id) by embedding, at or above
    the similarity threshold, skipping ``skip`` (already linked by an edge)."""
    if room <= 0:
        return []
    sql = text(
        f"""
        SELECT n.id, CAST(n.namespace AS text) AS ns, n.node_type, n.label,
               n.provenance->'subject'->>'name' AS subject_name,
               1 - (n.embedding <=> t.embedding) AS sim
        FROM kg_nodes n,
             (SELECT embedding FROM kg_nodes WHERE id = :id) t
        WHERE n.id <> :id AND n.embedding IS NOT NULL AND t.embedding IS NOT NULL
          AND (({scope}) OR n.id = ANY(:self_ids))
        ORDER BY n.embedding <=> t.embedding
        LIMIT :lim
        """
    )
    async with store.session() as s:
        rows = (
            await s.execute(
                sql,
                {"id": node_id, "user_id": user_id, "self_ids": self_ids, "lim": room + len(skip) + 1},
            )
        ).mappings().all()
    threshold = sim_threshold()
    out: List[Dict[str, Any]] = []
    for r in rows:
        other = str(r["id"])
        sim = float(r["sim"])
        if other in skip or sim < threshold - 1e-6:
            continue
        out.append(
            {
                "id": other,
                "label": (
                    f"{_clip(r['subject_name'], 80)}: {r['label'] or ''}"
                    if r["ns"] == "persona" and r["subject_name"]
                    else _label(r["ns"], r["node_type"], r["label"])
                ),
                "namespace": r["ns"],
                "type": r["node_type"],
                "kind": "similar",
                "relation": "",
                "direction": "none",
                "weight": _unit(_relevance.similar_relevance(sim)),
                "relevance": _unit(_relevance.similar_relevance(sim)),
                "similarity": _unit(sim),
            }
        )
        if len(out) >= room:
            break
    return out


async def get_node_detail(
    store: Any, user_id: str, admin: bool, node_id: str, include_episodes: bool = False,
    include_documents: bool = False,
) -> Optional[Dict[str, Any]]:
    """Detail for one visible node, or None (unknown, malformed or not visible).

    Loads only the node, its edges and a pgvector nearest-neighbour lookup
    restricted to the caller's visible set; no layout is computed, so ``x``,
    ``y`` and ``z`` are always 0 here (the graph response owns the layout).
    """
    try:
        parsed = uuid.UUID(node_id)
    except ValueError:
        return None
    me = str(parsed)
    selfs = await _visible_self(store, user_id)
    scope = _scope_predicate(("domain", "persona"), "n", include_episodes)
    if include_documents:
        # visible documents are similar-neighbour candidates too, as on the map
        scope = f"({scope}) OR {_doc_scope('n')}"
        found = await _load_documents(store, user_id, parsed)
        if found:  # a document the caller may read: similar neighbours, no passage text
            r, coll = found[0]
            node = _document_node(r, coll)
            public = _public_node(node, None)
            public["created_at"] = _iso(node["created_at"])
            public["sources"] = []
            neighbors = await _similar_neighbors(
                store, user_id, parsed, scope, _uuid_list(list(selfs)), set(), MAX_NEIGHBORS
            )
            return {
                "node": public, "neighbors": neighbors, "can_forget": False,
                "document": _document_object(r, coll),
            }
    node: Optional[Dict[str, Any]] = None
    prov: Any = None
    if me in selfs:
        node = _self_node(selfs[me])
    else:
        async with store.session() as s:
            r = (
                await s.execute(
                    text(
                        "SELECT n.id, CAST(n.namespace AS text) AS namespace, n.node_type, "
                        "n.label, n.summary, n.created_at, n.updated_at, n.provenance, n.team_id, "
                        "(SELECT t.name FROM teams t WHERE t.id = n.team_id) AS team_name "
                        f"FROM kg_nodes n WHERE n.id = :id AND ({scope})"
                    ),
                    {"id": parsed, "user_id": user_id},
                )
            ).mappings().first()
        if r is not None:
            prov = r["provenance"]
            label = _label(r["namespace"], r["node_type"], r["label"])
            summary = r["summary"] or ""
            subject = (prov or {}).get("subject") if isinstance(prov, dict) else None
            if r["namespace"] == "persona" and isinstance(subject, dict) and subject.get("name"):
                label, summary = _third_party(label, summary, subject["name"])
            node = {
                "id": me,
                "namespace": r["namespace"],
                "type": r["node_type"],
                "label": label,
                "summary": summary,
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
                "evidence": 0,
                "active": True,
                "degree": 0,
            }
            if (
                r["namespace"] == "domain"
                and isinstance(prov, dict)
                and prov.get("origin") == ORIGIN_CONVERSATION
            ):
                node["origin"] = ORIGIN_CONVERSATION
                node["speaker"] = prov.get("speaker")
            elif (
                r["namespace"] == "domain"
                and r["node_type"] == "finding"
                and isinstance(prov, dict)
                and prov.get("origin") == ORIGIN_TOOL_FINDING
            ):
                node["origin"] = ORIGIN_TOOL_FINDING
            if r["team_id"]:
                node["team_id"] = r["team_id"]
                node["team_name"] = r["team_name"] or ""
            if r["node_type"] == ENTITY_NODE_TYPE and isinstance(prov, dict):
                ent = prov.get("entity") if isinstance(prov.get("entity"), dict) else {}
                node["kind"] = ent.get("kind") or "other"
                node["aliases"] = [
                    _clip(a, 80) for a in (ent.get("aliases") or []) if isinstance(a, str)
                ][:10]
                node["label"] = ent.get("canonical") or node["label"]
    if node is None:
        return None

    self_ids = _uuid_list(list(selfs))
    esql = text(
        f"""
        SELECT e.id, e.source_id, e.target_id, e.relation, e.weight, e.evidence_count,
               o.id AS oid, CAST(o.namespace AS text) AS ons, o.node_type AS otype,
               o.label AS olabel, o.provenance->'subject'->>'name' AS osubject,
               {_relevance.relevance_sql("e", "s", "o")} AS relevance,
               {_relevance.similarity_sql("s", "o")} AS similarity
        FROM kg_edges e
        JOIN kg_nodes o ON o.id = CASE WHEN e.source_id = :id THEN e.target_id ELSE e.source_id END
        JOIN kg_nodes s ON s.id = :id
        WHERE (e.source_id = :id OR e.target_id = :id) AND e.source_id <> e.target_id
          AND (({_scope_predicate(("domain", "persona"), "o", include_episodes)}) OR o.id = ANY(:self_ids))
        """
    )
    async with store.session() as s:
        erows = (
            await s.execute(esql, {"id": parsed, "user_id": user_id, "self_ids": self_ids})
        ).mappings().all()
    edge_rows = sorted(
        erows, key=lambda r: (-_unit(r["relevance"]), str(r["id"]))
    )
    out: List[Dict[str, Any]] = []
    linked = set()
    for r in edge_rows:
        other = str(r["oid"])
        if (
            r["relation"] in SELF_LINK_RELATIONS
            and r["ons"] == SELF_NAMESPACE
            and me in selfs
            and not (selfs[me].get("active") and selfs.get(other, {}).get("active"))
        ):
            continue  # a link to a pending, hidden or retired view is not shown
        linked.add(other)
        node["degree"] += 1
        if node["namespace"] != SELF_NAMESPACE:
            node["evidence"] = max(node["evidence"], int(r["evidence_count"] or 0))
        out.append(
            {
                "id": other,
                "label": (
                    f"{_clip(r['osubject'], 80)}: {r['olabel'] or ''}"
                    if r["ons"] == "persona" and r["osubject"]
                    else _label(r["ons"], r["otype"], r["olabel"])
                ),
                "namespace": r["ons"],
                "type": r["otype"],
                "kind": "edge",
                "relation": r["relation"] or "",
                "direction": "out" if str(r["source_id"]) == me else "in",
                "weight": round(max(0.0, min(1.0, float(r["weight"] or 0.0) / EDGE_WEIGHT_MAX)), 4),
                "relevance": _unit(r["relevance"]),
                "similarity": None if r["similarity"] is None else _unit(r["similarity"]),
            }
        )
    cap = MAX_ENTITY_NEIGHBORS if node.get("kind") else MAX_NEIGHBORS
    out = out[:cap]
    out += await _similar_neighbors(
        store, user_id, parsed, scope, self_ids, linked, cap - len(out)
    )
    if node["namespace"] == "persona" and node["type"] != "user":
        node["active"] = node["evidence"] >= persona_min_evidence()
    node["weight"] = await _relative_weight(store, user_id, selfs, node, include_episodes)
    sources = _sources(prov) if node["namespace"] == "domain" else []
    public = _public_node(node, None)
    public["summary"] = node["summary"]
    public["created_at"] = _iso(node["created_at"])
    public["sources"] = sources
    if node.get("origin") == ORIGIN_CONVERSATION:
        public["origin"] = ORIGIN_CONVERSATION
        public["speaker"] = node.get("speaker") or "user"
        public["uncited"] = True
    elif node.get("origin") == ORIGIN_TOOL_FINDING:
        # found by the agent with tools: private, no speaker, not verified
        public["origin"] = ORIGIN_TOOL_FINDING
        public["uncited"] = True
        public["unverified"] = True
    if node.get("kind"):
        public["kind"] = node["kind"]
        public["aliases"] = node.get("aliases") or []
    if node.get("team_id"):
        public["team_id"] = node["team_id"]
        public["team_name"] = node.get("team_name") or ""
        public["sources"] = _sources(prov)
    return {"node": public, "neighbors": out, "can_forget": can_forget(node, admin)}


async def _relative_weight(
    store: Any, user_id: str, selfs: Dict[str, Dict[str, Any]], node: Dict[str, Any],
    include_episodes: bool = False,
) -> float:
    """The node's weight relative to the heaviest visible node (as in the graph)."""
    mine = _raw_score(node["evidence"], node["degree"], node["updated_at"])
    top = max([mine] + [_raw_score(int(r.get("evidence_count") or 0), 0, r["updated_at"])
                        for r in selfs.values()])
    cte = _scored_cte(("domain", "persona"), include_episodes)
    sql = text(
        cte
        + f"""
        SELECT {_SCORE_SQL} AS score FROM vis v LEFT JOIN deg d ON d.nid = v.id
        ORDER BY score DESC LIMIT 1
        """
    )
    async with store.session() as s:
        best = (await s.execute(sql, {"user_id": user_id})).scalar()
    top = max(top, float(best or 0.0))
    return round(mine / top, 4) if top > 0 else 0.0
