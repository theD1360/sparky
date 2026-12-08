"""SQL access layer for the user's own skills (tables ``user_skills`` / ``user_skill_files``).

Every method takes the ``user_id`` and puts it in the SQL ``WHERE``: nothing here can read
or change another user's skill. A skill is addressed by ``(user_id, name)``; ids never leave
this module. All SQL uses bound parameters. PostgreSQL only (see migration 025).
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

logger = logging.getLogger(__name__)


class SkillNameTaken(Exception):
    """The user already has a skill with this name."""


def _row(r: Any) -> Dict[str, Any]:
    return dict(r)


class SkillStore:
    """Reads and writes one user's skills. ``db_manager`` is a ``DatabaseManager``."""

    def __init__(self, db_manager: Any) -> None:
        self.db_manager = db_manager

    # -- reads --------------------------------------------------------------------

    async def list_skills(self, user_id: str) -> List[Dict[str, Any]]:
        """The user's skills by name: name, description, enabled, source, source_ref,
        allow_unattended, version, created_at, updated_at, files (count), bytes (total)."""
        sql = text(
            """
            SELECT s.name, s.description, s.enabled, s.source, s.source_ref,
                   s.allow_unattended, s.version, s.created_at, s.updated_at,
                   count(f.path) AS files, COALESCE(sum(f.size), 0) AS bytes
            FROM user_skills s
            LEFT JOIN user_skill_files f ON f.skill_id = s.id
            WHERE s.user_id = :user_id
            GROUP BY s.id
            ORDER BY s.name
            """
        )
        async with self.db_manager.get_session() as s:
            rows = (await s.execute(sql, {"user_id": user_id})).mappings().all()
        return [_row(r) for r in rows]

    async def get_skill(self, user_id: str, name: str) -> Optional[Dict[str, Any]]:
        for row in await self.list_skills(user_id):
            if row["name"] == name:
                return row
        return None

    async def list_files(self, user_id: str, name: str) -> Optional[List[Dict[str, Any]]]:
        """``[{path, size}]`` of one skill, or None when the user has no such skill."""
        sql = text(
            """
            SELECT f.path, f.size, f.sha256
            FROM user_skills s JOIN user_skill_files f ON f.skill_id = s.id
            WHERE s.user_id = :user_id AND s.name = :name
            ORDER BY f.path COLLATE "C"
            """
        )
        async with self.db_manager.get_session() as s:
            if await self._skill_id(s, user_id, name) is None:
                return None
            rows = (await s.execute(sql, {"user_id": user_id, "name": name})).mappings().all()
        return [_row(r) for r in rows]

    async def get_file(self, user_id: str, name: str, path: str) -> Optional[bytes]:
        sql = text(
            """
            SELECT f.content
            FROM user_skills s JOIN user_skill_files f ON f.skill_id = s.id
            WHERE s.user_id = :user_id AND s.name = :name AND f.path = :path
            """
        )
        async with self.db_manager.get_session() as s:
            row = (await s.execute(sql, {"user_id": user_id, "name": name, "path": path})).first()
        return bytes(row[0]) if row else None

    async def load_enabled(self, user_id: str, *, unattended: bool = False) -> Dict[str, Dict[str, Any]]:
        """Everything the agent may read: ``{name: {"files": {path: bytes}, "updated_at": dt}}``
        for the user's ENABLED skills (``unattended``: only those allowed in scheduled tasks)."""
        sql = text(
            """
            SELECT s.name, s.updated_at, f.path, f.content
            FROM user_skills s JOIN user_skill_files f ON f.skill_id = s.id
            WHERE s.user_id = :user_id AND s.enabled
              AND (NOT :unattended OR s.allow_unattended)
            ORDER BY s.name, f.path COLLATE "C"
            """
        )
        out: Dict[str, Dict[str, Any]] = {}
        async with self.db_manager.get_session() as s:
            rows = (
                await s.execute(sql, {"user_id": user_id, "unattended": bool(unattended)})
            ).mappings().all()
        for r in rows:
            entry = out.setdefault(r["name"], {"files": {}, "updated_at": r["updated_at"]})
            entry["files"][r["path"]] = bytes(r["content"])
        return out

    async def count_enabled(self, user_id: str) -> int:
        async with self.db_manager.get_session() as s:
            return int(
                (
                    await s.execute(
                        text("SELECT count(*) FROM user_skills WHERE user_id = :u AND enabled"),
                        {"u": user_id},
                    )
                ).scalar()
                or 0
            )

    # -- writes -------------------------------------------------------------------

    @staticmethod
    async def _skill_id(s: Any, user_id: str, name: str) -> Optional[Any]:
        row = (
            await s.execute(
                text("SELECT id FROM user_skills WHERE user_id = :u AND name = :n"),
                {"u": user_id, "n": name},
            )
        ).first()
        return row[0] if row else None

    @staticmethod
    async def _put_files(s: Any, skill_id: Any, files: Dict[str, bytes]) -> None:
        await s.execute(text("DELETE FROM user_skill_files WHERE skill_id = :id"), {"id": skill_id})
        for path, content in files.items():
            await s.execute(
                text(
                    "INSERT INTO user_skill_files (skill_id, path, content, size, sha256) "
                    "VALUES (:id, :path, :content, :size, :sha)"
                ),
                {
                    "id": skill_id,
                    "path": path,
                    "content": content,
                    "size": len(content),
                    "sha": hashlib.sha256(content).hexdigest(),
                },
            )

    async def create_skill(
        self,
        user_id: str,
        *,
        name: str,
        description: str,
        files: Dict[str, bytes],
        source: str,
        source_ref: str = "",
    ) -> None:
        """Add a skill, DISABLED. ``SkillNameTaken`` when the user already has this name."""
        try:
            async with self.db_manager.get_session() as s:
                row = (
                    await s.execute(
                        text(
                            "INSERT INTO user_skills (user_id, name, description, enabled, source, source_ref) "
                            "VALUES (:u, :n, :d, false, :src, :ref) RETURNING id"
                        ),
                        {"u": user_id, "n": name, "d": description, "src": source, "ref": source_ref},
                    )
                ).first()
                await self._put_files(s, row[0], files)
        except IntegrityError:
            raise SkillNameTaken(name) from None

    async def replace_skill(
        self,
        user_id: str,
        name: str,
        *,
        description: str,
        files: Dict[str, bytes],
        source_ref: Optional[str] = None,
        disable: bool = False,
    ) -> bool:
        """Replace a skill's description and files (version + 1). False when not the user's.
        ``source_ref`` also changes where it is recorded to come from; ``disable`` switches it
        off (an updated third-party skill is reviewed again)."""
        async with self.db_manager.get_session() as s:
            skill_id = await self._skill_id(s, user_id, name)
            if skill_id is None:
                return False
            await s.execute(
                text(
                    "UPDATE user_skills SET description = :d, version = version + 1, updated_at = now(), "
                    "source_ref = COALESCE(:ref, source_ref), enabled = enabled AND NOT :off "
                    "WHERE id = :id AND user_id = :u"
                ),
                {"d": description, "id": skill_id, "u": user_id, "ref": source_ref, "off": bool(disable)},
            )
            await self._put_files(s, skill_id, files)
        return True

    async def set_flags(
        self,
        user_id: str,
        name: str,
        *,
        enabled: Optional[bool] = None,
        allow_unattended: Optional[bool] = None,
    ) -> bool:
        """Set ``enabled`` / ``allow_unattended`` of one of the user's skills; False when not theirs."""
        sets = []
        params: Dict[str, Any] = {"u": user_id, "n": name}
        if enabled is not None:
            sets.append("enabled = :enabled")
            params["enabled"] = bool(enabled)
        if allow_unattended is not None:
            sets.append("allow_unattended = :unat")
            params["unat"] = bool(allow_unattended)
        if not sets:
            return await self.get_skill(user_id, name) is not None
        sql = text(
            f"UPDATE user_skills SET {', '.join(sets)}, updated_at = now() "
            "WHERE user_id = :u AND name = :n"
        )
        async with self.db_manager.get_session() as s:
            result = await s.execute(sql, params)
        return bool(result.rowcount)

    async def delete_skill(self, user_id: str, name: str) -> bool:
        async with self.db_manager.get_session() as s:
            result = await s.execute(
                text("DELETE FROM user_skills WHERE user_id = :u AND name = :n"),
                {"u": user_id, "n": name},
            )
        return bool(result.rowcount)


