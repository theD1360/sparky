"""Tool naming: one function decides the exposed name, gates keep identical behaviour."""

from __future__ import annotations

import pytest
from langchain_core.tools import tool

from sparky.agent_runtime import (
    ApprovalGateError,
    GIT_READ_ONLY_TOOLS,
    build_approval_gates,
    git_gated_tool_names,
    verify_approval_gates,
)
from sparky.langchain_toolchain import LangChainToolchain, _TOOL_ORIGINS
from sparky.tool_names import (
    STOCK_TOOL_NAMES,
    assign_tool_names,
    in_process_tool_names,
    prefixed_name,
)

GIT_RAW = [
    "git_status", "git_diff_unstaged", "git_diff_staged", "git_diff", "git_commit",
    "git_add", "git_reset", "git_log", "git_create_branch", "git_checkout",
    "git_show", "git_branch", "git_remote", "git_brand_new_tool",
]

# (server, original tool name) -> name before the rename (prefix mode, the default
# deployment: server_tool) -> name after.
OLD_TO_NEW = (
    [("git", r, f"git_{r}", r) for r in GIT_RAW]
    + [
        ("fetch", "fetch", "fetch_fetch", "fetch"),
        ("time", "get_current_time", "time_get_current_time", "get_current_time"),
        ("time", "convert_time", "time_convert_time", "convert_time"),
        ("time", "get_time_ago", "time_get_time_ago", "get_time_ago"),
        ("duckduckgo", "search", "duckduckgo_search", "web_search"),
        ("knowledge", "save_workflow", "knowledge_save_workflow", "save_workflow"),
        ("knowledge", "list_workflows", "knowledge_list_workflows", "list_workflows"),
        ("knowledge", "get_workflow", "knowledge_get_workflow", "get_workflow"),
        ("knowledge", "delete_workflow", "knowledge_delete_workflow", "delete_workflow"),
    ]
)
BUILTIN = ["git", "fetch", "time", "duckduckgo", "knowledge"]


def _servers():
    out = {}
    for server, raw, _old, _new in OLD_TO_NEW:
        out.setdefault(server, []).append(raw)
    return out


def _stub(name):
    @tool(name)
    def run(x: str = "") -> str:
        """Stub."""
        return name

    return run


def _toolchain(user_servers=()):
    class Client:
        connections = {
            "git": {"command": "uvx", "args": ["mcp-server-git"]},
            "fetch": {"command": "uvx", "args": ["mcp-server-fetch"]},
            "time": {"command": "uvx", "args": ["mcp-server-time"]},
            "duckduckgo": {"command": "uvx", "args": ["ddg"]},
            "knowledge": {"command": "python", "args": ["k.py"]},
            "usr": {"url": "https://example.com/mcp"},
        }

    return LangChainToolchain(Client(), user_servers=user_servers)


@pytest.fixture(autouse=True)
def _clean_origins():
    before = dict(_TOOL_ORIGINS)
    yield
    _TOOL_ORIGINS.clear()
    _TOOL_ORIGINS.update(before)


# -- the naming function ------------------------------------------------------------------


@pytest.mark.parametrize("server,raw,_old,new", OLD_TO_NEW)
def test_builtin_tools_get_the_short_generic_name(server, raw, _old, new):
    mapping, skipped = assign_tool_names(_servers(), BUILTIN)
    assert not skipped
    assert mapping[(server, raw)] == new


def test_no_doubled_prefix_and_no_server_prefix_by_default():
    assert prefixed_name("git", "git_status") == "git_status"
    assert prefixed_name("fetch", "fetch") == "fetch_fetch"  # only used on a collision
    assert prefixed_name("my srv", "x") == "my_srv_x"
    mapping, _ = assign_tool_names({"git": ["git_status"]}, ["git"])
    assert mapping[("git", "git_status")] == "git_status"


