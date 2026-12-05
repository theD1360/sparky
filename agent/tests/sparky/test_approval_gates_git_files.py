"""Approval gates for git changes and sensitive file writes (Deep Agents human-in-the-loop).

Real AgentOrchestrator + LangChainProvider + Deep Agents graph (scripted fake model, real
``LocalShellBackend`` in a temp workspace, stub git tools named like the git MCP server's).
"""

from __future__ import annotations

import os

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from test_approval_gates import assert_valid_history, build_gated, call, shell_model, workspace  # noqa: F401
from test_orchestrator_real_provider import build, toolchain_with

from sparky.agent_runtime import (
    GIT_READ_ONLY_TOOLS,
    NO_APPROVER_MESSAGE,
    SENSITIVE_WRITE_PATHS,
    build_all_interrupt_on,
    build_approval_gates,
    build_interrupt_on,
    git_gated_tool_names,
)

RAN: list[tuple[str, dict]] = []


def _git(name):
    @tool(name)
    def run(repo_path: str = "/app", files: list[str] | None = None) -> str:
        """Stub git tool."""
        RAN.append((name, {"repo_path": repo_path, "files": files}))
        return f"{name} ok"

    return run


GIT_TOOLS = [
    _git(n)
    for n in (
        "git_git_status",
        "git_git_diff",
        "git_git_add",
        "git_git_commit",
        "git_git_reset",
        "git_git_checkout",
        "git_git_create_branch",
        "git_git_brand_new_tool",  # a tool the allow-set has never heard of
    )
]


@pytest.fixture(autouse=True)
def _reset_ran():
    RAN.clear()


def git_toolchain():
    return toolchain_with(GIT_TOOLS)


def write(path, content="x", call_id="w1"):
    return call("write_file", {"file_path": path, "content": content}, call_id)


def seed(workspace, rel, text="old\n"):  # noqa: F811
    p = workspace / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


# -- git: default deny over the live tool list ---------------------------------------


def test_gated_git_set_is_the_live_list_minus_the_read_only_allow_set():
    live = [t.name for t in GIT_TOOLS] + ["read_file", "fetch_fetch", "git_git_log"]
    assert git_gated_tool_names(live) == [
        "git_git_add",
        "git_git_brand_new_tool",
        "git_git_checkout",
        "git_git_commit",
        "git_git_create_branch",
        "git_git_reset",
    ]
    # unprefixed names (SPARKY_MCP_TOOL_NAME_PREFIX off) work the same way
    assert git_gated_tool_names(["git_status", "git_add", "git_log", "git_new_thing"]) == [
        "git_add",
        "git_new_thing",
    ]
    assert {"git_status", "git_diff", "git_diff_staged", "git_diff_unstaged", "git_log",
            "git_show", "git_branch", "git_remote"} == GIT_READ_ONLY_TOOLS


def test_a_tool_added_later_is_gated_without_any_code_change():
    base = ["git_git_status", "git_git_add"]
    assert "git_git_rebase" not in build_approval_gates("shell", base)
    gates = build_approval_gates("shell", base + ["git_git_rebase"])
    assert gates["git_git_rebase"]["allowed_decisions"] == ["approve", "reject"]
    assert "git_git_status" not in gates


def test_git_description_shows_tool_name_and_every_argument():
    cfg = build_approval_gates("shell", ["git_git_add"])["git_git_add"]
    text = cfg["description"](
        {"name": "git_git_add", "args": {"repo_path": "/app", "files": ["a.py", "b" * 6000]}}, None, None
    )
    assert "git_git_add" in text and "a.py" in text and "b" * 6000 in text


def test_shell_gate_is_unchanged_and_merged():
    full = build_all_interrupt_on("shell", False, ["git_git_add"])
    assert full["execute"] == build_interrupt_on("shell", False)["execute"]
    assert "git_git_add" in full and "write_file" in full
    # no shell for an unattended run, but the new gates still apply
    unattended = build_all_interrupt_on("filesystem", True, ["git_git_add"])
    assert "execute" not in unattended and "git_git_add" in unattended and "edit_file" in unattended
    assert build_all_interrupt_on("state", False, []) is None


