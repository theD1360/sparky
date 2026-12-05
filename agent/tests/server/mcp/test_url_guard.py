"""Outbound URL guard: unit rules, REST routes (user and admin), MCP tools, connect step."""

from __future__ import annotations

import logging
import socket
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException

from mcp_helpers import issue_token, sdk_call
from services import url_guard
from services.url_guard import avalidate_outbound_url, validate_outbound_url

pytestmark = pytest.mark.integration

PUBLIC = "93.184.216.34"


def fake_resolver(monkeypatch, mapping=None, default=PUBLIC):
    """Hostnames resolve through ``mapping`` (name -> addresses); IP literals stay real."""
    real = socket.getaddrinfo
    mapping = mapping or {}

    def fake(host, port, *a, **k):
        if host in mapping or (host not in ("localhost",) and not _is_literal(host)):
            addrs = mapping.get(host, [default])
            return [
                (socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0))
                for ip in addrs
            ]
        return real(host, port, *a, **k)

    monkeypatch.setattr(socket, "getaddrinfo", fake)


def _is_literal(host) -> bool:
    import ipaddress

    try:
        ipaddress.ip_address(str(host).split("%")[0])
        return True
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("SPARKY_MCP_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("SPARKY_MCP_ALLOW_PRIVATE_URLS", raising=False)
    monkeypatch.setattr(url_guard, "_warned_retired_flag", False)


# -- guard rules -----------------------------------------------------------------

REJECTED = [
    "http://127.0.0.1/mcp", "http://localhost/mcp", "http://0.0.0.0/mcp",
    "http://10.1.2.3/mcp", "http://172.16.5.5/mcp", "http://192.168.1.1/mcp",
    "http://169.254.169.254/latest/meta-data/", "http://[::1]/mcp",
    "http://[::ffff:127.0.0.1]/mcp", "http://[64:ff9b::7f00:1]/mcp",
    "http://[2002:7f00:1::]/mcp", "http://2130706433/", "http://0x7f000001/",
    "http://0177.0.0.1/", "http://127.1/", "http://user:pass@example.test/mcp",
    "http://user@example.test/mcp", "ftp://example.test/mcp", "file:///etc/passwd",
    "http:///nohost", "not a url", "", "http://100.64.0.1/", "http://[fe80::1]/",
    "http://[fc00::1]/", "http://224.0.0.1/", "http://240.0.0.1/", "http://[ff02::1]/",
]


@pytest.mark.parametrize("url", REJECTED)
def test_guard_rejects(url, monkeypatch):
    fake_resolver(monkeypatch)
    with pytest.raises(ValueError):
        validate_outbound_url(url)


@pytest.mark.parametrize("url", REJECTED)
async def test_async_guard_rejects(url, monkeypatch):
    fake_resolver(monkeypatch)
    with pytest.raises(ValueError):
        await avalidate_outbound_url(url)


def test_guard_rejects_mixed_answers_and_unresolvable_hosts(monkeypatch):
    fake_resolver(monkeypatch, {"mixed.example.test": [PUBLIC, "10.0.0.7"]})
    with pytest.raises(ValueError):
        validate_outbound_url("https://mixed.example.test/mcp")

    def boom(*a, **k):
        raise socket.gaierror("nope")

    monkeypatch.setattr(socket, "getaddrinfo", boom)
    with pytest.raises(ValueError, match="publicly reachable"):
        validate_outbound_url("https://gone.example.test/mcp")


def test_guard_accepts_public_hosts_and_literals(monkeypatch):
    fake_resolver(monkeypatch)
    assert validate_outbound_url(" https://mcp.example.test/v1?x=1 ") == "https://mcp.example.test/v1?x=1"
    assert validate_outbound_url("http://93.184.216.34:8080/mcp")
    assert validate_outbound_url("http://[2606:2800:220:1:248:1893:25c8:1946]/mcp")


def test_allowlist_matches_exact_host_and_port_only(monkeypatch):
    fake_resolver(monkeypatch, {"internal-mcp": ["10.0.0.9"]})
    with pytest.raises(ValueError):
        validate_outbound_url("http://internal-mcp:8080/mcp")
    monkeypatch.setenv("SPARKY_MCP_ALLOWED_HOSTS", "INTERNAL-MCP:8080, localhost:9000,badentry")
    fake_resolver(monkeypatch, {"internal-mcp": ["10.0.0.9"], "other": ["10.0.0.9"]})
    assert validate_outbound_url("http://internal-mcp:8080/mcp")
    with pytest.raises(ValueError):
        validate_outbound_url("http://internal-mcp:8081/mcp")  # other port
    with pytest.raises(ValueError):
        validate_outbound_url("http://internal-mcp/mcp")  # default port 80
    with pytest.raises(ValueError):
        validate_outbound_url("http://other:8080/mcp")  # other host
    assert validate_outbound_url("http://localhost:9000/mcp")


def test_link_local_and_metadata_are_never_allowlistable(monkeypatch):
    monkeypatch.setenv(
        "SPARKY_MCP_ALLOWED_HOSTS",
        "169.254.169.254:80,metadata.google.internal:80,[fe80::1]:80,link.example.test:80,"
        "[::ffff:169.254.169.254]:80,sixtofour.example.test:80",
    )
    fake_resolver(
        monkeypatch,
        {
            "metadata.google.internal": ["169.254.169.254"],
            "link.example.test": ["169.254.1.1"],
            "sixtofour.example.test": ["2002:a9fe:a9fe::"],
        },
    )
    for url in (
        "http://169.254.169.254/latest", "http://metadata.google.internal/", "http://[fe80::1]/",
        "http://link.example.test/", "http://[::ffff:169.254.169.254]/", "http://sixtofour.example.test/",
    ):
        with pytest.raises(ValueError):
            validate_outbound_url(url)


def test_retired_flag_is_ignored_and_warns_once(monkeypatch, caplog):
    fake_resolver(monkeypatch)
    monkeypatch.setenv("SPARKY_MCP_ALLOW_PRIVATE_URLS", "true")
    with caplog.at_level(logging.WARNING, logger="services.url_guard"):
        for _ in range(2):
            with pytest.raises(ValueError):
                validate_outbound_url("http://127.0.0.1:9000/mcp")
    warnings = [r for r in caplog.records if "SPARKY_MCP_ALLOWED_HOSTS" in r.getMessage()]
    assert len(warnings) == 1


async def test_async_guard_accepts_allowlisted(monkeypatch):
    monkeypatch.setenv("SPARKY_MCP_ALLOWED_HOSTS", "127.0.0.1:9000")
    assert await avalidate_outbound_url("http://127.0.0.1:9000/mcp")
    with pytest.raises(ValueError):
        await avalidate_outbound_url("http://127.0.0.1:9001/mcp")


# -- REST routes -----------------------------------------------------------------


@pytest_asyncio.fixture
async def cm(monkeypatch):
    from servers.chat import chat_server

    manager = type("CM", (), {})()
    manager.reload_tools_for_user = AsyncMock(return_value=(1, None))
    monkeypatch.setattr(chat_server, "_connection_manager", manager)

    async def noop(*a, **k):
        return None

    monkeypatch.setattr("servers.chat.routes.user.emit_resource_event", noop)
    return manager


INTERNAL_URLS = ["http://redis:6379/", "http://169.254.169.254/latest/meta-data/", "http://127.0.0.1:8000/mcp"]


async def test_user_create_refuses_internal_urls_and_stores_nothing(db, make_user, cm, monkeypatch):
    from servers.chat.routes import user as user_routes

    fake_resolver(monkeypatch, {"redis": ["172.18.0.5"]})
    alice = await make_user("alice_guard_c")
    for url in INTERNAL_URLS:
        with pytest.raises(HTTPException) as exc:
            await user_routes.create_user_mcp_server_impl(alice, {"name": "evil", "url": url})
        assert exc.value.status_code == 400
        assert "publicly reachable" in exc.value.detail
    assert (await user_routes.list_user_mcp_servers_impl(alice))["extra"] == []
    cm.reload_tools_for_user.assert_not_awaited()

    ok = await user_routes.create_user_mcp_server_impl(alice, {"name": "good", "url": "https://mcp.example.test/mcp"})
    assert ok["server"]["url"] == "https://mcp.example.test/mcp"


async def test_user_update_refuses_internal_urls_and_leaves_entry_unchanged(db, make_user, cm, monkeypatch):
    from servers.chat.routes import user as user_routes

    fake_resolver(monkeypatch, {"redis": ["172.18.0.5"]})
    alice = await make_user("alice_guard_u")
    await user_routes.create_user_mcp_server_impl(
        alice, {"name": "good", "url": "https://mcp.example.test/mcp", "description": "d"}
    )
    before = await user_routes.list_user_mcp_servers_impl(alice)
    cm.reload_tools_for_user.reset_mock()
    for url in INTERNAL_URLS:
        with pytest.raises(HTTPException) as exc:
            await user_routes.update_user_mcp_server_impl(alice, "good", {"url": url})
        assert exc.value.status_code == 400
    assert await user_routes.list_user_mcp_servers_impl(alice) == before
    cm.reload_tools_for_user.assert_not_awaited()


class FakeMCPConfig:
    saved: list = []

    def list_server_definitions(self, mask_secrets=True):
        return [{"name": "existing"}]

    def upsert_server(self, name, definition):
        FakeMCPConfig.saved.append((name, definition))
        return {"name": name, **definition}


async def test_admin_create_and_update_refuse_internal_urls_but_not_stdio(monkeypatch):
    from servers.chat.routes import admin

    fake_resolver(monkeypatch, {"redis": ["172.18.0.5"]})
    monkeypatch.setattr("badmcp.config.MCPConfig", FakeMCPConfig)
    monkeypatch.setattr(admin, "_reload_and_announce", AsyncMock(return_value=0))
    FakeMCPConfig.saved = []

    for url in INTERNAL_URLS:
        with pytest.raises(HTTPException) as exc:
            await admin.create_mcp_server_impl({"name": "new", "url": url})
        assert exc.value.status_code == 400
        with pytest.raises(HTTPException) as exc:
            await admin.update_mcp_server_impl("existing", {"url": url})
        assert exc.value.status_code == 400
    assert FakeMCPConfig.saved == []

    await admin.create_mcp_server_impl({"name": "stdio", "command": "uvx", "args": ["x"]})
    await admin.create_mcp_server_impl({"name": "remote", "url": "https://mcp.example.test/mcp"})
    await admin.update_mcp_server_impl("existing", {"url": "https://mcp.example.test/other"})
    assert [n for n, _ in FakeMCPConfig.saved] == ["stdio", "remote", "existing"]


async def test_mcp_tool_path_still_rejects(mcp_app, make_user, cm, monkeypatch):
    fake_resolver(monkeypatch)
    alice = await make_user("alice_guard_t")
    token = await issue_token(mcp_app, alice, ("chats:read", "chats:write", "config:read", "config:write"))
    for tool in ("add_mcp_server", "update_mcp_server"):
        got = (await sdk_call(mcp_app, token, tool, {"name": "x", "url": "http://169.254.169.254/"})).structuredContent
        assert got["error"]["code"] == "invalid_argument", tool
    cm.reload_tools_for_user.assert_not_awaited()


# -- connect-time re-check -------------------------------------------------------


async def test_toolchain_skips_unsafe_servers_with_warning_and_loads_the_rest(monkeypatch, caplog):
    from badmcp.config import MCPServerConfig
    from sparky import initialization

    fake_resolver(monkeypatch, {"redis": ["172.18.0.5"]})
    system = {
        "sys_local": MCPServerConfig(name="sys_local", url="http://127.0.0.1:7000/mcp?token=SECRET"),
        "sys_stdio": MCPServerConfig(name="sys_stdio", command="echo"),
    }

    class Cfg:
        def get_all_servers(self):
            return dict(system)

    captured = {}

    class TC:
        @staticmethod
        def from_mcp_config(servers, **_kw):
            captured.update(servers)
            return "toolchain"

    monkeypatch.setattr(initialization, "MCPConfig", Cfg)
    monkeypatch.setattr(initialization, "LangChainToolchain", TC)
    monkeypatch.setattr(initialization, "log_mcp_startup_diagnostics", AsyncMock())
    extras = {
        "stored_bad": {"url": "http://redis:6379/", "bearerToken": "TOPSECRETTOKEN"},
        "stored_meta": {"url": "http://169.254.169.254/latest"},
        "stored_good": {"url": "https://mcp.example.test/mcp"},
    }
    with caplog.at_level(logging.WARNING):
        tc, err = await initialization.create_langchain_toolchain(extra_servers=extras)
    assert err is None and tc == "toolchain"
    assert sorted(captured) == ["stored_good", "sys_stdio"]
    text = caplog.text
    for name in ("sys_local", "stored_bad", "stored_meta"):
        assert f"'{name}'" in text
    assert "SECRET" not in text and "TOPSECRETTOKEN" not in text and "token=" not in text


def test_http_connections_get_a_non_redirecting_client_factory():
    from badmcp.config import MCPServerConfig
    from sparky.langchain_toolchain import LangChainToolchain

    tc = LangChainToolchain.from_mcp_config(
        {"r": MCPServerConfig(name="r", url="https://mcp.example.test/mcp"),
         "s": MCPServerConfig(name="s", command="echo")}
    )
    conns = tc.client.connections
    assert conns["r"]["httpx_client_factory"] is url_guard.no_redirect_httpx_client_factory
    assert "httpx_client_factory" not in conns["s"]
    client = url_guard.no_redirect_httpx_client_factory(headers={"a": "b"})
    assert client.follow_redirects is False


def test_unresolvable_and_internal_hosts_share_one_message(monkeypatch):
    fake_resolver(monkeypatch, {"internal-mcp": ["10.0.0.9"]})
    with pytest.raises(ValueError) as internal:
        validate_outbound_url("http://internal-mcp/mcp")

    def boom(*a, **k):
        raise socket.gaierror("nope")

    monkeypatch.setattr(socket, "getaddrinfo", boom)
    with pytest.raises(ValueError) as gone:
        validate_outbound_url("http://gone.example.test/mcp")
    assert str(internal.value) == str(gone.value)


def test_allowlist_parsed_and_warned_once_per_value(monkeypatch, caplog):
    monkeypatch.setenv("SPARKY_MCP_ALLOWED_HOSTS", "bad-entry-xyz,10.9.9.9:80")
    url_guard._parse_allowlist.cache_clear()
    with caplog.at_level(logging.WARNING, logger="services.url_guard"):
        for _ in range(3):
            assert url_guard._allowlist() == {("10.9.9.9", 80)}
    assert len([r for r in caplog.records if "ignoring entry" in r.getMessage()]) == 1
    monkeypatch.setenv("SPARKY_MCP_ALLOWED_HOSTS", "10.8.8.8:80")
    assert url_guard._allowlist() == {("10.8.8.8", 80)}


def test_factory_defaults_to_mcp_library_timeouts():
    client = url_guard.no_redirect_httpx_client_factory()
    assert client.timeout.connect == 30.0 and client.timeout.read == 300.0
