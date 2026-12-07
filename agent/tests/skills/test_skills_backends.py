"""The read-only skill backends, the composite routes, and the write refusal under /skills/."""

from __future__ import annotations

import pytest
from conftest import skill_md, write_skill
from deepagents.backends import FilesystemBackend
from deepagents.middleware.filesystem import _check_fs_permission
from deepagents.middleware.skills import _alist_skills_with_errors

from knowledge_graph.recall import CURRENT_USER_ID
from sparky import agent_runtime as rt
from sparky.skills import spec
from sparky.skills.backends import SourceSkillsBackend, UserSkillsBackend

ALICE, BOB = "alice", "bob"


def pkg(name, desc="Mine. Use when asked.", files=None):
    p = spec.package_from_editor(name, desc, f"# {name}\nBody of {name}.", files=files)
    return p


async def add(service, user, name, enabled=True, **kw):
    await service.create(user, pkg(name, **kw))
    if enabled:
        await service.set_enabled(user, "user", name, True)


def user_backend(store, user=None, **kw):
    return UserSkillsBackend(store, user_id=user, **kw)


# -- UserSkillsBackend -----------------------------------------------------------------


async def test_user_backend_lists_skill_folders_and_files(service, store):
    await add(service, ALICE, "mine", files={"ref/notes.md": "some notes", "a.txt": "a"})
    be = user_backend(store, ALICE)
    root = await be.als("/")
    assert [(e["path"], e["is_dir"]) for e in root.entries] == [("/mine/", True)]
    inner = await be.als("/mine")
    assert [(e["path"], e["is_dir"]) for e in inner.entries] == [
        ("/mine/SKILL.md", False),
        ("/mine/a.txt", False),
        ("/mine/ref/", True),
    ]
    assert [e["path"] for e in (await be.als("/mine/ref/")).entries] == ["/mine/ref/notes.md"]
    assert (await be.als("/nope/")).entries == []


async def test_user_backend_reads_with_pagination(service, store):
    await add(service, ALICE, "mine", files={"long.txt": "\n".join(f"line {i}" for i in range(10))})
    be = user_backend(store, ALICE)
    got = await be.aread("/mine/SKILL.md")
    assert got.error is None and "Body of mine." in got.file_data["content"]
    window = await be.aread("/mine/long.txt", offset=2, limit=3)
    assert window.file_data["content"] == "line 2\nline 3\nline 4\n" and window.next_offset == 5
    assert (await be.aread("/mine/missing.md")).error


async def test_user_backend_download_glob_grep(service, store):
    await add(service, ALICE, "mine", files={"ref/notes.md": "find the needle here"})
    be = user_backend(store, ALICE)
    dl = await be.adownload_files(["/mine/SKILL.md", "/mine/nope"])
    assert dl[0].error is None and b"Body of mine." in dl[0].content
    assert dl[1].error == "file_not_found" and dl[1].content is None
    paths = {m["path"] for m in (await be.aglob("*.md", "/")).matches}
    assert paths == {"/mine/SKILL.md", "/mine/ref/notes.md"}
    hits = (await be.agrep("needle", "/", None)).matches
    assert [(h["path"], h["line"]) for h in hits] == [("/mine/ref/notes.md", 1)]


async def test_user_backend_serves_images_as_base64(service, store):
    p = spec.finish_package({"SKILL.md": skill_md("pic"), "logo.png": b"\x89PNG\r\n\x1a\n"}, folder="pic")
    await service.create(ALICE, p)
    await service.set_enabled(ALICE, "user", "pic", True)
    be = user_backend(store, ALICE)
    got = await be.aread("/pic/logo.png")
    assert got.file_data["encoding"] == "base64"
    assert (await be.adownload_files(["/pic/logo.png"]))[0].content == b"\x89PNG\r\n\x1a\n"