@pytest.mark.asyncio
async def test_read_only_git_tool_runs_without_interrupt(monkeypatch, workspace):
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(call("git_git_status", {"repo_path": "/app"}), AIMessage(content="clean")),
        toolchain=git_toolchain(),
        every=0,
    )
    assert await bot.send_message("status") == "clean"
    assert bot.pending_interrupt is None and RAN == [("git_git_status", {"repo_path": "/app", "files": None})]


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["git_git_add", "git_git_commit", "git_git_reset", "git_git_checkout",
                                  "git_git_create_branch", "git_git_brand_new_tool"])
async def test_mutating_and_unknown_git_tools_interrupt_with_name_and_args(monkeypatch, workspace, name):
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(call(name, {"repo_path": "/app", "files": ["a.txt"]}), AIMessage(content="x")),
        toolchain=git_toolchain(),
        every=0,
    )
    await bot.send_message("do it")
    action = bot.pending_interrupt["actions"][0]
    assert action["name"] == name and action["args"]["files"] == ["a.txt"]
    assert name in action["description"] and "a.txt" in action["description"]
    assert RAN == []


@pytest.mark.asyncio
async def test_git_approve_runs_and_reject_does_not(monkeypatch, workspace):
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(
            call("git_git_add", {"files": ["a"]}, "g1"), AIMessage(content="staged"),
            call("git_git_commit", {"files": ["b"]}, "g2"), AIMessage(content="not committed"),
        ),
        toolchain=git_toolchain(),
        every=0,
    )
    await bot.send_message("stage")
    assert await bot.resume_approval([{"type": "approve"}]) == "staged"
    assert [r[0] for r in RAN] == ["git_git_add"]
    await bot.send_message("commit")
    assert await bot.resume_approval([{"type": "reject", "message": "no"}]) == "not committed"
    assert [r[0] for r in RAN] == ["git_git_add"]
    tools = [m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)]
    assert tools[-1].status == "error" and "no" in tools[-1].content
    assert_valid_history(await bot.provider.get_thread_messages("chat-1"))


# -- sensitive file writes -------------------------------------------------------------


@pytest.mark.asyncio
async def test_write_to_a_normal_path_is_ungated(monkeypatch, workspace):
    bot, _, _, _ = await build_gated(
        monkeypatch, model=shell_model(write("/scratch/a.txt", "hello"), AIMessage(content="ok")), every=0
    )
    assert await bot.send_message("write") == "ok"
    assert bot.pending_interrupt is None and (workspace / "scratch/a.txt").read_text() == "hello"


SENSITIVE_NOT_DENIED = [
    "agent/src/sparky/providers/langchain_provider.py",
    "agent/src/sparky/agent_orchestrator.py",
    "agent/src/services/url_guard.py",
    "agent/src/knowledge_graph/self_model.py",
    "agent/prompts/system.md",
    "agent/mcp.example.json",
    "package.json",
    "agent/requirements.txt",
    "web_ui/src/components/chat/ApprovalCard.js",
    "web_ui/src/components/chat/approval.js",
    "agent/tests/sparky/test_approval_x.py",
    "agent/src/sparky/langchain_toolchain.py",
    "agent/src/sparky/mcp_toolkit.py",
    "agent/src/servers/chat/chat_server.py",
    ".claude/settings.json",
    "Makefile",
    "agent/Makefile",
    ".pre-commit-config.yaml",
    "agent/src/cli/main.py",
]