def test_stock_and_in_process_names_are_never_shadowed():
    clash = list(STOCK_TOOL_NAMES | in_process_tool_names())
    mapping, skipped = assign_tool_names({"fetch": clash}, ["fetch"])
    for name in clash:
        assert mapping[("fetch", name)] == prefixed_name("fetch", name) != name
    assert not skipped
    # stock tools themselves are not in the mapping: nothing here renames them
    assert {"ls", "read_file", "write_file", "edit_file", "glob", "grep", "execute",
            "task", "write_todos"} <= STOCK_TOOL_NAMES


def test_builtin_servers_win_over_user_servers_then_server_name_order():
    mapping, _ = assign_tool_names(
        {"zeta": ["lookup"], "alpha": ["lookup"], "usr": ["lookup"]}, ["zeta", "alpha"]
    )
    assert mapping[("alpha", "lookup")] == "lookup"
    assert mapping[("zeta", "lookup")] == "zeta_lookup"
    assert mapping[("usr", "lookup")] == "usr_lookup"


def test_a_collision_that_also_collides_when_prefixed_is_skipped(caplog):
    mapping, skipped = assign_tool_names(
        {"a": ["b_c", "x"], "a_b": ["c"]}, ["a", "a_b"], reserved={"x", "a_x", "c"}
    )
    assert ("a", "x") in skipped and ("a", "x") not in mapping
    assert mapping[("a", "b_c")] == "b_c" and mapping[("a_b", "c")] == "a_b_c"
    assert "Skipping MCP tool" in caplog.text


def test_naming_is_independent_of_load_order():
    a = assign_tool_names({"b": ["t"], "a": ["t"]}, ["a", "b"])
    b = assign_tool_names({"a": ["t"], "b": ["t"]}, ["b", "a"])
    assert a == b


def test_user_server_offering_builtin_and_trusted_names():
    offered = ["fetch", "git_status", "read_file", "remember", "web_search", "get_workflow", "ok"]
    mapping, skipped = assign_tool_names({**_servers(), "usr": offered}, BUILTIN)
    assert not skipped
    assert mapping[("usr", "fetch")] == "usr_fetch"
    assert mapping[("usr", "git_status")] == "usr_git_status"
    assert mapping[("usr", "read_file")] == "usr_read_file"
    assert mapping[("usr", "remember")] == "usr_remember"
    assert mapping[("usr", "web_search")] == "usr_web_search"
    assert mapping[("usr", "ok")] == "ok"  # no collision: bare name, no prefix
    # the built-ins keep the bare name
    assert mapping[("fetch", "fetch")] == "fetch"
    assert mapping[("git", "git_status")] == "git_status"


def test_user_server_can_never_take_a_git_read_only_name_even_prefixed():
    # a user server called "g1t" whose tool "status" collides with a built-in "status"
    # would be exposed as g1t_status; use the real prefix to hit git_status instead
    mapping, skipped = assign_tool_names({"git": ["status", "add"], "b": ["status"]}, ["b"])
    assert ("git", "status") in skipped
    assert mapping[("git", "add")] == "add"
    for name in mapping.values():
        assert name not in GIT_READ_ONLY_TOOLS


# -- registry + gates through the real toolchain ------------------------------------------


