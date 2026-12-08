"""The edit_file diagnostic: whitespace drift, closest region, multiple matches, safety, a real agent run."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from sparky import edit_hints
from sparky.edit_hints import EditDiagnosticMiddleware, build_hint
from sparky.providers import LangChainProvider, ProviderConfig

NOT_FOUND = "Error: String not found in file: 'x'"
MULTI = "Error: String 'x' appears 3 times in file. Use replace_all=True to replace all instances."

CODE = "def f():\n    a = 1\n    b = 2\n    return a + b\n\n\ndef g():\n    return 0\n"


class FakeBackend:
    def __init__(self, text=CODE, encoding="utf-8", **extra):
        self.read_result = SimpleNamespace(
            error=None, file_data={"content": text, "encoding": encoding}, next_offset=None,
            total_lines=None, **extra,
        )
        self.reads = 0

    def read(self, path, offset=0, limit=2000):
        self.reads += 1
        return self.read_result

    async def aread(self, path, offset=0, limit=2000):
        return self.read(path, offset, limit)


def _req(old, path="/a.py", **extra):
    return SimpleNamespace(tool_call={"name": "edit_file", "id": "c1", "args": {"file_path": path, "old_string": old, **extra}})


def _err(text=NOT_FOUND):
    return ToolMessage(content=text, name="edit_file", tool_call_id="c1", status="error")


def _run(mw, old, result, **extra):
    return mw.wrap_tool_call(_req(old, **extra), lambda r: result)


def test_whitespace_drift_is_found_with_numbered_lines():
    mw = EditDiagnosticMiddleware(lambda: FakeBackend())
    out = _run(mw, "def f():\n  a = 1\n\tb = 2   \n", _err())
    assert out.status == "error" and out.content.startswith(NOT_FOUND)
    assert "ignoring whitespace was found at lines 1–3" in out.content
    assert "     2\t    a = 1" in out.content
    assert "Exact text in the file (copy as old_string):\n```\ndef f():\n    a = 1\n    b = 2\n```" in out.content


def test_callouts_name_what_differs():
    f = lambda c, o: build_hint(c, o, "not_found")
    assert "indentation: file has 4 spaces on lines 2\u20133, old_string has 2 spaces" in f("x\n    a\n    b\n", "x\n  a\n  b\n")
    assert "the file uses tabs, old_string uses spaces (lines 2\u20133)" in f("x\n\ta\n\tb\n", "x\n    a\n    b\n")
    assert "trailing spaces in the file on line 2." in f("x\ny  \n", "x\ny\n")
    assert "old_string has trailing spaces on line 2." in f("x\ny\n", "x\ny  \n")
    assert "the file has CRLF" in f("x\r\ny\r\n", "x  \ny\n")
    assert "old_string has CRLF" in f("x\ny\n", "x\r\ny  \r\n")
    assert "spacing inside the line differs on line 2" in f("x\na  =  1\n", "x\na = 1\n")
    notes = [l for l in build_hint("x\n    a\n    b  \n", "x\n  a\n  b\n", "not_found").splitlines()
             if l.startswith(("indentation", "trailing", "old_string", "spacing"))]
    assert 1 <= len(notes) <= 3


def test_the_copy_block_fence_survives_backticks_and_is_capped():
    out = build_hint("x = 1\n```py\n  y = 2\n```\n", "x = 1\n```py\ny = 2\n```\n", "not_found")
    assert "````\nx = 1\n```py\n  y = 2\n```\n````" in out
    big = "".join(f"    line{i} = '{'w' * 60}'\n" for i in range(30))
    long = build_hint(big, big.replace("    ", "  "), "not_found")
    assert len(long) <= edit_hints.MAX_HINT_CHARS
    assert "[clipped]" in long and long.rstrip().endswith("```") and "     1\t" not in long


def test_changed_line_reports_closest_region_and_first_difference():
    mw = EditDiagnosticMiddleware(lambda: FakeBackend())
    out = _run(mw, "def f():\n    a = 1\n    b = 3\n    return a + b\n", _err())
    assert "Closest region: lines 1–4" in out.content and "% similar" in out.content
    assert "First differing line 3" in out.content and "`b = 2`" in out.content
    assert "Exact text in the file (copy as old_string):\n```\ndef f():\n    a = 1\n    b = 2\n    return a + b\n```" in out.content


def test_nothing_similar():
    mw = EditDiagnosticMiddleware(lambda: FakeBackend())
    out = _run(mw, "zzzzzzzzzzzz qqqqqqqq", _err())
    assert "No region of the file is similar" in out.content


def test_multiple_matches_list_line_numbers():
    text = "x = 1\ny\nx = 1\nz\nx = 1\n"
    mw = EditDiagnosticMiddleware(lambda: FakeBackend(text))
    out = _run(mw, "x = 1", _err(MULTI))
    assert "start at lines 1, 3, 5" in out.content
    assert _run(mw, "x = 1", _err(MULTI), replace_all=True).content == MULTI


def test_multiple_matches_capped_at_ten():
    mw = EditDiagnosticMiddleware(lambda: FakeBackend("a\n" * 30))
    out = _run(mw, "a", _err(MULTI))
    assert "1, 2, 3, 4, 5, 6, 7, 8, 9, 10 (and more)" in out.content


def test_success_and_other_errors_untouched():
    backend = FakeBackend()
    mw = EditDiagnosticMiddleware(lambda: backend)
    ok = ToolMessage(content="Successfully replaced 1 instance(s)", name="edit_file", tool_call_id="c1")
    assert _run(mw, "x", ok) is ok
    other = _err("Error: File '/a.py' not found")
    assert _run(mw, "x", other) is other
    assert _run(mw, "x", _err("Error: permission denied for write on /a.py")).content.startswith("Error: perm")
    assert backend.reads == 0


def test_other_tools_untouched():
    mw = EditDiagnosticMiddleware(lambda: FakeBackend())
    req = SimpleNamespace(tool_call={"name": "read_file", "id": "c", "args": {}})
    res = _err()
    assert mw.wrap_tool_call(req, lambda r: res) is res


def test_a_failing_diagnostic_returns_the_original():
    def boom():
        raise RuntimeError("nope")

    res = _err()
    assert _run(EditDiagnosticMiddleware(boom), "q", res) is res
    with patch.object(edit_hints, "build_hint", side_effect=ValueError("x")):
        assert _run(EditDiagnosticMiddleware(lambda: FakeBackend()), "q", res) is res


def test_large_and_binary_files_are_skipped():
    res = _err()
    assert _run(EditDiagnosticMiddleware(lambda: FakeBackend("a" * 2_100_000)), "q", res) is res
    assert _run(EditDiagnosticMiddleware(lambda: FakeBackend("AAAA", encoding="base64")), "q", res) is res
    assert _run(EditDiagnosticMiddleware(lambda: FakeBackend("x\n", total_lines=50_000)), "q", res) is res
    paged = FakeBackend("x\n")
    paged.read_result.next_offset = 20001
    assert _run(EditDiagnosticMiddleware(lambda: paged), "q", res) is res


def test_a_file_the_agent_cannot_read_gets_no_hint():
    from sparky.agent_runtime import FilesystemPermission

    rules = [FilesystemPermission(operations=["read"], paths=["/**/secret.txt"], mode="deny")]
    backend = FakeBackend()
    res = _err()
    out = EditDiagnosticMiddleware(lambda: backend, rules).wrap_tool_call(_req("q", "/secret.txt"), lambda r: res)
    assert out is res and backend.reads == 0


def test_the_hint_is_short():
    text = "".join(f"line {i} " + "word " * 80 + "\n" for i in range(40))
    old = "".join(f"line {i} " + "word " * 79 + "\n" for i in range(40))
    assert len(build_hint(text, old, "not_found")) < 3000
    out = _run(EditDiagnosticMiddleware(lambda: FakeBackend(text)), old, _err())
    assert len(out.content) - len(NOT_FOUND) <= edit_hints.MAX_HINT_CHARS + 2


@pytest.mark.asyncio
async def test_async_path():
    mw = EditDiagnosticMiddleware(lambda: FakeBackend())

    async def handler(r):
        return _err()

    out = await mw.awrap_tool_call(_req("def f():\n  a = 1\n"), handler)
    assert "ignoring whitespace was found at lines 1–2" in out.content


class _Model(GenericFakeChatModel):
    def bind_tools(self, tools: Any, **kwargs: Any):
        return self


def _call(name, args, i):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"c{i}"}])


@pytest.mark.asyncio
async def test_a_real_agent_gets_the_hint_and_the_file_is_untouched(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text(CODE)
    monkeypatch.setenv("SPARKY_WORKSPACE", str(tmp_path))
    msgs = [
        _call("edit_file", {"file_path": "/a.py", "old_string": "def f():\n  a = 1\n", "new_string": "X"}, 1),
        _call("edit_file", {"file_path": "/a.py", "old_string": "    a = 2\n", "new_string": "X"}, 2),
        AIMessage(content="done"),
    ]
    provider = LangChainProvider(ProviderConfig(model_name="gemini-test", api_key="k", backend_mode="filesystem"))
    with patch("sparky.providers.langchain_provider.create_chat_model", return_value=_Model(messages=iter(msgs))):
        provider.initialize_model(checkpointer=InMemorySaver())
    response = await provider.send_message("go", thread_id="t-1")
    assert response.content == "done"
    history = (await provider.agent.aget_state({"configurable": {"thread_id": "t-1"}})).values["messages"]
    results = [m.content for m in history if isinstance(m, ToolMessage)]
    assert results[0].startswith("Error: String not found") and "ignoring whitespace was found at lines 1–2" in results[0]
    assert "Closest region" in results[1]
    assert (tmp_path / "a.py").read_text() == CODE