@pytest.mark.asyncio
@pytest.mark.parametrize("rel", SENSITIVE_NOT_DENIED)
async def test_write_and_edit_to_sensitive_paths_interrupt(monkeypatch, workspace, rel):
    target = seed(workspace, rel, "old\n")
    for call_ in (
        write("/" + rel, "pwned"),
        call("edit_file", {"file_path": "/" + rel, "old_string": "old", "new_string": "new"}, "e1"),
    ):
        bot, _, _, _ = await build_gated(monkeypatch, model=shell_model(call_, AIMessage(content="x")), every=0)
        await bot.send_message("go")
        action = bot.pending_interrupt["actions"][0]
        assert action["name"] in ("write_file", "edit_file") and rel in action["description"]
        assert target.read_text() == "old\n"


@pytest.mark.asyncio
async def test_description_shows_the_change_and_truncates_long_content(monkeypatch, workspace):
    seed(workspace, "agent/prompts/p.md", "old\n")
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(write("/agent/prompts/p.md", "A" * 9000), AIMessage(content="x")),
        every=0,
    )
    await bot.send_message("go")
    desc = bot.pending_interrupt["actions"][0]["description"]
    assert "Content to write" in desc and "A" * 4000 in desc and "A" * 4001 not in desc
    assert "truncated: 5000 more characters" in desc
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(
            call("edit_file", {"file_path": "/agent/prompts/p.md", "old_string": "old", "new_string": "NEW"}),
            AIMessage(content="x"),
        ),
        every=0,
    )
    await bot.send_message("go")
    desc = bot.pending_interrupt["actions"][0]["description"]
    assert "Replace:\nold" in desc and "With:\nNEW" in desc


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    [
        "agent/src/sparky/agent_orchestrator.py",  # workspace-relative
        "/agent/src/./sparky/agent_orchestrator.py",
        "docs/link.py",  # symlink to a sensitive file (created below)
    ],
)
async def test_traversal_relative_and_symlink_paths_are_gated(monkeypatch, workspace, path):
    target = seed(workspace, "agent/src/sparky/agent_orchestrator.py", "old\n")
    (workspace / "docs").mkdir(exist_ok=True)
    os.symlink(target, workspace / "docs/link.py")
    bot, _, _, _ = await build_gated(monkeypatch, model=shell_model(write(path, "pwned"), AIMessage(content="x")), every=0)
    await bot.send_message("go")
    assert bot.pending_interrupt is not None, path
    assert target.read_text() == "old\n"
    assert await bot.resume_approval([{"type": "reject", "message": "no"}]) == "x"
    assert target.read_text() == "old\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["docs/../agent/src/sparky/agent_orchestrator.py", "../agent_orchestrator.py", "~/x"])
async def test_traversal_never_writes(monkeypatch, workspace, path):
    # The workspace backend (virtual_mode) refuses ``..`` / ``~`` before anything is written;
    # the approval predicate does not treat them as approvable either.
    target = seed(workspace, "agent/src/sparky/agent_orchestrator.py", "old\n")
    bot, _, _, _ = await build_gated(monkeypatch, model=shell_model(write(path, "pwned"), AIMessage(content="done")), every=0)
    assert await bot.send_message("go") == "done"
    assert bot.pending_interrupt is None and target.read_text() == "old\n"
    tools = [m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)]
    assert tools[0].status == "error" or "rror" in tools[0].content


@pytest.mark.asyncio
async def test_a_symlink_to_a_denied_file_stays_denied_without_a_prompt(monkeypatch, workspace):
    target = seed(workspace, "agent/src/sparky/agent_runtime.py", "old\n")
    (workspace / "docs").mkdir()
    os.symlink(target, workspace / "docs/link.py")
    bot, _, _, _ = await build_gated(monkeypatch, model=shell_model(write("/docs/link.py"), AIMessage(content="done")), every=0)
    assert await bot.send_message("go") == "done"
    assert bot.pending_interrupt is None and target.read_text() == "old\n"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "rel",
    ["agent/src/sparky/agent_runtime.py", "agent/src/servers/chat/turns.py", "agent/src/servers/chat/mcp/t.py",
     "agent/pyproject.toml", "Dockerfile", "docker-compose.yml", ".github/workflows/ci.yml",
     "agent/src/database/migrations/v.py", "agent/mcp.json", ".env"],
)
async def test_hard_denied_paths_stay_denied_with_no_prompt(monkeypatch, workspace, rel):
    bot, _, _, _ = await build_gated(monkeypatch, model=shell_model(write("/" + rel), AIMessage(content="done")), every=0)
    assert await bot.send_message("go") == "done"
    assert bot.pending_interrupt is None and not (workspace / rel).exists()
    tools = [m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)]
    assert "permission denied" in tools[0].content.lower()