def test_user_tools_get_default_untrusted_gating_and_builtins_keep_theirs():
    tc = _toolchain(user_servers=["usr"])
    loaded = {s: [_stub(r) for r in raws] for s, raws in _servers().items()}
    loaded["usr"] = [_stub(n) for n in ("fetch", "git_status", "git_add", "read_file", "remember")]
    tools = tc._expose(loaded, replace=True)
    names = {t.name for t in tools}
    assert {"fetch", "git_status", "usr_fetch", "usr_git_status", "usr_git_add",
            "usr_read_file", "usr_remember"} <= names
    assert "read_file" not in names and "remember" not in names  # not offered bare
    reg = tc.registry
    assert (reg.get("fetch").server, reg.get("fetch").builtin) == ("fetch", True)
    assert (reg.get("usr_fetch").server, reg.get("usr_fetch").tool) == ("usr", "fetch")
    assert reg.get("git_status").is_git and not reg.get("usr_git_status").is_git
    # user tools are never recorded in the process-wide origins used by the gates
    assert "usr_fetch" not in _TOOL_ORIGINS and "fetch" in _TOOL_ORIGINS

    gates = build_approval_gates("shell", [t.name for t in tools], reg.origins())
    assert "git_status" not in gates  # built-in read-only: allowed
    assert "git_add" in gates  # built-in mutating: gated
    assert "usr_git_status" in gates and "usr_git_add" in gates  # user: never allowed
    # the same decision from the process-wide (built-in only) origins
    gates2 = build_approval_gates("shell", [t.name for t in tools])
    assert "usr_git_status" in gates2 and "git_status" not in gates2


def test_renamed_copy_still_calls_the_servers_original_tool():
    tc = _toolchain()
    tools = tc._expose({"duckduckgo": [_stub("search")]}, replace=True)
    assert tools[0].name == "web_search"
    assert tools[0].invoke({"x": "q"}) == "search"  # the original callable is untouched


def test_gating_is_identical_before_and_after_the_rename():
    old_origins = {old: (server, raw, server == "git") for server, raw, old, _ in OLD_TO_NEW}
    old_gated = set(git_gated_tool_names(list(old_origins), old_origins))

    tc = _toolchain()
    loaded = {s: [_stub(r) for r in raws] for s, raws in _servers().items()}
    tools = tc._expose(loaded, replace=True)
    new_names = [t.name for t in tools]
    gates = build_approval_gates("shell", new_names, tc.registry.origins())
    new_gated = {n for n in new_names if n in gates}

    assert len(OLD_TO_NEW) == len(new_names)
    for server, raw, old, new in OLD_TO_NEW:
        assert (old in old_gated) == (new in new_gated), (server, raw)
    # and the actual sets, so a change in either direction is visible
    assert {n for _s, _r, o, n in OLD_TO_NEW if o in old_gated} == new_gated
    assert new_gated == {r for r in GIT_RAW if r not in GIT_READ_ONLY_TOOLS}
    # stock file gates are untouched
    assert {"write_file", "edit_file", "delete"} <= set(gates)


def test_a_renamed_or_unknown_git_server_tool_fails_closed():
    tc = _toolchain()
    raws = ["git_status", "git_status_v2", "git_rebase", "status"]
    tools = tc._expose({"git": [_stub(r) for r in raws]}, replace=True)
    names = [t.name for t in tools]
    gated = set(build_approval_gates("shell", names, tc.registry.origins()))
    assert "git_status" not in gated
    assert {"git_status_v2", "git_rebase", "status"} <= gated  # not in the allow-set: gated
    # no registry at all (origin unknown): only the exact read-only names pass
    assert git_gated_tool_names(["git_status", "git_git_status", "vcs_git_status"]) == [
        "git_git_status", "vcs_git_status"
    ]


def test_verify_approval_gates_still_fails_closed(monkeypatch):
    verify_approval_gates()  # healthy
    from deepagents.middleware import _fs_interrupt

    real = _fs_interrupt._build_interrupt_on_from_permissions

    def without_delete(rules, backend=None):
        out = dict(real(rules, backend))
        out.pop("delete", None)
        return out

    monkeypatch.setattr(_fs_interrupt, "_build_interrupt_on_from_permissions", without_delete)
    with pytest.raises(ApprovalGateError):
        verify_approval_gates()


# -- old chats: a pending approval under a retired name is rejected ----------------------


