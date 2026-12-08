"""Scheduled (unattended) runs: built-in and server skills that are on, plus the owner's skills
marked "allow in scheduled tasks". Also: what an admin switched off for everyone."""

from __future__ import annotations

import pytest
from conftest import skill_md, write_skill
from test_skills_agent import _Recorder, agent_env, build, system_text  # noqa: F401  (fixtures)

from knowledge_graph.recall import CURRENT_USER_ID
from sparky.skills import spec
from sparky.skills.backends import SKILLS_SCOPE, SourceSkillsBackend, UserSkillsBackend, current_unattended, current_user_id
from sparky.skills.service import SkillsService

ALICE, BOB = "alice", "bob"


async def add(service, user, name, *, enabled=True, unattended=False, desc="Does it. Use it."):
    await service.create(user, spec.package_from_skill_md(skill_md(name, desc)))
    if enabled:
        await service.set_enabled(user, "user", name, True)
    if unattended:
        await service.set_unattended(user, name, True)


async def test_the_unattended_listing_keeps_only_allowed_user_skills(service):
    await add(service, ALICE, "allowed", unattended=True)
    await add(service, ALICE, "denied")
    interactive = {e["name"] for e in await service.list_for_user(ALICE)}
    scheduled = {e["name"] for e in await service.list_for_user(ALICE, unattended=True)}
    assert {"allowed", "denied"} <= interactive
    assert "allowed" in scheduled and "denied" not in scheduled
    assert {"deep-dive", "solve-problem", "company-style"} <= scheduled


async def test_unattended_effective_names_and_hidden_names(service):
    await add(service, ALICE, "allowed", unattended=True)
    await add(service, ALICE, "denied")
    await add(service, ALICE, "off-but-allowed", enabled=False, unattended=True)
    names = await service.effective_names(ALICE, unattended=True)
    assert names["allowed"] == "user" and "denied" not in names and "off-but-allowed" not in names
    assert names["deep-dive"] == "built-in"
    assert "denied" in (await service.effective_names(ALICE))


async def test_the_users_own_switches_still_apply_to_scheduled_runs(service):
    await service.set_enabled(ALICE, "built-in", "deep-dive", False)
    names = await service.effective_names(ALICE, unattended=True)
    assert "deep-dive" not in names and "solve-problem" in names


async def test_an_allowed_skill_can_replace_a_built_in_only_when_allowed(service):
    await add(service, ALICE, "deep-dive", unattended=False)
    scheduled = {e["name"]: e for e in await service.list_for_user(ALICE, unattended=True)}
    assert scheduled["deep-dive"]["source"] == "built-in" and scheduled["deep-dive"]["in_prompt"]
    await service.set_unattended(ALICE, "deep-dive", True)
    scheduled = await service.list_for_user(ALICE, unattended=True)
    top = [e for e in scheduled if e["name"] == "deep-dive" and e["in_prompt"]]
    assert [e["source"] for e in top] == ["user"]


async def test_no_user_means_built_in_and_server_only(service, settings):
    await add(service, ALICE, "mine", unattended=True)
    assert set(await service.effective_names(None)) == {"deep-dive", "solve-problem", "company-style"}
    assert await service.hidden_names("user", None) == set()
    settings.keys = {"built-in/deep-dive"}
    service.invalidate()
    assert set(await service.effective_names(None)) == {"solve-problem", "company-style"}
    assert await service.hidden_names("built-in", None) == {"deep-dive"}


async def test_the_scope_names_the_owner_of_a_scheduled_run(store):
    assert current_user_id() is None and current_unattended() is False
    token = SKILLS_SCOPE.set((ALICE, True))
    try:
        assert current_user_id() == ALICE and current_unattended() is True
    finally:
        SKILLS_SCOPE.reset(token)
    assert current_user_id() is None


async def test_the_user_backend_serves_only_allowed_skills_in_a_scheduled_run(service, store):
    await add(service, ALICE, "allowed", unattended=True)
    await add(service, ALICE, "denied")
    await add(service, BOB, "bobs", unattended=True)
    token = SKILLS_SCOPE.set((ALICE, True))
    try:
        backend = UserSkillsBackend(store)
        assert [e["path"] for e in (await backend.als("/")).entries] == ["/allowed/"]
        assert (await backend.aread("/denied/SKILL.md")).error
        assert (await backend.aread("/bobs/SKILL.md")).error
    finally:
        SKILLS_SCOPE.reset(token)
    # an interactive turn of the same user still sees both
    interactive = UserSkillsBackend(store, ALICE)
    assert [e["path"] for e in (await interactive.als("/")).entries] == ["/allowed/", "/denied/"]


async def test_the_source_backend_hides_what_is_off_for_everyone(service, dirs, settings):
    from deepagents.backends import FilesystemBackend

    settings.keys = {"built-in/deep-dive"}
    service.invalidate()

    async def hidden():
        return await service.hidden_names("built-in", ALICE)

    backend = SourceSkillsBackend(FilesystemBackend(root_dir=str(dirs["built-in"]), virtual_mode=True), hidden)
    assert [e["path"] for e in (await backend.als("/")).entries] == ["/solve-problem/"]
    assert (await backend.aread("/deep-dive/SKILL.md")).error


# -- a real agent turn --------------------------------------------------------------------------


async def test_a_scheduled_turn_sees_built_in_server_and_allowed_user_skills(agent_env):  # noqa: F811
    svc = agent_env
    await add(svc, ALICE, "alice-allowed", unattended=True, desc="Allowed in schedules. Use it.")
    await add(svc, ALICE, "alice-denied", desc="Interactive only. Use it.")
    await add(svc, BOB, "bob-skill", unattended=True, desc="Bob's. Use it.")
    CURRENT_USER_ID.set(None)  # a scheduled run publishes no user ...
    token = SKILLS_SCOPE.set((ALICE, True))  # ... but the skills know whose run it is
    try:
        provider = build([_ai("ok")])
        await provider.send_message("scheduled", thread_id="u1")
    finally:
        SKILLS_SCOPE.reset(token)
    prompt = system_text(_Recorder.seen[0])
    assert "deep-dive" in prompt and "company-style" in prompt
    assert "alice-allowed" in prompt
    assert "alice-denied" not in prompt and "bob-skill" not in prompt


async def test_a_turn_skips_what_an_admin_switched_off_for_everyone(agent_env, settings):  # noqa: F811
    svc = agent_env
    settings.keys = {"built-in/deep-dive", "server/company-style"}
    svc.invalidate()
    CURRENT_USER_ID.set(ALICE)
    provider = build([_ai("ok")])
    await provider.send_message("hello", thread_id="u2")
    prompt = system_text(_Recorder.seen[0])
    assert "solve-problem" in prompt
    assert "deep-dive" not in prompt and "company-style" not in prompt


def _ai(text):
    from langchain_core.messages import AIMessage

    return AIMessage(content=text)


def test_the_orchestrator_publishes_the_scope_only_for_scheduled_runs():
    from types import SimpleNamespace

    from sparky.agent_orchestrator import AgentOrchestrator

    def scope(unattended, user):
        fake = SimpleNamespace(provider=SimpleNamespace(config=SimpleNamespace(unattended=unattended)), _user_id=user)
        return AgentOrchestrator._skills_scope(fake)

    assert scope(True, "alice") == ("alice", True)
    assert scope(False, "alice") is None
    assert scope(True, None) is None
    assert scope(True, "agent") is None and scope(True, "default") is None