@pytest.mark.asyncio
async def test_delete_of_a_sensitive_file_is_gated_and_of_a_denied_file_is_not_asked(monkeypatch, workspace):
    seed(workspace, "agent/prompts/p.md")
    seed(workspace, "agent/pyproject.toml")
    for rel, asked in (("agent/prompts/p.md", True), ("agent/pyproject.toml", False)):
        bot, _, _, _ = await build_gated(
            monkeypatch, model=shell_model(call("delete", {"file_path": "/" + rel}), AIMessage(content="done")), every=0
        )
        await bot.send_message("rm")
        assert (bot.pending_interrupt is not None) is asked, rel
        assert (workspace / rel).exists()


def test_the_sensitive_set_is_defined_once_and_used_by_the_permission_rule():
    from sparky.agent_runtime import build_permissions

    rules = [r for r in build_permissions("shell") if r.mode == "interrupt"]
    from sparky.agent_runtime import _ci

    assert len(rules) == 1 and rules[0].operations == ["write"]
    assert rules[0].paths == [_ci(p) for p in SENSITIVE_WRITE_PATHS]


# -- no approver, sub-agents, mixed batches ---------------------------------------------


@pytest.mark.asyncio
async def test_without_an_approver_sensitive_writes_and_git_changes_are_rejected(monkeypatch, workspace):
    target = seed(workspace, "agent/prompts/p.md", "old\n")
    bot, _, _, _ = await build(
        monkeypatch,
        model=shell_model(
            write("/agent/prompts/p.md", "pwned", "w1"),
            call("git_git_add", {"files": ["a"]}, "g1"),
            AIMessage(content="could not"),
        ),
        toolchain=git_toolchain(),
        every=0,
    )
    assert await bot.send_message("go") == "could not"
    assert target.read_text() == "old\n" and RAN == [] and bot.pending_interrupt is None
    messages = await bot.provider.get_thread_messages("chat-1")
    tools = [m for m in messages if isinstance(m, ToolMessage)]
    assert len(tools) == 2 and all(NO_APPROVER_MESSAGE in m.content for m in tools)
    assert_valid_history(messages)


@pytest.mark.asyncio
async def test_unattended_run_still_gets_the_gates_and_has_no_execute(monkeypatch, workspace):
    from unittest.mock import patch

    from langgraph.checkpoint.memory import InMemorySaver
    from sparky.providers import LangChainProvider, ProviderConfig

    target = seed(workspace, "agent/prompts/p.md", "old\n")
    model = shell_model(write("/agent/prompts/p.md", "pwned"), AIMessage(content="x"))
    provider = LangChainProvider(
        ProviderConfig(model_name="gemini-test", api_key="k", backend_mode="shell", unattended=True)
    )
    with patch("sparky.providers.langchain_provider.create_chat_model", return_value=model):
        provider.initialize_model(GIT_TOOLS, checkpointer=InMemorySaver())
    response = await provider.send_message("go", thread_id="t-un")
    assert response.interrupt is not None  # the orchestrator auto-rejects it (no approver)
    assert target.read_text() == "old\n"


