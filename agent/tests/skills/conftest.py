"""Fixtures for the skills tests: an in-memory store with the real store's interface."""

from __future__ import annotations

import datetime as dt
import hashlib
from typing import Any, Dict, List, Optional, Set

import pytest

from sparky.skills.service import SkillsService
from sparky.skills.store import SkillNameTaken

GOOD_MD = (
    "---\nname: {name}\ndescription: {desc}\n---\n\n# {name}\nInstructions for {name}.\n"
)


def skill_md(name: str, desc: str = "Does the thing. Use when asked.") -> bytes:
    return GOOD_MD.format(name=name, desc=desc).encode()


class FakeStore:
    """Same methods as ``SkillStore``; every one is scoped by ``user_id`` like the SQL."""

    def __init__(self) -> None:
        self.rows: Dict[tuple, Dict[str, Any]] = {}
        self.tick = 0

    def _now(self) -> dt.datetime:
        self.tick += 1
        return dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(seconds=self.tick)

    async def list_skills(self, user_id: str) -> List[Dict[str, Any]]:
        out = []
        for (uid, name), r in sorted(self.rows.items()):
            if uid != user_id:
                continue
            out.append(
                {
                    **{k: v for k, v in r.items() if k != "files"},
                    "name": name,
                    "files": len(r["files"]),
                    "bytes": sum(len(c) for c in r["files"].values()),
                }
            )
        return out

    async def get_skill(self, user_id: str, name: str) -> Optional[Dict[str, Any]]:
        return next((r for r in await self.list_skills(user_id) if r["name"] == name), None)

    async def list_files(self, user_id: str, name: str):
        r = self.rows.get((user_id, name))
        if r is None:
            return None
        return [
            {"path": p, "size": len(c), "sha256": hashlib.sha256(c).hexdigest()}
            for p, c in sorted(r["files"].items())
        ]

    async def get_file(self, user_id: str, name: str, path: str):
        r = self.rows.get((user_id, name))
        return r["files"].get(path) if r else None

    async def load_enabled(self, user_id: str, *, unattended: bool = False):
        return {
            name: {"files": dict(r["files"]), "updated_at": r["updated_at"]}
            for (uid, name), r in self.rows.items()
            if uid == user_id and r["enabled"] and (not unattended or r["allow_unattended"])
        }

    async def count_enabled(self, user_id: str) -> int:
        return sum(1 for (uid, _), r in self.rows.items() if uid == user_id and r["enabled"])

    async def create_skill(self, user_id, *, name, description, files, source, source_ref=""):
        if (user_id, name) in self.rows:
            raise SkillNameTaken(name)
        now = self._now()
        self.rows[(user_id, name)] = {
            "description": description,
            "enabled": False,
            "source": source,
            "source_ref": source_ref,
            "allow_unattended": False,
            "version": 1,
            "created_at": now,
            "updated_at": now,
            "files": dict(files),
        }

    async def replace_skill(self, user_id, name, *, description, files, source_ref=None, disable=False) -> bool:
        r = self.rows.get((user_id, name))
        if r is None:
            return False
        r.update(description=description, files=dict(files), version=r["version"] + 1, updated_at=self._now())
        if source_ref is not None:
            r["source_ref"] = source_ref
        if disable:
            r["enabled"] = False
        return True

    async def set_flags(self, user_id, name, *, enabled=None, allow_unattended=None) -> bool:
        r = self.rows.get((user_id, name))
        if r is None:
            return False
        if enabled is not None:
            r["enabled"] = enabled
        if allow_unattended is not None:
            r["allow_unattended"] = allow_unattended
        r["updated_at"] = self._now()
        return True

    async def delete_skill(self, user_id, name) -> bool:
        return self.rows.pop((user_id, name), None) is not None


class FakePrefs:
    def __init__(self) -> None:
        self.disabled: Dict[str, Set[str]] = {}

    async def get_disabled(self, user_id: str) -> Set[str]:
        return set(self.disabled.get(user_id, set()))

    async def set_disabled(self, user_id: str, keys: Set[str]) -> None:
        self.disabled[user_id] = set(keys)


class FakeServerSettings:
    """Same methods as ``sparky.skills.store.ServerSettings``."""

    def __init__(self) -> None:
        self.keys: Set[str] = set()
        self.by = ""

    async def get_disabled_skills(self) -> Set[str]:
        return set(self.keys)

    async def set_disabled_skills(self, keys: Set[str], updated_by: str = "") -> None:
        self.keys, self.by = set(keys), updated_by


def write_skill(directory, name: str, desc: str = "Built in. Use when asked.", extra: Optional[Dict[str, str]] = None):
    folder = directory / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_bytes(skill_md(name, desc))
    for path, text in (extra or {}).items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


@pytest.fixture
def dirs(tmp_path):
    builtin, server = tmp_path / "built-in", tmp_path / "server"
    builtin.mkdir()
    server.mkdir()
    write_skill(builtin, "deep-dive", "Explore a topic. Use when asked about a topic.", {"ref/guide.md": "# guide"})
    write_skill(builtin, "solve-problem", "Solve a problem. Use for problems.")
    write_skill(server, "company-style", "House style. Use when writing for the company.")
    return {"built-in": builtin, "server": server}


@pytest.fixture
def store():
    return FakeStore()


@pytest.fixture
def prefs():
    return FakePrefs()


@pytest.fixture
def settings():
    return FakeServerSettings()


@pytest.fixture
def service(store, prefs, dirs, settings):
    return SkillsService(store, prefs, dirs=dirs, server_settings=settings)