async def test_user_backend_serves_only_enabled_skills_of_that_user(service, store):
    await add(service, ALICE, "alice-on")
    await add(service, ALICE, "alice-off", enabled=False)
    await add(service, BOB, "bob-on")
    a, b = user_backend(store, ALICE), user_backend(store, BOB)
    assert [e["path"] for e in (await a.als("/")).entries] == ["/alice-on/"]
    assert [e["path"] for e in (await b.als("/")).entries] == ["/bob-on/"]
    assert (await a.aread("/bob-on/SKILL.md")).error  # never reaches another user's skill
    assert (await b.aread("/alice-on/SKILL.md")).error
    assert (await a.aread("/alice-off/SKILL.md")).error
    assert (await a.adownload_files(["/bob-on/SKILL.md"]))[0].error == "file_not_found"
    assert (await a.aglob("**", "/")).matches and all("bob" not in m["path"] for m in (await a.aglob("**", "/")).matches)
    assert (await a.agrep("Body", "/", None)).matches and all("bob" not in m["path"] for m in (await a.agrep("Body", "/", None)).matches)


async def test_user_backend_follows_the_turns_user_and_sees_nothing_without_one(service, store):
    await add(service, ALICE, "alice-on")
    be = UserSkillsBackend(store)  # no fixed user: ask the ContextVar at call time
    assert (await be.als("/")).entries == []
    token = CURRENT_USER_ID.set(ALICE)
    try:
        assert [e["path"] for e in (await be.als("/")).entries] == ["/alice-on/"]
        CURRENT_USER_ID.set(BOB)
        assert (await be.als("/")).entries == []
    finally:
        CURRENT_USER_ID.reset(token)
    assert (await be.als("/")).entries == []


async def test_user_backend_excluded_names(service, store):
    await add(service, ALICE, "one")
    await add(service, ALICE, "two")

    async def excluded(user_id):
        return {"two"}

    be = user_backend(store, ALICE, excluded=excluded)
    assert [e["path"] for e in (await be.als("/")).entries] == ["/one/"]


async def test_backends_refuse_writes_and_sync_reads(service, store, dirs):
    await add(service, ALICE, "mine")
    for be in (
        user_backend(store, ALICE),
        SourceSkillsBackend(FilesystemBackend(root_dir=str(dirs["built-in"]), virtual_mode=True)),
    ):
        assert (await be.awrite("/mine/SKILL.md", "x")).error
        assert (await be.aedit("/mine/SKILL.md", "a", "b")).error
        assert (await be.adelete("/mine/SKILL.md")).error
        assert (await be.aupload_files([("/mine/new.md", b"x")]))[0].error == "permission_denied"
        assert be.write("/x", "y").error and be.edit("/x", "a", "b").error and be.delete("/x").error
        assert be.ls("/").error and be.read("/x").error  # sync reads are not offered
    assert await store.get_file(ALICE, "mine", "new.md") is None


# -- SourceSkillsBackend ---------------------------------------------------------------


def source_backend(directory, hidden=()):
    async def names():
        return set(hidden)

    return SourceSkillsBackend(FilesystemBackend(root_dir=str(directory), virtual_mode=True), names)


async def test_source_backend_hides_disabled_skills_everywhere(dirs):
    be = source_backend(dirs["built-in"], hidden={"deep-dive"})
    assert [e["path"] for e in (await be.als("/")).entries] == ["/solve-problem/"]
    assert (await be.als("/deep-dive/")).entries == []
    assert (await be.aread("/deep-dive/SKILL.md")).error
    assert (await be.aread("/solve-problem/SKILL.md")).error is None
    dl = await be.adownload_files(["/deep-dive/SKILL.md", "/solve-problem/SKILL.md"])
    assert dl[0].error == "file_not_found" and dl[1].error is None
    assert {m["path"] for m in (await be.aglob("**/*.md", "/")).matches} == {"/solve-problem/SKILL.md"}
    assert {m["path"] for m in (await be.agrep("Instructions", "/", None)).matches} == {"/solve-problem/SKILL.md"}


async def test_source_backend_with_a_missing_folder_has_no_skills(tmp_path):
    be = source_backend(tmp_path / "does-not-exist")
    assert (await be.als("/")).entries == []


# -- the composite and the skills middleware ------------------------------------------------


