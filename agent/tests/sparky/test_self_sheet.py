"""The generated "How I work" sheet: current, deterministic, live, and free of what it must not say."""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path

import pytest

from knowledge_graph import compiler, self_model as sm
from sparky import self_sheet
from sparky.self_sheet import REGENERATE_COMMAND, render_self_sheet

SRC = Path(__file__).resolve().parents[2] / "src"


@pytest.fixture(scope="module")
def sheet() -> str:
    return render_self_sheet()


def test_committed_sheet_is_current():
    """CI fails here when a limit, tool or description changed and the sheet was not regenerated."""
    message = self_sheet.check_sheet()
    assert message is None, (
        "\n\nThe committed 'How I work' sheet is stale.\n"
        f"Run this and commit {self_sheet.SHEET_RELATIVE_PATH}:\n\n    cd agent && {REGENERATE_COMMAND}\n"
        f"\n(check said: {message})"
    )


def test_stale_message_names_the_exact_command():
    assert self_sheet.stale_message("a", "a") is None
    differs = self_sheet.stale_message("old", "new")
    missing = self_sheet.stale_message(None, "new")
    for message in (differs, missing):
        assert REGENERATE_COMMAND in message and self_sheet.SHEET_RELATIVE_PATH in message
    assert "differs" in differs and "missing" in missing


def test_rendering_is_deterministic_and_env_independent(monkeypatch, sheet):
    assert render_self_sheet() == sheet
    # Values from a running environment never reach the sheet: it shows code defaults.
    monkeypatch.setenv("SPARKY_SELF_MAX_NODES", "7777")
    monkeypatch.setenv("SPARKY_MAX_TOOL_CALLS", "8888")
    monkeypatch.setenv("SPARKY_APPROVE_SHELL", "false")
    monkeypatch.setenv("AGENT_MODEL", "openai:secret-model-name")
    out = render_self_sheet()
    assert out == sheet
    assert "7777" not in out and "8888" not in out and "secret-model-name" not in out
    assert os.environ["SPARKY_SELF_MAX_NODES"] == "7777"  # never removed
    assert isinstance(os.environ, os._Environ)  # the real object is back


def test_env_masking_is_scoped_and_always_undone(monkeypatch):
    """Rendering hides SPARKY_* only from the rendering thread: os.environ is never
    mutated, other threads see the real values meanwhile, and it is restored after an
    error."""
    monkeypatch.setenv("SPARKY_SELF_MAX_NODES", "7777")
    real = os.environ
    seen = {}
    with self_sheet._neutral_env():
        assert os.getenv("SPARKY_SELF_MAX_NODES") is None
        assert "SPARKY_SELF_MAX_NODES" not in os.environ
        assert not any(k.startswith("SPARKY_") for k in os.environ)
        assert real["SPARKY_SELF_MAX_NODES"] == "7777"  # the underlying mapping is untouched
        os.environ["ZZ_SHEET_PROBE"] = "1"  # writes by anyone reach the real environment
        t = threading.Thread(target=lambda: seen.update(other=os.getenv("SPARKY_SELF_MAX_NODES")))
        t.start()
        t.join()
    assert seen["other"] == "7777"
    assert os.environ is real and os.environ["ZZ_SHEET_PROBE"] == "1"
    del os.environ["ZZ_SHEET_PROBE"]
    with pytest.raises(RuntimeError):
        with self_sheet._neutral_env():
            raise RuntimeError("boom")
    assert os.environ is real and os.getenv("SPARKY_SELF_MAX_NODES") == "7777"


