"""Team knowledge: notes a team shares with its members (migration 031).

A team note is a ``kg_nodes`` row with ``team_id`` set, namespace ``domain``, ``node_type``
``team_note`` and ``user_id = 'team:<team_id>'``. The AUTHOR is ``provenance.author_id``.

Why the owner is not the author: every private-scope query of the store matches
``user_id = :user_id`` and every shared-scope query ``user_id IS NULL``. A team note matches
neither, ever, so the background compiler, entity resolution, the merge judge, retention and the
user's own forget/delete paths cannot reach it by accident; and an author's private notes can
never be read through the team clause. The only way to read a team note is the explicit
``team_id IN (SELECT team_id FROM team_members WHERE user_id = :user_id)`` clause below (and the
copy of it in ``brain._scope_predicate``), evaluated at query time so a removed member loses
access with the next query. Site admins read nothing here unless they are members.

Writes are explicit only: the REST routes (``routes/team_knowledge.py``) and the agent tool
(``note_team_knowledge``) call ``create_team_note`` / ``update_team_note`` / ``delete_team_note``
after their own permission checks. Nothing in the compiler, retention or maintenance calls them.
A ``kg_edges`` row never connects a team note to a node of another scope (DB trigger; and the
store's ``upsert_edge`` refuses first with a readable error).
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import text

TEAM_NOTE_TYPE = "team_note"
TEAM_NOTE_ORIGIN = "team"
TEAM_OWNER_PREFIX = "team:"
MAX_TITLE_CHARS = 200
MAX_TEXT_CHARS = 2000
MAX_SOURCES = 5
MAX_NOTES_PER_TEAM = 500
DELETED_USER = "deleted user"

# Rows visible to ``:user_id`` through CURRENT membership. ``n`` is the kg_nodes alias.
MEMBER_CLAUSE = (
    "n.team_id IN (SELECT tm.team_id FROM team_members tm WHERE tm.user_id = :user_id)"
)

_COLS = (
    "n.id, n.team_id, t.name AS team_name, n.label, n.summary, n.provenance, "
    "n.created_at, n.updated_at, n.provenance->>'author_id' AS author_id, "
    "u.username AS author_name"
)
_FROM = (
    "FROM kg_nodes n JOIN teams t ON t.id = n.team_id "
    "LEFT JOIN users u ON u.id = n.provenance->>'author_id'"
)


def owner_of(team_id: str) -> str:
    return f"{TEAM_OWNER_PREFIX}{team_id}"


def is_team_note(node: Any) -> bool:
    return isinstance(node, dict) and bool(node.get("team_id")) and node.get("node_type") == TEAM_NOTE_TYPE


def _row(r: Any) -> Dict[str, Any]:
    out = dict(r)
    prov = out.get("provenance")
    if isinstance(prov, str):
        try:
            prov = json.loads(prov)
        except ValueError:
            prov = {}
    out["provenance"] = prov if isinstance(prov, dict) else {}
    out["author"] = out.get("author_name") or DELETED_USER
    out["node_type"] = TEAM_NOTE_TYPE
    out["namespace"] = "domain"
    out["sources"] = [u for u in out["provenance"].get("source_urls") or [] if isinstance(u, str)]
    return out


def _clean_sources(sources: Optional[Sequence[str]]) -> List[str]:
    out: List[str] = []
    for s in sources or []:
        s = " ".join(str(s).split())
        if not s.lower().startswith(("http://", "https://")):
            continue  # only web links are kept, whoever sent them
        if s and s not in out:
            out.append(s[:500])
    return out[:MAX_SOURCES]


class TeamNoteError(ValueError):
    """A team-note write that is refused (limit reached, unknown note, ...)."""


class TeamNotesMixin:
    """Team-note persistence, mixed into ``KGStore`` (uses its ``session``)."""

    async def team_ids_of(self, user_id: str, *, session: Any = None) -> List[str]:
        async with self.session(session) as s:
            rows = await s.execute(
                text("SELECT team_id FROM team_members WHERE user_id = :u ORDER BY team_id"),
                {"u": user_id},
            )
            return [str(r[0]) for r in rows]

    async def team_note_rights(self, user_id: str, team_id: str, *, session: Any = None) -> Dict[str, bool]:
        """``{member, write}`` of ``user_id`` in ``team_id`` from the CURRENT rows. A site admin
        who is not a member is neither: team notes are members-only."""
        from services.teams import get_membership, role_permissions

        async with self.session(session) as s:
            found = await get_membership(s, team_id, user_id)
        if found is None:
            return {"member": False, "write": False}
        return {"member": True, "write": "team.knowledge.write" in role_permissions(found[1])}

    async def team_by_ref(self, user_id: str, ref: str, *, session: Any = None) -> Optional[Dict[str, str]]:
        """A team of ``user_id`` named by id, slug or name (case-insensitive); None if none or
        ambiguous."""
        ref = " ".join((ref or "").split())
        if not ref:
            return None
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT t.id, t.name FROM teams t JOIN team_members tm ON tm.team_id = t.id "
                        "WHERE tm.user_id = :u AND (t.id = :r OR lower(t.slug) = lower(:r) "
                        "OR lower(t.name) = lower(:r))"
                    ),
                    {"u": user_id, "r": ref},
                )
            ).mappings().all()
        return dict(rows[0]) if len(rows) == 1 else None

    # -- writes ----------------------------------------------------------------------------

    async def create_team_note(
        self,
        team_id: str,
        author_id: str,
        title: str,
        body: str,
        embedding: Optional[Sequence[float]],
        sources: Optional[Sequence[str]] = None,
        *,
        session: Any = None,
    ) -> uuid.UUID:
        from knowledge_graph.store import SUMMARY_CAP, vector_literal

        prov = {"origin": TEAM_NOTE_ORIGIN, "author_id": author_id, "source_urls": _clean_sources(sources)}
        async with self.session(session) as s:
            count = (
                await s.execute(text("SELECT count(*) FROM kg_nodes WHERE team_id = :t"), {"t": team_id})
            ).scalar_one()
            if int(count) >= MAX_NOTES_PER_TEAM:
                raise TeamNoteError(f"the team already holds {MAX_NOTES_PER_TEAM} notes, the limit")
            return (
                await s.execute(
                    text(
                        "INSERT INTO kg_nodes (namespace, node_type, label, summary, embedding, "
                        "provenance, user_id, team_id) VALUES (CAST('domain' AS kg_namespace), "
                        "'team_note', :label, :summary, CAST(:embedding AS vector), "
                        "CAST(:prov AS jsonb), :owner, :team) RETURNING id"
                    ),
                    {
                        "label": title,
                        "summary": (body or "")[:SUMMARY_CAP],
                        "embedding": vector_literal(embedding) if embedding is not None else None,
                        "prov": json.dumps(prov),
                        "owner": owner_of(team_id),
                        "team": team_id,
                    },
                )
            ).scalar_one()

    async def update_team_note(
        self,
        team_id: str,
        note_id: uuid.UUID,
        editor_id: str,
        title: Optional[str] = None,
        body: Optional[str] = None,
        embedding: Optional[Sequence[float]] = None,
        sources: Optional[Sequence[str]] = None,
        *,
        session: Any = None,
    ) -> bool:
        from knowledge_graph.store import SUMMARY_CAP, vector_literal

        async with self.session(session) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT label, summary, provenance FROM kg_nodes WHERE id = :id "
                        "AND team_id = :t AND node_type = 'team_note' FOR UPDATE"
                    ),
                    {"id": note_id, "t": team_id},
                )
            ).mappings().first()
            if row is None:
                return False
            prov = row["provenance"] if isinstance(row["provenance"], dict) else json.loads(row["provenance"] or "{}")
            prov["edited_by"] = editor_id
            if sources is not None:
                prov["source_urls"] = _clean_sources(sources)
            await s.execute(
                text(
                    "UPDATE kg_nodes SET label = :label, summary = :summary, "
                    "embedding = CASE WHEN CAST(:embedding AS text) IS NULL THEN embedding "
                    "ELSE CAST(:embedding AS vector) END, "
                    "provenance = CAST(:prov AS jsonb), updated_at = now() "
                    "WHERE id = :id AND team_id = :t"
                ),
                {
                    "label": title if title is not None else row["label"],
                    "summary": (body if body is not None else row["summary"] or "")[:SUMMARY_CAP],
                    "embedding": vector_literal(embedding) if embedding is not None else None,
                    "prov": json.dumps(prov),
                    "id": note_id,
                    "t": team_id,
                },
            )
            return True

    async def delete_team_note(self, team_id: str, note_id: uuid.UUID, *, session: Any = None) -> bool:
        async with self.session(session) as s:
            res = await s.execute(
                text("DELETE FROM kg_nodes WHERE id = :id AND team_id = :t AND node_type = 'team_note'"),
                {"id": note_id, "t": team_id},
            )
            return bool(res.rowcount)

    # -- reads (members only) --------------------------------------------------------------

    async def get_team_note(
        self, note_id: uuid.UUID, user_id: str, *, session: Any = None
    ) -> Optional[Dict[str, Any]]:
        """The note, if ``user_id`` is a CURRENT member of its team; else None."""
        if not user_id:
            return None
        async with self.session(session) as s:
            r = (
                await s.execute(
                    text(f"SELECT {_COLS} {_FROM} WHERE n.id = :id AND {MEMBER_CLAUSE}"),
                    {"id": note_id, "user_id": user_id},
                )
            ).mappings().first()
        return _row(r) if r else None

    async def list_team_notes(
        self,
        user_id: str,
        team_id: Optional[str] = None,
        *,
        query: str = "",
        limit: int = 100,
        offset: int = 0,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        if not user_id:
            return []
        params: Dict[str, Any] = {
            "user_id": user_id, "limit": max(1, min(int(limit), 500)), "offset": max(0, int(offset)),
        }
        where = f"n.node_type = 'team_note' AND {MEMBER_CLAUSE}"
        if team_id:
            where += " AND n.team_id = :team"
            params["team"] = team_id
        q = " ".join((query or "").split())
        if q:
            where += " AND (n.label ILIKE :q OR n.summary ILIKE :q)"
            params["q"] = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        f"SELECT {_COLS} {_FROM} WHERE {where} "
                        "ORDER BY n.updated_at DESC, n.id LIMIT :limit OFFSET :offset"
                    ),
                    params,
                )
            ).mappings().all()
        return [_row(r) for r in rows]

    async def search_team_notes(
        self,
        user_id: str,
        embedding: Sequence[float],
        *,
        k: int = 5,
        min_similarity: float = 0.0,
        team_id: Optional[str] = None,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Top-k team notes by similarity among the teams ``user_id`` CURRENTLY belongs to."""
        from knowledge_graph.store import vector_literal

        if not user_id:
            return []
        params: Dict[str, Any] = {
            "user_id": user_id,
            "embedding": vector_literal(embedding),
            "min_similarity": min_similarity,
            "limit": max(1, int(k)),
        }
        extra = ""
        if team_id:
            extra = " AND n.team_id = :team"
            params["team"] = team_id
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        f"SELECT {_COLS}, 1 - (n.embedding <=> CAST(:embedding AS vector)) AS similarity "
                        f"{_FROM} WHERE n.node_type = 'team_note' AND {MEMBER_CLAUSE}{extra} "
                        "AND n.embedding IS NOT NULL "
                        "AND 1 - (n.embedding <=> CAST(:embedding AS vector)) >= :min_similarity "
                        "ORDER BY similarity DESC LIMIT :limit"
                    ),
                    params,
                )
            ).mappings().all()
        return [_row(r) for r in rows]

    async def team_note_neighbors(
        self, note_id: uuid.UUID, user_id: str, *, limit: int = 10, session: Any = None
    ) -> List[Dict[str, Any]]:
        """Notes linked to a team note, only those the reader may see: the edge trigger already
        keeps a team note's links inside its team; the member clause is applied again here."""
        if not user_id:
            return []
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        f"SELECT {_COLS}, e.relation FROM kg_edges e "
                        "JOIN kg_nodes src ON src.id = :id AND src.team_id IS NOT NULL "
                        "JOIN kg_nodes n ON n.id = CASE WHEN e.source_id = :id THEN e.target_id "
                        "ELSE e.source_id END "
                        "JOIN teams t ON t.id = n.team_id "
                        "LEFT JOIN users u ON u.id = n.provenance->>'author_id' "
                        "WHERE (e.source_id = :id OR e.target_id = :id) "
                        f"AND n.team_id = src.team_id AND {MEMBER_CLAUSE} "
                        "ORDER BY e.weight DESC, n.label LIMIT :limit"
                    ),
                    {"id": note_id, "user_id": user_id, "limit": limit},
                )
            ).mappings().all()
        return [_row(r) for r in rows]

    async def link_team_notes(
        self, team_id: str, a: uuid.UUID, b: uuid.UUID, relation: str = "RELATES_TO",
        *, session: Any = None,
    ) -> bool:
        """Link two notes of ``team_id`` (both must belong to it)."""
        if a == b:
            return False
        async with self.session(session) as s:
            n = (
                await s.execute(
                    text("SELECT count(*) FROM kg_nodes WHERE id = ANY(:ids) AND team_id = :t"),
                    {"ids": [a, b], "t": team_id},
                )
            ).scalar_one()
            if int(n) != 2:
                return False
            await self.upsert_edge(a, b, "domain", relation, {"origin": TEAM_NOTE_ORIGIN}, session=s)
            return True

    async def check_edge_teams(self, source_id: Any, target_id: Any, *, session: Any) -> None:
        """Refuse an edge whose ends are not in the same team (or both in none)."""
        rows = (
            await session.execute(
                text("SELECT id, team_id FROM kg_nodes WHERE id = ANY(CAST(:ids AS uuid[]))"),
                {"ids": [str(source_id), str(target_id)]},
            )
        ).mappings().all()
        teams = {str(r["id"]): r["team_id"] for r in rows}
        if teams.get(str(source_id)) != teams.get(str(target_id)):
            raise ValueError(
                "an edge may not connect a team note to a node outside its team"
            )
