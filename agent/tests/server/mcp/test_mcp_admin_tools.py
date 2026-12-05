"""Admin tools: absent unless enabled, refused without role AND scope, masked and scrubbed."""

from __future__ import annotations

import json

import pytest

from mcp_helpers import issue_token, sdk_call, sdk_tool_names

pytestmark = pytest.mark.integration

ADMIN_TOOLS = {
    "admin_mcp_list", "admin_mcp_add", "admin_mcp_update", "admin_mcp_set_disabled",
    "admin_mcp_remove", "admin_mcp_reload", "get_env", "set_env", "get_logs",
}

pytestmark = pytest.mark.usefixtures("public_dns")


async def call(app, user_id, tool, args=None, scopes=("chats:read", "admin")):
    token = await issue_token(app, user_id, scopes)
    return (await sdk_call(app, token, tool, args)).structuredContent


async def test_admin_tools_are_not_registered_by_default(mcp_app, make_user):
    admin = await make_user("adm_off", roles=("admin",))
    names = await sdk_tool_names(mcp_app, await issue_token(mcp_app, admin, ("chats:read", "admin")))
    assert not names & ADMIN_TOOLS


async def test_admin_tools_are_registered_when_enabled(mcp_app_admin, make_user):
    admin = await make_user("adm_on", roles=("admin",))
    names = await sdk_tool_names(mcp_app_admin, await issue_token(mcp_app_admin, admin, ("chats:read", "admin")))
    assert ADMIN_TOOLS <= names


async def test_admin_tools_need_the_admin_role_and_the_admin_scope(mcp_app_admin, make_user):
    admin = await make_user("adm_a", roles=("admin",))
    plain = await make_user("adm_plain")
    # Not an admin, even holding the admin scope on the token.
    got = await call(mcp_app_admin, plain, "get_env")
    assert got["error"]["code"] == "forbidden"
    # An admin whose token lacks the admin scope.
    got = await call(mcp_app_admin, admin, "get_env", scopes=("chats:read", "config:write"))
    assert got["error"]["code"] == "forbidden"
    # Both present.
    got = await call(mcp_app_admin, admin, "get_env")
    assert "env" in got
    for tool, args in (
        ("set_env", {"key": "LOG_LEVEL", "value": "INFO"}),
        ("get_logs", {}),
        ("admin_mcp_list", {}),
        ("admin_mcp_remove", {"name": "x"}),
    ):
        denied = await call(mcp_app_admin, plain, tool, args)
        assert denied["error"]["code"] == "forbidden", tool


async def test_get_env_masks_sensitive_values(mcp_app_admin, make_user, monkeypatch):
    admin = await make_user("adm_env", roles=("admin",))
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSySecretSecretSecret1234")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@db/x")
    monkeypatch.setenv("REDIS_URL", "redis://:hunter2@redis:6379")
    monkeypatch.setenv("LOG_LEVEL", "INFO")
    got = await call(mcp_app_admin, admin, "get_env")
    text = json.dumps(got)
    assert "SecretSecret" not in text and "pw@db" not in text and "hunter2" not in text
    rows = {r["key"]: r for r in got["env"]}
    assert rows["GEMINI_API_KEY"]["value"] == "***"  # fully masked: no last characters
    assert rows["LOG_LEVEL"]["value"] == "INFO"


async def test_set_env_refuses_sensitive_undocumented_and_url_keys(mcp_app_admin, make_user, monkeypatch):
    import os

    admin = await make_user("adm_set", roles=("admin",))
    monkeypatch.setenv("LOG_LEVEL", "INFO")
    for key in ("GEMINI_API_KEY", "DATABASE_URL", "PATH", "SPARKY_MCP_ADMIN_TOOLS", "OPENAI_BASE_URL", "REDIS_URL"):
        got = await call(mcp_app_admin, admin, "set_env", {"key": key, "value": "x"})
        assert got["error"]["code"] == "forbidden", key
    assert os.environ["LOG_LEVEL"] == "INFO"
    ok = await call(mcp_app_admin, admin, "set_env", {"key": "LOG_LEVEL", "value": "DEBUG"})
    assert ok == {"ok": True, "key": "LOG_LEVEL", "value": "DEBUG"}
    assert os.environ["LOG_LEVEL"] == "DEBUG"