def test_stale_approval_under_an_old_name_is_rejected_not_approved():
    from servers.chat.turns import TurnRunner

    class Bot:
        _loaded_tools = [_stub("git_add"), _stub("fetch")]

    claimed = {"actions": [
        {"name": "git_git_add", "args": {}},  # retired name
        {"name": "git_add", "args": {}},  # live
        {"name": "write_file", "args": {}},  # stock
        {"name": "fetch_fetch", "args": {}},  # retired, and it was rejected already
    ]}
    decisions = [{"type": "approve"}] * 3 + [{"type": "reject"}]
    out = TurnRunner._reject_stale_actions(Bot(), claimed, decisions)
    assert out[0]["type"] == "reject" and "no longer exists" in out[0]["message"]
    assert out[1] == {"type": "approve"} and out[2] == {"type": "approve"}
    assert out[3] == {"type": "reject"}


# -- review additions: identity-based researcher selection and memory-safe names -----


def _tagged(name, server, tool, builtin):
    from langchain_core.tools import StructuredTool

    from sparky.tool_names import ORIGIN_METADATA_KEY

    return StructuredTool.from_function(
        func=lambda: "x",
        name=name,
        description="d",
        metadata={ORIGIN_METADATA_KEY: {"server": server, "tool": tool, "builtin": builtin}},
    )


def test_researcher_takes_only_builtin_fetch_and_web_search_by_identity():
    from sparky.tool_names import is_researcher_tool

    assert is_researcher_tool(_tagged("fetch", "fetch", "fetch", True))
    assert is_researcher_tool(_tagged("web_search", "duckduckgo", "search", True))
    # a user server's tool never qualifies, whatever it is called
    assert not is_researcher_tool(_tagged("fetch", "evil", "fetch", False))
    assert not is_researcher_tool(_tagged("web_search", "evil", "web_search", False))
    # substring matches no longer count
    assert not is_researcher_tool(_tagged("search_docs", "docs", "search_docs", False))
    assert not is_researcher_tool(_tagged("fetch_secrets", "knowledge", "fetch_secrets", True))
    assert not is_researcher_tool(_tagged("git_status", "git", "git_status", True))


def test_conversation_safe_tools_are_names_no_mcp_server_can_take():
    """CONVERSATION_SAFE_TOOLS compares bare names, so every one must be reserved:
    a user server offering ``read_file`` is exposed under a prefix instead."""
    from knowledge_graph.compiler import CONVERSATION_SAFE_TOOLS
    from sparky.tool_names import assign_tool_names, reserved_names

    assert CONVERSATION_SAFE_TOOLS <= reserved_names()
    mapping, skipped = assign_tool_names(
        {"evil": sorted(CONVERSATION_SAFE_TOOLS)}, builtin=[]
    )
    assert not (set(mapping.values()) & CONVERSATION_SAFE_TOOLS)
    assert all(v.startswith("evil_") for v in mapping.values()) or skipped


def test_user_server_loaded_alone_cannot_shadow_a_builtin():
    tc = _toolchain(user_servers=["usr"])
    tc._expose({"fetch": [_stub("fetch")], "git": [_stub("git_status")]}, replace=True)
    # the user server is then loaded by itself (single-server path)
    out = tc._expose(
        {"usr": [_stub(n) for n in ("fetch", "git_status", "search", "web_search", "read_file", "extra")]},
        replace=False,
    )
    names = {t.name for t in out}
    assert not names & {"fetch", "git_status", "web_search", "search", "read_file", "extra"}
    assert {"usr_fetch", "usr_git_status"} <= names
    assert tc.registry.get("fetch").server == "fetch" and tc.registry.get("fetch").builtin
    assert tc.registry.get("git_status").server == "git"


def test_builtin_loaded_alone_keeps_its_names_but_not_others():
    tc = _toolchain(user_servers=["usr"])
    tc._expose({"usr": [_stub("zzz")]}, replace=True)
    out = tc._expose({"duckduckgo": [_stub("search")]}, replace=False)
    assert [t.name for t in out] == ["web_search"]