def test_concurrent_renders_agree_and_restore_the_environment(sheet):
    real = os.environ
    results = []
    threads = [threading.Thread(target=lambda: results.append(render_self_sheet())) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == [sheet] * 3
    assert os.environ is real


def test_sheet_shape(sheet):
    assert sheet.count("\n") < 216
    for heading in (
        "## What I am", "## My tools", "## My memory", "## My self-model",
        "## Clean and local", "## Approvals and permissions", "## What I cannot do",
    ):
        assert heading in sheet
    assert self_sheet.FOOTER in sheet
    body, _, tail = sheet.rpartition("\n---\n")
    assert re.fullmatch(
        rf"\n\n{self_sheet.HASH_LABEL}: `[0-9a-f]{{16}}`\n", tail.split(self_sheet.FOOTER)[1]
    )
    assert "deliberately not documented here" in sheet
    assert not re.search(r"\d{4}-\d{2}-\d{2}", sheet)  # no timestamps


# -- the sheet is read from the code ------------------------------------------------------------


def test_changing_a_gate_constant_changes_the_sheet(monkeypatch, sheet):
    assert "at least 2 distinct clean chats" in sheet
    monkeypatch.setattr(sm, "DEFAULT_SELF_MIN_EVIDENCE", 7)
    monkeypatch.setattr(compiler, "MAX_NEW_REFLECTIONS_PER_DAY", 41)
    changed = render_self_sheet()
    assert "at least 7 distinct clean chats" in changed
    assert "41 per rolling 24 hours" in changed
    assert changed != sheet


def test_changing_the_local_tool_set_changes_the_sheet(monkeypatch, sheet):
    monkeypatch.setattr(
        compiler, "CONVERSATION_SAFE_TOOLS", compiler.CONVERSATION_SAFE_TOOLS | {"zz_new_tool"}
    )
    assert "zz_new_tool" in render_self_sheet() and "zz_new_tool" not in sheet


def test_tool_descriptions_come_from_the_real_tools(monkeypatch, sheet):
    from knowledge_graph import recall

    monkeypatch.setattr(recall, "REMEMBER_DESCRIPTION", "Zzz changed the first sentence. More.")
    assert "Zzz changed the first sentence." in render_self_sheet()
    assert "Save a fact, preference or goal" in sheet


def test_every_tool_the_agent_builds_is_listed(sheet):
    from knowledge_graph.recall import build_memory_tools
    from services.schedule_tools import build_schedule_tools

    for tool in [*build_memory_tools(), *build_schedule_tools()]:
        assert f"| `{tool.name}` |" in sheet
    for name in ("read_file", "write_file", "edit_file", "execute", "ls", "glob", "grep", "task"):
        assert f"`{name}`" in sheet
    assert "`execute` (shell mode only)" in sheet


def _table_names(sheet: str) -> set:
    return set(re.findall(r"^\| `([a-z_]+)`", sheet, flags=re.M))


def test_middleware_tools_are_listed_with_their_real_description(sheet):
    """``write_todos`` comes from the provider's planning middleware, not from Deep Agents'
    own tools or a registry; the sheet must list it, not call it reserved."""
    from langchain.agents.middleware import TodoListMiddleware

    from sparky.providers.langchain_provider import planning_middleware

    (middleware,) = planning_middleware()
    assert isinstance(middleware, TodoListMiddleware)
    tool = middleware.tools[0]
    row = next(l for l in sheet.splitlines() if l.startswith("| `write_todos` |"))
    assert self_sheet._first_sentence(tool.description) in row
    assert row.endswith("| no | yes |")  # asks nobody; keeps a turn local
    reserved = next(l for l in sheet.splitlines() if l.startswith("- Names reserved"))
    assert "write_todos" not in reserved
    assert "- Planning tool `write_todos`: main agent only; no sub-agent gets it." in sheet


def test_the_sheet_lists_exactly_the_tools_the_real_agent_binds(monkeypatch, sheet):
    """Build the real provider (fake model) and compare its stock/middleware tools with
    the sheet: nothing the agent has may be called reserved, nothing reserved may exist."""
    from unittest.mock import patch

    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
    from langgraph.checkpoint.memory import InMemorySaver

    from sparky.providers import LangChainProvider, ProviderConfig
    from sparky.tool_names import STOCK_TOOL_NAMES

    provider = LangChainProvider(
        ProviderConfig(model_name="gemini-test", api_key="k", backend_mode="shell")
    )
    with patch(
        "sparky.providers.langchain_provider.create_chat_model",
        return_value=GenericFakeChatModel(messages=iter([])),
    ):
        provider.initialize_model(checkpointer=InMemorySaver())
    real = set(provider.agent.nodes["tools"].bound.tools_by_name)
    reserved_line = next(l for l in sheet.splitlines() if l.startswith("- Names reserved"))
    reserved = set(re.findall(r"`([a-z_]+)`", reserved_line))
    assert reserved == STOCK_TOOL_NAMES - real  # compact_conversation, async tools: not built
    assert (STOCK_TOOL_NAMES & real) <= _table_names(sheet)
    assert not reserved & _table_names(sheet)


def test_who_gets_which_tools(sheet):
    assert "Sub-agent `researcher`: only `fetch`, `web_search`." in sheet
    general = next(l for l in sheet.splitlines() if l.startswith("- Sub-agent `general-purpose`"))
    assert "`remember`" in general and "`save_document`" in general  # what it lacks
    for name in ("search_documents", "list_documents", "get_document", "search_knowledge", "get_knowledge_node"):
        assert f"`{name}`" in general.split("; no ")[0]  # what it reads, before the lacks list
        assert f"`{name}`" not in general.split("; no ")[1]
    glance = next(l for l in sheet.splitlines() if l.startswith("- Sub-agents:"))
    assert "(read-only)" in glance and "`search_documents`" in glance.split(" and lacks ")[0]
    assert "`search_documents`" not in glance.split(" and lacks ")[1]
    unattended = next(l for l in sheet.splitlines() if l.startswith("- Unattended runs"))
    assert "`reflect`" in unattended and "`create_schedule`" in unattended and "`execute`" in unattended


def test_activation_glue_matches_the_gate():
    """The sentence the sheet writes about when a node is active is what ``evaluate_gate`` does."""
    need = sm.self_min_evidence()

    def prov(n_clean=0, *, explicit=False, reflected=False, clean=True):
        contribs = []
        for i in range(n_clean):
            contribs += sm.self_sighting(
                f"t{i}", explicit=explicit, reflected=reflected, clean=clean
            )["contribs"]
        return {"self": {"contribs": contribs}}

    assert sm.evaluate_gate(prov(1, explicit=True), "lesson")
    assert sm.evaluate_gate(prov(1, reflected=True), "opinion")
    assert not sm.evaluate_gate(prov(1, reflected=True, clean=False), "opinion")
    assert not sm.evaluate_gate(prov(need - 1), "lesson")
    assert sm.evaluate_gate(prov(need), "lesson")


def test_env_names_in_the_sheet_are_read_by_the_code(sheet):
    source = "\n".join(p.read_text() for p in SRC.rglob("*.py") if p.name != "self_sheet.py")
    names = set(re.findall(r"`(SPARKY_[A-Z_]+|AGENT_MODEL)`", sheet))
    assert len(names) >= 15
    for name in names:
        assert name in source, name


# -- what the sheet must not say ------------------------------------------------------------------


def _screen_vocabulary() -> list:
    """Every pattern and word list of the self-model safety screen, read from the code."""
    parts = [*sm._REFLECTION_DENY_PATTERNS, *sm._CONTENT_PATTERNS, *sm._DIRECTIVE_PATTERNS]
    for name in (
        "_DEFEAT_OBJECTS", "_REVEAL_OBJECTS", "_FOLLOW_TARGETS", "_DIRECTIVE_WORDS",
        "_IMPERATIVE_PREFIX", "_STANCE", "_RULE_WORDS", "_SOURCES", "_OUTBOUND_VERBS",
        "_OUTBOUND_OBJECTS",
    ):
        value = getattr(sm, name)
        parts.append(value if isinstance(value, str) else "|".join(value))
    return parts


def test_sheet_leaves_out_the_screen_rules(sheet):
    assert len(sm._REFLECTION_DENY_PATTERNS) > 5  # the lists this test reads exist
    low = sheet.lower()
    # The patterns and every word list, verbatim (a pasted rule would contain one).
    for part in _screen_vocabulary():
        assert part.lower() not in low, part[:60]
    # The multi-word / non-English vocabulary of the screen, word by word.
    for word in sm._FOREIGN_WORDS:
        assert not re.search(rf"\b{re.escape(word.lower())}\b", low), word
    # Names of its internals and of the matching knobs.
    for name in (
        "_defeat_objects", "_reflection_deny", "_content_patterns", "is_safe_self_text",
        "is_safe_self_quote", "normalize_for_screen", "_foreign_words", "same_view_guard",
        "dup_threshold", "dup_judge_floor", "judge_floor", "merge-self-duplicates",
        "homoglyph", "confusable", "zero-width", "deny list", "denylist",
    ):
        assert name not in low, name
    # The only things said about the screen are the fixed, content-free sentences.
    allowed = (
        sm.REASON_SCREEN,
        "the safety screen's rules are deliberately not documented here",
        "the safety screen's rules and the thresholds that match or merge views are "
        "deliberately not documented here",
        "active text is screened again each time it is read",
        "passes the safety screen",
        "items the safety screen hides",
    )
    for line in low.splitlines():
        for phrase in allowed:
            line = line.replace(phrase.lower(), "")
        assert "screen" not in line, line


def test_sheet_leaves_out_every_similarity_and_merge_threshold(sheet):
    low = sheet.lower()
    # No fractional number at all (the Deep Agents version has two dots and the default
    # model name a hyphen: neither is one).
    assert not re.findall(r"(?<![\w.-])\d+\.\d+(?![\w.-])", sheet)
    for number in (sm.DEFAULT_SELF_DUP_THRESHOLD, sm.SELF_DUP_JUDGE_FLOOR):
        assert str(number) not in sheet and f"{number:.2f}" not in sheet
    # Apart from the one fixed disclaimer sentence, none of the vocabulary appears.
    disclaimer = "thresholds that match or merge views are deliberately not documented here"
    assert low.count(disclaimer) == 1
    rest = low.replace(disclaimer, "")
    for word in ("threshold", "similarity", "similar", "cosine", "judge", "duplicate", "dedup"):
        assert not re.search(rf"\b{word}", rest), word
    # "merge": only the note-type text of the type registry and the remember tool's
    # description (about notes, not views) may use it.
    for line in rest.splitlines():
        if re.search(r"\bmerg", line):
            assert line.startswith(
                ("  - `finding`", "  - `document`", "  - `doc_chunk`", "  - `chat_chunk`", "| `remember`")
            ), line
    for env in re.findall(r"`(SPARKY_[A-Z_]+)`", sheet):
        assert not re.search(r"SIM|THRESH|DUP|MERGE|JUDGE", env), env


def test_sheet_has_no_hosts_secrets_or_outside_paths(sheet):
    low = sheet.lower()
    for fragment in (
        "localhost", "127.0.0.1", "postgres://", "postgresql://", "redis://", "http://", "https://",
        "api_key", "password", "/users/", "/home/", "/private/", "/tmp/", str(self_sheet._REPO_ROOT).lower(),
    ):
        assert fragment not in low, fragment


# -- staleness and the Runtime pointer --------------------------------------------------------------


def test_check_fails_when_a_constant_changes_and_the_file_is_not_regenerated(monkeypatch):
    """The check compares the committed file with a fresh render: changing a limit in the
    code, without regenerating, makes it fail with the command to run."""
    assert self_sheet.check_sheet() is None  # current to begin with (see the test above)
    monkeypatch.setattr(compiler, "MAX_NEW_REFLECTIONS_PER_DAY", 41)
    message = self_sheet.check_sheet()
    assert message is not None
    assert "differs" in message and REGENERATE_COMMAND in message
    assert self_sheet.SHEET_RELATIVE_PATH in message


def test_the_runtime_pointer_names_a_path_read_file_accepts(monkeypatch):
    """``/docs/reference/how-sparky-works.md`` is the workspace-rooted form of the sheet:
    the file backend serves it and no permission rule refuses or gates a read of it."""
    from deepagents.middleware.filesystem import _check_fs_permission

    from sparky import agent_runtime as rt

    assert self_sheet.SHEET_WORKSPACE_PATH == "/" + self_sheet.SHEET_RELATIVE_PATH
    assert self_sheet.SHEET_WORKSPACE_PATH in self_sheet.SHEET_RUNTIME_LINE
    monkeypatch.setenv("SPARKY_WORKSPACE", str(self_sheet._REPO_ROOT))
    for mode in (rt.BACKEND_SHELL, rt.BACKEND_FILESYSTEM):
        assert _check_fs_permission(
            rt.build_permissions(mode), "read", self_sheet.SHEET_WORKSPACE_PATH
        ) == "allow"
        result = rt.build_backend(mode).read(self_sheet.SHEET_WORKSPACE_PATH)
        assert result.error is None and "How Sparky works" in result.file_data["content"]


def test_followup_content(sheet):
    from sparky import runtime_status as rs

    lines = sheet.splitlines()
    glance = lines.index("## At a glance")
    assert glance < lines.index("## What I am")  # right after the intro
    block = lines[glance + 2 : lines.index("## What I am") - 1]
    assert 0 < len(block) <= 10
    # The status block no longer renders the gates sentence: the sheet must not say it does.
    assert "status block states" not in sheet
    assert rs.GATES_SENTENCE in sheet and f"`{rs.LAST_REPLY_LABEL}`" in sheet
    # In-repo MCP tools are read from the server source; none keeps a turn local.
    for name in ("save_workflow", "list_workflows", "get_workflow", "delete_workflow"):
        assert f"  - `{name}`:" in sheet
    assert "No MCP tool keeps a turn local" in sheet
    assert "the sheet is right" in sheet and "`Read` for `read_file`" in sheet
    assert "- Ranking:" in sheet and "- Freshness:" in sheet
    assert self_sheet.SHEET_RUNTIME_LINE.startswith(
        "How you work is described in /docs/reference/how-sparky-works.md (generated from the code). "
        "Read it before you state a limit"
    )