async def test_get_logs_is_bounded_filtered_and_scrubbed(mcp_app_admin, make_user, monkeypatch, tmp_path):
    admin = await make_user("adm_logs", roles=("admin",))
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop"
    lines = [f"2026-12-05 03:10:{i % 60:02d},000 [INFO] mod: line {i}" for i in range(800)]
    lines += [
        "2026-12-05 03:11:00,000 [ERROR] mod: boom with Authorization: Bearer abcdefgh12345678",
        f"2026-12-05 03:11:01,000 [WARNING] mod: token=spk_at_ABCDEFG1234567 jwt {jwt}",
        "2026-12-05 03:11:02,000 [INFO] mod: db postgresql://admin:s3cret@db:5432/x api_key=AIzaSyAAAAAAAAAAAAAAAAAAAAAA",
    ]
    (tmp_path / "sparky.log").write_text("\n".join(lines) + "\n")

    got = await call(mcp_app_admin, admin, "get_logs", {"lines": 9999})
    assert got["lines"] == 500 and got["untrusted_content"] is True and got["source"] == "sparky.log"
    for secret in ("abcdefgh12345678", "spk_at_ABCDEFG", jwt, "s3cret", "AIzaSyAAAA"):
        assert secret not in got["text"], secret
    errors = await call(mcp_app_admin, admin, "get_logs", {"level": "error"})
    assert errors["lines"] == 1 and "boom" in errors["text"] and "[redacted]" in errors["text"]
    grepped = await call(mcp_app_admin, admin, "get_logs", {"grep": "LINE 799"})
    assert grepped["lines"] == 1
    bad = await call(mcp_app_admin, admin, "get_logs", {"level": "nope"})
    assert bad["error"]["code"] == "invalid_argument"


async def test_get_logs_without_a_log_file(mcp_app_admin, make_user, monkeypatch, tmp_path):
    admin = await make_user("adm_logs2", roles=("admin",))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "missing"))
    assert (await call(mcp_app_admin, admin, "get_logs"))["error"]["code"] == "not_found"


async def test_admin_mcp_server_tools_mask_and_announce(mcp_app_admin, make_user, monkeypatch, tmp_path):
    from unittest.mock import AsyncMock

    from servers.chat.routes import admin as admin_routes

    admin = await make_user("adm_mcp", roles=("admin",))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "mcp.json").write_text(json.dumps({"mcpServers": {}}))
    monkeypatch.setattr(admin_routes, "_reload_all_toolchains", AsyncMock(return_value=2))
    seen: list[tuple] = []

    async def record(resource, action, **kw):
        seen.append((resource, action, kw.get("id"), kw.get("scope")))

    monkeypatch.setattr(admin_routes, "emit_resource_event", record)

    added = await call(
        mcp_app_admin, admin, "admin_mcp_add",
        {"name": "files", "url": "https://files.example.test/mcp", "headers": {"X-Key": "env-secret-value-123"}, "bearer_token": "bearer-secret-12345"},
    )
    assert added["ok"] and added["reloaded_connections"] == 2
    assert "env-secret-value-123" not in json.dumps(added) and "bearer-secret-12345" not in json.dumps(added)
    assert ("mcp_server", "created", "files", "admin") in seen
    listed = await call(mcp_app_admin, admin, "admin_mcp_list")
    row = next(s for s in listed["servers"] if s["name"] == "files")
    assert row["headers"]["X-Key"].startswith("***") and "env-secret" not in json.dumps(listed)

    updated = await call(
        mcp_app_admin, admin, "admin_mcp_update",
        {"name": "files", "url": "https://files.example.test/v2", "headers": {"X-Key": row["headers"]["X-Key"]}},
    )
    assert updated["ok"]
    stored = json.loads((tmp_path / "mcp.json").read_text())["mcpServers"]["files"]
    assert stored["headers"] == {"X-Key": "env-secret-value-123"} and stored["url"].endswith("/v2")

    dis = await call(mcp_app_admin, admin, "admin_mcp_set_disabled", {"name": "files", "disabled": True})
    assert dis["server"]["disabled"] is True
    assert (await call(mcp_app_admin, admin, "admin_mcp_reload"))["ok"]
    assert (await call(mcp_app_admin, admin, "admin_mcp_remove", {"name": "files"}))["ok"]
    assert (await call(mcp_app_admin, admin, "admin_mcp_remove", {"name": "files"}))["error"]["code"] == "not_found"