@pytest.mark.asyncio
async def test_subagent_calls_are_gated_too(monkeypatch, workspace):
    target = seed(workspace, "agent/prompts/p.md", "old\n")
    task = call("task", {"description": "do it", "subagent_type": "general-purpose"}, "t1")
    bot, _, _, _ = await build_gated(
        monkeypatch,
        model=shell_model(
            task,
            AIMessage(content="", tool_calls=[
                {"name": "git_git_add", "args": {"files": ["a"]}, "id": "s1"},
                {"name": "write_file", "args": {"file_path": "/agent/prompts/p.md", "content": "z"}, "id": "s2"},
            ]),
            AIMessage(content="sub done"),
            AIMessage(content="parent done"),
        ),
        toolchain=git_toolchain(),
        every=0,
    )
    assert await bot.send_message("delegate") == ""
    assert [a["name"] for a in bot.pending_interrupt["actions"]] == ["git_git_add", "write_file"]
    assert RAN == [] and target.read_text() == "old\n"
    assert await bot.resume_approval([{"type": "approve"}, {"type": "reject", "message": "no"}]) == "parent done"
    assert [r[0] for r in RAN] == ["git_git_add"] and target.read_text() == "old\n"


@pytest.mark.asyncio
async def test_mixed_batch_resumes_with_positional_decisions(monkeypatch, workspace):
    target = seed(workspace, "agent/prompts/p.md", "old\n")
    batch = AIMessage(content="", tool_calls=[
        {"name": "git_git_status", "args": {}, "id": "b1"},  # ungated
        {"name": "git_git_add", "args": {"files": ["a"]}, "id": "b2"},  # gated
        write("/scratch/free.txt", "free", "b3").tool_calls[0],  # ungated
        {"name": "write_file", "args": {"file_path": "/agent/prompts/p.md", "content": "new"}, "id": "b4"},  # gated
        {"name": "git_git_commit", "args": {"files": ["a"]}, "id": "b5"},  # gated
    ])
    bot, _, _, _ = await build_gated(
        monkeypatch, model=shell_model(batch, AIMessage(content="mixed done")), toolchain=git_toolchain(), every=0
    )
    await bot.send_message("go")
    assert [a["name"] for a in bot.pending_interrupt["actions"]] == ["git_git_add", "write_file", "git_git_commit"]
    assert await bot.resume_approval(
        [{"type": "approve"}, {"type": "reject", "message": "no"}, {"type": "approve"}]
    ) == "mixed done"
    assert sorted(r[0] for r in RAN) == ["git_git_add", "git_git_commit", "git_git_status"]
    assert target.read_text() == "old\n" and (workspace / "scratch/free.txt").read_text() == "free"
    messages = await bot.provider.get_thread_messages("chat-1")
    by_id = {m.tool_call_id: m for m in messages if isinstance(m, ToolMessage)}
    assert by_id["b4"].status == "error" and by_id["b2"].status != "error" and by_id["b5"].status != "error"
    assert_valid_history(messages)


# -- case-insensitive rules (case-insensitive bind mounts) ------------------------------

import itertools  # noqa: E402

from sparky.agent_runtime import (  # noqa: E402
    FILE_GATED_TOOLS,
    ApprovalGateError,
    _file_gates,
    build_permissions,
    verify_approval_gates,
)


def _decision(op, path):
    from deepagents.middleware.filesystem import _check_fs_permission

    return _check_fs_permission(build_permissions("shell"), op, path)


@pytest.mark.parametrize(
    "path",
    ["/.ENV", "/.Env", "/app/.eNv.local", "/agent/MCP.JSON", "/agent/Mcp.json", "/x/.ENV.PROD"],
)
def test_mixed_case_secret_paths_are_denied_for_read_and_write(path):
    assert _decision("read", path) == "deny" and _decision("write", path) == "deny"


@pytest.mark.parametrize(
    "path",
    ["/agent/src/SPARKY/Agent_Runtime.py", "/AGENT/PYPROJECT.TOML", "/.GIT/config", "/.Github/w/ci.yml",
     "/a/DOCKERFILE", "/a/Migrations/x.py", "/A/B.SQL", "/a/servers/CHAT/Turns.py"],
)
def test_mixed_case_hard_deny_paths_are_denied_for_write(path):
    assert _decision("write", path) == "deny"


