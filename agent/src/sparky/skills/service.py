"""Where skills come from, and which of them one user can use.

Three sources, loaded in this order (a later skill with the same name replaces an earlier
one for that user):

* ``built-in``: ``agent/skills/`` in the repository (``SPARKY_BUILTIN_SKILLS_DIR`` overrides it);
* ``server``: ``SPARKY_SKILLS_DIR`` (default ``agent/uploads/skills/server/``), managed by the admin;
* ``user``: the user's own skills in Postgres (``sparky.skills.store``).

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

import logging
import os
import time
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

logger = logging.getLogger(__name__)

BUILT_IN = "built-in"
SERVER = "server"
USER = "user"
SOURCES = (BUILT_IN, SERVER, USER)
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
        if child.is_symlink() or not child.is_dir():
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

    def __init__(self, store: Any, prefs: Any, dirs: Optional[Dict[str, Path]] = None) -> None:
        self.store = store
        self.prefs = prefs
        self._dirs = dirs
        self._cache: Dict[str, tuple] = {}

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
        else:
            self._cache.pop(user_id, None)

    # -- the listing -----------------------------------------------------------------

    async def list_for_user(self, user_id: str) -> List[Dict[str, Any]]:
        """Every skill the user can see in Settings, with its state for them."""
        disabled = await self.prefs.get_disabled(user_id)
        entries: List[Dict[str, Any]] = []
        for source in (BUILT_IN, SERVER):
            for name, skill in sorted(self.disk_skills(source).items()):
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
        for row in await self.store.list_skills(user_id):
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
        winner: Dict[str, Dict[str, Any]] = {}
        for e in sorted(entries, key=lambda e: order[e["source"]]):
            if not e["enabled"]:
                continue
            if e["source"] == USER and not override and e["name"] in winner:
                continue
            winner[e["name"]] = e
        names_below = {
            e["name"] for e in entries if e["source"] != USER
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
            e["refused"] = bool(e["source"] == USER and not override and e["name"] in names_below)
            e["in_prompt"] = bool(
                e["enabled"] and top is e and not (e["source"] == USER and e["name"] in dropped)
            )
        return entries

    async def visibility(self, user_id: str) -> Visibility:
        """Names each backend must hide for this user (cached for a few seconds)."""
        now = time.monotonic()
        cached = self._cache.get(user_id)
        if cached and now - cached[0] < CACHE_SECONDS:
            return cached[1]
        entries = await self.list_for_user(user_id)
        hidden: Dict[str, Set[str]] = {s: set() for s in SOURCES}
        for e in entries:
            if not e["in_prompt"] and e["overridden_by"] is None:
                hidden[e["source"]].add(e["name"])
            if e["source"] == USER and e["refused"]:
                hidden[USER].add(e["name"])
        vis = Visibility(entries=entries, hidden=hidden)
        self._cache[user_id] = (now, vis)
        return vis

    async def effective_names(self, user_id: Optional[str]) -> Dict[str, str]:
        """``{name: source}`` of the skills the user's agent has (enabled, not replaced, in
        the prompt budget). With no user (an unattended run) only built-in and server skills."""
        if not user_id:
            names: Dict[str, str] = {}
            for source in (BUILT_IN, SERVER):
                names.update({n: source for n in self.disk_skills(source)})
            return names
        entries = (await self.visibility(user_id)).entries
        return {e["name"]: e["source"] for e in entries if e["in_prompt"]}

    async def hidden_names(self, source: str, user_id: Optional[str]) -> Set[str]:
        """Skill names of ``source`` the backend must not serve to ``user_id``."""
        if not user_id:
            # No user (a scheduled run): built-in and server skills, none of the user's.
            return set()
        return set((await self.visibility(user_id)).hidden.get(source, set()))

    # -- reading one skill ------------------------------------------------------------

    async def get(self, user_id: str, source: str, name: str) -> Optional[Dict[str, Any]]:
        """The listing entry plus ``skill_md`` and ``file_list``; None when not visible."""
        entries = await self.list_for_user(user_id)
        entry = next((e for e in entries if e["source"] == source and e["name"] == name), None)
        if entry is None:
            return None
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

    async def read_file(self, user_id: str, source: str, name: str, path: str) -> Optional[bytes]:
        """One file of a visible skill, or None (unknown skill, path or not the user's)."""
        try:
            path = clean_path(path)
        except SkillError:
            return None
        if source == USER:
            return await self.store.get_file(user_id, name, path)
        if source not in (BUILT_IN, SERVER) or self.disk_skills(source).get(name) is None:
            return None
        skill = self.disk_skills(source)[name]
        target = _safe_child(skill.path, path)
        if target is None or target.stat().st_size > MAX_FILE_BYTES:
            return None
        return target.read_bytes()

    # -- changes ---------------------------------------------------------------------

    async def clash(self, name: str) -> Optional[str]:
        """The lower source holding a skill of this name (a user skill would replace it)."""
        for source in (SERVER, BUILT_IN):
            if name in self.disk_skills(source):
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

    async def replace(self, user_id: str, name: str, pkg: SkillPackage) -> bool:
        if pkg.name != name:
            raise SkillError("A skill cannot be renamed; save it under the new name instead")
        ok = await self.store.replace_skill(
            user_id, name, description=pkg.description, files=pkg.files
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
            if name not in self.disk_skills(source):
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


# -- process-wide instance ------------------------------------------------------------

_service: Optional[SkillsService] = None


def get_service() -> SkillsService:
    """The server's ``SkillsService`` over the shared database manager."""
    global _service
    if _service is None:
        from database.database import get_database_manager
        from database.repository import KnowledgeRepository
        from services.user_service import UserService

        manager = get_database_manager()
        _service = SkillsService(
            SkillStore(manager), PrefsAdapter(UserService(KnowledgeRepository(manager)))
        )
    return _service


__all__ = [
    "BUILT_IN",
    "SERVER",
    "USER",
    "OverrideRefused",
    "SkillNameTaken",
    "SkillsLimitReached",
    "SkillsService",
    "get_service",
]