@pytest.fixture
def composite(monkeypatch, service, dirs, tmp_path):
    monkeypatch.setattr("sparky.skills.wiring.get_service", lambda: service)
    monkeypatch.setenv("SPARKY_BUILTIN_SKILLS_DIR", str(dirs["built-in"]))
    monkeypatch.setenv("SPARKY_SKILLS_DIR", str(dirs["server"]))
    monkeypatch.setenv("SPARKY_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    return rt.build_backend("filesystem")


@pytest.fixture
def as_user():
    """Set the turn's user (the test's own context; nothing to undo)."""
    return CURRENT_USER_ID.set


async def test_skills_middleware_loads_the_three_sources_per_user(composite, service, as_user):
    await add(service, ALICE, "alice-skill")
    await add(service, BOB, "bob-skill")
    await service.set_enabled(ALICE, "built-in", "solve-problem", False)
    as_user(ALICE)
    loaded = {}
    for source in ("/skills/built-in/", "/skills/server/", "/skills/user/"):
        skills, error = await _alist_skills_with_errors(composite, source)
        assert error is None
        loaded[source] = sorted(s["name"] for s in skills)
    assert loaded == {
        "/skills/built-in/": ["deep-dive"],  # solve-problem is off for alice
        "/skills/server/": ["company-style"],
        "/skills/user/": ["alice-skill"],
    }
    as_user(BOB)
    skills, _ = await _alist_skills_with_errors(composite, "/skills/user/")
    assert [s["name"] for s in skills] == ["bob-skill"]
    assert skills[0]["path"] == "/skills/user/bob-skill/SKILL.md"
    builtin, _ = await _alist_skills_with_errors(composite, "/skills/built-in/")
    assert sorted(s["name"] for s in builtin) == ["deep-dive", "solve-problem"]


async def test_composite_read_of_a_skill_and_its_supporting_file(composite, as_user):
    as_user(ALICE)
    md = await composite.aread("/skills/built-in/deep-dive/SKILL.md")
    assert md.error is None and "name: deep-dive" in md.file_data["content"]
    guide = await composite.aread("/skills/built-in/deep-dive/ref/guide.md")
    assert guide.file_data["content"] == "# guide"


async def test_composite_writes_under_skills_are_refused_by_every_route(composite, service, as_user):
    await add(service, ALICE, "alice-skill")
    as_user(ALICE)
    for path in ("/skills/built-in/deep-dive/SKILL.md", "/skills/server/new/SKILL.md", "/skills/user/alice-skill/SKILL.md"):
        assert (await composite.awrite(path, "pwned")).error
        assert (await composite.aedit(path, "a", "b")).error
    assert (await composite.aread("/skills/user/alice-skill/SKILL.md")).file_data["content"].count("pwned") == 0


@pytest.mark.parametrize("mode", ["shell", "filesystem", "state"])
def test_permissions_deny_writes_under_skills_in_every_mode(mode, monkeypatch, tmp_path):
    monkeypatch.setenv("SPARKY_WORKSPACE", str(tmp_path))
    rules = rt.build_permissions(mode)
    for path in (
        "/skills/user/x/SKILL.md",
        "/skills/built-in/deep-dive/SKILL.md",
        "/skills/server/x/SKILL.md",
        "/skills/anything.md",
        "/SKILLS/User/x/SKILL.md",  # letter case does not matter
        "/agent/skills/deep-dive/SKILL.md",  # the real built-in folder inside the workspace
    ):
        assert _check_fs_permission(rules, "write", path) == "deny", path
    assert _check_fs_permission(rules, "read", "/skills/user/x/SKILL.md") == "allow"
    assert _check_fs_permission(rules, "write", "/notes/todo.md") == "allow"


def test_permissions_cover_a_server_folder_inside_the_workspace(monkeypatch, tmp_path):
    (tmp_path / "data" / "my-skills").mkdir(parents=True)
    monkeypatch.setenv("SPARKY_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("SPARKY_SKILLS_DIR", str(tmp_path / "data" / "my-skills"))
    rules = rt.build_permissions("filesystem")
    assert _check_fs_permission(rules, "write", "/data/my-skills/x/SKILL.md") == "deny"
    assert _check_fs_permission(rules, "write", "/data/other.md") == "allow"
    assert _check_fs_permission(rules, "read", "/data/my-skills/x/SKILL.md") == "allow"


def test_state_mode_has_skill_routes_too(monkeypatch, tmp_path):
    monkeypatch.setenv("SPARKY_WORKSPACE", str(tmp_path))
    backend = rt.build_backend("state")
    assert {"/skills/built-in/", "/skills/server/", "/skills/user/"} <= set(backend.routes)
    assert rt.build_permissions("state")  # at least the skills rule