@pytest.mark.parametrize(
    "path",
    ["/agent/PROMPTS/p.md", "/agent/src/SPARKY/Langchain_Toolchain.py", "/web_ui/src/components/chat/APPROVALCARD.JS",
     "/a/MAKEFILE", "/a/.CLAUDE/x", "/a/.Pre-Commit-Config.YAML", "/agent/SRC/CLI/x.py", "/a/tests/b/TEST_APPROVAL_X.PY",
     "/a/Mcp-Other.JSON", "/a/package.JSON"],
)
def test_mixed_case_sensitive_paths_are_gated(path):
    assert _decision("write", path) == "interrupt"


def test_lower_case_matches_are_unchanged_and_ordinary_paths_unaffected():
    assert _decision("read", "/.env.example") == "allow" and _decision("read", "/.ENV.EXAMPLE") == "allow"
    assert _decision("write", "/agent/prompts/p.md") == "interrupt"
    for path in ("/readme.md", "/agent/src/foo.py", "/Envelope.txt", "/environment.md", "/agent/src/sparky/other.py"):
        assert _decision("read", path) == "allow" and _decision("write", path) == "allow", path
    for combo in itertools.product(*[(ch.lower(), ch.upper()) for ch in ".env"]):
        assert _decision("read", "/" + "".join(combo)) == "deny"


@pytest.mark.asyncio
async def test_upper_case_env_read_is_denied_by_the_real_tool(monkeypatch, workspace):
    seed(workspace, ".env", "SECRET=1\n")
    bot, _, _, _ = await build_gated(
        monkeypatch, model=shell_model(call("read_file", {"file_path": "/.ENV"}, "r1"), AIMessage(content="done")), every=0
    )
    await bot.send_message("read")
    tools = [m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)]
    assert "permission denied" in tools[0].content.lower() and "SECRET" not in tools[0].content


# -- git server identification ---------------------------------------------------------


def test_git_tools_found_by_origin_even_when_the_server_is_renamed():
    origins = {
        "vcs_status": ("vcs", "git_status", True),
        "vcs_git_commit": ("vcs", "git_commit", True),
        "vcs_new_thing": ("vcs", "new_thing", True),  # not even a git_ name
        "vcs_git_log": ("vcs", "git_log", True),
        "fetch_fetch": ("fetch", "fetch", False),
    }
    assert git_gated_tool_names(origins, origins) == ["vcs_git_commit", "vcs_new_thing"]


def test_read_only_matches_the_unprefixed_name_from_the_origin():
    origins = {"git_git_status": ("git", "git_status", True), "git_git_remote": ("git", "git_remote", True)}
    assert git_gated_tool_names(origins, origins) == []
    # the server's own name is not what is matched: a raw name outside the allow-set is gated
    odd = {"vcs_git_status": ("vcs", "git_status_all", True)}
    assert git_gated_tool_names(odd, odd) == ["vcs_git_status"]


def test_fallback_without_origins_fails_closed():
    # prefix off, prefix on, and a renamed server whose prefix is unknown
    assert git_gated_tool_names(["git_add", "git_status"]) == ["git_add"]
    assert git_gated_tool_names(["git_git_add", "git_git_status"]) == ["git_git_add"]
    # renamed server, no origin: even a read-only name is gated (cannot be trusted)
    assert git_gated_tool_names(["vcs_git_add", "vcs_git_status"]) == ["vcs_git_add", "vcs_git_status"]
    # "git" in the middle of a word is not a git tool; my_git_x is gated (acceptable)
    assert git_gated_tool_names(["digit_sum", "legit_tool", "my_git_helper"]) == ["my_git_helper"]


