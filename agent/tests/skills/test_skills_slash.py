"""``/skill-name ...`` pins an enabled skill; skills win over MCP prompts of the same name."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from conftest import skill_md

from sparky.middleware.base import MessageContext
from sparky.middleware.message_middlewares import CommandPromptMiddleware
from sparky.skills import spec

ALICE, BOB = "alice", "bob"


class Prompt(str):
    """What the toolchain lists: a name that also answers to ``.name``."""

    @property
    def name(self):
        return str(self)


class FakeBot:
    def __init__(self, user, prompts=()):
        self._user = user
        self.langchain_toolchain = object()
        self.prompt_names = list(prompts)
        self.list_prompts = AsyncMock(side_effect=lambda: [("knowledge", Prompt(n)) for n in self.prompt_names])
        self.get_prompt = AsyncMock(return_value="RENDERED MCP PROMPT")

    def _context_user_id(self):
        return self._user


@pytest.fixture(autouse=True)
def _service(monkeypatch, service):
    monkeypatch.setattr("sparky.skills.service.get_service", lambda: service)


async def run(message, bot):
    seen = {}

    async def final(ctx):
        seen["ctx"] = ctx
        return ctx

    ctx = MessageContext(message=message, bot_instance=bot)
    return await CommandPromptMiddleware()(ctx, final)


async def own(service, user, name, enabled=True):
    await service.create(user, spec.package_from_skill_md(skill_md(name)))
    if enabled:
        await service.set_enabled(user, "user", name, True)


async def test_slash_pins_an_enabled_user_skill(service):
    await own(service, ALICE, "pdf-forms")
    ctx = await run("/pdf-forms fill this in", FakeBot(ALICE))
    assert ctx.pinned_skills == ["pdf-forms"]
    assert ctx.modified_message == "fill this in"


async def test_slash_without_input_asks_for_the_skill(service):
    await own(service, ALICE, "pdf-forms")
    ctx = await run("/pdf-forms", FakeBot(ALICE))
    assert ctx.pinned_skills == ["pdf-forms"] and "pdf-forms" in ctx.modified_message


async def test_multiline_input_is_kept(service):
    await own(service, ALICE, "pdf-forms")
    ctx = await run("/pdf-forms line one\nline two", FakeBot(ALICE))
    assert ctx.modified_message == "line one\nline two"


async def test_disabled_skill_is_not_pinned(service):
    await own(service, ALICE, "pdf-forms", enabled=False)
    bot = FakeBot(ALICE)
    ctx = await run("/pdf-forms go", bot)
    assert ctx.pinned_skills == []
    assert ctx.modified_message is None  # an ordinary message, sent as typed


async def test_another_users_skill_is_not_pinned(service):
    await own(service, ALICE, "pdf-forms")
    ctx = await run("/pdf-forms go", FakeBot(BOB))
    assert ctx.pinned_skills == []


async def test_disabled_built_in_is_not_pinned_but_still_pinned_for_others(service):
    await service.set_enabled(ALICE, "built-in", "deep-dive", False)
    assert (await run("/deep-dive cats", FakeBot(ALICE))).pinned_skills == []
    assert (await run("/deep-dive cats", FakeBot(BOB))).pinned_skills == ["deep-dive"]


async def test_skill_wins_over_a_prompt_and_underscores_find_hyphenated_skills(service):
    bot = FakeBot(ALICE, prompts=["deep_dive", "ask"])
    ctx = await run("/deep_dive black holes", bot)
    assert ctx.pinned_skills == ["deep-dive"] and ctx.modified_message == "black holes"
    bot.get_prompt.assert_not_awaited()


async def test_mcp_prompts_still_work_when_no_skill_matches(service):
    bot = FakeBot(ALICE, prompts=["ask"])
    ctx = await run("/ask what is a graph", bot)
    assert ctx.pinned_skills == [] and ctx.modified_message == "RENDERED MCP PROMPT"
    bot.get_prompt.assert_awaited_once()


async def test_plain_messages_and_paths_are_untouched(service):
    for text in ("hello there", "/tmp/some/path is odd", "/Upper-Case x"):
        ctx = await run(text, FakeBot(ALICE))
        assert ctx.pinned_skills == []


async def test_a_failing_lookup_does_not_block_the_message(monkeypatch):
    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr("sparky.skills.service.get_service", boom)
    ctx = await run("/anything-here x", FakeBot(ALICE))
    assert ctx.pinned_skills == []


async def test_without_a_user_only_disk_skills_pin(service):
    ctx = await run("/deep-dive x", FakeBot(None))
    assert ctx.pinned_skills == ["deep-dive"]
    await own(service, ALICE, "pdf-forms")
    assert (await run("/pdf-forms x", FakeBot(None))).pinned_skills == []


async def test_a_dashed_command_resolves_the_underscore_named_mcp_prompt(service):
    bot = FakeBot(ALICE, prompts=["report_issue", "ask"])
    for typed in ("/report-issue the export is broken", "/report_issue the export is broken"):
        bot.get_prompt.reset_mock()
        ctx = await run(typed, bot)
        assert ctx.pinned_skills == [] and ctx.modified_message == "RENDERED MCP PROMPT"
        bot.get_prompt.assert_awaited_once_with("knowledge:report_issue", {"input": "the export is broken"})


async def test_both_spellings_of_a_prompt_the_server_keeps_apart_stay_apart(service):
    bot = FakeBot(ALICE, prompts=["foo_bar", "foo-bar"])
    await run("/foo-bar x", bot)
    bot.get_prompt.assert_awaited_once_with("knowledge:foo-bar", {"input": "x"})
    bot.get_prompt.reset_mock()
    await run("/foo_bar x", bot)
    bot.get_prompt.assert_awaited_once_with("knowledge:foo_bar", {"input": "x"})


async def test_an_unknown_command_lists_the_dashed_names(service):
    ctx = await run("/nothing_here x", FakeBot(ALICE, prompts=["report_issue"]))
    assert "report-issue" in ctx.modified_message and "report_issue" not in ctx.modified_message


@pytest.mark.parametrize("typed", ["make-plan", "make_plan", "execute-plan", "execute_plan"])
async def test_a_skill_cannot_take_over_the_plan_commands(service, typed):
    await own(service, ALICE, "make-plan")
    await own(service, ALICE, "execute-plan")
    ctx = await run(f"/{typed} something", FakeBot(ALICE))
    assert ctx.pinned_skills == []
