"""Where skills come from, and which of them one user can use.

Four sources, loaded in this order (a later skill with the same name replaces an earlier
one for that user):

* ``built-in``: ``agent/skills/`` in the repository (``SPARKY_BUILTIN_SKILLS_DIR`` overrides it);
* ``server``: ``SPARKY_SKILLS_DIR`` (default ``agent/uploads/skills/server/``), managed by the admin;
* ``team``: the skills of the teams the user belongs to (``sparky.skills.team_store``), managed with
  ``team.skills.manage``; when two of the user's teams have a skill of the same name the team that
  comes first alphabetically (case-insensitive) wins, and Settings shows the conflict;
* ``user``: the user's own skills in Postgres (``sparky.skills.store``).

So a name conflict resolves user > team > server > built-in.

An admin can also turn a built-in or server skill off for everyone (``server_settings``, key
``skills.disabled``): it then disappears from every user's list and from the agent. Scheduled
(unattended) runs see the built-in and server skills that are on, plus the user's own skills
marked ``allow_unattended``.

Per-user choices live in the user's preferences (``skills.disabled``: ``["built-in/name", ...]``
for built-in and server skills; a user's own skill has its ``enabled`` column). Nothing here
trusts a skill's content: names and descriptions are re-validated whenever they are read.

Environment variables (all optional):

``SPARKY_SKILLS_DIR``
    Server skills folder (default ``agent/uploads/skills/server/``). Read-only to the agent.
``SPARKY_SKILLS_MAX``
    Most skills one user can have enabled at once (default 50).
``SPARKY_SKILLS_USER_OVERRIDE``
    ``true`` (default): a user's skill may replace a built-in or server skill of the same
    name for that user. ``false``: such a skill is refused when saved and never loaded.
``SPARKY_SKILLS_PROMPT_CHARS``
    Budget for the skill descriptions in the agent's prompt (default 8000 characters); user
    skills that do not fit (least recently changed first) are left out and flagged in Settings.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from .spec import (
    MAX_FILE_BYTES,
    SKILL_FILE,
    SkillError,
    SkillPackage,
    clean_path,
    parse_skill_md,
    validate_name,
)
from .store import SkillNameTaken, SkillStore
from .team_store import TeamSkillStore

logger = logging.getLogger(__name__)

BUILT_IN = "built-in"
SERVER = "server"
TEAM = "team"
USER = "user"
SOURCES = (BUILT_IN, SERVER, TEAM, USER)
PREF_DISABLED = "skills.disabled"
DEFAULT_MAX_ENABLED = 50
DEFAULT_PROMPT_CHARS = 8000
CACHE_SECONDS = 3.0


class SkillsLimitReached(Exception):
    """The user already has the most enabled skills."""


class OverrideRefused(Exception):
    """A user skill may not replace a built-in or server skill (admin setting)."""


def builtin_skills_dir() -> Path:
    raw = (os.getenv("SPARKY_BUILTIN_SKILLS_DIR") or "").strip()
    if raw:
        return Path(raw)
    # agent/src/sparky/skills/service.py -> agent/skills
    return Path(__file__).resolve().parents[3] / "skills"


def server_skills_dir() -> Path:
    raw = (os.getenv("SPARKY_SKILLS_DIR") or "").strip()
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[3] / "uploads" / "skills" / "server"


def source_dirs() -> Dict[str, Path]:
    return {BUILT_IN: builtin_skills_dir(), SERVER: server_skills_dir()}


def _int_env(name: str, default: int) -> int:
    try:
        value = int((os.getenv(name) or "").strip())
    except ValueError:
        return default
    return value if value > 0 else default


def max_enabled() -> int:
    return _int_env("SPARKY_SKILLS_MAX", DEFAULT_MAX_ENABLED)


def prompt_budget() -> int:
    return _int_env("SPARKY_SKILLS_PROMPT_CHARS", DEFAULT_PROMPT_CHARS)


def user_override_allowed() -> bool:
    return (os.getenv("SPARKY_SKILLS_USER_OVERRIDE") or "true").strip().lower() not in (
        "0", "false", "no", "off",
    )


@dataclass
class DiskSkill:
    name: str
    description: str
    path: Path
    files: List[Dict[str, Any]] = field(default_factory=list)


def _safe_child(base: Path, rel: str) -> Optional[Path]:
    """``base / rel`` when it is a real file inside ``base`` (no symlink on the way)."""
    try:
        rel = clean_path(rel)
    except SkillError:
        return None
    candidate = base
    for part in rel.split("/"):
        candidate = candidate / part
        if candidate.is_symlink():
            return None
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(base.resolve(strict=True))
    except (OSError, ValueError):
        return None
    return resolved if resolved.is_file() else None


def read_disk_skills(directory: Path) -> Dict[str, DiskSkill]:
    """Valid skills of one source folder: ``{name: DiskSkill}``. A folder whose SKILL.md is
    missing or invalid (or whose frontmatter name differs from the folder) is skipped."""
    found: Dict[str, DiskSkill] = {}
    try:
        children = sorted(directory.iterdir())
    except OSError:
        return found
    for child in children:
        if child.is_symlink() or not child.is_dir() or child.name.startswith("."):
            continue
        md = _safe_child(child, SKILL_FILE)
        if md is None:
            continue
        try:
            if md.stat().st_size > MAX_FILE_BYTES:
                raise SkillError("SKILL.md is too large")
            name, description, _w = parse_skill_md(md.read_text(encoding="utf-8"), folder=child.name)
        except (SkillError, OSError, UnicodeDecodeError) as exc:
            logger.warning("Skipping skill folder %s: %s", child, exc)
            continue
        files = []
        for p in sorted(child.rglob("*")):
            if p.is_symlink() or not p.is_file():
                continue
            files.append({"path": p.relative_to(child).as_posix(), "size": p.stat().st_size})
        found[name] = DiskSkill(name=name, description=description, path=child, files=files)
    return found


class PrefsAdapter:
    """The user's disabled built-in / server skills, kept in the user's preferences."""

    def __init__(self, user_service: Any) -> None:
        self._svc = user_service

    async def get_disabled(self, user_id: str) -> Set[str]:
        value = await self._svc.get_user_preference(user_id, PREF_DISABLED, [])
        return {v for v in value if isinstance(v, str)} if isinstance(value, list) else set()

    async def set_disabled(self, user_id: str, keys: Set[str]) -> None:
        await self._svc.set_user_preference(user_id, PREF_DISABLED, sorted(keys))


@dataclass
class Visibility:
    """What one user's agent can see, worked out from all three sources."""

    entries: List[Dict[str, Any]]
    hidden: Dict[str, Set[str]]  # source -> names the backend must not serve


