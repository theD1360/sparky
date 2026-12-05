"""File and git tools share one root: ``/`` is the workspace (``sparky.workspace_paths``)."""

from __future__ import annotations

import os

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import StructuredTool, ToolException
from test_approval_gates import build_gated, call, shell_model, workspace  # noqa: F401
from test_approval_gates_git_files import RAN, git_toolchain, seed  # noqa: F401
from test_orchestrator_real_provider import toolchain_with

from sparky.langchain_toolchain import _git_path_update
from sparky.workspace_paths import (
    PathRefused,
    git_repo_path,
    to_virtual_path,
    translate_git_args,
)


GIT_STUBS = ("git_add", "git_status", "git_commit", "git_reset", "git_checkout",
             "git_create_branch", "git_brand_new_tool", "git_diff")


@pytest.fixture(autouse=True)
def _git_origins(monkeypatch):
    """The stub git tools are identified like the real ones: by their built-in server."""
    from sparky import langchain_toolchain as lt

    for n in GIT_STUBS:
        monkeypatch.setitem(lt._TOOL_ORIGINS, n, ("git", n, True))


@pytest.fixture
def root(workspace):  # noqa: F811
    (workspace / "agent").mkdir()
    return os.path.realpath(workspace)


# -- translation ---------------------------------------------------------------------


@pytest.mark.parametrize("given", [None, "", ".", "/", "agent", "/agent", "AGENT_REAL"])
def test_repo_path_forms_map_into_the_workspace(root, given):
    if given == "AGENT_REAL":
        given = root + "/agent"
    got = git_repo_path(given, root)
    assert got in (root, root + "/agent")
    assert got == root + "/agent" if given in ("agent", "/agent", root + "/agent") else got == root


def test_real_root_is_accepted_as_is(root):
    assert git_repo_path(root, root) == root


@pytest.mark.parametrize("bad", ["/etc", "/app/../etc", "../etc", "/agent/../../etc", "nope", "/nope"])
def test_paths_outside_or_missing_are_refused_with_the_valid_form(root, bad):
    with pytest.raises(PathRefused) as exc:
        git_repo_path(bad, root)
    assert "'/' is the workspace" in str(exc.value)


def test_symlink_escape_is_refused(root, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    os.symlink(outside, root + "/link")
    with pytest.raises(PathRefused):
        git_repo_path("link", root)


def test_git_add_files_are_translated_and_cannot_escape(root):
    out = translate_git_args({"files": [".", "a.py", "/agent/x.py", root + "/b.py"]}, root)
    assert out["repo_path"] == root
    assert out["files"] == [".", "a.py", root + "/agent/x.py", root + "/b.py"]
    with pytest.raises(PathRefused):
        translate_git_args({"files": ["../x"]}, root)


def test_file_paths_with_the_real_prefix_become_virtual(root):
    assert to_virtual_path(root + "/agent/x.py", root) == "/agent/x.py"
    assert to_virtual_path(root, root) == "/"
    assert to_virtual_path("/agent/x.py", root) == "/agent/x.py"
    assert to_virtual_path(root + "xx/y", root) == root + "xx/y"  # not a prefix match


def test_real_prefix_dir_that_exists_in_the_workspace_keeps_its_meaning(root):
    os.makedirs(root + root)  # workspace/<root path>: a virtual path that really exists
    assert to_virtual_path(root + "/", root) == root + "/"


# -- the git tool layer ---------------------------------------------------------------


def _server_tool(name="git_log"):
    seen = []

    async def run(**kwargs):
        seen.append(kwargs)
        return "ok", None

    tool = StructuredTool(
        name=name,
        description="Shows the commit logs.",
        args_schema={
            "type": "object",
            "properties": {"repo_path": {"type": "string", "description": "x"},
                           "max_count": {"type": "integer"}},
            "required": ["repo_path"],
        },
        coroutine=run,
        response_format="content_and_artifact",
    )
    return tool.model_copy(update=_git_path_update(tool)), seen


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["git_log", "git_status"])
@pytest.mark.parametrize("given", ["OMIT", "/", ".", "ROOT", "agent"])
async def test_git_tool_translates_repo_path(root, name, given):
    tool, seen = _server_tool(name)
    args = {} if given == "OMIT" else {"repo_path": root if given == "ROOT" else given}
    await tool.ainvoke(args)
    assert seen[-1]["repo_path"] == (root + "/agent" if given == "agent" else root)


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["/etc", "/app/../etc"])
async def test_git_tool_refuses_paths_outside(root, bad):
    tool, seen = _server_tool()
    with pytest.raises(ToolException) as exc:
        await tool.ainvoke({"repo_path": bad})
    assert str(exc.value).startswith("Refused path") and "'/' is the workspace" in str(exc.value)
    assert seen == []


def test_git_tool_schema_makes_repo_path_optional_and_says_what_the_root_is(root):
    tool, _ = _server_tool()
    assert tool.args_schema["required"] == []
    assert "`/` is the workspace" in tool.description
    assert "`/` is the workspace" in tool.args_schema["properties"]["repo_path"]["description"]


# -- through the real graph: gates and permissions see the translated call -------------


