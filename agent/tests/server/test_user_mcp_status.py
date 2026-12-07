"""MCP server status/tools listing, connection test endpoint and token update semantics."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from middleware.auth_middleware import get_current_user
from servers.chat.chat_server import app
from servers.chat.routes import user as user_routes
from services import user_mcp
from services.user_mcp import describe_load_error, normalize_remote_definition
from sparky.langchain_toolchain import LangChainToolchain

pytestmark = pytest.mark.usefixtures("public_dns")


class FakePrefs:
    def __init__(self, extras):
        self.extras = extras

    async def get_user_preference(self, user_id, key, default=None):
        return self.extras

    async def set_user_preference(self, user_id, key, value):
        self.extras = value


@pytest.fixture
def client():
    app.dependency_overrides[get_current_user] = lambda: MagicMock(id="bob", is_active=True)
    yield TestClient(app)
    app.dependency_overrides.clear()


def _patches(extras, toolchain=None, system=()):
    prefs = FakePrefs(extras)
    cm = MagicMock(langchain_toolchains={"bob": toolchain} if toolchain else {})
    cm.reload_tools_for_user = AsyncMock(return_value=(1, None))
    ps = [
        patch.object(user_routes, "_ensure_db", new=AsyncMock(return_value=object())),
        patch.object(user_routes, "UserService", return_value=prefs),
        patch.object(user_routes, "_get_connection_manager", new=AsyncMock(return_value=cm)),
        patch.object(user_routes, "system_server_names", return_value={"sys"}),
        patch.object(
            user_routes,
            "list_system_servers_readonly",
            return_value=[{"name": n, "readonly": True} for n in system],
        ),
    ]
    return prefs, ps


class _Ctx:
    def __init__(self, ps):
        self.ps = ps

    def __enter__(self):
        for p in self.ps:
            p.start()

    def __exit__(self, *a):
        for p in self.ps:
            p.stop()


def _toolchain():
    tc = LangChainToolchain(MagicMock(connections={}))
    tc.server_status = {
        "sys": {"status": "connected", "error": None, "tools": [{"name": "fetch", "description": "d"}]},
        "good": {"status": "connected", "error": None, "tools": [{"name": "a", "description": "x"}]},
        "bad": {"status": "failed", "error": "TimeoutError: slow", "tools": []},
    }
    return tc


EXTRAS = [
    {"name": "good", "url": "https://example.com/mcp", "bearerToken": "tok-secret-1234"},
    {"name": "bad", "url": "https://bad.example.com/mcp"},
    {"name": "fresh", "url": "https://fresh.example.com/mcp"},
]


def test_list_has_status_tools_and_builtin_tools(client):
    _, ps = _patches(EXTRAS, _toolchain(), system=["sys"])
    with _Ctx(ps):
        body = client.get("/api/user/bob/mcp/servers").json()
    sys = body["system"][0]
    assert (sys["status"], sys["tools"], sys["error"]) == ("connected", [{"name": "fetch", "description": "d"}], None)
    by = {e["name"]: e for e in body["extra"]}
    assert by["good"]["status"] == "connected" and by["good"]["tools"][0]["name"] == "a"
    assert by["bad"]["status"] == "failed" and by["bad"]["error"] == "TimeoutError: slow" and by["bad"]["tools"] == []
    assert by["fresh"]["status"] == "not_loaded" and by["fresh"]["error"] is None and by["fresh"]["tools"] == []
    assert by["good"]["bearerToken"].startswith("***")
    names = {t["name"] for t in body["builtin_tools"]}
    assert {"remember", "search_documents", "create_schedule"} <= names
    assert all(set(t) == {"name", "description"} for t in body["builtin_tools"])


def test_list_without_toolchain_is_not_loaded(client):
    _, ps = _patches(EXTRAS, None, system=["sys"])
    with _Ctx(ps):
        body = client.get("/api/user/bob/mcp/servers").json()
    assert {e["status"] for e in body["system"] + body["extra"]} == {"not_loaded"}


def test_discovery_records_status_with_exposed_names():
    class Client:
        connections = {"ok": {}, "boom": {"headers": {"Authorization": "Bearer s3cr3t-token"}}}

        async def get_tools(self, server_name):
            if server_name == "boom":
                raise RuntimeError("401 Bearer s3cr3t-token rejected\nTraceback...")
            t = MagicMock()
            t.name, t.description, t.metadata = "ping", "Pings.\nMore detail", {}
            t.model_copy = lambda update: SimpleNamespace(
                name=update["name"], description=t.description, metadata=update["metadata"]
            )
            return [t]

    import asyncio

    tc = LangChainToolchain(Client(), user_servers=["ok", "boom"])
    asyncio.run(tc.get_langchain_tools())
    st = tc.server_status
    assert st["ok"]["status"] == "connected"
    assert st["ok"]["tools"] == [{"name": "ping", "description": "Pings."}]
    assert st["boom"]["status"] == "failed" and st["boom"]["tools"] == []
    assert "s3cr3t" not in st["boom"]["error"] and "\n" not in st["boom"]["error"]


def test_describe_load_error_scrubs_and_caps():
    msg = describe_load_error(ValueError("x" * 1000 + " tok-abcd"), ["tok-abcd"])
    assert len(msg) <= 300 and "tok-abcd" not in msg


# --- test endpoint ---------------------------------------------------------------------


def test_endpoint_ok_and_failure(client):
    _, ps = _patches([])
    ok = {"ok": True, "tools": [{"name": "t", "description": ""}], "error": None}
    with _Ctx(ps), patch.object(user_routes, "probe_remote_server", new=AsyncMock(return_value=ok)) as probe:
        r = client.post("/api/user/bob/mcp/test", json={"url": "https://example.com/mcp", "bearerToken": "abc12345"})
    assert r.status_code == 200 and r.json() == ok
    assert probe.await_args.args[1]["bearerToken"] == "abc12345"

    fail = {"ok": False, "tools": [], "error": "ConnectError: nope"}
    with _Ctx(ps), patch.object(user_routes, "probe_remote_server", new=AsyncMock(return_value=fail)):
        r = client.post("/api/user/bob/mcp/test", json={"url": "https://example.com/mcp"})
    assert r.status_code == 200 and r.json() == fail


@pytest.mark.parametrize("token", [None, "***1234"])
def test_endpoint_reuses_saved_token(client, token):
    _, ps = _patches(EXTRAS)
    body = {"url": "https://example.com/mcp", "server_name": "good"}
    if token:
        body["bearerToken"] = token
    with _Ctx(ps), patch.object(
        user_routes, "probe_remote_server", new=AsyncMock(return_value={"ok": True, "tools": [], "error": None})
    ) as probe:
        r = client.post("/api/user/bob/mcp/test", json=body)
    assert r.status_code == 200
    assert probe.await_args.args[1]["bearerToken"] == "tok-secret-1234"


def test_endpoint_does_not_send_saved_token_to_other_origin(client):
    _, ps = _patches(EXTRAS)
    with _Ctx(ps), patch.object(
        user_routes, "probe_remote_server", new=AsyncMock(return_value={"ok": True, "tools": [], "error": None})
    ) as probe:
        r = client.post("/api/user/bob/mcp/test", json={"url": "https://evil.example.org/mcp", "server_name": "good"})
        assert r.status_code == 200 and "bearerToken" not in probe.await_args.args[1]
        r = client.post(
            "/api/user/bob/mcp/test",
            json={"url": "https://evil.example.org/mcp", "server_name": "good", "bearerToken": "***1234"},
        )
    assert r.status_code == 422


@pytest.mark.parametrize("url", ["http://127.0.0.1/mcp", "file:///etc/passwd", None])
def test_endpoint_invalid_definition_is_422(client, url):
    _, ps = _patches([])
    body = {"url": url} if url else {"description": "no url"}
    with _Ctx(ps):
        assert client.post("/api/user/bob/mcp/test", json=body).status_code == 422


def test_endpoint_unknown_server_name_404_and_ownership_403(client):
    _, ps = _patches([])
    with _Ctx(ps):
        r = client.post("/api/user/bob/mcp/test", json={"url": "https://example.com/mcp", "server_name": "nope"})
        assert r.status_code == 404
        r = client.post("/api/user/alice/mcp/test", json={"url": "https://example.com/mcp"})
        assert r.status_code == 403


async def test_probe_reports_connection_error_without_secret():
    class Boom:
        connections = {}

        async def get_tools(self, server_name):
            raise RuntimeError("refused with tok-secret-1234")

    tc = LangChainToolchain(Boom())
    with patch.object(LangChainToolchain, "from_mcp_config", return_value=tc):
        res = await user_mcp.probe_remote_server(
            "x", {"url": "https://example.com/mcp", "bearerToken": "tok-secret-1234"}
        )
    assert res["ok"] is False and "tok-secret-1234" not in res["error"]


# --- token update semantics --------------------------------------------------------------

SAVED = {"url": "https://example.com/mcp", "bearerToken": "tok-secret-1234"}


@pytest.mark.parametrize(
    "given,expected",
    [
        ({}, "tok-secret-1234"),  # omitted keeps
        ({"bearerToken": "***1234"}, "tok-secret-1234"),  # masked keeps
        ({"bearerToken": ""}, None),  # empty removes
        ({"bearerToken": "new-token-99"}, "new-token-99"),  # replace
    ],
)
def test_update_token_semantics(given, expected):
    out = normalize_remote_definition({"url": "https://example.com/mcp", **given}, existing=SAVED)
    assert out.get("bearerToken") == expected


def test_update_route_keeps_token_when_omitted(client):
    prefs, ps = _patches([{"name": "good", **SAVED}])
    with _Ctx(ps):
        r = client.put("/api/user/bob/mcp/servers/good", json={"url": "https://example.com/mcp", "description": "d"})
    assert r.status_code == 200
    assert prefs.extras[0]["bearerToken"] == "tok-secret-1234"
    with _Ctx(ps):
        client.put("/api/user/bob/mcp/servers/good", json={"url": "https://example.com/mcp", "bearerToken": ""})
    assert "bearerToken" not in prefs.extras[0]
