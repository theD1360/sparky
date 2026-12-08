"""SQL access layer for a team's skills (tables ``team_skills`` / ``team_skill_files``).

The team twin of ``store.SkillStore``. Management methods take the ``team_id`` and put it in the
SQL ``WHERE`` (the route has already checked ``team.skills.manage``); the ``*_for_user`` read
methods join ``team_members`` on the user, so they only ever see the skills of the teams the user
belongs to RIGHT NOW. A skill is addressed by ``(team_id, name)``; ids never leave this module.
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .store import SkillNameTaken, _row


class TeamSkillStore:
    def __init__(self, db_manager: Any) -> None:
        self.db_manager = db_manager

    # -- reads for one team (management) -------------------------------------------------

    async def list_skills(self, team_id: str) -> List[Dict[str, Any]]:
        sql = text(
            """
            SELECT s.name, s.description, s.enabled, s.source, s.source_ref, s.allow_unattended,
                   s.version, s.created_by, s.created_at, s.updated_at,
                   count(f.path) AS files, COALESCE(sum(f.size), 0) AS bytes
            FROM team_skills s LEFT JOIN team_skill_files f ON f.skill_id = s.id
            WHERE s.team_id = :t GROUP BY s.id ORDER BY s.name
            """
        )
        async with self.db_manager.get_session() as s:
            rows = (await s.execute(sql, {"t": team_id})).mappings().all()
        return [_row(r) for r in rows]

    async def get_skill(self, team_id: str, name: str) -> Optional[Dict[str, Any]]:
        for row in await self.list_skills(team_id):
            if row["name"] == name:
                return row
        return None

    async def list_files(self, team_id: str, name: str) -> Optional[List[Dict[str, Any]]]:
        sql = text(
            """
            SELECT f.path, f.size, f.sha256
            FROM team_skills s JOIN team_skill_files f ON f.skill_id = s.id
            WHERE s.team_id = :t AND s.name = :n ORDER BY f.path COLLATE "C"
            """
        )
        async with self.db_manager.get_session() as s:
            if await self._skill_id(s, team_id, name) is None:
                return None
            rows = (await s.execute(sql, {"t": team_id, "n": name})).mappings().all()
        return [_row(r) for r in rows]

    async def get_file(self, team_id: str, name: str, path: str) -> Optional[bytes]:
        sql = text(
            """
            SELECT f.content FROM team_skills s JOIN team_skill_files f ON f.skill_id = s.id
            WHERE s.team_id = :t AND s.name = :n AND f.path = :p
            """
        )
        async with self.db_manager.get_session() as s:
            row = (await s.execute(sql, {"t": team_id, "n": name, "p": path})).first()
        return bytes(row[0]) if row else None

    # -- reads for one user (members only) ------------------------------------------------

    async def list_for_user(self, user_id: str) -> List[Dict[str, Any]]:
        """Skills of every team the user belongs to, by team name then skill name: the
        ``list_skills`` fields plus ``team_id``, ``team_name``."""
        sql = text(
            """
            SELECT s.team_id, t.name AS team_name, s.name, s.description, s.enabled, s.source,
                   s.source_ref, s.allow_unattended, s.version, s.created_at, s.updated_at,
                   count(f.path) AS files, COALESCE(sum(f.size), 0) AS bytes
            FROM team_skills s
            JOIN teams t ON t.id = s.team_id
            JOIN team_members tm ON tm.team_id = s.team_id AND tm.user_id = :u
            LEFT JOIN team_skill_files f ON f.skill_id = s.id
            GROUP BY s.id, t.name, t.id ORDER BY lower(t.name), t.id, s.name
            """
        )
        async with self.db_manager.get_session() as s:
            rows = (await s.execute(sql, {"u": user_id})).mappings().all()
        return [_row(r) for r in rows]

    async def load_enabled(self, user_id: str, *, unattended: bool = False) -> Dict[str, Dict[str, Any]]:
        """What the agent may read from the user's teams: ``{name: {"files": {path: bytes},
        "updated_at": dt, "team": name}}`` for ENABLED skills (``unattended``: only those allowed
        in scheduled tasks). Two teams with the same skill name: the team that comes first by
        name (case-insensitive, then id) wins, deterministically."""
        sql = text(
            """
            SELECT t.id AS team_id, t.name AS team_name, s.name, s.updated_at, f.path, f.content
            FROM team_skills s
            JOIN teams t ON t.id = s.team_id
            JOIN team_members tm ON tm.team_id = s.team_id AND tm.user_id = :u
            JOIN team_skill_files f ON f.skill_id = s.id
            WHERE s.enabled AND (NOT :unattended OR s.allow_unattended)
            ORDER BY lower(t.name), t.id, s.name, f.path COLLATE "C"
            """
        )
        async with self.db_manager.get_session() as s:
            rows = (await s.execute(sql, {"u": user_id, "unattended": bool(unattended)})).mappings().all()
        out: Dict[str, Dict[str, Any]] = {}
        owner: Dict[str, str] = {}
        for r in rows:
            if owner.setdefault(r["name"], r["team_id"]) != r["team_id"]:
                continue  # an earlier team (by name) already holds this skill name
            entry = out.setdefault(
                r["name"], {"files": {}, "updated_at": r["updated_at"], "team": r["team_name"]}
            )
            entry["files"][r["path"]] = bytes(r["content"])
        return out

    # -- writes --------------------------------------------------------------------------

    @staticmethod
    async def _skill_id(s: Any, team_id: str, name: str) -> Optional[Any]:
        row = (
            await s.execute(
                text("SELECT id FROM team_skills WHERE team_id = :t AND name = :n"),
                {"t": team_id, "n": name},
            )
        ).first()
        return row[0] if row else None

    @staticmethod
    async def _put_files(s: Any, skill_id: Any, files: Dict[str, bytes]) -> None:
        await s.execute(text("DELETE FROM team_skill_files WHERE skill_id = :id"), {"id": skill_id})
        for path, content in files.items():
            await s.execute(
                text(
                    "INSERT INTO team_skill_files (skill_id, path, content, size, sha256) "
                    "VALUES (:id, :p, :c, :sz, :sha)"
                ),
                {"id": skill_id, "p": path, "c": content, "sz": len(content),
                 "sha": hashlib.sha256(content).hexdigest()},
            )

    async def create_skill(
        self, team_id: str, *, name: str, description: str, files: Dict[str, bytes],
        source: str, source_ref: str = "", created_by: str = "",
    ) -> None:
        """Add a skill, DISABLED. ``SkillNameTaken`` when the team already has this name."""
        try:
            async with self.db_manager.get_session() as s:
                row = (
                    await s.execute(
                        text(
                            "INSERT INTO team_skills (team_id, name, description, enabled, source, "
                            "source_ref, created_by) VALUES (:t, :n, :d, false, :src, :ref, :by) RETURNING id"
                        ),
                        {"t": team_id, "n": name, "d": description, "src": source,
                         "ref": source_ref, "by": created_by},
                    )
                ).first()
                await self._put_files(s, row[0], files)
        except IntegrityError:
            raise SkillNameTaken(name) from None

    async def replace_skill(
        self, team_id: str, name: str, *, description: str, files: Dict[str, bytes],
        source_ref: Optional[str] = None, disable: bool = False,
    ) -> bool:
        async with self.db_manager.get_session() as s:
            skill_id = await self._skill_id(s, team_id, name)
            if skill_id is None:
                return False
            await s.execute(
                text(
                    "UPDATE team_skills SET description = :d, version = version + 1, updated_at = now(), "
                    "source_ref = COALESCE(:ref, source_ref), enabled = enabled AND NOT :off "
                    "WHERE id = :id AND team_id = :t"
                ),
                {"d": description, "id": skill_id, "t": team_id, "ref": source_ref, "off": bool(disable)},
            )
            await self._put_files(s, skill_id, files)
        return True

    async def set_flags(
        self, team_id: str, name: str, *, enabled: Optional[bool] = None,
        allow_unattended: Optional[bool] = None,
    ) -> bool:
        sets: List[str] = []
        params: Dict[str, Any] = {"t": team_id, "n": name}
        if enabled is not None:
            sets.append("enabled = :enabled")
            params["enabled"] = bool(enabled)
        if allow_unattended is not None:
            sets.append("allow_unattended = :unat")
            params["unat"] = bool(allow_unattended)
        if not sets:
            return await self.get_skill(team_id, name) is not None
        async with self.db_manager.get_session() as s:
            result = await s.execute(
                text(f"UPDATE team_skills SET {', '.join(sets)}, updated_at = now() "
                     "WHERE team_id = :t AND name = :n"),
                params,
            )
        return bool(result.rowcount)

    async def delete_skill(self, team_id: str, name: str) -> bool:
        async with self.db_manager.get_session() as s:
            result = await s.execute(
                text("DELETE FROM team_skills WHERE team_id = :t AND name = :n"),
                {"t": team_id, "n": name},
            )
        return bool(result.rowcount)

    async def count(self, team_id: str) -> int:
        async with self.db_manager.get_session() as s:
            return int(
                (await s.execute(text("SELECT count(*) FROM team_skills WHERE team_id = :t"), {"t": team_id})).scalar()
                or 0
            )
