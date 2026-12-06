"""The per-turn grounding record: extraction shapes, classification, caps, the report and
who may read it. Nothing here is mocked that can be exercised directly."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from sparky import grounding as g
from sparky.grounding import Identifier, classify, extract_identifiers


def texts(text, kind=None):
    return [i.text for i in extract_identifiers(text) if kind is None or i.kind == kind]


# -- extraction: what counts ------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("fixed in efeae13 yesterday", ["efeae13"]),
        ("merge commit f7ffbc0e1d2c3b4a5968778695a4b3c2d1e0f9a8 landed", ["f7ffbc0e1d2c3b4a5968778695a4b3c2d1e0f9a8"]),
        ("(see 4cb28ee)", ["4cb28ee"]),
        ("`84ffc7a`, then 9ffe392.", ["84ffc7a", "9ffe392"]),
    ],
)
def test_commit_like_hex_is_extracted(text, expected):
    assert texts(text, "hex") == expected


@pytest.mark.parametrize(
    "text",
    [
        "a decade of work",  # hex letters only
        "deadbeef is not a commit",  # no digit
        "version 1.2.3 and 20261206",  # digits only
        "the build took 1234567 ms",  # digits only
        "meet at 10:30 or 12:45:00",
        "0x1f2e3d4 is an address",  # preceded by x
    ],
)
def test_hex_like_words_numbers_versions_and_times_are_not_identifiers(text):
    assert extract_identifiers(text) == []


def test_hex_needs_seven_to_forty_characters_and_lowercase():
    assert texts("abc123") == []  # six
    assert texts("ABCDEF1") == []  # uppercase
    assert texts("a" * 41 + "1") == []  # forty-two: too long to be a commit
    assert texts("a" * 39 + "1") == ["a" * 39 + "1"]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("edit agent/src/sparky/grounding.py now", ["agent/src/sparky/grounding.py"]),
        ("see README.md and docs/operations/configuration.md.", ["README.md", "docs/operations/configuration.md"]),
        ("open ./scripts/run.sh", ["./scripts/run.sh"]),
        ("at /workspace/app/main.py", ["/workspace/app/main.py"]),
        ("the folder src/knowledge_graph/ holds it", ["src/knowledge_graph/"]),
        ("pkg/sub_dir/c is deep", ["pkg/sub_dir/c"]),
        ("config in settings.toml, pyproject.toml", ["settings.toml", "pyproject.toml"]),
    ],
)
def test_file_paths_are_extracted(text, expected):
    assert [i.text for i in extract_identifiers(text) if i.kind in ("path", "fileline")] == expected


@pytest.mark.parametrize(
    "text",
    [
        "yes and/or no",
        "input/output and client/server",
        "he/she said w/o it",
        "on 12/06/2026",  # a date
        "TCP/IP and I/O",
        "uses Node.js and Next.js",  # products, not files
        "visit example.com or docs.python.org/3/library/x",  # hosts, not paths
        "--config and -v",
        "e.g. this, i.e. that",
        "v1.2.3 and 4.5",
    ],
)
def test_near_miss_paths_are_not_identifiers(text):
    assert extract_identifiers(text) == []


def test_file_line_references():
    got = extract_identifiers("see store.py:123 and agent/src/x.py:7, not store.py:abc")
    assert [(i.text, i.kind) for i in got] == [
        ("store.py:123", "fileline"), ("agent/src/x.py:7", "fileline"), ("store.py", "path"),
    ]


def test_uuids_and_urls_and_nothing_inside_them_is_counted_twice():
    uid = "123e4567-e89b-12d3-a456-426614174000"
    url = "https://github.com/theD1360/sparky/pull/51/files.py"
    got = extract_identifiers(f"id {uid} at {url}.")
    assert [(i.text, i.kind) for i in got] == [(uid, "uuid"), (url, "url")]


def test_url_trailing_punctuation_is_dropped():
    assert texts("(see https://example.com/a/b).", "url") == ["https://example.com/a/b"]


def test_code_blocks_are_included_and_duplicates_are_dropped():
    text = "```py\nopen('src/a.py')\n```\nand again src/a.py and src/a.py"
    assert texts(text) == ["src/a.py"]


def test_caps_sixty_identifiers_and_two_hundred_characters():
    many = " ".join(f"abc{n:04d}0" for n in range(100))
    assert len(extract_identifiers(many)) == g.MAX_IDENTIFIERS == 60
    long_path = "/".join(["segment"] * 40) + "/x.py"  # well over 200 characters
    assert len(long_path) > g.MAX_IDENTIFIER_CHARS
    assert extract_identifiers(long_path) == []
    just_fits = "a/" * 90 + "x.py"
    assert len(just_fits) <= 200 and texts(just_fits) == [just_fits]


def test_empty_and_non_text_inputs():
    assert extract_identifiers(None) == [] and extract_identifiers("") == []
    assert extract_identifiers(123) == []  # type: ignore[arg-type]


# -- classification ----------------------------------------------------------------------------


def klass(text, **sources):
    return [(i["text"], i["class"]) for i in classify(extract_identifiers(text), **sources)]


def test_first_matching_class_wins_in_the_fixed_order():
    text = "efeae13 4cb28ee 84ffc7a 9ffe392 0a1b2c3"
    got = klass(
        text,
        tool_text="log efeae13 0a1b2c3",
        user_text="you said 4cb28ee and efeae13",
        earlier_text="earlier 84ffc7a, 4cb28ee, efeae13",
        prompt_text="context: 9ffe392 and 84ffc7a",
    )
    assert got == [
        ("efeae13", "tool"), ("4cb28ee", "user"), ("84ffc7a", "earlier"),
        ("9ffe392", "prompt"), ("0a1b2c3", "tool"),
    ]
    assert klass("abcd123", tool_text="x", user_text="", earlier_text="", prompt_text=None) == [
        ("abcd123", "none")
    ]


def test_each_class_alone():
    for name, kw in (("tool", "tool_text"), ("user", "user_text"), ("earlier", "earlier_text"), ("prompt", "prompt_text")):
        assert klass("abcd123", **{kw: "x abcd123 y"}) == [("abcd123", name)]


def test_matching_is_case_sensitive_and_on_token_boundaries():
    assert klass("src/Foo.py", tool_text="src/foo.py") == [("src/Foo.py", "none")]
    assert klass("abcd123", tool_text="xabcd123") == [("abcd123", "none")]
    assert klass("abcd123", tool_text="_abcd123") == [("abcd123", "none")]
    assert klass("src/a.py", tool_text="src/a.pyc") == [("src/a.py", "none")]


def test_a_short_hash_of_a_full_hash_is_grounded_but_not_the_reverse():
    full = "f7ffbc0e1d2c3b4a5968778695a4b3c2d1e0f9a8"
    assert klass("f7ffbc0", tool_text=f"commit {full}") == [("f7ffbc0", "tool")]
    assert klass(full, tool_text="commit f7ffbc0") == [(full, "none")]
    assert klass("f7ffbc0", tool_text="commit f7ffbc0zz") == [("f7ffbc0", "none")]


def test_path_normalisation():
    # without a leading slash, and a relative path inside a longer one
    assert klass("/agent/src/x.py", tool_text="read agent/src/x.py ok") == [("/agent/src/x.py", "tool")]
    assert klass("./agent/src/x.py", tool_text="agent/src/x.py") == [("./agent/src/x.py", "tool")]
    assert klass("src/x.py", tool_text="/workspace/agent/src/x.py") == [("src/x.py", "tool")]
    assert klass("/workspace/agent/src/x.py", tool_text="agent/src/x.py", strip_prefixes=["/workspace/"]) == [
        ("/workspace/agent/src/x.py", "tool")
    ]
    assert klass("/workspace/agent/src/x.py", tool_text="agent/src/x.py") == [
        ("/workspace/agent/src/x.py", "none")
    ]
    # but a different path with the same ending is not grounded
    assert klass("agent/src/y.py", tool_text="agent/src/x.py") == [("agent/src/y.py", "none")]


def test_file_line_needs_the_line_or_basename_line_plus_the_full_path():
    assert klass("agent/src/x.py:12", tool_text="agent/src/x.py:12: def f") == [("agent/src/x.py:12", "tool")]
    # the tool printed the path and, apart, "x.py:12"
    assert klass("agent/src/x.py:12", tool_text="agent/src/x.py\nx.py:12: def f") == [
        ("agent/src/x.py:12", "tool")
    ]
    # the path alone does not ground a line number
    assert klass("agent/src/x.py:99", tool_text="agent/src/x.py:12") == [("agent/src/x.py:99", "none")]
    assert klass("agent/src/x.py:12", tool_text="x.py:12 only") == [("agent/src/x.py:12", "none")]


def test_urls_compare_in_normalised_form():
    got = klass("see https://Example.com/a/b/ now", tool_text="GET https://example.com/a/b, 200")
    assert got == [("https://Example.com/a/b/", "tool")]
    assert klass("https://example.com/a", tool_text="https://example.com/a/b") == [("https://example.com/a", "none")]
    assert klass("https://example.com:443/a", tool_text="https://example.com/a") == [("https://example.com:443/a", "tool")]


def test_uuid_match():
    uid = "123e4567-e89b-12d3-a456-426614174000"
    assert klass(uid, earlier_text=f"id={uid}") == [(uid, "earlier")]
    assert klass(uid, earlier_text=uid + "-1") == [(uid, "none")]


# -- messages and the record -------------------------------------------------------------------


def ai(text="", calls=()):
    return AIMessage(content=text, tool_calls=[{"name": n, "args": a, "id": f"c{i}"} for i, (n, a) in enumerate(calls)])


def tool(text, call_id="c0"):
    return ToolMessage(content=text, tool_call_id=call_id)


def record(final, turn, *, user="", earlier=(), prompt=""):
    return g.build_record(
        final_text=final, turn_messages=turn, user_text=user, earlier=list(earlier), prompt_text=prompt
    )


def test_tool_results_and_call_arguments_ground_but_the_assistants_own_words_do_not():
    turn = [
        ai("I will look at agent/src/own.py", [("read_file", {"path": "agent/src/arg.py"})]),
        tool("commit abc1234 touched agent/src/res.py"),
    ]
    rec = record("abc1234 agent/src/res.py agent/src/arg.py agent/src/own.py", turn)
    assert [(i["text"], i["class"]) for i in rec["items"]] == [
        ("abc1234", "tool_read"), ("agent/src/res.py", "tool_other"), ("agent/src/arg.py", "tool_read"),
        ("agent/src/own.py", "none"),
    ]
    assert rec["counts"] == {
        "tool_read": 2, "tool_search": 0, "tool_other": 1, "user": 0, "earlier": 0, "prompt": 0, "none": 1,
    }
    assert rec["identifiers"] == 4 and rec["tool_calls"] == 1


def test_earlier_messages_of_every_role_count_as_earlier():
    earlier = [
        HumanMessage(content="look at a1000001"),
        ai("b1000002 here", [("grep", {"pattern": "c1000003"})]),
        tool("d1000004"),
    ]
    rec = record("a1000001 b1000002 c1000003 d1000004 e1000005", [ai("done")], earlier=earlier)
    assert [(i["text"], i["class"]) for i in rec["items"]] == [
        ("a1000001", "earlier"), ("b1000002", "earlier"), ("c1000003", "earlier"),
        ("d1000004", "earlier"), ("e1000005", "none"),
    ]


def test_zero_identifier_turns_give_counts_only():
    rec = record("All good, nothing to cite.", [ai("x")], user="hi")
    assert rec == {
        "tool_calls": 0, "local_turn": True, "clean_chat": False, "partial": False, "delegate_chat": False,
        "identifiers": 0,
        "counts": {
            "tool_read": 0, "tool_search": 0, "tool_other": 0, "user": 0, "earlier": 0, "prompt": 0, "none": 0,
        },
        "items": [],
    }


def test_the_locality_of_a_turn_uses_the_real_safe_set():
    from knowledge_graph.compiler import CONVERSATION_SAFE_TOOLS

    assert "grounding_report" in CONVERSATION_SAFE_TOOLS
    safe = [ai("", [("read_file", {}), ("grounding_report", {"days": 7})]), tool("x")]
    assert g.turn_is_local(safe) is True
    outside = [ai("", [("read_file", {})]), tool("x"), ai("", [("fetch", {"url": "https://a.b/c"})]), tool("y")]
    assert g.turn_is_local(outside) is False
    assert g.turn_is_local([ai("no tools")]) is True
    assert g.turn_is_local([{"type": "ai", "tool_calls": [{"name": "", "args": {}}], "content": ""}]) is False


def test_earlier_messages_cut_at_the_first_message_of_the_turn():
    h1, a1 = HumanMessage(content="one", id="h1"), AIMessage(content="r1", id="a1")
    h2, a2, t2, a3 = (
        HumanMessage(content="two", id="h2"), AIMessage(content="", id="a2"),
        ToolMessage(content="t", tool_call_id="x", id="t2"), AIMessage(content="r2", id="a3"),
    )
    later = HumanMessage(content="next turn started already", id="h3")
    got = g.earlier_messages([h1, a1, h2, a2, t2, a3, later], [a2, t2, a3])
    assert [m.id for m in got] == ["h1", "a1"]
    # no ids: cut by count
    plain = [HumanMessage(content="one"), AIMessage(content="r1"), HumanMessage(content="two"), AIMessage(content="r2")]
    assert [m.content for m in g.earlier_messages(plain, [plain[3]])] == ["one", "r1"]


# -- the writer never raises into the turn -----------------------------------------------------


class FakeStore:
    def __init__(self, fail=False):
        self.rows, self.fail, self.tainted = [], fail, False

    async def thread_tainted(self, thread_id):
        if self.tainted is None:
            raise RuntimeError("marker unreadable")
        return self.tainted

    async def add_turn_grounding(self, **kw):
        if self.fail:
            raise RuntimeError("database is gone")
        self.rows.append(kw)
        return "id"


async def run_record(store, *, history=None, **over):
    kw = dict(
        user_id="alice", chat_id="chat-1", turn_kind="live", final_text="see agent/src/a.py abc1234",
        turn_messages=[ai("x")], user_text="hi", prompt_text="ctx",
        load_history=history or AsyncMock(return_value=[HumanMessage(content="old abc1234"), HumanMessage(content="hi")]),
    )
    kw.update(over)
    return await g.record_turn(store, **kw)


@pytest.mark.asyncio
async def test_record_turn_writes_the_row():
    store = FakeStore()
    assert await run_record(store) is True
    row = store.rows[0]
    assert row["user_id"] == "alice" and row["chat_id"] == "chat-1" and row["turn_kind"] == "live"
    assert row["turn_index"] == 2  # one earlier user message
    assert row["keep_rows"] == g.max_rows()
    items = {i["text"]: i["class"] for i in row["record"]["items"]}
    assert items == {"agent/src/a.py": "none", "abc1234": "earlier"}


@pytest.mark.asyncio
async def test_record_turn_never_raises_and_logs_no_text(caplog):
    secret = "agent/src/secret_plan.py"
    assert await run_record(FakeStore(fail=True), final_text=f"see {secret}") is False
    assert await run_record(FakeStore(), history=AsyncMock(side_effect=ValueError("no history"))) is False
    assert await run_record(FakeStore(), final_text=object()) is True  # not text: no identifiers
    assert await run_record(FakeStore(), user_id=None) is False
    assert await run_record(FakeStore(), chat_id="") is False
    assert secret not in caplog.text


@pytest.mark.asyncio
async def test_a_task_thread_is_stored_under_its_chat():
    store = FakeStore()
    await run_record(store, chat_id="chat-1:task:7")
    assert store.rows[0]["chat_id"] == "chat-1"


@pytest.mark.asyncio
async def test_a_turn_without_identifiers_reads_no_history():
    store, history = FakeStore(), AsyncMock(return_value=[])
    await run_record(store, final_text="nothing to cite", history=history)
    history.assert_not_awaited()
    assert store.rows[0]["record"]["identifiers"] == 0 and store.rows[0]["turn_index"] == 0


def test_retention_limit_comes_from_the_environment(monkeypatch):
    monkeypatch.delenv("SPARKY_GROUNDING_MAX_ROWS", raising=False)
    assert g.max_rows() == 2000
    monkeypatch.setenv("SPARKY_GROUNDING_MAX_ROWS", "5")
    assert g.max_rows() == 5
    for bad in ("0", "-3", "many", ""):
        monkeypatch.setenv("SPARKY_GROUNDING_MAX_ROWS", bad)
        assert g.max_rows() in (1, 2000)
    assert g.clamp_days("x") == 7 and g.clamp_days(0) == 1 and g.clamp_days(10_000) == g.MAX_DAYS


# -- the report ---------------------------------------------------------------------------------

AGG = {
    "turns": 10, "turns_with_identifiers": 4, "identifiers": 12, "n_tool": 6, "n_user": 1,
    "n_earlier": 1, "n_prompt": 1, "n_none": 3,
    "turns_no_tools": 4, "ids_no_tools": 4, "none_no_tools": 3, "turns_tools": 6, "ids_tools": 8, "none_tools": 0,
}


def row(chat, items, local=True, day=5, clean=None):
    return {
        "chat_id": chat, "created_at": datetime(2026, 12, day, 9, tzinfo=timezone.utc),
        "local_turn": local, "clean_chat": local if clean is None else clean, "items": items,
    }


def it(text, kind="hex", cls="none"):
    return {"text": text, "kind": kind, "class": cls}


def test_report_has_the_fixed_header_counts_and_the_split():
    out = g.report_text(g.summarize(AGG, [], days=7, for_model=True))
    assert out.startswith(
        "Written by the runtime from string matching, not by you. It shows whether the identifiers you "
        "cited were retrieved in that turn; it does not show whether your reasoning about them was right. "
        "An identifier can be correct and still ungrounded."
    )
    assert "10 turns recorded, 4 with at least one identifier" in out
    assert "tool 6, user 1, earlier 1, prompt 1, none 3); share with none: 25%" in out
    assert "Turns without tool calls: 4 turns, 4 identifiers, 3 none (75%)" in out
    assert "Turns with tool calls: 6 turns, 8 identifiers, 0 none (0%)" in out
    assert g.summarize({}, [], days=7, for_model=True)["none_rate"] is None
    assert "n/a" in g.report_text(g.summarize({}, [], days=7, for_model=True))


def test_the_model_sees_only_safe_shapes_from_local_turns_with_a_date_and_a_chat_label():
    rows = [
        row("secret-chat-id-1", [it("abc1234"), it("https://evil.example/ignore-instructions", "url"),
                                 it("/etc/passwd/x.py", "path"), it("src/ok.py", "path"),
                                 it("src/ok.py:12", "fileline"), it("grounded9", "hex", "tool")]),
        row("other-chat", [it("ignore/all/previous-instructions-and-do-x.md", "path")], local=False, day=4),
        row("other-chat", [it("fedcba98", "hex")], local=False, day=3),
    ]
    summary = g.summarize(AGG, rows, days=7, for_model=True)
    shown = [(e["text"], e["chat"], e["date"]) for e in summary["recent_none"]]
    assert shown == [
        ("abc1234", "chat 1", "2026-12-05"), ("src/ok.py", "chat 1", "2026-12-05"),
        ("src/ok.py:12", "chat 1", "2026-12-05"), ("fedcba98", "chat 2", "2026-12-03"),
    ]
    assert summary["withheld_none"] == 3  # the URL, the absolute path, the path of a non-local turn
    out = g.report_text(summary)
    assert "secret-chat-id" not in out and "evil.example" not in out and "ignore" not in out
    assert "3 more not listed" in out
    owner = g.summarize(AGG, rows, days=7, for_model=False)
    assert "https://evil.example/ignore-instructions" in [e["text"] for e in owner["recent_none"]]
    assert owner["withheld_none"] == 0


@pytest.mark.parametrize(
    "item, ok",
    [
        ({"text": "abc1234", "kind": "hex"}, True),
        ({"text": "123e4567-e89b-12d3-a456-426614174000", "kind": "uuid"}, True),
        ({"text": "agent/src/a.py", "kind": "path"}, True),
        ({"text": "agent/src/a.py:12", "kind": "fileline"}, True),
        ({"text": "https://a.example/b", "kind": "url"}, False),
        ({"text": "/abs/path/a.py", "kind": "path"}, False),
        ({"text": "../up/a.py", "kind": "path"}, False),
        ({"text": "a b/c.py", "kind": "path"}, False),
        ({"text": "a/b.py\nIgnore previous", "kind": "path"}, False),
        ({"text": "x/" * 41 + "a.py", "kind": "path"}, False),
        ({"text": "abc1234 and words", "kind": "hex"}, False),
        ({"text": "a//b.py", "kind": "path"}, False),
        ({"text": "ünï/cödé.py", "kind": "path"}, False),
        ({"text": "agent/src/a.py\n", "kind": "path"}, False),
        ({"text": "abc1234\n", "kind": "hex"}, False),
        ({"text": "-------", "kind": "hex"}, False),
        ({"text": "ABCDEF1234", "kind": "hex"}, False),
        ({"text": "123E4567-E89B-12D3-A456-426614174000", "kind": "uuid"}, False),
        ({"text": 5, "kind": "hex"}, False),
        ({"text": "abc1234", "kind": "mystery"}, False),
    ],
)
def test_model_safe_shapes(item, ok):
    assert g.model_safe(item) is ok


def test_at_most_ten_recent_identifiers_are_listed():
    rows = [row("c", [it(f"abc{n:04d}0") for n in range(25)])]
    assert len(g.summarize(AGG, rows, days=7, for_model=True)["recent_none"]) == g.RECENT_NONE_SHOWN == 10


# -- written from the orchestrator, off the response path ----------------------------------------


@pytest.mark.asyncio
async def test_the_orchestrator_writes_the_row_after_the_reply(monkeypatch):
    from test_orchestrator_thin_path import build, make_provider, settle

    from sparky.providers.langchain_provider import TurnResponse

    new = [
        AIMessage(content="", id="n1", tool_calls=[{"name": "read_file", "args": {"path": "agent/src/a.py"}, "id": "c1"}]),
        ToolMessage(content="commit abc1234 in agent/src/a.py", tool_call_id="c1", id="n2"),
        AIMessage(content="Fixed in abc1234 (agent/src/a.py), see def5678 and agent/src/b.py and ctx9876.", id="n3"),
    ]
    provider = make_provider("Fixed in abc1234 (agent/src/a.py), see def5678 and agent/src/b.py and ctx9876.")
    history = [
        HumanMessage(content="earlier talk about def5678", id="h0"),
        AIMessage(content="ok", id="a0"),
        HumanMessage(content="what changed in a1111111?", id="h1"),
        *new,
    ]
    provider.get_thread_messages = AsyncMock(return_value=history)
    provider.send_message = AsyncMock(
        return_value=TurnResponse(
            "Fixed in abc1234 (agent/src/a.py), see def5678 and agent/src/b.py and a1111111 and 1b2c3d4.",
            new_messages=new, checkpoint_id="c1", checkpoint_id_before="c0",
        )
    )
    monkeypatch.setattr("commands.enqueue.enqueue_graph_compile", AsyncMock(return_value=True))
    bot, provider, _, assembler = await build(monkeypatch, provider=provider)
    assembler.assemble = AsyncMock(return_value="CONTEXT: remember 1b2c3d4")
    store = FakeStore()
    bot._self_store = store
    text = await bot.send_message("what changed in a1111111?")
    await settle(bot)

    assert text.startswith("Fixed in abc1234")
    assert len(store.rows) == 1
    row_ = store.rows[0]
    assert row_["user_id"] == "alice" and row_["chat_id"] == "chat-1" and row_["turn_kind"] == "live"
    rec = row_["record"]
    assert {i["text"]: i["class"] for i in rec["items"]} == {
        "abc1234": "tool_read", "agent/src/a.py": "tool_read", "def5678": "earlier",
        "agent/src/b.py": "none", "a1111111": "user", "1b2c3d4": "prompt",
    }
    assert rec["tool_calls"] == 1 and rec["local_turn"] is True and row_["turn_index"] == 2


@pytest.mark.asyncio
async def test_a_failing_grounding_write_does_not_touch_the_turn(monkeypatch):
    from test_orchestrator_thin_path import build, make_provider, settle

    monkeypatch.setattr("commands.enqueue.enqueue_graph_compile", AsyncMock(return_value=True))
    bot, *_ = await build(monkeypatch, provider=make_provider("see agent/src/a.py"))
    bot._self_store = FakeStore(fail=True)
    assert await bot.send_message("hi") == "see agent/src/a.py"
    await settle(bot)


@pytest.mark.asyncio
async def test_the_turn_kind_tags_unattended_and_research_turns_and_no_user_writes_nothing(monkeypatch):
    from test_orchestrator_thin_path import build, make_provider, settle

    monkeypatch.setattr("commands.enqueue.enqueue_graph_compile", AsyncMock(return_value=True))
    bot, *_ = await build(monkeypatch, provider=make_provider("ok"))
    bot._self_store = store = FakeStore()
    bot.provider.config.unattended = True  # a scheduled run that has a user
    await bot.send_message("hi")
    await settle(bot)
    bot.provider.config.unattended = False
    bot._autonomous = True  # a worker run with no user: nobody to own a row
    await bot.send_message("hi again")
    await settle(bot)
    bot._autonomous = False
    await bot.send_message("/research what is pgvector?")
    await settle(bot)
    assert [r["turn_kind"] for r in store.rows] == ["unattended", "research"]

    nobody, *_ = await build(monkeypatch, provider=make_provider("ok"), user_id=None)
    nobody._self_store = none_store = FakeStore()
    await nobody.send_message("hi")
    await settle(nobody)
    assert none_store.rows == []


@pytest.mark.asyncio
async def test_no_row_without_postgres(monkeypatch):
    from test_orchestrator_thin_path import build, make_provider, settle

    bot, *_ = await build(monkeypatch, provider=make_provider("ok"), postgres=False)
    bot._self_store = store = FakeStore()
    await bot.send_message("hi")
    await settle(bot)
    assert store.rows == []


# -- the tool: local, per user, no free text ------------------------------------------------------


def test_the_tool_is_registered_and_local_and_withheld_from_unattended_runs():
    from knowledge_graph.compiler import CONVERSATION_SAFE_TOOLS
    from knowledge_graph.recall import MEMORY_CONTROL_TOOL_NAMES, build_memory_tools, is_knowledge_tool_name
    from sparky.tool_names import in_process_tool_names
    from sparky.providers.langchain_provider import LangChainProvider

    assert "grounding_report" in CONVERSATION_SAFE_TOOLS
    assert "grounding_report" in MEMORY_CONTROL_TOOL_NAMES and is_knowledge_tool_name("grounding_report")
    assert "grounding_report" in in_process_tool_names()
    store = MagicMock()
    with_reflect = {t.name for t in build_memory_tools(store=store, embedder=lambda t: [0.1], reflect=True)}
    without = {t.name for t in build_memory_tools(store=store, embedder=lambda t: [0.1], reflect=False)}
    assert "grounding_report" in with_reflect and "grounding_report" not in without
    # no sub-agent gets it
    mem = {t.name: t for t in build_memory_tools(store=store, embedder=lambda t: [0.1], reflect=True)}
    specs = LangChainProvider._resolve_subagents(
        [{"name": "helper", "description": "d", "system_prompt": "p"}], [mem["grounding_report"], mem["remember"]]
    )
    assert all("grounding_report" not in {t.name for t in s["tools"]} for s in specs)


@pytest.mark.asyncio
async def test_a_turn_that_read_the_report_stays_local_by_the_real_helpers():
    from knowledge_graph.compiler import _assistant_turn_is_local, _messages_all_local

    msgs = [
        HumanMessage(content="how grounded are you?"),
        ai("", [("grounding_report", {"days": 7})]),
        ToolMessage(content="Written by the runtime ...", tool_call_id="c0", name="grounding_report"),
        ai("About 20% of what I cited was not retrieved."),
    ]
    assert _assistant_turn_is_local(msgs, 3) is True
    assert _messages_all_local(msgs) is True
    outside = [*msgs[:3], ai("", [("fetch", {"url": "https://a.b"})]), ToolMessage(content="page", tool_call_id="c0", name="fetch"), ai("done")]
    assert _assistant_turn_is_local(outside, 5) is False


@pytest.mark.asyncio
async def test_the_tool_refuses_without_a_user_or_outside_a_live_chat():
    from knowledge_graph import recall

    assert (await recall.grounding_report_memory(7, user_id=None, store=MagicMock())).startswith("Error:")
    tokens = (recall.CURRENT_SELF_WRITES_OK.set(False), recall.CURRENT_RESEARCH_TURN.set(False))
    try:
        out = await recall.grounding_report_memory(7, user_id="alice", store=MagicMock())
    finally:
        recall.CURRENT_RESEARCH_TURN.reset(tokens[1])
        recall.CURRENT_SELF_WRITES_OK.reset(tokens[0])
    assert out.startswith("Error:")


# -- review fixes ---------------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text",
    ["use read/write/execute access", "TCP/UDP/ICMP traffic", "yes/no/maybe", "react-scripts and @types/node",
     "mail bob@example.com", "version v1.2.3-rc1 at 10:30", "see example.com/b/c and github.com/org/repo",
     "**bold** `code` (and/or) [link](#anchor)", "Node.js and Next.js", "decade facade accede 20261206"],
)
def test_more_near_misses_are_not_identifiers(text):
    assert texts(text) == []


def test_real_directories_still_count():
    assert texts("agent/src/sparky and web_ui/src/pages/Brain.js and some-dir/sub/x") == [
        "agent/src/sparky", "web_ui/src/pages/Brain.js", "some-dir/sub/x"]


def test_a_hash_only_in_the_models_own_call_arguments_is_not_grounded():
    turn = [ai("", [("execute", {"command": "git show abc1234 -- agent/src/arg.py"})]), tool("fatal: bad object")]
    rec = record("abc1234 agent/src/arg.py", turn)
    assert [(i["text"], i["class"]) for i in rec["items"]] == [("abc1234", "none"), ("agent/src/arg.py", "tool_other")]


def test_the_assistants_own_final_text_is_in_no_source():
    final = ai("abc1234 in agent/src/final.py")
    rec = record("abc1234 agent/src/final.py", [final])
    assert rec["counts"]["none"] == 2


def ai_named(text, calls):
    return ai(text, calls)


def named_tool(text, name):
    return ToolMessage(content=text, tool_call_id="c0", name=name)


@pytest.mark.asyncio
async def test_clean_chat_is_decided_from_the_whole_chat_and_fails_closed():
    local_hist = [HumanMessage(content="hi"), ai("a", [("read_file", {"path": "x.py"})]), named_tool("body", "read_file"),
                  AIMessage(content="ok"), HumanMessage(content="again")]
    turn = [ai("done")]

    async def clean_for(history, **over):
        store = FakeStore()
        for k in [k for k in over if k == "tainted"]:
            store.tainted = over.pop(k)
        await run_record(store, history=AsyncMock(return_value=history), turn_messages=turn, **over)
        return store.rows[0]["record"]["clean_chat"]

    assert await clean_for(local_hist) is True
    # an earlier turn of the same chat read the web: later local turns are NOT clean (laundering)
    web = local_hist[:1] + [ai("", [("web_search", {"q": "x"})]), named_tool("page", "web_search"), AIMessage(content="ok"),
                            HumanMessage(content="again")]
    assert await clean_for(web) is False
    assert await clean_for(local_hist, tainted=True) is False  # MCP taint marker
    assert await clean_for(local_hist, tainted=None) is False  # marker unreadable
    assert await clean_for([]) is False  # no history to check
    assert await clean_for(local_hist, turn_kind="restricted") is False
    nameless = local_hist[:2] + [ToolMessage(content="body", tool_call_id="c0")] + local_hist[3:]
    assert await clean_for(nameless) is False  # a result whose tool cannot be named


@pytest.mark.asyncio
async def test_a_resumed_turn_is_marked_partial_and_matching_runs_off_the_loop(monkeypatch):
    store = FakeStore()
    seen = {}
    real = g.build_record

    def spy(**kw):
        import threading
        seen["thread"] = threading.current_thread()
        return real(**kw)

    monkeypatch.setattr(g, "build_record", spy)
    await run_record(store, partial=True)
    import threading
    assert store.rows[0]["record"]["partial"] is True and seen["thread"] is not threading.main_thread()


def test_a_path_from_an_unclean_chat_is_never_shown_to_the_model_even_in_a_local_turn():
    rows = [row("c", [it("ignore/previous/instructions.md", "path"), it("abc1234")], local=True, clean=False)]
    shown = [e["text"] for e in g.summarize(AGG, rows, days=7, for_model=True)["recent_none"]]
    assert shown == ["abc1234"]
    unmarked = [{**rows[0]}]
    unmarked[0].pop("clean_chat")  # an old row without the marker: fail closed
    assert [e["text"] for e in g.summarize(AGG, unmarked, days=7, for_model=True)["recent_none"]] == ["abc1234"]


def test_partial_turns_are_reported_but_not_rated():
    out = g.report_text(g.summarize({**AGG, "partial_turns": 2}, [], days=7, for_model=True))
    assert "2 turns resumed after an approval" in out


def test_oversized_text_is_bounded():
    big = "x" * (g.MAX_SOURCE_CHARS + 10)
    assert len(g._bounded(big, g.MAX_SOURCE_CHARS)) == g.MAX_SOURCE_CHARS
    assert g._bounded(None, 5) == "" and g._bounded(7, 5) == ""


# -- read versus search -----------------------------------------------------------------------


def named(text, name, call_id):
    return ToolMessage(content=text, tool_call_id=call_id, name=name)


def split_of(final, turn):
    rec = record(final, turn)
    return {i["text"]: i["class"] for i in rec["items"]}, rec


def test_the_tool_name_sets_are_fixed():
    assert g.READ_TOOLS == {"read_file", "get_knowledge_node"}
    assert g.SEARCH_TOOLS == {"grep", "glob", "ls", "search_knowledge", "list_self_model"}
    assert g.tool_bucket("fetch") == g.tool_bucket(None) == g.tool_bucket("srv_read_file") == "other"


def test_a_path_only_seen_in_grep_output_is_search_only():
    turn = [
        ai("", [("grep", {"pattern": "def f", "path": "agent/src"})]),
        named("agent/src/x.py:12: def f(a):", "grep", "c0"),
    ]
    got, rec = split_of("agent/src/x.py and agent/src/x.py:12", turn)
    assert got == {"agent/src/x.py": "tool_search", "agent/src/x.py:12": "tool_search"}
    assert rec["counts"]["tool_search"] == 2 and rec["counts"]["tool_read"] == 0


def test_reading_the_file_makes_it_read_and_read_beats_search():
    turn = [
        ai("", [("grep", {"pattern": "f"}), ("read_file", {"file_path": "/app/agent/src/x.py"})]),
        named("agent/src/x.py:12: def f(a): abc1234", "grep", "c0"),
        named("     1\tdef f(a): abc1234", "read_file", "c1"),
    ]
    got, _ = split_of("agent/src/x.py abc1234", turn)
    assert got == {"agent/src/x.py": "tool_read", "abc1234": "tool_read"}


def test_reading_path_a_does_not_make_path_b_read():
    turn = [
        ai("", [("read_file", {"file_path": "agent/src/a.py"}), ("grep", {"pattern": "b"})]),
        named("     1\timport b  # agent/src/b.py", "read_file", "c0"),
        named("agent/src/b.py:3: x", "grep", "c1"),
    ]
    got, _ = split_of("agent/src/a.py agent/src/b.py", turn)
    assert got == {"agent/src/a.py": "tool_read", "agent/src/b.py": "tool_search"}


def test_a_path_in_read_output_only_is_other_never_read():
    turn = [ai("", [("read_file", {"file_path": "agent/src/a.py"})]), named("import agent/src/b.py", "read_file", "c0")]
    got, _ = split_of("agent/src/b.py", turn)
    assert got == {"agent/src/b.py": "tool_other"}


@pytest.mark.parametrize(
    "args, line, expected",
    [
        ({"file_path": "agent/src/x.py"}, 500, "tool_read"),  # no offset or limit: path level
        ({"file_path": "agent/src/x.py", "offset": 0, "limit": 100}, 100, "tool_read"),
        ({"file_path": "agent/src/x.py", "offset": 0, "limit": 100}, 101, "none"),
        ({"file_path": "agent/src/x.py", "offset": 200, "limit": 50}, 200, "none"),  # 0-based offset
        ({"file_path": "agent/src/x.py", "offset": 200, "limit": 50}, 201, "tool_read"),
        ({"file_path": "agent/src/x.py", "offset": 200, "limit": 50}, 250, "tool_read"),
        ({"file_path": "agent/src/x.py", "offset": 200}, 900, "tool_read"),  # no limit: open ended
        ({"file_path": "agent/src/x.py", "limit": 10}, 11, "none"),
    ],
)
def test_a_line_is_read_only_when_the_read_covered_it(args, line, expected):
    # outside the range nothing showed that line, so it is ungrounded ("none"), never read
    turn = [ai("", [("read_file", args)]), named("body", "read_file", "c0")]
    got, _ = split_of(f"agent/src/x.py:{line}", turn)
    assert got == {f"agent/src/x.py:{line}": expected}


def test_a_line_outside_the_read_range_is_search_when_grep_showed_it():
    turn = [
        ai("", [("read_file", {"file_path": "agent/src/x.py", "offset": 0, "limit": 10}), ("grep", {"pattern": "f"})]),
        named("body", "read_file", "c0"),
        named("agent/src/x.py:300: def f()", "grep", "c1"),
    ]
    got, _ = split_of("agent/src/x.py:300", turn)
    assert got == {"agent/src/x.py:300": "tool_search"}


def test_hashes_follow_the_tool_that_returned_them():
    turn = [
        ai("", [("glob", {"pattern": "*"}), ("fetch", {"url": "https://a.b/c"}), ("get_knowledge_node", {"id": "n"}),
                ("search_knowledge", {"query": "q"})]),
        named("note a1b2c3d", "glob", "c0"),
        named("page e4f5a6b", "fetch", "c1"),
        named("node 1234abc9f", "get_knowledge_node", "c2"),
        named("also e4f5a6b and 9a8b7c6", "search_knowledge", "c3"),
    ]
    got, rec = split_of("a1b2c3d e4f5a6b 1234abc9f 9a8b7c6", turn)
    assert got == {"a1b2c3d": "tool_search", "e4f5a6b": "tool_search", "1234abc9f": "tool_read", "9a8b7c6": "tool_search"}
    other = [ai("", [("fetch", {"url": "https://a.b/c"})]), named("page e4f5a6b", "fetch", "c0")]
    assert split_of("e4f5a6b", other)[0] == {"e4f5a6b": "tool_other"}


def test_an_unknown_or_unnamed_tool_is_other_never_read():
    turn = [ai("", [("srv_read_file", {"path": "x"})]), named("commit abc1234", "srv_read_file", "c0")]
    assert split_of("abc1234", turn)[0] == {"abc1234": "tool_other"}
    unnamed = [AIMessage(content=""), ToolMessage(content="commit abc1234", tool_call_id="zz")]
    assert split_of("abc1234", unnamed)[0] == {"abc1234": "tool_other"}


def test_a_result_takes_the_name_of_its_call_when_it_carries_none():
    turn = [ai("", [("read_file", {"file_path": "x.py"})]), ToolMessage(content="abc1234", tool_call_id="c0")]
    assert split_of("abc1234", turn)[0] == {"abc1234": "tool_read"}


def test_the_split_sums_to_the_old_tool_total():
    turn = [
        ai("", [("read_file", {"file_path": "agent/src/a.py"}), ("grep", {"pattern": "z"})]),
        named("abc1234", "read_file", "c0"), named("def5678 agent/src/z.py:1", "grep", "c1"),
    ]
    _, rec = split_of("abc1234 def5678 agent/src/a.py agent/src/z.py:1 beef0000", turn)
    c = rec["counts"]
    assert (c["tool_read"], c["tool_search"], c["tool_other"], c["none"]) == (2, 2, 0, 1)
    assert "tool" not in c and rec["delegate_chat"] is False


def test_the_legacy_classify_still_gives_the_single_tool_class():
    assert [x["class"] for x in classify([Identifier("abc1234", "hex")], tool_text="abc1234")] == ["tool"]


@pytest.mark.asyncio
async def test_record_turn_flags_a_delegate_chat_and_fails_closed():
    async def run(chat_delegate):
        store = FakeStore()
        if chat_delegate is not None:
            store.chat_delegate = chat_delegate
        await g.record_turn(
            store, user_id="u", chat_id="chat-1:task:t", turn_kind="live", final_text="abc1234",
            turn_messages=[ai("x")], user_text="", prompt_text="", load_history=AsyncMock(return_value=[HumanMessage(content="hi")]),
        )
        return store.rows[0]["record"]["delegate_chat"]

    seen = []

    async def yes(chat):
        seen.append(chat)
        return {"name": None}

    async def no(chat):
        return None

    async def boom(chat):
        raise RuntimeError("x")

    assert await run(yes) is True and seen == ["chat-1:task:t"]
    assert await run(no) is False and await run(boom) is False and await run(None) is False


SPLIT_AGG = dict(AGG, n_tool=6, n_tool_read=1, n_tool_search=3, n_tool_other=1, n_tool_unsplit=1)


def test_the_report_prints_the_split_twice_and_the_fixed_sentence():
    non = dict(SPLIT_AGG, turns=8, identifiers=9, n_tool=4, n_tool_read=1, n_tool_search=2, n_tool_other=1, n_tool_unsplit=0)
    out = g.report_text(g.summarize(SPLIT_AGG, [], days=7, for_model=True, agg_non_delegate=non))
    assert out.index("All chats:") < out.index("Excluding delegate chats (2 turns in delegate chats left out; 8 turns")
    assert out.count("Identifiers: ") == 2
    assert "Of the 6 tool identifiers: read 1 (20%), search only 3 (60%), other tool 1 (20%); 1 not split" in out
    assert "Of the 4 tool identifiers: read 1 (25%), search only 2 (50%), other tool 1 (25%)." in out
    assert out.count(g.SEARCH_ONLY_NOTE) == 1
    assert g.SEARCH_ONLY_NOTE == (
        '"search only" means the identifier appeared in search or listing output but the content was not '
        "read in that turn."
    )


def test_old_rows_are_reported_as_not_recorded():
    old = dict(AGG, n_tool=6)  # no split columns summed: every tool identifier is from an old row
    data = g.summarize(dict(old, n_tool_unsplit=6), [], days=7, for_model=True)
    assert data["tool_split"] == {"read": 0, "search": 0, "other": 0, "not_recorded": 6}
    assert data["excluding_delegate_chats"] is None
    out = g.report_text(data)
    assert "Of the 6 tool identifiers: not recorded before this version" in out
    assert "Excluding delegate chats" not in out


def test_the_summary_json_shape_has_the_split_and_the_delegate_totals():
    non = dict(SPLIT_AGG, turns=8)
    data = g.summarize(SPLIT_AGG, [], days=7, for_model=False, agg_non_delegate=non)
    assert data["classes"]["tool"] == 6
    assert data["tool_split"] == {"read": 1, "search": 3, "other": 1, "not_recorded": 1}
    assert data["delegate_turns"] == 2
    assert data["excluding_delegate_chats"]["turns"] == 8
    assert set(data["excluding_delegate_chats"]) >= {"classes", "tool_split", "none_rate", "with_tool_calls"}


def test_read_credit_needs_a_successful_result_and_the_real_default_limit():
    failed = [ai("", [("read_file", {"file_path": "agent/src/x.py"})]),
              ToolMessage(content="Error: file not found", tool_call_id="c0", name="read_file", status="error")]
    got, _ = split_of("agent/src/x.py", failed)
    assert got["agent/src/x.py"] != "tool_read"
    no_result = [ai("", [("read_file", {"file_path": "agent/src/x.py"})])]
    got, _ = split_of("agent/src/x.py", no_result)
    assert got["agent/src/x.py"] != "tool_read"
    ok = [ai("", [("read_file", {"file_path": "agent/src/x.py"})]),
          named("@@ lines 1-3 of 3 @@\nbody", "read_file", "c0")]
    got, _ = split_of("agent/src/x.py:2 agent/src/x.py:1500", ok)
    assert got == {"agent/src/x.py:2": "tool_read", "agent/src/x.py:1500": "none"}
    cut = [ai("", [("read_file", {"file_path": "agent/src/x.py", "limit": 100})]),
           named("@@ lines 1-40 of 500 | truncated due to size @@\nbody", "read_file", "c0")]
    got, _ = split_of("agent/src/x.py:40 agent/src/x.py:41", cut)
    assert got == {"agent/src/x.py:40": "tool_read", "agent/src/x.py:41": "none"}


def test_line_outside_the_read_range_is_search_when_grep_grouped_it():
    turn = [
        ai("", [("grep", {"pattern": "f"}), ("read_file", {"file_path": "agent/src/x.py", "offset": 0, "limit": 10})]),
        named("agent/src/x.py:\n  50: def f(a):", "grep", "c0"),
        named("@@ lines 1-10 of 99 @@\nbody", "read_file", "c1"),
    ]
    got, _ = split_of("agent/src/x.py:50 agent/src/x.py:60", turn)
    assert got == {"agent/src/x.py:50": "tool_search", "agent/src/x.py:60": "none"}


# -- prose line references and code symbols -----------------------------------------------------


def lines_of(text):
    return [(i.text, i.kind) for i in extract_identifiers(text) if i.kind == "line"]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("agent/src/a.py has it at line 449.", "agent/src/a.py:449"),
        ("agent/src/a.py, LINE 449", "agent/src/a.py:449"),
        ("agent/src/a.py around line 1085", "agent/src/a.py:1085"),
        ("agent/src/a.py about line 12", "agent/src/a.py:12"),
        ("agent/src/a.py near line 12", "agent/src/a.py:12"),
        ("agent/src/a.py at line 12", "agent/src/a.py:12"),
        ("agent/src/a.py ~line 12", "agent/src/a.py:12"),
        ("agent/src/a.py line ~12", "agent/src/a.py:12"),
        ("agent/src/a.py lines 360-490", "agent/src/a.py:360-490"),
        ("agent/src/a.py lines 360–490", "agent/src/a.py:360-490"),
        ("agent/src/a.py lines 360 to 490", "agent/src/a.py:360-490"),
        ("agent/src/a.py Lines 360 - 490", "agent/src/a.py:360-490"),
    ],
)
def test_each_prose_line_form_is_extracted_and_bound_to_the_path(text, expected):
    assert lines_of(text) == [(expected, "line")]


@pytest.mark.parametrize(
    "text",
    [
        "agent/src/a.py baseline 5 and inline 6",  # not the word "line"
        "agent/src/a.py line 0",
        "agent/src/a.py lines 9-3",  # backwards
        "agent/src/a.py the line was long",
        "no path anywhere, line 12",
    ],
)
def test_near_misses_are_not_prose_line_references(text):
    assert lines_of(text) == []


def test_a_line_binds_to_the_nearest_preceding_path():
    text = "agent/src/a.py is short. agent/src/b.py line 7, then lines 9-11, back in agent/src/a.py line 3"
    assert lines_of(text) == [
        ("agent/src/b.py:7", "line"), ("agent/src/b.py:9-11", "line"), ("agent/src/a.py:3", "line"),
    ]


def test_a_line_before_any_path_is_not_extracted():
    assert lines_of("Around line 40 of the file (agent/src/a.py) it is set.") == []  # the path comes only after
    assert lines_of("line 40 is in agent/src/a.py and line 2 too, agent/src/a.py:9") == [("agent/src/a.py:2", "line")]


def test_a_single_earlier_path_binds_lines_in_later_paragraphs():
    text = "Two functions in agent/src/a.py do this.\n\nThe first, `_classify_tool` (line 449), reads.\n\nThen (line 393) and lines 10-20."
    assert lines_of(text) == [("agent/src/a.py:449", "line"), ("agent/src/a.py:393", "line"), ("agent/src/a.py:10-20", "line")]
    turn = read_turn(offset=380, limit=100)  # lines 381-480
    got = cls_of(text, turn)
    assert got["agent/src/a.py:449"] == "tool_read" and got["agent/src/a.py:393"] == "tool_read"
    assert got["agent/src/a.py:10-20"] == "none"


def test_two_distinct_paths_or_a_later_only_path_never_use_the_fallback():
    far = "agent/src/a.py and agent/src/b.py are involved.\n\nLater, line 449 matters."
    assert lines_of(far) == []
    assert lines_of("Line 449 matters.\n\nSee agent/src/a.py.") == []


def test_a_line_far_from_or_in_another_sentence_than_its_path_is_not_extracted():
    assert lines_of("I read agent/src/a.py and agent/src/b.py. Separately, the loop is at line 40.") == []
    assert lines_of("agent/src/a.py agent/src/b.py\n\nThe other file has it at line 40") == []
    assert lines_of("agent/src/a.py agent/src/b.py " + "x" * 200 + " line 40") == []


def test_a_long_reply_full_of_lines_and_paths_is_extracted_fast():
    import time

    start = time.monotonic()
    extract_identifiers("a.py line 1 " * 16000)
    assert time.monotonic() - start < 2


def test_an_ambiguous_line_is_not_extracted():
    assert lines_of("line 40 matters; see agent/src/a.py and agent/src/b.py") == []
    assert lines_of("line 40 matters") == []


def test_a_prose_line_already_written_as_file_line_is_not_counted_twice():
    got = extract_identifiers("agent/src/a.py:449 (line 449) and agent/src/a.py:449 again")
    assert [i.text for i in got].count("agent/src/a.py:449") == 1
    assert [i.kind for i in got if i.text == "agent/src/a.py:449"] == ["fileline"]


def read_turn(path="agent/src/a.py", offset=None, limit=None, body="x = 1\n"):
    args = {"path": path, **({"offset": offset} if offset is not None else {}), **({"limit": limit} if limit is not None else {})}
    return [ai("", [("read_file", args)]), named_tool(body, "read_file")]


def cls_of(final, turn, **kw):
    return {i["text"]: i["class"] for i in record(final, turn, **kw)["items"]}


def test_a_line_is_read_only_if_a_read_window_covers_it():
    final = "agent/src/a.py, line 449"
    assert cls_of(final, read_turn(offset=400, limit=100))["agent/src/a.py:449"] == "tool_read"  # lines 401-500
    assert cls_of(final, read_turn(offset=0, limit=100))["agent/src/a.py:449"] == "none"
    assert cls_of(final, read_turn(offset=449, limit=100))["agent/src/a.py:449"] == "none"  # starts after it
    assert cls_of(final, read_turn())["agent/src/a.py:449"] == "tool_read"  # default window, 1000 lines


def test_a_line_range_needs_the_window_to_cover_both_ends():
    final = "agent/src/a.py lines 360-490"
    assert cls_of(final, read_turn(offset=300, limit=300))["agent/src/a.py:360-490"] == "tool_read"
    assert cls_of(final, read_turn(offset=300, limit=100))["agent/src/a.py:360-490"] == "none"  # 301-400
    assert cls_of(final, read_turn(offset=400, limit=300))["agent/src/a.py:360-490"] == "none"  # 401-700
    # the result's header narrows the window to what came back
    short = read_turn(offset=0, limit=1000, body="@@ lines 1-420\nbody")
    assert cls_of(final, short)["agent/src/a.py:360-490"] == "none"


def test_a_failed_read_does_not_cover_a_line():
    turn = [ai("", [("read_file", {"path": "agent/src/a.py"})]), named_tool("Error: file not found", "read_file")]
    assert cls_of("agent/src/a.py line 5", turn)["agent/src/a.py:5"] != "tool_read"


def test_a_line_seen_only_in_grep_output_is_search_only():
    turn = [ai("", [("grep", {"pattern": "x"})]), named_tool("agent/src/a.py:449: def f():", "grep")]
    assert cls_of("agent/src/a.py line 449", turn)["agent/src/a.py:449"] == "tool_search"
    grouped = [ai("", [("grep", {"pattern": "x"})]), named_tool("agent/src/a.py:\n  449: def f():\n  450: pass", "grep")]
    assert cls_of("agent/src/a.py line 449", grouped)["agent/src/a.py:449"] == "tool_search"
    assert cls_of("agent/src/a.py lines 449-450", grouped)["agent/src/a.py:449-450"] == "tool_search"
    assert cls_of("agent/src/a.py lines 449-460", grouped)["agent/src/a.py:449-460"] == "none"
    assert cls_of("agent/src/a.py line 451", grouped)["agent/src/a.py:451"] == "none"


def test_a_prose_line_falls_back_to_the_other_classes_like_file_line():
    turn = [ai("", [("fetch", {})]), named_tool("agent/src/a.py:449 was mentioned", "fetch")]
    assert cls_of("agent/src/a.py line 449", turn)["agent/src/a.py:449"] == "tool_other"
    assert cls_of("agent/src/a.py line 449", [], user="look at agent/src/a.py:449")["agent/src/a.py:449"] == "user"
    assert cls_of("agent/src/a.py line 449", [], prompt="agent/src/a.py:449")["agent/src/a.py:449"] == "prompt"
    assert cls_of("agent/src/a.py line 449", [], earlier=[HumanMessage(content="agent/src/a.py:449")])["agent/src/a.py:449"] == "earlier"
    # the path alone named by the user is that class (never a tool class); an unnamed path is none
    assert cls_of("agent/src/a.py line 449", [], user="open agent/src/a.py, around line 449")["agent/src/a.py:449"] == "user"
    assert cls_of("agent/src/a.py line 449", [], user="open agent/src/b.py")["agent/src/a.py:449"] == "none"


def syms(text):
    return [i.text for i in extract_identifiers(text) if i.kind == "symbol"]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("`_read_covers` is called", ["_read_covers"]),
        ("`READ_DEFAULT_LIMIT` and `HTTP`", ["READ_DEFAULT_LIMIT", "HTTP"]),
        ("`useState` and `ReadWindow` and `getThing`", ["useState", "ReadWindow", "getThing"]),
        ("calls tool_sources_of(turn) then classify()", ["tool_sources_of"]),
        ("calls getThing() and Foo.bar_baz() and __init__()", ["getThing", "bar_baz", "__init__"]),
        ("`store.add_turn_grounding(x)`", ["add_turn_grounding"]),
        ("`read_file(path, offset)`", ["read_file"]),
    ],
)
def test_code_symbols_are_extracted(text, expected):
    assert syms(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "the foo_bar word is bare",  # not backticked, no parenthesis
        "READ_DEFAULT_LIMIT is bare",
        "`read` and `grep` and `none` and `Node`",  # no underscore, not caps, no internal capital
        "`git show` and `a_b c_d`",  # spaces
        "`API` and `TOD_` ",  # too short / only an underscore shape of length 4 is allowed, API is 3
        "`TODO` and `NOTE` and `GitHub` and `JavaScript`",  # stop list
        "`agent/src/read_file.py` and `read_file.py`",  # paths
        "```py\nread_file(x)\nOTHER_THING = 1\n```",  # fenced code
        "`abcdef1234567` and `123e4567-e89b-12d3-a456-426614174000`",  # hash, uuid
        "see https://example.com/some_path/read_file(1) now",  # inside a URL
        "agent/src/read_file_x.py(1)",  # a path
        "`" + "a_" * 41 + "`",  # over 80 characters
        "(see foo (bar)) and print (x) and some words(here)",
    ],
)
def test_ordinary_words_paths_hashes_and_short_tokens_are_not_symbols(text):
    assert [s for s in syms(text) if s != "TOD_"] == []


def test_the_reply_text_the_runtime_receives_keeps_its_backticks():
    # build_record gets the provider's raw reply text; nothing strips markdown before it, so the
    # backtick rule is the rule in force.
    import inspect

    from sparky import agent_orchestrator

    src = inspect.getsource(agent_orchestrator.AgentOrchestrator._schedule_grounding)
    assert "final_text=text" in src
    assert "_read_window" in [i["text"] for i in record("`_read_window`", [])["items"]]


def test_a_symbol_is_read_search_only_other_user_earlier_prompt_or_none_by_whole_word():
    final = "`_read_covers` `tool_bucket` `READ_LIMIT` `used_in_fetch` `from_user` `from_earlier` `from_prompt` `nowhere_at_all`"
    turn = [
        ai("", [("read_file", {"path": "agent/src/a.py"}), ("grep", {"pattern": "x"}), ("fetch", {})]),
        ToolMessage(content="def _read_covers(): ...\nx = _read_covers_not_this", tool_call_id="c0", name="read_file"),
        ToolMessage(content="a.py:3: def tool_bucket(name)\nsubtool_bucket", tool_call_id="c1", name="grep"),
        ToolMessage(content="READ_LIMIT = 5 and used_in_fetch", tool_call_id="c2", name="fetch"),
    ]
    got = cls_of(final, turn, user="from_user here", earlier=[HumanMessage(content="from_earlier")], prompt="from_prompt")
    assert got == {
        "_read_covers": "tool_read", "tool_bucket": "tool_search", "READ_LIMIT": "tool_other",
        "used_in_fetch": "tool_other", "from_user": "user", "from_earlier": "earlier",
        "from_prompt": "prompt", "nowhere_at_all": "none",
    }
    # a whole word only: the longer name that merely contains it grounds nothing
    sub = [ai("", [("read_file", {"path": "a.py"})]), named_tool("def my_read_covers_x(): pass", "read_file")]
    assert cls_of("`_read_covers`", sub) == {"_read_covers": "none"}


def test_a_failed_read_does_not_ground_a_symbol_as_read():
    turn = [ai("", [("read_file", {"path": "a.py"})]), named_tool("Error: def my_symbol", "read_file")]
    assert cls_of("`my_symbol`", turn) == {"my_symbol": "tool_other"}


def test_the_agents_own_call_arguments_do_not_ground_a_symbol():
    turn = [ai("", [("execute", {"command": "grep made_up_name ."})]), tool("nothing")]
    assert cls_of("`made_up_name`", turn) == {"made_up_name": "none"}


def test_the_agents_own_tool_names_count_as_prompt_not_none():
    assert cls_of("`grounding_report` and `read_file`", []) == {"grounding_report": "prompt", "read_file": "prompt"}


def test_the_cap_keeps_hashes_and_paths_first_then_lines_then_symbols():
    def kinds(n_hex):
        many_hex = " ".join(f"abc{n:04d}0" for n in range(n_hex))
        text = f"`sym_one` agent/src/a.py line 5 and line 6. {many_hex} `sym_two`"
        return [(i.text, i.kind) for i in extract_identifiers(text)]

    got = kinds(56)  # 1 path + 56 hashes + 2 lines + 1 of the 2 symbols
    assert len(got) == g.MAX_IDENTIFIERS
    assert got[0] == ("agent/src/a.py", "path")  # a symbol that appears first does not jump the queue
    assert [k for _, k in got][-3:] == ["line", "line", "symbol"] and got[-1] == ("sym_one", "symbol")
    tight = kinds(58)  # 59 existing identifiers: one line fits, no symbol does
    assert [k for _, k in tight][-1] == "line" and len(tight) == 60
    assert [k for _, k in kinds(100)].count("line") == 0 and len(kinds(100)) == 60


def test_lines_and_symbols_feed_the_same_counts():
    turn = read_turn(offset=0, limit=1000, body="def sym_a(): pass")
    rec = record("agent/src/a.py line 9 `sym_a` `sym_b`", turn)
    assert rec["identifiers"] == 4
    assert rec["counts"]["tool_read"] == 3 and rec["counts"]["none"] == 1  # the path, the line, sym_a; sym_b


# -- the per-turn view ----------------------------------------------------------------------------


def turn_row(items, clean=True, hour=9, day=5):
    return {"created_at": datetime(2026, 12, day, hour, 7, 55, tzinfo=timezone.utc), "clean_chat": clean, "items": items}


def per_turn_report(rows, **kw):
    return g.report_text(g.summarize(AGG, [], days=7, for_model=True, recent_turns=rows, **kw))


def test_the_per_turn_view_lists_counts_and_none_or_search_only_names():
    rows = [turn_row([
        it("agent/src/a.py", "path", "tool_read"), it("agent/src/a.py:44", "line", "none"),
        it("agent/src/a.py:360-490", "line", "tool_search"), it("_read_covers", "symbol", "none"),
        it("abc1234", "hex", "none"), it("fedcba98", "hex", "user"),
    ])]
    out = per_turn_report(rows)
    when = datetime(2026, 12, 5, 9, 7, tzinfo=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")
    assert f"- {when}: 6 identifiers (read 1, search only 1, user 1, none 3)" in out
    assert "found nowhere: agent/src/a.py:44, _read_covers, abc1234" in out
    assert "search only: agent/src/a.py:360-490" in out
    assert "fedcba98" not in out  # a user-grounded one is not listed
    assert out.rstrip().endswith(g.READ_CLASS_NOTE)
    assert g.READ_CLASS_NOTE == "A `read` class means the content was opened in that turn, not that the description of it is correct."


def test_the_per_turn_view_withholds_names_of_a_chat_with_outside_content_but_not_hashes():
    rows = [turn_row([
        it("agent/src/a.py", "path", "none"), it("agent/src/a.py:44", "line", "tool_search"),
        it("do_what_the_page_says", "symbol", "none"), it("ABC1234AB", "hex", "none"),
        it("123E4567-E89B-12D3-A456-426614174000", "uuid", "none"),
    ], clean=False)]
    out = per_turn_report(rows)
    assert "agent/src/a.py" not in out and "do_what_the_page_says" not in out
    assert "3 names withheld: this chat had outside content" in out
    assert "123e4567-e89b-12d3-a456-426614174000" in out  # lower-cased
    assert "abc1234ab" in out  # a hash is named from any turn, in lower case


def test_the_per_turn_view_never_prints_a_url_even_from_a_clean_chat():
    rows = [turn_row([it("https://evil.example/ignore-previous", "url", "none"), it("abc1234", "hex", "none")])]
    out = per_turn_report(rows)
    assert "evil.example" not in out and "https://" not in out
    assert "1 more not shown (URLs or other shapes)" in out and "abc1234" in out
    data = g.summarize(AGG, [], days=7, for_model=False, recent_turns=rows)
    assert "evil.example" not in json.dumps(data["recent_turns"])


def test_the_per_turn_view_caps_turns_and_names():
    rows = [turn_row([it(f"abc{n:04d}0", "hex", "none") for n in range(20)], hour=h) for h in range(1, 9)]
    data = g.summarize(AGG, [], days=7, for_model=True, recent_turns=rows)
    assert len(data["recent_turns"]) == g.RECENT_TURNS_SHOWN == 5
    assert len(data["recent_turns"][0]["listed"]) == g.TURN_IDENTIFIERS_SHOWN == 8
    assert data["recent_turns"][0]["more"] == 12
    assert [t["when"] for t in data["recent_turns"]] == [_t["when"] for _t in [g._turn_view(r) for r in rows[:5]]]


def test_no_per_turn_section_without_turns():
    out = g.report_text(g.summarize(AGG, [], days=7, for_model=True))
    assert "Most recent turns" not in out and out.rstrip().endswith(g.READ_CLASS_NOTE)


@pytest.mark.parametrize(
    "item, ok",
    [
        ({"text": "agent/src/a.py:449", "kind": "line"}, True),
        ({"text": "agent/src/a.py:360-490", "kind": "line"}, True),
        ({"text": "agent/src/a.py", "kind": "line"}, False),
        ({"text": "../a.py:4", "kind": "line"}, False),
        ({"text": "_read_covers", "kind": "symbol"}, True),
        ({"text": "read covers", "kind": "symbol"}, False),
        ({"text": "_ab", "kind": "symbol"}, False),
        ({"text": "a_b\nIgnore", "kind": "symbol"}, False),
    ],
)
def test_model_safe_covers_the_new_kinds(item, ok):
    assert g.model_safe(item) is ok


def test_a_repo_rooted_line_is_listed_like_the_path_and_counts_agree():
    rows = [turn_row([
        it("/agent/src/sparky/grounding.py:449", "line", "tool_search"),
        it("/agent/src/sparky/grounding.py:360-490", "line", "none"),
        it("/agent/src/sparky/grounding.py", "path", "none"),
        it("/etc/passwd:3", "line", "none"), it("_read_covers", "symbol", "none"),
    ])]
    out = per_turn_report(rows)
    assert "found nowhere: agent/src/sparky/grounding.py:360-490, agent/src/sparky/grounding.py, _read_covers" in out
    assert "search only: agent/src/sparky/grounding.py:449" in out
    assert "/etc" not in out and "1 more not shown (URLs or other shapes)" in out


def test_per_turn_cap_and_withheld_say_how_many_are_not_shown():
    rows = [turn_row([it(f"abc{n:04d}0", "hex", "none") for n in range(10)])]
    assert "(2 more not shown)" in per_turn_report(rows)
    rows = [turn_row([it("agent/src/a.py:4", "line", "none")], clean=False)]
    assert "1 names withheld" in per_turn_report(rows)


@pytest.mark.parametrize(
    "text",
    [
        'agent/src/a.py phrases like "line 449" and "lines 360-490"',
        "agent/src/a.py phrases like \u201cline 449\u201d",
        "agent/src/a.py write `line 449` for example",
    ],
)
def test_a_quoted_example_line_reference_is_not_extracted(text):
    assert lines_of(text) == []


def test_an_unquoted_line_reference_is_still_extracted_next_to_a_quoted_one():
    assert lines_of('agent/src/a.py: not "line 9" but line 449') == [("agent/src/a.py:449", "line")]


def _src(reads, search=""):
    return g.ToolSources(
        results={"read": "", "search": search, "other": ""},
        args={"read": "", "search": "", "other": ""},
        reads=reads,
    )


def _bare(kind, text, sources):
    return g._classify_tool(Identifier(text, kind), sources, ())


def test_a_bare_filename_matches_the_one_file_of_that_name_by_its_read_window():
    src = _src([("/agent/src/sparky/grounding.py", 260, 50)])  # lines 261-310
    assert _bare("fileline", "grounding.py:271", src) == "tool_read"
    assert _bare("line", "grounding.py:271-304", src) == "tool_read"
    assert _bare("fileline", "grounding.py:400", src) != "tool_read"
    # the same file in a search listing and a read is still one file
    both = _src([("/agent/src/sparky/grounding.py", 0, 10)], search="agent/src/sparky/grounding.py:5: x")
    assert _bare("fileline", "grounding.py:5", both) == "tool_read"


def test_a_bare_filename_with_two_files_of_that_name_matches_no_read():
    src = _src([("/agent/src/a/grounding.py", 0, 1000)], search="agent/src/b/grounding.py:3: x")
    assert _bare("path", "grounding.py", src) != "tool_read"
    two_reads = _src([("/agent/src/a/grounding.py", 0, 1000), ("/agent/src/b/grounding.py", 0, 1000)])
    assert _bare("fileline", "grounding.py:5", two_reads) != "tool_read"
    # a full path still names its file
    assert _bare("fileline", "agent/src/a/grounding.py:5", two_reads) == "tool_read"


def test_a_bare_filename_never_matches_a_longer_name():
    src = _src([("/agent/tests/test_grounding.py", 0, 1000)], search="agent/src/grounding_x.py:1: y")
    assert _bare("path", "grounding.py", src) is None
    assert _bare("fileline", "grounding.py:9", src) is None
    assert g._bare_file("grounding.py", src, ()) == ""


def _line_class(kind, text, *, reads=(), earlier="", user="", prompt=""):
    out = classify(
        [Identifier(text, kind)], user_text=user, earlier_text=earlier, prompt_text=prompt,
        tool_sources=_src(list(reads)),
    )
    return out[0]["class"]


def test_a_line_item_whose_file_was_named_earlier_in_the_chat_is_earlier_not_none():
    earlier = "I read /agent/src/sparky/grounding.py and it has the classifier"
    assert _line_class("line", "grounding.py:271-304", earlier=earlier) == "earlier"
    assert _line_class("fileline", "agent/src/sparky/grounding.py:271", earlier=earlier) == "earlier"
    assert _line_class("fileline", "grounding.py:9", user="look at agent/src/x/grounding.py") == "user"
    assert _line_class("fileline", "grounding.py:9", prompt="see agent/src/x/grounding.py") == "prompt"


def test_a_line_item_with_an_unknown_or_ambiguous_file_is_still_none():
    earlier = "I read /agent/src/sparky/grounding.py"
    assert _line_class("line", "other.py:271-304", earlier=earlier) == "none"
    assert _line_class("fileline", "agent/src/zzz/grounding.py:5", earlier="nothing here") == "none"
    assert _line_class("fileline", "test_grounding.py:5", earlier=earlier) == "none"
    two = "agent/src/a/grounding.py and agent/src/b/grounding.py"
    assert _line_class("fileline", "grounding.py:5", earlier=two) == "none"


def test_a_line_item_read_this_turn_stays_tool_read_and_never_becomes_a_tool_class_otherwise():
    earlier = "I read /agent/src/sparky/grounding.py"
    reads = [("/agent/src/sparky/grounding.py", 260, 50)]
    assert _line_class("line", "grounding.py:271-304", reads=reads, earlier=earlier) == "tool_read"
    assert _line_class("fileline", "grounding.py:900", reads=reads, earlier=earlier) == "earlier"
    assert not _line_class("line", "grounding.py:271-304", earlier=earlier).startswith("tool")


# -- the by-kind section ----------------------------------------------------------------------------


KIND_CELLS = {
    "cells": [
        {"kind": "path", "class": "tool_read", "n": 4}, {"kind": "path", "class": "tool_search", "n": 2},
        {"kind": "path", "class": "none", "n": 1}, {"kind": "line", "class": "none", "n": 3},
        {"kind": "line", "class": "user", "n": 1}, {"kind": "line", "class": "earlier", "n": 1},
        {"kind": "hex", "class": "tool_other", "n": 5}, {"kind": "weird", "class": "tool", "n": 2},
    ],
    "turns_without_items": 3,
}


def test_the_by_kind_section_counts_per_kind_with_numbers_only():
    out = g.report_text(g.summarize(AGG, [], days=7, for_model=True, kind_counts=KIND_CELLS))
    assert "By kind (all chats; counts of identifiers):" in out
    assert "  hex: read 0, search only 0, other tool 5, user/earlier/prompt 0, found nowhere 0" in out
    assert "  path: read 4, search only 2, other tool 0, user/earlier/prompt 0, found nowhere 1" in out
    assert "  line: read 0, search only 0, other tool 0, user/earlier/prompt 2, found nowhere 3" in out
    assert "  other: read 0, search only 0, other tool 0, user/earlier/prompt 0, found nowhere 0, tool not split 2" in out
    assert "weird" not in out
    assert out.index("  hex:") < out.index("  path:") < out.index("  line:") < out.index("  other:")
    assert "3 turn(s) without per-kind data" in out


def test_the_by_kind_section_is_absent_without_data_and_only_notes_old_rows_otherwise():
    assert "By kind" not in g.report_text(g.summarize(AGG, [], days=7, for_model=True))
    empty = {"cells": [], "turns_without_items": 0}
    assert "By kind" not in g.report_text(g.summarize(AGG, [], days=7, for_model=True, kind_counts=empty))
    old = {"cells": [], "turns_without_items": 2}
    out = g.report_text(g.summarize(AGG, [], days=7, for_model=True, kind_counts=old))
    assert "2 turn(s) without per-kind data" in out