@pytest.mark.asyncio
@pytest.mark.parametrize("given", ["/", ".", None, "agent"])
async def test_translated_git_call_is_gated_exactly_like_the_real_path(monkeypatch, workspace, root, given):
    expected = root + "/agent" if given == "agent" else root

    async def run(name, repo_path):
        RAN.clear()
        args = {} if repo_path is None else {"repo_path": repo_path}
        bot, _, _, _ = await build_gated(
            monkeypatch,
            model=shell_model(call(name, {**args, "files": ["a"]}), AIMessage(content="x")),
            toolchain=git_toolchain(),
            every=0,
        )
        await bot.send_message("go")
        return bot.pending_interrupt, list(RAN)

    gate, ran = await run("git_add", given)
    real_gate, real_ran = await run("git_add", expected)
    assert gate is not None and real_gate is not None and ran == real_ran == []
    # the card shows what will run (the real path), not what was typed
    assert gate["actions"][0]["args"]["repo_path"] == expected
    assert expected in gate["actions"][0]["description"]
    assert gate["actions"][0]["description"] == real_gate["actions"][0]["description"]
    # a read-only git tool runs ungated with the translated path
    gate, ran = await run("git_status", given)
    assert gate is None and ran[0][1]["repo_path"] == expected


@pytest.mark.asyncio
async def test_refused_git_path_is_left_for_the_tool_to_refuse(monkeypatch, workspace, root):
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(call("git_add", {"repo_path": "/etc", "files": ["a"]}), AIMessage(content="x")),
        toolchain=git_toolchain(),
        every=0,
    )
    await bot.send_message("go")
    assert bot.pending_interrupt["actions"][0]["args"]["repo_path"] == "/etc"  # still gated


@pytest.mark.asyncio
async def test_file_tool_with_the_real_prefix_reads_the_virtual_file(monkeypatch, workspace, root):
    seed(workspace, "agent/hello.txt", "hello there\n")
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(call("read_file", {"file_path": root + "/agent/hello.txt"}, "r1"),
                          AIMessage(content="done")),
        every=0,
    )
    await bot.send_message("read")
    tools = [m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)]
    assert "hello there" in tools[0].content and tools[0].status != "error"


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", ["real", "REAL_UPPER", "/APP/.Env", "/.ENV"])
async def test_env_stays_denied_after_translation(monkeypatch, workspace, root, variant):
    seed(workspace, ".env", "SECRET=1\n")
    path = {"real": root + "/.env", "REAL_UPPER": root + "/.ENV"}.get(variant, variant)
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(call("read_file", {"file_path": path}, "r1"), AIMessage(content="done")),
        every=0,
    )
    await bot.send_message("read")
    tools = [m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)]
    assert "SECRET" not in tools[0].content
    assert "denied" in tools[0].content.lower() or "not found" in tools[0].content.lower()
    if variant != "/APP/.Env":  # the others resolve to the real .env: must be a permission denial
        assert "permission denied" in tools[0].content.lower()


@pytest.mark.asyncio
async def test_sensitive_write_with_the_real_prefix_is_still_gated_on_the_virtual_path(monkeypatch, workspace, root):
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(call("write_file", {"file_path": root + "/Makefile", "content": "x"}),
                          AIMessage(content="x")),
        every=0,
    )
    await bot.send_message("write")
    action = bot.pending_interrupt["actions"][0]
    assert action["args"]["file_path"] == "/Makefile"
    assert not (workspace / "Makefile").exists()


def test_long_values_are_capped_in_the_refusal(root):
    with pytest.raises(PathRefused) as exc:
        git_repo_path("/etc/" + "x" * 5000, root)
    assert len(str(exc.value)) < 700


@pytest.mark.parametrize("bad", ["-rf", "--force", ":(top)x", ":/x"])
def test_git_add_refuses_option_and_pathspec_magic(root, bad):
    with pytest.raises(PathRefused):
        translate_git_args({"files": [bad]}, root)


@pytest.mark.asyncio
async def test_refusal_is_an_error_result_and_is_not_retried(monkeypatch, workspace, root):
    from sparky.langchain_toolchain import _TOOL_ORIGINS

    monkeypatch.setitem(_TOOL_ORIGINS, "git_log", ("git", "git_log", True))
    tool, seen = _server_tool("git_log")
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(call("git_log", {"repo_path": "/etc"}, "g1"), AIMessage(content="refused")),
        toolchain=toolchain_with([tool]),
        every=0,
    )
    dispatched = []
    real = bot.events.async_dispatch

    async def spy(event, *args, **kw):
        dispatched.append((event, args))
        return await real(event, *args, **kw)

    monkeypatch.setattr(bot.events, "async_dispatch", spy)
    await bot.send_message("log /etc")
    results = [a for e, a in dispatched if e == "bot:tool_result"]
    assert len(results) == 1  # one attempt, no retry
    name, payload, status = results[0]
    assert name == "git_log" and status == "error" and payload.startswith("Refused path")
    tools = [m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)]
    assert len(tools) == 1 and "Refused path" in tools[0].content  # the model sees why
    assert seen == []


@pytest.mark.asyncio
async def test_a_user_tool_with_git_in_its_name_is_left_alone(monkeypatch, workspace, root):
    """Identified by the built-in git server, not by name: no repo_path is injected."""
    from sparky import langchain_toolchain as lt

    monkeypatch.delitem(lt._TOOL_ORIGINS, "git_status")
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(call("git_status", {}), AIMessage(content="x")),
        toolchain=git_toolchain(),
        every=0,
    )
    RAN.clear()
    await bot.send_message("go")
    assert RAN and RAN[0][1]["repo_path"] == "/app"  # the stub's own default, untouched


def test_subagents_get_the_path_middleware():
    from sparky.providers.langchain_provider import LangChainProvider
    from sparky.workspace_paths import WorkspacePathMiddleware

    specs = LangChainProvider._resolve_subagents(None, [])
    gp = next(s for s in specs if s["name"] == "general-purpose")
    assert any(isinstance(m, WorkspacePathMiddleware) for m in gp["middleware"])
