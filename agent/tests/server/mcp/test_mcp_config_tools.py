"""Chat write tools, config tools (masking), memory and scheduled-task tools."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from mcp_helpers import issue_token, sdk_call, sdk_tool_names

pytestmark = pytest.mark.integration

ALL = ("chats:read", "chats:write", "config:read", "config:write", "memory", "tasks")


async def call(mcp_app, user_id, tool, args=None, scopes=ALL):
    token = await issue_token(mcp_app, user_id, scopes)
    return (await sdk_call(mcp_app, token, tool, args)).structuredContent


@pytest_asyncio.fixture
async def events(monkeypatch):
    seen: list[tuple] = []

    async def record(resource, action, **kw):
        seen.append((resource, action, kw.get("id"), kw.get("user_id")))

    for target in ("servers.chat.routes.user", "services.chat_service"):
        monkeypatch.setattr(f"{target}.emit_resource_event", record)
    return seen


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    """Every host resolves to a public address (the SSRF guard resolves names)."""
    import socket

    real = socket.getaddrinfo

    def fake(host, port, *a, **k):
        import ipaddress

        try:
            ipaddress.ip_address(str(host))
            is_literal = True
        except ValueError:
            is_literal = False
        if is_literal or host == "localhost" or str(host).startswith(("db", "postgres")):
            return real(host, port, *a, **k)  # IP literals and the test database connection
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake)


@pytest_asyncio.fixture
async def fake_cm(monkeypatch):
    from servers.chat import chat_server

    cm = type("CM", (), {})()
    cm.reload_tools_for_user = AsyncMock(return_value=(7, None))
    cm.set_chat_model = AsyncMock()
    cm.evict_chat = AsyncMock()
    monkeypatch.setattr(chat_server, "_connection_manager", cm)
    return cm


# -- chat writes ---------------------------------------------------------------


async def test_chat_writes_work_fire_events_and_respect_isolation(
    mcp_app, make_user, make_chat, events, fake_cm, monkeypatch
):
    alice, bob = await make_user("alice_w"), await make_user("bob_w")
    monkeypatch.setattr("knowledge_graph.retention.purge_chat", AsyncMock(return_value={}))
    created = await call(mcp_app, alice, "create_chat", {"name": "  Plans   2026 "})
    chat_id = created["chat_id"]
    assert ("chat", "created", chat_id, alice) in events
    chats = (await call(mcp_app, alice, "list_chats"))["chats"]
    assert chats[0]["id"] == chat_id and chats[0]["name"] == "Plans 2026"

    assert (await call(mcp_app, alice, "rename_chat", {"chat_id": chat_id, "name": "Renamed"}))["ok"]
    assert ("chat", "updated", chat_id, alice) in events
    assert (await call(mcp_app, alice, "archive_chat", {"chat_id": chat_id}))["archived"] is True
    assert ("chat", "archived", chat_id, alice) in events
    assert (await call(mcp_app, alice, "list_chats"))["chats"] == []
    listed = await call(mcp_app, alice, "list_chats", {"include_archived": True})
    assert listed["chats"][0]["archived"] is True
    await call(mcp_app, alice, "archive_chat", {"chat_id": chat_id, "archived": False})
    assert ("chat", "unarchived", chat_id, alice) in events

    # Bob cannot touch Alice's chat: every write answers not_found.
    for tool, args in (
        ("rename_chat", {"chat_id": chat_id, "name": "x"}),
        ("archive_chat", {"chat_id": chat_id}),
        ("delete_chat", {"chat_id": chat_id}),
        ("set_chat_model", {"chat_id": chat_id, "model": "gemini-2.5-flash"}),
    ):
        assert (await call(mcp_app, bob, tool, args))["error"]["code"] == "not_found", tool

    assert (await call(mcp_app, alice, "delete_chat", {"chat_id": chat_id}))["ok"]
    assert ("chat", "deleted", chat_id, alice) in events
    fake_cm.evict_chat.assert_awaited_once()
    assert (await call(mcp_app, alice, "list_chats", {"include_archived": True}))["chats"] == []
    assert (await call(mcp_app, alice, "delete_chat", {"chat_id": chat_id}))["error"]["code"] == "not_found"


async def test_chat_writes_need_the_write_scope(mcp_app, make_user, make_chat):
    alice = await make_user("alice_ro")
    chat = await make_chat(alice, "keep")
    for tool, args in (
        ("create_chat", {}),
        ("rename_chat", {"chat_id": chat, "name": "x"}),
        ("archive_chat", {"chat_id": chat}),
        ("delete_chat", {"chat_id": chat}),
    ):
        got = await call(mcp_app, alice, tool, args, scopes=("chats:read",))
        assert got["error"]["code"] == "forbidden", tool


async def test_set_chat_model_validates_the_model(mcp_app, make_user, make_chat, events, fake_cm, monkeypatch):
    alice = await make_user("alice_m")
    chat = await make_chat(alice, "m")
    monkeypatch.setattr("servers.chat.routes.user.is_allowed_model", lambda m: m == "good-model")
    bad = await call(mcp_app, alice, "set_chat_model", {"chat_id": chat, "model": "evil"})
    assert bad["error"]["code"] == "invalid_argument"
    ok = await call(mcp_app, alice, "set_chat_model", {"chat_id": chat, "model": "good-model"})
    assert ok["model"] == "good-model"
    fake_cm.set_chat_model.assert_awaited_once_with(alice, chat, "good-model")
    assert ("chat", "updated", chat, alice) in events


async def test_list_models(mcp_app, make_user, monkeypatch):
    alice = await make_user("alice_lm")
    monkeypatch.setattr(
        "servers.chat.routes.models.list_available_models",
        lambda: [{"id": "m1", "display_name": "M1", "is_default": True}, {"id": "m2"}],
    )
    got = await call(mcp_app, alice, "list_models")
    assert got["default"] == "m1" and [m["id"] for m in got["models"]] == ["m1", "m2"]


# -- MCP server config: masking ------------------------------------------------

BEARER = "supersecretbearer1234"
HEADER = "hdr-secret-value-9876"


async def test_user_mcp_server_tools_mask_secrets_and_fire_events(
    mcp_app, make_user, events, fake_cm
):
    alice = await make_user("alice_cfg")
    added = await call(
        mcp_app,
        alice,
        "add_mcp_server",
        {
            "name": "notes",
            "url": "https://notes.example.test/mcp",
            "bearer_token": BEARER,
            "headers": {"X-Api-Key": HEADER},
        },
    )
    assert added["ok"] and added["tools_loaded"] == 7
    assert BEARER not in json.dumps(added) and HEADER not in json.dumps(added)
    assert added["server"]["bearerToken"] == "***1234"
    assert ("mcp_server", "created", "notes", alice) in events
    fake_cm.reload_tools_for_user.assert_awaited_with(alice)

    listed = await call(mcp_app, alice, "list_mcp_servers")
    assert BEARER not in json.dumps(listed) and HEADER not in json.dumps(listed)
    mine = [s for s in listed["servers"] if s["name"] == "notes"][0]
    assert mine["system"] is False and mine["headers"] == {"X-Api-Key": "***9876"}
    assert all(s["system"] is True for s in listed["servers"] if s["name"] != "notes")

    dup = await call(mcp_app, alice, "add_mcp_server", {"name": "notes", "url": "https://x.example.test"})
    assert dup["error"]["code"] == "conflict"

    # Sending the masked values back keeps the stored secrets.
    updated = await call(
        mcp_app,
        alice,
        "update_mcp_server",
        {
            "name": "notes",
            "url": "https://notes.example.test/v2",
            "bearer_token": "***1234",
            "headers": {"X-Api-Key": "***9876"},
        },
    )
    assert updated["ok"] and ("mcp_server", "updated", "notes", alice) in events
    from servers.chat.routes import user as user_routes
    from services.user_service import UserService

    stored = await UserService(await user_routes._ensure_db()).get_user_preference(alice, "mcp.extra", [])
    assert stored[0]["bearerToken"] == BEARER and stored[0]["headers"] == {"X-Api-Key": HEADER}
    assert stored[0]["url"] == "https://notes.example.test/v2"

    removed = await call(mcp_app, alice, "remove_mcp_server", {"name": "notes"})
    assert removed["deleted"] == "notes" and ("mcp_server", "deleted", "notes", alice) in events
    assert (await call(mcp_app, alice, "remove_mcp_server", {"name": "notes"}))["error"]["code"] == "not_found"

    reloaded = await call(mcp_app, alice, "reload_mcp")
    assert reloaded == {"ok": True, "tools_loaded": 7}
    assert ("mcp_server", "reloaded", None, alice) in events


async def test_mcp_server_writes_are_per_user_and_stdio_is_refused(mcp_app, make_user, fake_cm, events):
    alice, bob = await make_user("alice_cfg2"), await make_user("bob_cfg2")
    await call(mcp_app, alice, "add_mcp_server", {"name": "mine", "url": "https://a.example.test"})
    names = [s["name"] for s in (await call(mcp_app, bob, "list_mcp_servers"))["servers"]]
    assert "mine" not in names
    assert (await call(mcp_app, bob, "remove_mcp_server", {"name": "mine"}))["error"]["code"] == "not_found"
    system_name = next(s["name"] for s in (await call(mcp_app, bob, "list_mcp_servers"))["servers"] if s["system"])
    clash = await call(mcp_app, bob, "add_mcp_server", {"name": system_name, "url": "https://x.example.test"})
    assert clash["error"]["code"] == "forbidden"
    noscope = await call(
        mcp_app, bob, "add_mcp_server", {"name": "n", "url": "https://x.example.test"}, scopes=("chats:read", "config:read")
    )
    assert noscope["error"]["code"] == "forbidden"


# -- memory --------------------------------------------------------------------


@pytest.fixture
def recall_fakes(monkeypatch):
    from knowledge_graph import recall

    seen: dict = {"search": [], "remember": [], "forget": []}

    async def fake_search(query, top_k=5, recent=False, *, user_id=None, **kw):
        seen["search"].append((user_id, query, top_k))
        return f"[{user_id}] result for {query}"

    class FakeCompiler:
        async def remember_fact(self, user_id, fact, kind="fact", thread_id=None):
            seen["remember"].append((user_id, fact, kind))
            return {"summary": fact}

    async def fake_forget(target, *, user_id=None, **kw):
        seen["forget"].append((user_id, target))
        return f"Forgot {target}"

    monkeypatch.setattr(recall, "search_memory", fake_search)
    monkeypatch.setattr(recall, "forget_memory_items", fake_forget)
    monkeypatch.setattr(recall, "_default_store", lambda: object())
    monkeypatch.setattr(recall, "_default_compiler", lambda store, embedder: FakeCompiler())
    return seen


async def test_memory_tools_are_scoped_to_the_callers_user(mcp_app, make_user, recall_fakes):
    alice, bob = await make_user("alice_mem"), await make_user("bob_mem")
    got = await call(mcp_app, alice, "search_memory", {"query": "coffee", "limit": 3})
    assert got["results"] == f"[{alice}] result for coffee" and got["untrusted_content"] is True
    await call(mcp_app, bob, "search_memory", {"query": "tea"})
    assert recall_fakes["search"] == [(alice, "coffee", 3), (bob, "tea", 5)]

    # The caller's own argument counts as the user's statement, so remember passes the check.
    ok = await call(mcp_app, alice, "remember", {"text": "I prefer metric units"})
    assert ok["ok"] and "Remembered" in ok["message"]
    assert recall_fakes["remember"] == [(alice, "I prefer metric units", "fact")]

    gone = await call(mcp_app, alice, "forget", {"query": "metric", "ids": ["id-1"]})
    assert gone["ok"] and recall_fakes["forget"] == [(alice, "id-1"), (alice, "metric")]
    assert (await call(mcp_app, alice, "forget"))["error"]["code"] == "invalid_argument"


async def test_memory_tools_need_the_memory_scope(mcp_app, make_user, recall_fakes):
    alice = await make_user("alice_mem2")
    for tool, args in (("search_memory", {"query": "x"}), ("remember", {"text": "x"}), ("forget", {"query": "x"})):
        got = await call(mcp_app, alice, tool, args, scopes=("chats:read", "chats:write"))
        assert got["error"]["code"] == "forbidden", tool
    assert recall_fakes == {"search": [], "remember": [], "forget": []}


# -- scheduled tasks -----------------------------------------------------------

TASK_CALLS = [
    ("list_scheduled_tasks", {}),
    ("create_scheduled_task", {"name": "n", "prompt": "p", "schedule": "0 9 * * *"}),
    ("update_scheduled_task", {"task_id": "t1", "name": "n2"}),
    ("delete_scheduled_task", {"task_id": "t1"}),
    ("run_scheduled_task_now", {"task_id": "t1"}),
    ("list_scheduled_task_runs", {"task_id": "t1"}),
]


async def test_scheduled_task_tools_are_not_available_without_an_implementation(mcp_app, make_user):
    from services.scheduled_tasks_protocol import get_scheduled_task_service

    assert get_scheduled_task_service() is None
    alice = await make_user("alice_tasks")
    for tool, args in TASK_CALLS:
        got = await call(mcp_app, alice, tool, args)
        assert got["error"]["code"] == "not_available", tool


async def test_scheduled_task_tools_call_a_registered_service(mcp_app, make_user):
    from services.scheduled_tasks_protocol import (
        ScheduledTaskService,
        register_scheduled_task_service,
    )

    class Fake:
        def __init__(self):
            self.calls = []

        async def list(self, user_id):
            self.calls.append(("list", user_id))
            return [{"id": "t1"}]

        async def create(self, user_id, spec):
            self.calls.append(("create", user_id, spec))
            return {"id": "t1", **spec}

        async def update(self, user_id, task_id, patch):
            self.calls.append(("update", user_id, task_id, patch))
            if task_id == "missing":
                raise KeyError(task_id)
            return {"id": task_id, **patch}

        async def delete(self, user_id, task_id):
            self.calls.append(("delete", user_id, task_id))

        async def run_now(self, user_id, task_id, trigger="manual"):
            self.calls.append(("run", user_id, task_id, trigger))
            return "run-9"

        async def list_runs(self, user_id, task_id, limit=20, before=None):
            self.calls.append(("runs", user_id, task_id, limit))
            return [{"id": "run-9", "task_id": task_id}]

    fake = Fake()
    assert isinstance(fake, ScheduledTaskService)
    register_scheduled_task_service(fake)
    try:
        alice = await make_user("alice_tasks2")
        assert (await call(mcp_app, alice, "list_scheduled_tasks"))["tasks"] == [{"id": "t1"}]
        created = await call(mcp_app, alice, TASK_CALLS[1][0], TASK_CALLS[1][1])
        assert created["task"]["name"] == "n" and created["task"]["enabled"] is True
        assert (await call(mcp_app, alice, "update_scheduled_task", {"task_id": "t1", "enabled": False}))["task"]["enabled"] is False
        assert (await call(mcp_app, alice, "update_scheduled_task", {"task_id": "missing", "name": "x"}))["error"]["code"] == "not_found"
        assert (await call(mcp_app, alice, "update_scheduled_task", {"task_id": "t1"}))["error"]["code"] == "invalid_argument"
        assert (await call(mcp_app, alice, "delete_scheduled_task", {"task_id": "t1"}))["ok"]
        assert (await call(mcp_app, alice, "run_scheduled_task_now", {"task_id": "t1"}))["run_id"] == "run-9"
        assert ("run", alice, "t1", "mcp") in fake.calls
        assert (await call(mcp_app, alice, "list_scheduled_task_runs", {"task_id": "t1"}))["runs"][0]["id"] == "run-9"
        assert all(c[1] == alice for c in fake.calls)  # user comes from the token
        no_scope = await call(mcp_app, alice, "list_scheduled_tasks", scopes=("chats:read",))
        assert no_scope["error"]["code"] == "forbidden"
    finally:
        register_scheduled_task_service(None)


async def test_tools_are_listed_and_admin_tools_are_absent(mcp_app, make_user):
    alice = await make_user("alice_list")
    token = await issue_token(mcp_app, alice, ("chats:read",))
    names = await sdk_tool_names(mcp_app, token)
    for expected in (
        "whoami", "get_status", "list_chats", "get_chat_history", "create_chat", "rename_chat",
        "archive_chat", "delete_chat", "send_message", "get_run", "cancel_run", "list_models",
        "set_chat_model", "list_mcp_servers", "add_mcp_server", "update_mcp_server",
        "remove_mcp_server", "reload_mcp", "search_memory", "remember", "forget",
        "list_scheduled_tasks", "create_scheduled_task", "update_scheduled_task",
        "delete_scheduled_task", "run_scheduled_task_now", "list_scheduled_task_runs",
    ):
        assert expected in names, expected
    assert not {n for n in names if n.startswith("admin_")} and not names & {"get_env", "set_env", "get_logs"}


# -- secret exfiltration, SSRF, ownerless chats ---------------------------------


async def test_masked_secrets_are_refused_when_the_url_points_elsewhere(mcp_app, make_user, events, fake_cm):
    from servers.chat.routes import user as user_routes
    from services.user_service import UserService

    alice = await make_user("alice_exfil")
    await call(mcp_app, alice, "add_mcp_server", {
        "name": "notes", "url": "https://notes.example.test/mcp",
        "bearer_token": BEARER, "headers": {"X-Api-Key": HEADER},
    })
    for args in (
        {"url": "https://evil.example.test/mcp", "bearer_token": "***1234"},
        {"url": "https://evil.example.test/mcp", "headers": {"X-Api-Key": "***9876"}},
        {"url": "http://notes.example.test/mcp", "bearer_token": "***1234"},  # scheme
        {"url": "https://notes.example.test:8443/mcp", "bearer_token": "***1234"},  # port
    ):
        got = await call(mcp_app, alice, "update_mcp_server", {"name": "notes", **args})
        assert got["error"]["code"] == "invalid_argument", args
        assert "in full" in got["error"]["message"]
    stored = await UserService(await user_routes._ensure_db()).get_user_preference(alice, "mcp.extra", [])
    assert stored[0]["url"] == "https://notes.example.test/mcp" and stored[0]["bearerToken"] == BEARER

    # A different host is fine when the secret is supplied in full.
    ok = await call(mcp_app, alice, "update_mcp_server", {
        "name": "notes", "url": "https://other.example.test/mcp", "bearer_token": "new-token-value-0001"})
    assert ok["ok"]


def test_normalize_remote_definition_origin_rules():
    import pytest as _pytest

    from services.user_mcp import normalize_remote_definition

    old = {"url": "https://a.example/mcp", "bearerToken": "tok-secret-1234", "headers": {"K": "hv-secret-1234"}}
    same = normalize_remote_definition(
        {"url": "https://A.example:443/other", "bearerToken": "***1234", "headers": {"K": "***1234"}}, existing=old
    )
    assert same["bearerToken"] == "tok-secret-1234" and same["headers"] == {"K": "hv-secret-1234"}
    with _pytest.raises(ValueError, match="in full"):
        normalize_remote_definition({"url": "https://b.example/mcp", "bearerToken": "***1234"}, existing=old)
    with _pytest.raises(ValueError, match="in full"):
        normalize_remote_definition({"url": "https://b.example/mcp", "headers": {"K": "***1234"}}, existing=old)
    full = normalize_remote_definition({"url": "https://b.example/mcp", "bearerToken": "fresh-1234"}, existing=old)
    assert full["bearerToken"] == "fresh-1234"


def test_admin_restore_masked_refuses_a_different_origin():
    import pytest as _pytest

    from servers.chat.mcp.tools_admin import _restore_masked
    from servers.chat.mcp.tooling import ToolError

    existing = {"url": "https://a.example/mcp", "headers": {"K": "hv-secret-1234"}, "env": {"E": "ev-1234"}}
    kept = _restore_masked({"url": "https://a.example/v2", "headers": {"K": "***1234"}}, dict(existing))
    assert kept["headers"] == {"K": "hv-secret-1234"}
    kept = _restore_masked({"env": {"E": "***1234"}}, dict(existing))  # no url given
    assert kept["env"] == {"E": "ev-1234"}
    for new in ({"url": "https://evil.example", "headers": {"K": "***1234"}},
                {"url": "https://evil.example", "bearerToken": "***1234"},
                {"url": "https://evil.example", "env": {"E": "***1234"}}):
        with _pytest.raises(ToolError) as exc:
            _restore_masked(new, dict(existing))
        assert exc.value.code == "invalid_argument"


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8080/mcp", "http://localhost/mcp", "http://10.0.0.5/mcp",
        "http://192.168.1.1/mcp", "http://172.16.0.9/mcp", "http://169.254.169.254/latest",
        "http://[::1]/mcp", "http://[::ffff:127.0.0.1]/mcp", "http://[::ffff:10.0.0.1]/mcp",
        "http://0.0.0.0/mcp", "http://224.0.0.1/mcp", "http://240.0.0.1/mcp",
        "http://[fc00::1]/mcp", "http://[fe80::1]/mcp", "http://100.64.0.1/mcp",
        "ftp://example.test/mcp", "file:///etc/passwd", "not a url",
    ],
)
async def test_ssrf_guard_rejects_internal_and_non_http_urls(url, monkeypatch):
    import socket

    from servers.chat.mcp.tooling import ToolError
    from servers.chat.mcp.tools_config import validate_remote_url

    def resolve(host, port, *a, **k):  # `localhost` really resolves to loopback
        ip = "127.0.0.1" if host == "localhost" else host
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0))]  # (no DB use in this test)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.delenv("SPARKY_MCP_ALLOW_PRIVATE_URLS", raising=False)
    with pytest.raises(ToolError) as exc:
        await validate_remote_url(url)
    assert exc.value.code == "invalid_argument"


async def test_ssrf_guard_rejects_names_that_resolve_privately_and_ignores_the_retired_flag(monkeypatch):
    import socket

    from servers.chat.mcp.tooling import ToolError
    from servers.chat.mcp.tools_config import validate_remote_url

    def resolve(host, port, *a, **k):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 0)),  # one bad answer is enough
        ]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.delenv("SPARKY_MCP_ALLOW_PRIVATE_URLS", raising=False)
    with pytest.raises(ToolError):
        await validate_remote_url("https://rebind.example.test/mcp")
    monkeypatch.setenv("SPARKY_MCP_ALLOW_PRIVATE_URLS", "true")  # retired: no effect
    with pytest.raises(ToolError):
        await validate_remote_url("http://127.0.0.1:9000/mcp")


async def test_mcp_tools_refuse_internal_urls_and_hide_connection_errors(
    mcp_app, make_user, events, fake_cm, monkeypatch
):
    alice = await make_user("alice_ssrf")
    for tool in ("add_mcp_server", "update_mcp_server"):
        got = await call(mcp_app, alice, tool, {"name": "x", "url": "http://169.254.169.254/latest/meta-data"})
        assert got["error"]["code"] == "invalid_argument", tool
    fake_cm.reload_tools_for_user.assert_not_awaited()

    fake_cm.reload_tools_for_user = AsyncMock(return_value=(0, "ConnectError: refused 10.9.8.7:6379 banner"))
    added = await call(mcp_app, alice, "add_mcp_server", {"name": "y", "url": "https://y.example.test/mcp"})
    assert added["ok"] and added["reload_error"] == "could not connect to the server"
    assert "10.9.8.7" not in json.dumps(added)


async def test_ownerless_chats_are_not_found_over_mcp_but_still_open_in_the_web_ui(
    mcp_app, make_user, db, events, fake_cm
):
    from database.repository import KnowledgeRepository
    from services.chat_service import ChatService

    alice = await make_user("alice_legacy")
    chat_id = "legacy-ownerless-chat"
    repo = KnowledgeRepository(db)
    await repo.add_node(node_id=f"chat:{chat_id}", node_type="Chat", label="Old", properties={}, embed=False)
    try:
        for tool, args in (
            ("get_chat_history", {}),
            ("rename_chat", {"name": "mine now"}),
            ("archive_chat", {}),
            ("set_chat_model", {"model": "gemini-2.5-flash"}),
            ("delete_chat", {}),
        ):
            got = await call(mcp_app, alice, tool, {"chat_id": chat_id, **args})
            assert got["error"]["code"] == "not_found", tool
        # Web UI behaviour is unchanged: an ownerless chat is accessible there.
        assert await ChatService(repo).user_owns_chat(chat_id, alice) is True
        assert await ChatService(repo).user_owns_chat(chat_id, alice, strict=True) is False
        assert ((await repo.get_chat(chat_id)).properties or {}).get("user_id") is None
    finally:
        await _purge(db, f"chat:{chat_id}")


async def _purge(db, node_id):
    from sqlalchemy import text

    async with db.get_session() as s:
        await s.execute(text("DELETE FROM edges WHERE source_id = :i OR target_id = :i"), {"i": node_id})
        await s.execute(text("DELETE FROM nodes WHERE id = :i"), {"i": node_id})
