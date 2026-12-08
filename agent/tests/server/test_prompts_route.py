"""GET /api/prompts lists dashed command names, each once."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from servers.chat.routes import prompts as route


async def _listed(pairs):
    toolchain = SimpleNamespace(list_prompts=AsyncMock(return_value=pairs))
    manager = SimpleNamespace(langchain_toolchains={"u": toolchain})
    with patch("servers.chat.chat_server._connection_manager", manager):
        return await route.list_prompts()


@pytest.mark.asyncio
async def test_built_ins_and_mcp_prompts_are_listed_dashed():
    items = await _listed(
        [("knowledge", "ask"), ("knowledge", "report_issue"), ("knowledge", "execute_workflow")]
    )
    names = [i.name for i in items]
    assert names == ["make-plan", "execute-plan", "ask", "report-issue", "execute-workflow"]
    by_name = {i.name: i for i in items}
    assert by_name["report-issue"].prompt_name == "report_issue"
    assert by_name["ask"].prompt_name is None
    assert not any("_" in n for n in names)


@pytest.mark.asyncio
async def test_no_duplicates_even_if_a_prompt_has_both_spellings_of_a_built_in_or_repeats():
    items = await _listed(
        [("a", "make_plan"), ("a", "ask"), ("b", "ask"), ("a", "execute-plan")]
    )
    assert [i.name for i in items] == ["make-plan", "execute-plan", "ask"]


@pytest.mark.asyncio
async def test_a_server_with_foo_bar_and_foo_dash_bar_keeps_each_real_name():
    items = await _listed([("a", "foo_bar"), ("a", "foo-bar")])
    assert [i.name for i in items][2:] == ["foo_bar", "foo-bar"]