class SkillsService:
    """Listing, import and enable/disable of skills for a user. ``prefs`` and ``store`` are
    injected so tests need no database."""

    def __init__(
        self,
        store: Any,
        prefs: Any,
        dirs: Optional[Dict[str, Path]] = None,
        server_settings: Any = None,
        team_store: Any = None,
    ) -> None:
        self.store = store
        self.team_store = team_store  # TeamSkillStore, or None (no team skills)
        self.prefs = prefs
        self._dirs = dirs
        self.server_settings = server_settings  # has get_disabled_skills / set_disabled_skills
        self._cache: Dict[tuple, tuple] = {}
        self._admin_cache: Optional[tuple] = None

    # -- sources ---------------------------------------------------------------------

    def dirs(self) -> Dict[str, Path]:
        return self._dirs if self._dirs is not None else source_dirs()

    def disk_skills(self, source: str) -> Dict[str, DiskSkill]:
        directory = self.dirs().get(source)
        return read_disk_skills(directory) if directory else {}

    def invalidate(self, user_id: Optional[str] = None) -> None:
        """Forget cached visibility (after any change). ``None`` forgets every user."""
        if user_id is None:
            self._cache.clear()
            self._admin_cache = None
        else:
            for unattended in (False, True):
                self._cache.pop((user_id, unattended), None)

    async def admin_disabled(self) -> Set[str]:
        """``{"built-in/<name>", "server/<name>"}`` an admin turned off for everyone (cached
        for a few seconds; a failing lookup means nothing is switched off)."""
        if self.server_settings is None:
            return set()
        now = time.monotonic()
        if self._admin_cache and now - self._admin_cache[0] < CACHE_SECONDS:
            return set(self._admin_cache[1])
        try:
            keys = set(await self.server_settings.get_disabled_skills())
        except Exception:
            logger.warning("Could not read the server's disabled skills", exc_info=True)
            return set(self._admin_cache[1]) if self._admin_cache else set()
        self._admin_cache = (now, keys)
        return set(keys)

    # -- the listing -----------------------------------------------------------------

    async def list_for_user(self, user_id: str, unattended: bool = False) -> List[Dict[str, Any]]:
        """Every skill the user can see in Settings, with its state for them. Skills an admin
        turned off for everyone are not listed. ``unattended`` is the view of a scheduled run:
        only the user's skills marked ``allow_unattended`` are there."""
        disabled = await self.prefs.get_disabled(user_id)
        off_for_all = await self.admin_disabled()
        entries: List[Dict[str, Any]] = []
        for source in (BUILT_IN, SERVER):
            for name, skill in sorted(self.disk_skills(source).items()):
                if f"{source}/{name}" in off_for_all:
                    continue
                entries.append(
                    {
                        "name": name,
                        "description": skill.description,
                        "source": source,
                        "enabled": f"{source}/{name}" not in disabled,
                        "files": len(skill.files),
                        "bytes": sum(f["size"] for f in skill.files),
                        "source_ref": "",
                        "allow_unattended": True,
                        "version": 1,
                        "updated_at": None,
                    }
                )
        if self.team_store is not None:
            for row in await self.team_store.list_for_user(user_id):
                if unattended and not row["allow_unattended"]:
                    continue
                entries.append(
                    {
                        "name": row["name"],
                        "description": row["description"],
                        "source": TEAM,
                        "team_id": row["team_id"],
                        "team_name": row["team_name"],
                        "enabled": bool(row["enabled"]),
                        "files": int(row["files"]),
                        "bytes": int(row["bytes"]),
                        "source_ref": row.get("source_ref") or "",
                        "origin": row.get("source") or "upload",
                        "allow_unattended": bool(row["allow_unattended"]),
                        "version": int(row["version"]),
                        "updated_at": row.get("updated_at"),
                    }
                )
        for row in await self.store.list_skills(user_id):
            if unattended and not row["allow_unattended"]:
                continue
            entries.append(
                {
                    "name": row["name"],
                    "description": row["description"],
                    "source": USER,
                    "enabled": bool(row["enabled"]),
                    "files": int(row["files"]),
                    "bytes": int(row["bytes"]),
                    "source_ref": row.get("source_ref") or "",
                    "origin": row.get("source") or "upload",
                    "allow_unattended": bool(row["allow_unattended"]),
                    "version": int(row["version"]),
                    "updated_at": row.get("updated_at"),
                }
            )
        return self._annotate(entries)

    def _annotate(self, entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Add ``overridden_by`` (the enabled higher-source skill that replaces it for the
        user), ``refused`` (a user skill an admin does not let replace a lower one) and
        ``in_prompt`` (it fits the prompt budget)."""
        override = user_override_allowed()
        order = {s: i for i, s in enumerate(SOURCES)}
        # A later entry replaces an earlier one. Within the team source the team that comes first
        # by name must win, so those go last: sort them by team name descending first (stable).
        ranked = sorted(
            entries, key=lambda e: ((e.get("team_name") or "").lower(), e.get("team_id") or ""), reverse=True
        )
        winner: Dict[str, Dict[str, Any]] = {}
        for e in sorted(ranked, key=lambda e: order[e["source"]]):
            if not e["enabled"]:
                continue
            if e["source"] in (TEAM, USER) and not override and e["name"] in winner and winner[e["name"]]["source"] in (BUILT_IN, SERVER):
                continue
            winner[e["name"]] = e
        names_below = {
            e["name"] for e in entries if e["source"] in (BUILT_IN, SERVER)
        }
        budget = prompt_budget()
        # Effective skills in load order; user skills that do not fit are dropped, the
        # least recently changed first.
        effective = list(winner.values())
        used = sum(len(e["name"]) + len(e["description"]) for e in effective)
        dropped: Set[str] = set()
        if used > budget:
            user_eff = sorted(
                (e for e in effective if e["source"] == USER),
                key=lambda e: str(e.get("updated_at") or ""),
            )
            for e in user_eff:
                if used <= budget:
                    break
                used -= len(e["name"]) + len(e["description"])
                dropped.add(e["name"])
        for e in entries:
            top = winner.get(e["name"])
            e["overridden_by"] = (
                top["source"] if top is not None and top is not e and e["enabled"] else None
            )
            e["refused"] = bool(e["source"] in (TEAM, USER) and not override and e["name"] in names_below)
            # two teams hold this name: the one named here wins (shown as a conflict in Settings)
            e["conflict_with"] = (
                top["team_name"]
                if e["source"] == TEAM and e["enabled"] and top is not None and top is not e
                and top["source"] == TEAM
                else None
            )
            e["in_prompt"] = bool(
                e["enabled"] and top is e and not (e["source"] == USER and e["name"] in dropped)
            )
        return entries

    async def visibility(self, user_id: str, unattended: bool = False) -> Visibility:
        """Names each backend must hide for this user (cached for a few seconds)."""
        now = time.monotonic()
        cached = self._cache.get((user_id, unattended))
        if cached and now - cached[0] < CACHE_SECONDS:
            return cached[1]
        entries = await self.list_for_user(user_id, unattended)
        hidden: Dict[str, Set[str]] = {s: set() for s in SOURCES}
        for key in await self.admin_disabled():
            source, _, name = key.partition("/")
            if source in hidden:
                hidden[source].add(name)
        for e in entries:
            if not e["in_prompt"] and e["overridden_by"] is None:
                hidden[e["source"]].add(e["name"])
            if e["source"] in (TEAM, USER) and e["refused"]:
                hidden[e["source"]].add(e["name"])
        vis = Visibility(entries=entries, hidden=hidden)
        self._cache[(user_id, unattended)] = (now, vis)
        return vis

    async def effective_names(self, user_id: Optional[str], unattended: bool = False) -> Dict[str, str]:
        """``{name: source}`` of the skills the user's agent has (enabled, not replaced, in
        the prompt budget). With no user (an unattended run that is not the user's) only the
        built-in and server skills that are on for everyone."""
        if not user_id:
            off_for_all = await self.admin_disabled()
            names: Dict[str, str] = {}
            for source in (BUILT_IN, SERVER):
                names.update(
                    {n: source for n in self.disk_skills(source) if f"{source}/{n}" not in off_for_all}
                )
            return names
        entries = (await self.visibility(user_id, unattended)).entries
        return {e["name"]: e["source"] for e in entries if e["in_prompt"]}

    async def hidden_names(self, source: str, user_id: Optional[str], unattended: bool = False) -> Set[str]:
        """Skill names of ``source`` the backend must not serve to ``user_id``."""
        if not user_id:
            # No user: built-in and server skills that are on for everyone, none of the user's.
            return {k.partition("/")[2] for k in await self.admin_disabled() if k.partition("/")[0] == source}
        return set((await self.visibility(user_id, unattended)).hidden.get(source, set()))

    # -- reading one skill ------------------------------------------------------------

    async def get(
        self, user_id: str, source: str, name: str, team_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """The listing entry plus ``skill_md`` and ``file_list``; None when not visible. A team
        skill is found among the skills of the user's own teams (``team_id`` picks one when two
        teams have the name; the effective one otherwise)."""
        entries = await self.list_for_user(user_id)
        entry = next(
            (
                e for e in entries
                if e["source"] == source and e["name"] == name
                and (source != TEAM or not team_id or e.get("team_id") == team_id)
            ),
            None,
        )
        if entry is None:
            return None
        if source == TEAM:
            files = await self._teams().list_files(entry["team_id"], name)
            if files is None:
                return None
            md = await self._teams().get_file(entry["team_id"], name, SKILL_FILE)
            return {
                **entry,
                "skill_md": (md or b"").decode("utf-8", errors="replace"),
                "file_list": [{"path": f["path"], "size": f["size"]} for f in files],
            }
        if source == USER:
            files = await self.store.list_files(user_id, name)
            if files is None:
                return None
            md = await self.store.get_file(user_id, name, SKILL_FILE)
            file_list = [{"path": f["path"], "size": f["size"]} for f in files]
        else:
            skill = self.disk_skills(source).get(name)
            if skill is None:
                return None
            md_path = _safe_child(skill.path, SKILL_FILE)
            md = md_path.read_bytes() if md_path else None
            file_list = skill.files
        return {
            **entry,
            "skill_md": (md or b"").decode("utf-8", errors="replace"),
            "file_list": file_list,
        }

    async def read_file(
        self, user_id: str, source: str, name: str, path: str, team_id: Optional[str] = None
    ) -> Optional[bytes]:
        """One file of a visible skill, or None (unknown skill, path or not the user's)."""
        try:
            path = clean_path(path)
        except SkillError:
            return None
        if source == TEAM:
            entry = next(
                (
                    e for e in await self.list_for_user(user_id)
                    if e["source"] == TEAM and e["name"] == name
                    and (not team_id or e.get("team_id") == team_id)
                ),
                None,
            )
            return await self._teams().get_file(entry["team_id"], name, path) if entry else None
        if source == USER:
            return await self.store.get_file(user_id, name, path)
        if source not in (BUILT_IN, SERVER) or self.disk_skills(source).get(name) is None:
            return None
        if f"{source}/{name}" in await self.admin_disabled():
            return None
        skill = self.disk_skills(source)[name]
        target = _safe_child(skill.path, path)
        if target is None or target.stat().st_size > MAX_FILE_BYTES:
            return None
        return target.read_bytes()

    # -- changes ---------------------------------------------------------------------

    async def clash(self, name: str) -> Optional[str]:
        """The lower source holding a skill of this name (a user skill would replace it)."""
        off_for_all = await self.admin_disabled()
        for source in (SERVER, BUILT_IN):
            if name in self.disk_skills(source) and f"{source}/{name}" not in off_for_all:
                return source
        return None

    async def create(self, user_id: str, pkg: SkillPackage) -> None:
        """Save a reviewed package as the user's skill, DISABLED. ``SkillNameTaken`` when the
        user has this name; ``OverrideRefused`` when it would replace a built-in/server skill
        and an admin turned that off."""
        if not user_override_allowed() and await self.clash(pkg.name):
            raise OverrideRefused(pkg.name)
        await self.store.create_skill(
            user_id,
            name=pkg.name,
            description=pkg.description,
            files=pkg.files,
            source=pkg.source,
            source_ref=pkg.source_ref,
        )
        self.invalidate(user_id)

    async def replace(
        self, user_id: str, name: str, pkg: SkillPackage, *, update_source: bool = False
    ) -> bool:
        """Save a new version of the user's skill. ``update_source`` (an update from its URL)
        also records the new ``source_ref`` and switches the skill OFF until it is reviewed again."""
        if pkg.name != name:
            raise SkillError("A skill cannot be renamed; save it under the new name instead")
        extra = {"source_ref": pkg.source_ref, "disable": True} if update_source else {}
        ok = await self.store.replace_skill(
            user_id, name, description=pkg.description, files=pkg.files, **extra
        )
        self.invalidate(user_id)
        return ok

    async def set_enabled(self, user_id: str, source: str, name: str, enabled: bool) -> bool:
        """Turn one skill on or off for the user. False when it is not theirs / not there.
        ``SkillsLimitReached`` when turning on would exceed ``SPARKY_SKILLS_MAX``."""
        validate_name(name)
        if source == USER:
            row = await self.store.get_skill(user_id, name)
            if row is None:
                return False
            if enabled and not row["enabled"] and await self.store.count_enabled(user_id) >= max_enabled():
                raise SkillsLimitReached(max_enabled())
            ok = await self.store.set_flags(user_id, name, enabled=enabled)
        elif source in (BUILT_IN, SERVER):
            if name not in self.disk_skills(source) or f"{source}/{name}" in await self.admin_disabled():
                return False
            disabled = await self.prefs.get_disabled(user_id)
            key = f"{source}/{name}"
            disabled.discard(key) if enabled else disabled.add(key)
            await self.prefs.set_disabled(user_id, disabled)
            ok = True
        else:
            return False
        self.invalidate(user_id)
        return ok

    async def set_unattended(self, user_id: str, name: str, allow: bool) -> bool:
        ok = await self.store.set_flags(user_id, name, allow_unattended=allow)
        self.invalidate(user_id)
        return ok

    async def delete(self, user_id: str, name: str) -> bool:
        ok = await self.store.delete_skill(user_id, name)
        self.invalidate(user_id)
        return ok

    # -- team skills (managed with team.skills.manage; the route checks it) ---------------------

    def _teams(self) -> Any:
        if self.team_store is None:
            raise RuntimeError("Team skills are not available")
        return self.team_store

    async def team_list(self, team_id: str) -> List[Dict[str, Any]]:
        """A team's own skills as its members see them (no per-user state)."""
        rows = await self._teams().list_skills(team_id)
        return [
            {
                "name": r["name"],
                "description": r["description"],
                "source": TEAM,
                "team_id": team_id,
                "enabled": bool(r["enabled"]),
                "files": int(r["files"]),
                "bytes": int(r["bytes"]),
                "source_ref": r.get("source_ref") or "",
                "origin": r.get("source") or "upload",
                "allow_unattended": bool(r["allow_unattended"]),
                "version": int(r["version"]),
                "updated_at": r.get("updated_at"),
            }
            for r in rows
        ]

    async def team_get(self, team_id: str, name: str) -> Optional[Dict[str, Any]]:
        entry = next((e for e in await self.team_list(team_id) if e["name"] == name), None)
        if entry is None:
            return None
        files = await self._teams().list_files(team_id, name)
        if files is None:
            return None
        md = await self._teams().get_file(team_id, name, SKILL_FILE)
        return {
            **entry,
            "skill_md": (md or b"").decode("utf-8", errors="replace"),
            "file_list": [{"path": f["path"], "size": f["size"]} for f in files],
        }

    async def team_read_file(self, team_id: str, name: str, path: str) -> Optional[bytes]:
        try:
            path = clean_path(path)
        except SkillError:
            return None
        return await self._teams().get_file(team_id, name, path)

    async def team_create(self, team_id: str, pkg: SkillPackage, by: str = "") -> None:
        """Save a reviewed package as the team's skill, DISABLED (``SkillNameTaken``;
        ``OverrideRefused`` as for a user skill)."""
        if not user_override_allowed() and await self.clash(pkg.name):
            raise OverrideRefused(pkg.name)
        await self._teams().create_skill(
            team_id, name=pkg.name, description=pkg.description, files=pkg.files,
            source=pkg.source, source_ref=pkg.source_ref, created_by=by,
        )
        self.invalidate()

    async def team_replace(
        self, team_id: str, name: str, pkg: SkillPackage, *, update_source: bool = False
    ) -> bool:
        if pkg.name != name:
            raise SkillError("A skill cannot be renamed; save it under the new name instead")
        extra = {"source_ref": pkg.source_ref, "disable": True} if update_source else {}
        ok = await self._teams().replace_skill(
            team_id, name, description=pkg.description, files=pkg.files, **extra
        )
        self.invalidate()
        return ok

    async def team_set_flags(
        self, team_id: str, name: str, *, enabled: Optional[bool] = None,
        allow_unattended: Optional[bool] = None,
    ) -> bool:
        validate_name(name)
        ok = await self._teams().set_flags(
            team_id, name, enabled=enabled, allow_unattended=allow_unattended
        )
        self.invalidate()
        return ok

    async def team_delete(self, team_id: str, name: str) -> bool:
        ok = await self._teams().delete_skill(team_id, name)
        self.invalidate()
        return ok

    # -- the admin's view: server skills on disk, and what is off for everyone ---------------

    async def admin_list(self) -> List[Dict[str, Any]]:
        """Built-in and server skills as an admin sees them: ``enabled`` is the setting for everyone."""
        off_for_all = await self.admin_disabled()
        out: List[Dict[str, Any]] = []
        for source in (BUILT_IN, SERVER):
            for name, skill in sorted(self.disk_skills(source).items()):
                out.append(
                    {
                        "name": name,
                        "description": skill.description,
                        "source": source,
                        "enabled": f"{source}/{name}" not in off_for_all,
                        "files": len(skill.files),
                        "bytes": sum(f["size"] for f in skill.files),
                        "overrides": (
                            BUILT_IN if source == SERVER and name in self.disk_skills(BUILT_IN) else None
                        ),
                    }
                )
        return out

    async def admin_get(self, source: str, name: str) -> Optional[Dict[str, Any]]:
        validate_name(name)
        entry = next(
            (e for e in await self.admin_list() if e["source"] == source and e["name"] == name), None
        )
        skill = self.disk_skills(source).get(name) if source in (BUILT_IN, SERVER) else None
        if entry is None or skill is None:
            return None
        md_path = _safe_child(skill.path, SKILL_FILE)
        return {
            **entry,
            "skill_md": (md_path.read_bytes() if md_path else b"").decode("utf-8", errors="replace"),
            "file_list": skill.files,
        }

    async def admin_read_file(self, source: str, name: str, path: str) -> Optional[bytes]:
        """One file of a built-in or server skill, whether or not it is on."""
        try:
            path = clean_path(path)
        except SkillError:
            return None
        skill = self.disk_skills(source).get(name) if source in (BUILT_IN, SERVER) else None
        if skill is None:
            return None
        target = _safe_child(skill.path, path)
        if target is None or target.stat().st_size > MAX_FILE_BYTES:
            return None
        return target.read_bytes()

    async def set_enabled_for_everyone(
        self, source: str, name: str, enabled: bool, by: str = ""
    ) -> bool:
        """Turn a built-in or server skill on or off for every user. False when there is no such skill."""
        validate_name(name)
        if source not in (BUILT_IN, SERVER) or name not in self.disk_skills(source):
            return False
        if self.server_settings is None:
            raise RuntimeError("Server settings are not available")
        keys = set(await self.server_settings.get_disabled_skills())
        key = f"{source}/{name}"
        keys.discard(key) if enabled else keys.add(key)
        await self.server_settings.set_disabled_skills(keys, by)
        self.invalidate()
        return True

    def server_files(self, name: str) -> Optional[Dict[str, bytes]]:
        """Every file of a server skill (path -> bytes), or None."""
        skill = self.disk_skills(SERVER).get(name)
        if skill is None:
            return None
        files: Dict[str, bytes] = {}
        for f in skill.files:
            target = _safe_child(skill.path, f["path"])
            if target is not None and target.stat().st_size <= MAX_FILE_BYTES:
                files[f["path"]] = target.read_bytes()
        return files

    async def server_save(self, pkg: SkillPackage, *, replace: bool) -> None:
        """Write a server skill to ``SPARKY_SKILLS_DIR``, atomically: the folder is built next to
        its final place and renamed into it, so the agent never reads a half-written skill.
        ``SkillNameTaken`` when ``replace`` is false and the skill exists, ``KeyError`` when
        ``replace`` is true and it does not; ``OSError`` when the folder cannot be written."""
        base = self.dirs()[SERVER]
        existing = pkg.name in self.disk_skills(SERVER)
        if existing and not replace:
            raise SkillNameTaken(pkg.name)
        if not existing and replace:
            raise KeyError(pkg.name)
        await asyncio.to_thread(_write_skill_dir, base, pkg)
        self.invalidate()

    async def server_delete(self, name: str, by: str = "") -> bool:
        validate_name(name)
        base = self.dirs()[SERVER]
        if name not in self.disk_skills(SERVER):
            return False
        await asyncio.to_thread(_remove_skill_dir, base, name)
        if self.server_settings is not None:
            keys = set(await self.server_settings.get_disabled_skills())
            if f"{SERVER}/{name}" in keys:
                keys.discard(f"{SERVER}/{name}")
                await self.server_settings.set_disabled_skills(keys, by)
        self.invalidate()
        return True


def _write_skill_dir(base: Path, pkg: SkillPackage) -> None:
    base.mkdir(parents=True, exist_ok=True)
    final = base / pkg.name
    tmp = base / f".tmp-{pkg.name}-{uuid.uuid4().hex[:8]}"
    old = base / f".old-{pkg.name}-{uuid.uuid4().hex[:8]}"
    try:
        for path, content in pkg.files.items():
            target = tmp / clean_path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        if final.is_symlink():
            raise OSError("The skill folder is a symbolic link")
        if final.exists():
            os.replace(final, old)
        try:
            os.replace(tmp, final)
        except OSError:
            if old.exists():
                os.replace(old, final)  # put the old version back
            raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)


def _remove_skill_dir(base: Path, name: str) -> None:
    final = base / name
    if final.is_symlink():
        final.unlink()
        return
    trash = base / f".trash-{name}-{uuid.uuid4().hex[:8]}"
    os.replace(final, trash)  # out of the listing in one step, then deleted
    shutil.rmtree(trash, ignore_errors=True)



# -- process-wide instance ------------------------------------------------------------

_service: Optional[SkillsService] = None


def get_service() -> SkillsService:
    """The server's ``SkillsService`` over the shared database manager."""
    global _service
    if _service is None:
        from database.database import get_database_manager
        from database.repository import KnowledgeRepository
        from services.user_service import UserService

        from .store import ServerSettings

        manager = get_database_manager()
        _service = SkillsService(
            SkillStore(manager),
            PrefsAdapter(UserService(KnowledgeRepository(manager))),
            server_settings=ServerSettings(manager),
            team_store=TeamSkillStore(manager),
        )
    return _service


__all__ = [
    "BUILT_IN",
    "SERVER",
    "TEAM",
    "USER",
    "OverrideRefused",
    "SkillNameTaken",
    "SkillsLimitReached",
    "SkillsService",
    "get_service",
]
