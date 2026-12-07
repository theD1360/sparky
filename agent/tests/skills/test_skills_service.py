"""Listing, enable/disable, overrides, limits and per-user isolation of ``SkillsService``."""

from __future__ import annotations

import pytest
from conftest import skill_md, write_skill

from sparky.skills import spec
from sparky.skills.service import (
    OverrideRefused,
    SkillNameTaken,
    SkillsLimitReached,
)

ALICE, BOB = "alice", "bob"


def pkg(name: str, desc: str = "Mine. Use when asked."):
    return spec.package_from_skill_md(skill_md(name, desc))


async def by_name(service, user, source=None):
    return {e["name"] + ("" if source is None else ""): e for e in await service.list_for_user(user)}


async def test_lists_built_in_server_and_own_skills(service):
    await service.create(ALICE, pkg("mine"))
    entries = await service.list_for_user(ALICE)
    assert [(e["name"], e["source"], e["enabled"]) for e in entries] == [
        ("deep-dive", "built-in", True),
        ("solve-problem", "built-in", True),
        ("company-style", "server", True),
        ("mine", "user", False),  # a new skill starts disabled
    ]
    assert all(e["in_prompt"] for e in entries if e["enabled"])
    assert not next(e for e in entries if e["name"] == "mine")["in_prompt"]


async def test_new_user_skill_is_disabled_and_not_served_until_enabled(service, store):
    await service.create(ALICE, pkg("mine"))
    assert (await store.get_skill(ALICE, "mine"))["enabled"] is False
    assert await store.load_enabled(ALICE) == {}
    assert "mine" not in await service.effective_names(ALICE)
    assert await service.set_enabled(ALICE, "user", "mine", True)
    assert "mine" in await service.effective_names(ALICE)


async def test_users_never_see_each_others_skills(service, store):
    await service.create(ALICE, pkg("secret-notes"))
    await service.set_enabled(ALICE, "user", "secret-notes", True)
    assert "secret-notes" not in [e["name"] for e in await service.list_for_user(BOB)]
    assert await service.get(BOB, "user", "secret-notes") is None
    assert await service.read_file(BOB, "user", "secret-notes", "SKILL.md") is None
    assert not await service.set_enabled(BOB, "user", "secret-notes", False)
    assert not await service.delete(BOB, "secret-notes")
    assert not await service.replace(BOB, "secret-notes", pkg("secret-notes"))
    assert (await store.get_skill(ALICE, "secret-notes"))["enabled"] is True  # untouched
    assert "secret-notes" not in await service.effective_names(BOB)


async def test_same_name_for_two_users_is_fine_twice_for_one_user_is_not(service):
    await service.create(ALICE, pkg("shared-name"))
    await service.create(BOB, pkg("shared-name"))
    with pytest.raises(SkillNameTaken):
        await service.create(ALICE, pkg("shared-name"))


async def test_disabling_a_built_in_skill_is_per_user(service, prefs):
    assert await service.set_enabled(ALICE, "built-in", "deep-dive", False)
    assert prefs.disabled[ALICE] == {"built-in/deep-dive"}
    names_a = await service.effective_names(ALICE)
    names_b = await service.effective_names(BOB)
    assert "deep-dive" not in names_a and "deep-dive" in names_b
    assert await service.hidden_names("built-in", ALICE) == {"deep-dive"}
    assert await service.hidden_names("built-in", BOB) == set()
    await service.set_enabled(ALICE, "built-in", "deep-dive", True)
    assert "deep-dive" in await service.effective_names(ALICE)


async def test_enabling_unknown_or_invalid_names(service):
    assert not await service.set_enabled(ALICE, "built-in", "nope", True)
    assert not await service.set_enabled(ALICE, "user", "nope", True)
    assert not await service.set_enabled(ALICE, "bogus", "deep-dive", True)
    with pytest.raises(spec.SkillError):
        await service.set_enabled(ALICE, "user", "../x", True)


async def test_user_skill_overrides_a_built_in_one(service):
    await service.create(ALICE, pkg("deep-dive", "My own dive. Use for dives."))
    await service.set_enabled(ALICE, "user", "deep-dive", True)
    entries = await service.list_for_user(ALICE)
    builtin = next(e for e in entries if e["name"] == "deep-dive" and e["source"] == "built-in")
    mine = next(e for e in entries if e["name"] == "deep-dive" and e["source"] == "user")
    assert builtin["overridden_by"] == "user" and not builtin["in_prompt"]
    assert mine["overridden_by"] is None and mine["in_prompt"]
    assert (await service.effective_names(ALICE))["deep-dive"] == "user"
    # Bob keeps the built-in one
    assert (await service.effective_names(BOB))["deep-dive"] == "built-in"
    assert (await service.clash("deep-dive")) == "built-in"