class ServerSettings:
    """Settings an admin makes for the whole server (table ``server_settings``, migration 026)."""

    DISABLED_KEY = "skills.disabled"

    def __init__(self, db_manager: Any) -> None:
        self.db_manager = db_manager

    async def get(self, key: str, default: Any = None) -> Any:
        async with self.db_manager.get_session() as s:
            row = (
                await s.execute(text("SELECT value FROM server_settings WHERE key = :k"), {"k": key})
            ).first()
        if row is None or row[0] is None:
            return default
        value = row[0]
        if isinstance(value, (str, bytes)):  # the driver may hand JSON over as text
            try:
                return json.loads(value)
            except ValueError:
                return default
        return value

    async def set(self, key: str, value: Any, updated_by: str = "") -> None:
        async with self.db_manager.get_session() as s:
            await s.execute(
                text(
                    "INSERT INTO server_settings (key, value, updated_by, updated_at) "
                    "VALUES (:k, CAST(:v AS jsonb), :by, now()) "
                    "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, "
                    "updated_by = EXCLUDED.updated_by, updated_at = now()"
                ),
                {"k": key, "v": json.dumps(value), "by": updated_by},
            )

    async def get_disabled_skills(self) -> Set[str]:
        """``{"built-in/<name>", "server/<name>"}`` an admin turned off for everyone."""
        value = await self.get(self.DISABLED_KEY, [])
        return {v for v in value if isinstance(v, str)} if isinstance(value, list) else set()

    async def set_disabled_skills(self, keys: Set[str], updated_by: str = "") -> None:
        await self.set(self.DISABLED_KEY, sorted(keys), updated_by)


def iso(value: Any) -> Optional[str]:
    return value.isoformat() if isinstance(value, datetime) else value