def test_toolchain_records_origins_and_detects_the_git_server_by_command():
    from sparky.langchain_toolchain import LangChainToolchain, _TOOL_ORIGINS, mcp_tool_origins

    class T:
        def __init__(self, name):
            self.name = name

    class Client:
        connections = {"vcs": {"command": "uvx", "args": ["mcp-server-git"]}, "time": {"command": "uvx", "args": ["x"]}}

    tc = LangChainToolchain(Client())
    try:
        monkey = os.environ.get("SPARKY_MCP_TOOL_NAME_PREFIX")
        os.environ["SPARKY_MCP_TOOL_NAME_PREFIX"] = "true"
        tc._record_origins("vcs", [T("vcs_git_commit")])
        tc._record_origins("time", [T("time_get_time")])
        os.environ.pop("SPARKY_MCP_TOOL_NAME_PREFIX")
        tc._record_origins("vcs", [T("git_status")])
        origins = mcp_tool_origins()
        assert origins["vcs_git_commit"] == ("vcs", "git_commit", True)
        assert origins["time_get_time"] == ("time", "get_time", False)
        assert origins["git_status"] == ("vcs", "git_status", True)
    finally:
        if monkey is not None:
            os.environ["SPARKY_MCP_TOOL_NAME_PREFIX"] = monkey
        for k in ("vcs_git_commit", "time_get_time", "git_status"):
            _TOOL_ORIGINS.pop(k, None)


# -- file gates fail closed -------------------------------------------------------------


def test_missing_stock_gate_raises_instead_of_skipping(monkeypatch):
    from deepagents.middleware import _fs_interrupt

    real = _fs_interrupt._build_interrupt_on_from_permissions

    def without_delete(rules, backend=None):
        out = real(rules, backend)
        out.pop("delete")
        return out

    monkeypatch.setattr(_fs_interrupt, "_build_interrupt_on_from_permissions", without_delete)
    with pytest.raises(ApprovalGateError, match="delete"):
        _file_gates("shell")
    with pytest.raises(ApprovalGateError):
        build_all_interrupt_on("shell", False, [])
    with pytest.raises(ApprovalGateError):
        verify_approval_gates()


def test_gates_cover_every_file_tool_and_the_startup_check_passes():
    assert set(_file_gates("shell")) >= set(FILE_GATED_TOOLS)
    verify_approval_gates()


@pytest.mark.asyncio
async def test_startup_refuses_to_build_a_toolchain_when_gates_break(monkeypatch):
    from deepagents.middleware import _fs_interrupt

    from sparky.initialization import create_langchain_toolchain

    monkeypatch.setattr(_fs_interrupt, "_build_interrupt_on_from_permissions", lambda rules, backend=None: {})
    toolchain, error = await create_langchain_toolchain(log_prefix="test")
    assert toolchain is None and "Approval gate startup check failed" in error


# -- audit string keeps the target ------------------------------------------------------


def test_audit_string_names_tool_and_target_and_leaves_shell_alone():
    from servers.chat.turns import _command_of

    long = "x" * 5000
    w = _command_of({"name": "write_file", "args": {"file_path": "/agent/src/a.py", "content": long}})
    assert w.startswith("write_file /agent/src/a.py ") and len(w[:200]) == 200
    assert "/agent/src/a.py" in w[:200]
    assert _command_of({"name": "delete", "args": {"file_path": "/a/b"}}).startswith("delete /a/b ")
    assert _command_of({"name": "git_commit", "args": {"repo_path": "/app", "message": "m"}}).startswith("git_commit /app ")
    assert _command_of({"name": "x", "args": {"path": "/p"}}).startswith("x /p ")
    assert _command_of({"name": "execute", "args": {"command": "ls -la", "timeout": 5}}) == "ls -la"
    assert _command_of({"args": {"command": "ls"}}) == "ls"
    # a non-shell tool carrying a "command" argument is not recorded as a bare command
    assert _command_of({"name": "write_file", "args": {"file_path": "/a", "command": "rm -rf /"}}).startswith("write_file /a ")