async def test_override_can_be_turned_off_by_the_admin(service, monkeypatch):
    monkeypatch.setenv("SPARKY_SKILLS_USER_OVERRIDE", "false")
    with pytest.raises(OverrideRefused):
        await service.create(ALICE, pkg("deep-dive"))
    # a skill saved earlier is refused at load time too
    monkeypatch.setenv("SPARKY_SKILLS_USER_OVERRIDE", "true")
    await service.create(ALICE, pkg("deep-dive"))
    await service.set_enabled(ALICE, "user", "deep-dive", True)
    monkeypatch.setenv("SPARKY_SKILLS_USER_OVERRIDE", "false")
    service.invalidate()
    entries = await service.list_for_user(ALICE)
    mine = next(e for e in entries if e["source"] == "user")
    assert mine["refused"] and not mine["in_prompt"]
    assert (await service.effective_names(ALICE))["deep-dive"] == "built-in"
    assert await service.hidden_names("user", ALICE) == {"deep-dive"}


async def test_enabled_skill_cap(service, monkeypatch):
    monkeypatch.setenv("SPARKY_SKILLS_MAX", "2")
    for n in ("one", "two", "three"):
        await service.create(ALICE, pkg(n))
    assert await service.set_enabled(ALICE, "user", "one", True)
    assert await service.set_enabled(ALICE, "user", "two", True)
    with pytest.raises(SkillsLimitReached):
        await service.set_enabled(ALICE, "user", "three", True)
    assert await service.set_enabled(ALICE, "user", "one", False)
    assert await service.set_enabled(ALICE, "user", "three", True)


async def test_prompt_budget_leaves_out_the_least_recently_changed_user_skills(service, monkeypatch):
    base = sum(len(e["name"]) + len(e["description"]) for e in await service.list_for_user(ALICE))
    monkeypatch.setenv("SPARKY_SKILLS_PROMPT_CHARS", str(base + 120))
    await service.create(ALICE, pkg("older", "x" * 80))
    await service.create(ALICE, pkg("newer", "y" * 80))
    await service.set_enabled(ALICE, "user", "older", True)
    await service.set_enabled(ALICE, "user", "newer", True)
    entries = {e["name"]: e for e in await service.list_for_user(ALICE)}
    assert entries["newer"]["in_prompt"] and not entries["older"]["in_prompt"]
    assert await service.hidden_names("user", ALICE) == {"older"}


async def test_get_returns_skill_md_and_files_and_blocks_traversal(service, dirs):
    got = await service.get(ALICE, "built-in", "deep-dive")
    assert got["skill_md"].startswith("---") and {f["path"] for f in got["file_list"]} == {"SKILL.md", "ref/guide.md"}
    assert await service.read_file(ALICE, "built-in", "deep-dive", "ref/guide.md") == b"# guide"
    for bad in ("../solve-problem/SKILL.md", "/etc/passwd", "ref/../../solve-problem/SKILL.md", "ref"):
        assert await service.read_file(ALICE, "built-in", "deep-dive", bad) is None
    assert await service.get(ALICE, "built-in", "missing") is None


async def test_disk_symlinks_are_not_followed(service, dirs, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("top secret")
    (dirs["built-in"] / "deep-dive" / "leak.txt").symlink_to(secret)
    (dirs["built-in"] / "linked").symlink_to(dirs["built-in"] / "solve-problem")
    assert await service.read_file(ALICE, "built-in", "deep-dive", "leak.txt") is None
    names = {e["name"] for e in await service.list_for_user(ALICE)}
    assert "linked" not in names
    got = await service.get(ALICE, "built-in", "deep-dive")
    assert "leak.txt" not in {f["path"] for f in got["file_list"]}


async def test_invalid_disk_skills_are_skipped(service, dirs):
    bad = dirs["server"] / "broken"
    bad.mkdir()
    (bad / "SKILL.md").write_text("no frontmatter")
    mismatch = dirs["server"] / "folder-name"
    mismatch.mkdir()
    (mismatch / "SKILL.md").write_bytes(skill_md("other-name"))
    names = {e["name"] for e in await service.list_for_user(ALICE)}
    assert "broken" not in names and "other-name" not in names and "folder-name" not in names


async def test_effective_names_without_a_user_are_the_disk_skills(service):
    assert set(await service.effective_names(None)) == {"deep-dive", "solve-problem", "company-style"}


async def test_edit_bumps_the_version_and_cannot_rename(service, store):
    await service.create(ALICE, pkg("mine"))
    assert await service.replace(ALICE, "mine", pkg("mine", "New text. Use when new."))
    assert (await store.get_skill(ALICE, "mine"))["version"] == 2
    with pytest.raises(spec.SkillError):
        await service.replace(ALICE, "mine", pkg("other"))


async def test_visibility_is_cached_until_a_change(service, prefs):
    first = await service.effective_names(ALICE)
    prefs.disabled[ALICE] = {"built-in/deep-dive"}  # changed behind the cache's back
    assert await service.effective_names(ALICE) == first
    service.invalidate(ALICE)
    assert "deep-dive" not in await service.effective_names(ALICE)
