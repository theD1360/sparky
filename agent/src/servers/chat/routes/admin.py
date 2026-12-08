"""Admin API endpoints for system management."""

import os
import sys
from datetime import datetime
from logging import getLogger
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from database.auth_models import User
from events.resource_events import emit_resource_event
from middleware.auth_middleware import get_current_active_user, get_db, require_permission
from sqlalchemy.ext.asyncio import AsyncSession

from services.audit import audit_now

try:
    import psutil

    PSUTIL_AVAILABLE = True
except ImportError:
    PSUTIL_AVAILABLE = False
    print("Warning: psutil not available, system metrics will be limited")

logger = getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin"])


class EnvVarInfo(BaseModel):
    """Environment variable information."""

    key: str
    value: str
    description: Optional[str] = None


class EnvVarUpdate(BaseModel):
    """Environment variable update request."""

    value: str


class SystemInfoResponse(BaseModel):
    """System information response."""

    python_version: str
    platform: str
    uptime_seconds: float
    memory_used_mb: float
    memory_total_mb: float
    memory_percent: float
    disk_used_gb: float
    disk_total_gb: float
    disk_percent: float
    active_sessions: int
    total_connections: int


class CacheStatusResponse(BaseModel):
    """Tool cache status response."""

    success: bool
    cache_initialized: bool
    servers: Dict
    total_servers: int


class ServerReloadResponse(BaseModel):
    """Server reload response."""

    success: bool
    message: str
    server_name: str


class MCPServerDefinition(BaseModel):
    """MCP server definition for create/update."""

    name: Optional[str] = None
    command: Optional[str] = None
    args: Optional[List[str]] = None
    url: Optional[str] = None
    type: Optional[str] = None
    transport: Optional[str] = None
    env: Optional[Dict[str, str]] = None
    headers: Optional[Dict[str, str]] = None
    bearerToken: Optional[str] = None
    description: Optional[str] = None
    disabled: Optional[bool] = False


class MCPServerDisableUpdate(BaseModel):
    disabled: bool = Field(..., description="Whether the server should be disabled")


# Environment variable descriptions
ENV_VAR_DESCRIPTIONS = {
    "AGENT_MODEL": "LLM model for the agent, as provider:model (e.g., gemini-2.5-flash, openai:auto)",
    "SPARKY_MODEL_PROVIDER": "Provider for AGENT_MODEL names without a provider: prefix",
    "SPARKY_SUMMARY_MODEL": "Model used for conversation summaries (default: derived from AGENT_MODEL)",
    "SPARKY_MODEL_CONTEXT_WINDOW": "Context window in tokens when the model does not report one",
    "SPARKY_EMBEDDING_MODEL": "Embedding model as provider:model (changing it requires re-embedding)",
    "OPENAI_BASE_URL": "OpenAI-compatible endpoint for openai: models (e.g., OmniRoute)",
    "SPARKY_ENABLE_AGENT_LOOP": "Deprecated — use the agent worker service instead",
    "REDIS_URL": "Redis URL for command bus and task event pub/sub",
    "REDIS_QUEUE_NAME": "Redis list key for the command bus queue",
    "REDIS_EVENTS_CHANNEL": "Redis pub/sub channel for live task WebSocket updates",
    "REDIS_COMMAND_BUS_RESPONSE_TTL_SECONDS": "TTL for wait=True command response keys",
    "WORKER_PROCESSES": "Number of agent worker processes",
    "SPARKY_RECONCILE_INTERVAL_SECONDS": "How often the worker re-dispatches stuck pending tasks",
    "SPARKY_TOOL_CACHE_TTL": "Tool cache TTL in minutes",
    "GEMINI_API_KEY": "Google Gemini API key (hidden for security)",
    "DATABASE_URL": "Database connection URL (hidden for security)",
    "LOG_LEVEL": "Logging level (DEBUG, INFO, WARNING, ERROR)",
}

# Sensitive keys that should be masked
SENSITIVE_KEYS = {
    "GEMINI_API_KEY",
    "DATABASE_URL",
    "API_KEY",
    "SECRET",
    "PASSWORD",
    "TOKEN",
}


def _changed_fields(old: Dict[str, Any], new: Dict[str, Any]) -> List[str]:
    """Names of the definition fields that differ (never their values: they may be secrets)."""
    skip = {"name"}
    return sorted(k for k in (set(old) | set(new)) - skip if old.get(k) != new.get(k))


async def _audit_mcp(
    action: str, name: str, actor: Any, request: Any, via: Optional[str], details: Optional[dict] = None
) -> None:
    if actor is None:
        return
    await audit_now(
        actor, action, target_type="mcp_server", target_id=name, target_name=name, request=request,
        details={**(details or {}), **({"via": via} if via else {})},
    )


async def _emit_admin_mcp_event(
    action: str, server_name: Optional[str], *, tool_cache: bool = True
) -> None:
    """Tell admins' tabs an MCP server (and so the tool cache) changed; never raises.

    ``tool_cache=False`` announces only the server (the toolchain reload has not
    happened, or failed).

    Admin scope only: ordinary users are not notified (their server list refreshes on
    their next reload), as nothing else in the server notifies them either.
    """
    await emit_resource_event("mcp_server", action, id=server_name, scope="admin")
    if tool_cache:
        await emit_resource_event("tool_cache", "reloaded", scope="admin")


async def _reload_and_announce(reason: str, action: str, server_name: str) -> int:
    """After a config write succeeded: announce the server change, reload toolchains.

    The ``mcp_server/*`` event goes out before the reload, so it is emitted even when
    the reload raises; ``tool_cache/reloaded`` only follows a successful reload.
    """
    await _emit_admin_mcp_event(action, server_name, tool_cache=False)
    reloaded = await _reload_all_toolchains(reason)
    await emit_resource_event("tool_cache", "reloaded", scope="admin")
    return reloaded


async def _reload_all_toolchains(reason: str = "mcp-config-change") -> int:
    """Recreate active LangChain toolchains after mcp.json changes."""
    from servers.chat.chat_server import _connection_manager
    from sparky.initialization import create_langchain_toolchain
    from sparky.mcp_toolkit import clear_mcp_tool_cache

    clear_mcp_tool_cache()
    if not _connection_manager or not _connection_manager.langchain_toolchains:
        return 0

    reloaded = 0
    for user_id in list(_connection_manager.langchain_toolchains.keys()):
        try:
            new_toolchain, error = await create_langchain_toolchain(
                log_prefix=f"[{reason}:{user_id}]"
            )
            if new_toolchain and not error:
                _connection_manager.langchain_toolchains[user_id] = new_toolchain
                _connection_manager.tools_initialized[user_id] = True
                reloaded += 1
            else:
                logger.error("Failed to reload toolchain for %s: %s", user_id, error)
        except Exception as e:
            logger.error("Error reloading toolchain for %s: %s", user_id, e)
    return reloaded


async def list_mcp_servers_impl() -> Dict[str, Any]:
    """MCP servers from mcp.json (REST route and MCP tool)."""
    from badmcp.config import MCPConfig

    config = MCPConfig()
    servers = config.list_server_definitions(mask_secrets=True)
    return {
        "success": True,
        "config_path": config.resolve_writable_path(),
        "servers": servers,
        "total": len(servers),
    }


@router.get("/mcp/servers")
async def list_mcp_servers(
    current_user: User = Depends(require_permission("mcp.manage")),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """List MCP servers from mcp.json (Claude Desktop format)."""
    return await list_mcp_servers_impl()


async def _check_admin_url(definition: Dict[str, Any]) -> None:
    """400 when a url-based server points at an internal address (stdio is unaffected)."""
    if definition.get("command") or not definition.get("url"):
        return
    from services.url_guard import avalidate_outbound_url

    try:
        await avalidate_outbound_url(definition["url"])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


async def create_mcp_server_impl(
    definition_in: Dict[str, Any], actor: Any = None, request: Any = None, via: Optional[str] = None
) -> Dict[str, Any]:
    """Add a system MCP server to mcp.json (``definition_in`` includes ``name``)."""
    from badmcp.config import MCPConfig

    name = (definition_in.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Server name is required")

    config = MCPConfig()
    existing = {
        s["name"] for s in config.list_server_definitions(mask_secrets=False)
    }
    if name in existing:
        raise HTTPException(status_code=409, detail=f"Server '{name}' already exists")

    definition = {k: v for k, v in definition_in.items() if k != "name" and v is not None}
    if not definition.get("command") and not definition.get("url"):
        raise HTTPException(
            status_code=400, detail="Server requires either command (stdio) or url"
        )

    await _check_admin_url(definition)
    saved = config.upsert_server(name, definition)
    await _audit_mcp(
        "mcp.server.create", name, actor, request, via,
        {"fields": sorted(definition), "type": "url" if definition.get("url") else "stdio"},
    )
    reloaded = await _reload_and_announce("mcp-create", "created", name)
    return {
        "success": True,
        "server": {"name": name, **{k: v for k, v in saved.items() if k != "name"}},
        "reloaded_connections": reloaded,
    }


@router.post("/mcp/servers", status_code=201)
async def create_mcp_server(
    body: MCPServerDefinition,
    http: Request,
    current_user: User = Depends(require_permission("mcp.manage")),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Add a new MCP server to mcp.json and reload active toolchains."""
    return await create_mcp_server_impl(body.model_dump(exclude_none=True), current_user, http)


async def update_mcp_server_impl(
    server_name: str, definition: Dict[str, Any], actor: Any = None, request: Any = None,
    via: Optional[str] = None,
) -> Dict[str, Any]:
    """Replace a system MCP server's definition."""
    from badmcp.config import MCPConfig

    config = MCPConfig()
    current = {
        s["name"]: s for s in config.list_server_definitions(mask_secrets=False)
    }
    if server_name not in current:
        raise HTTPException(status_code=404, detail=f"Server '{server_name}' not found")

    await _check_admin_url(definition)
    saved = config.upsert_server(server_name, definition)
    await _audit_mcp(
        "mcp.server.update", server_name, actor, request, via,
        {"fields": _changed_fields(current[server_name], {"name": server_name, **definition})},
    )
    reloaded = await _reload_and_announce("mcp-update", "updated", server_name)
    return {
        "success": True,
        "server": {
            "name": server_name,
            **{k: v for k, v in saved.items() if k != "name"},
        },
        "reloaded_connections": reloaded,
    }


@router.put("/mcp/servers/{server_name}")
async def update_mcp_server(
    server_name: str,
    body: MCPServerDefinition,
    http: Request,
    current_user: User = Depends(require_permission("mcp.manage")),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Update an existing MCP server definition."""
    return await update_mcp_server_impl(
        server_name, body.model_dump(exclude_none=True, exclude={"name"}), current_user, http
    )


async def set_mcp_server_disabled_impl(
    server_name: str, disabled: bool, actor: Any = None, request: Any = None, via: Optional[str] = None
) -> Dict[str, Any]:
    """Enable or disable a system MCP server."""
    from badmcp.config import MCPConfig

    config = MCPConfig()
    try:
        saved = config.set_server_disabled(server_name, disabled)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Server '{server_name}' not found")
    await _audit_mcp(
        "mcp.server.update", server_name, actor, request, via, {"fields": ["disabled"], "disabled": disabled}
    )
    reloaded = await _reload_and_announce("mcp-disable", "updated", server_name)
    return {
        "success": True,
        "server": saved,
        "reloaded_connections": reloaded,
    }


@router.patch("/mcp/servers/{server_name}/disabled")
async def set_mcp_server_disabled(
    server_name: str,
    body: MCPServerDisableUpdate,
    http: Request,
    current_user: User = Depends(require_permission("mcp.manage")),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Enable or disable an MCP server."""
    return await set_mcp_server_disabled_impl(server_name, body.disabled, current_user, http)


async def delete_mcp_server_impl(
    server_name: str, actor: Any = None, request: Any = None, via: Optional[str] = None
) -> Dict[str, Any]:
    """Remove a system MCP server from mcp.json."""
    from badmcp.config import MCPConfig

    config = MCPConfig()
    deleted = config.delete_server(server_name)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Server '{server_name}' not found")
    await _audit_mcp("mcp.server.delete", server_name, actor, request, via)
    reloaded = await _reload_and_announce("mcp-delete", "deleted", server_name)
    return {
        "success": True,
        "server_name": server_name,
        "reloaded_connections": reloaded,
    }


@router.delete("/mcp/servers/{server_name}")
async def delete_mcp_server(
    server_name: str,
    http: Request,
    current_user: User = Depends(require_permission("mcp.manage")),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Remove an MCP server from mcp.json."""
    return await delete_mcp_server_impl(server_name, current_user, http)


async def reload_mcp_toolchains_impl() -> Dict[str, Any]:
    """Reload every active toolchain from mcp.json."""
    reloaded = await _reload_all_toolchains("mcp-reload")
    await _emit_admin_mcp_event("reloaded", None)
    return {
        "success": True,
        "message": f"Reloaded {reloaded} active toolchain(s)",
        "reloaded_connections": reloaded,
    }


@router.post("/mcp/reload")
async def reload_mcp_toolchains(
    current_user: User = Depends(require_permission("mcp.manage")),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Reload all active toolchains from the current mcp.json."""
    return await reload_mcp_toolchains_impl()


@router.get("/tool_cache_status", response_model=CacheStatusResponse)
async def get_tool_cache_status(
    current_user: User = Depends(require_permission("system.view")),
    db: AsyncSession = Depends(get_db),
):
    """Get status of toolchains (per-websocket)."""
    try:
        from servers.chat.chat_server import _connection_manager

        if _connection_manager and _connection_manager.langchain_toolchains:
            toolchains_info = {}
            for user_id, toolchain in _connection_manager.langchain_toolchains.items():
                toolchains_info[user_id] = {
                    "active": True,
                    "server_count": len(toolchain.client.connections),
                }
            return {
                "success": True,
                "cache_initialized": True,
                "servers": toolchains_info,
                "total_servers": sum(
                    len(tc.client.connections)
                    for tc in _connection_manager.langchain_toolchains.values()
                ),
            }
        return {
            "success": True,
            "cache_initialized": False,
            "servers": {},
            "total_servers": 0,
        }
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "cache_initialized": False,
            "servers": {},
            "total_servers": 0,
        }


@router.post("/servers/{server_name}/reload")
async def reload_server(
    server_name: str,
    current_user: User = Depends(require_permission("mcp.manage")),
    db: AsyncSession = Depends(get_db),
) -> ServerReloadResponse:
    """Force reload MCP toolchains for all active connections."""
    try:
        reloaded_count = await _reload_all_toolchains(f"reload:{server_name}")
        await _emit_admin_mcp_event("reloaded", server_name)
        if reloaded_count > 0:
            return ServerReloadResponse(
                success=True,
                message=f"Reloaded toolchains for {reloaded_count} connection(s)",
                server_name=server_name,
            )
        return ServerReloadResponse(
            success=True,
            message="No active toolchains; mcp.json will apply on next connect",
            server_name=server_name,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error reloading server: {str(e)}")


def is_sensitive_env_key(key: str) -> bool:
    return any(sensitive in key.upper() for sensitive in SENSITIVE_KEYS)


def list_env_vars_impl() -> List[EnvVarInfo]:
    """The documented environment variables; sensitive values masked."""
    logger.info("Fetching environment variables...")
    env_vars = []

    for key, description in ENV_VAR_DESCRIPTIONS.items():
        value = os.getenv(key, "")

        if is_sensitive_env_key(key):
            if value:
                value = "***" + value[-4:] if len(value) > 4 else "****"

        env_vars.append(
            EnvVarInfo(
                key=key,
                value=value if value else "(not set)",
                description=description,
            )
        )

    logger.info(f"Fetched {len(env_vars)} environment variables")
    return env_vars


@router.get("/env", response_model=List[EnvVarInfo])
async def list_env_vars(
    current_user: User = Depends(require_permission("settings.manage")),
    db: AsyncSession = Depends(get_db),
):
    """List environment variables (filtered for relevant ones)."""
    try:
        return list_env_vars_impl()
    except Exception as e:
        logger.error(f"Error fetching env vars: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail=f"Error fetching env vars: {str(e)}"
        )


async def update_env_var_impl(
    key: str, value: str, actor: Any = None, request: Any = None, via: Optional[str] = None
) -> Dict[str, Any]:
    """Set an environment variable for this process (runtime only; sensitive keys refused)."""
    if is_sensitive_env_key(key):
        raise HTTPException(
            status_code=403,
            detail="Cannot update sensitive environment variables through API",
        )

    os.environ[key] = value
    if actor is not None:
        # the key name only, never the value
        await audit_now(
            actor, "env.update", target_type="env", target_id=key, target_name=key, request=request,
            details={"key": key, "changed": True, **({"via": via} if via else {})},
        )
    # Only the key name is announced, never the value.
    await emit_resource_event("env", "updated", id=key, scope="admin")

    return {
        "success": True,
        "message": f"Environment variable '{key}' updated to '{value}' (runtime only)",
        "key": key,
        "value": value,
    }


@router.put("/env/{key}")
async def update_env_var(
    key: str,
    update: EnvVarUpdate,
    http: Request,
    current_user: User = Depends(require_permission("settings.manage")),
    db: AsyncSession = Depends(get_db),
):
    """Update an environment variable (runtime only, not persistent)."""
    try:
        return await update_env_var_impl(key, update.value, current_user, http)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error updating env var: {str(e)}")


@router.get("/system", response_model=SystemInfoResponse)
async def get_system_info(
    current_user: User = Depends(require_permission("system.view")),
    db: AsyncSession = Depends(get_db),
):
    """Get system information and metrics."""
    try:
        logger.info("Fetching system information...")

        if not PSUTIL_AVAILABLE:
            logger.error("psutil not available")
            raise HTTPException(
                status_code=503,
                detail="psutil library not available - cannot get system metrics",
            )

        process = psutil.Process()
        mem = psutil.virtual_memory()
        memory_used_mb = mem.used / (1024 * 1024)
        memory_total_mb = mem.total / (1024 * 1024)
        memory_percent = mem.percent

        disk = psutil.disk_usage("/")
        disk_used_gb = disk.used / (1024 * 1024 * 1024)
        disk_total_gb = disk.total / (1024 * 1024 * 1024)
        disk_percent = disk.percent

        create_time = datetime.fromtimestamp(process.create_time())
        uptime = (datetime.now() - create_time).total_seconds()

        active_sessions = 0
        total_connections = 0
        try:
            from servers.chat.chat_server import _connection_manager

            if _connection_manager:
                session_info = _connection_manager.get_session_info()
                active_sessions = session_info.get("total_sessions", 0)
                total_connections = session_info.get("active_connections", 0)
        except Exception as e:
            logger.warning(f"Could not get connection manager stats: {e}")

        result = SystemInfoResponse(
            python_version=f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            platform=sys.platform,
            uptime_seconds=uptime,
            memory_used_mb=memory_used_mb,
            memory_total_mb=memory_total_mb,
            memory_percent=memory_percent,
            disk_used_gb=disk_used_gb,
            disk_total_gb=disk_total_gb,
            disk_percent=disk_percent,
            active_sessions=active_sessions,
            total_connections=total_connections,
        )
        logger.info("System information fetched successfully")
        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching system info: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail=f"Error fetching system info: {str(e)}"
        )


# -- Skills: server skills and what is off for everyone ------------------------------------------
#
# ``GET /api/admin/skills``: every built-in and server skill with ``enabled`` = the setting for
# everyone (a skill that is off disappears from every user's list). ``GET /api/admin/skills/
# {source}/{name}`` (+ ``/files/{path}``): its SKILL.md and files, on or off.
# ``POST /api/admin/skills/import``: a preview of a server skill from an upload, a URL
# ({url, path?}) or the editor's fields; nothing is saved. ``POST /api/admin/skills``: save it to
# ``SPARKY_SKILLS_DIR`` (201; 409 when a server skill has the name). ``PUT /api/admin/skills/
# server/{name}``: replace one (``skill_md`` or ``description``/``body``, ``files``; or ``url``).
# ``PATCH /api/admin/skills/{source}/{name}`` ``{enabled}``: turn a built-in or server skill on or
# off for everyone. ``DELETE /api/admin/skills/server/{name}``: remove a server skill.
# Built-in skills cannot be edited or deleted. Admin only (403 otherwise).


class SkillEnabledBody(BaseModel):
    enabled: bool


async def _skills_service():
    from servers.chat.routes import skills as skills_routes

    return await skills_routes._service()


def _admin_skill_name(name: str) -> str:
    from sparky.skills import spec

    try:
        return spec.validate_name(name)
    except spec.SkillError:
        raise HTTPException(status_code=404, detail="Skill not found") from None


def _admin_skill_source(source: str) -> str:
    if source not in ("built-in", "server"):
        raise HTTPException(status_code=404, detail="Skill not found")
    return source


def _skill_write_error(exc: OSError) -> HTTPException:
    logger.error("Could not write the server skills folder: %s", exc)
    return HTTPException(status_code=500, detail="The server skills folder cannot be written to")


@router.get("/skills")
async def list_skills_admin(
    current_user: User = Depends(require_permission("skills.manage")),
    db: AsyncSession = Depends(get_db),
) -> list:
    svc = await _skills_service()
    return await svc.admin_list()


@router.get("/skills/{source}/{name}")
async def get_skill_admin(
    source: str,
    name: str,
    current_user: User = Depends(require_permission("skills.manage")),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    _admin_skill_source(source), _admin_skill_name(name)
    svc = await _skills_service()
    found = await svc.admin_get(source, name)
    if found is None:
        raise HTTPException(status_code=404, detail="Skill not found")
    return found


@router.get("/skills/{source}/{name}/files/{path:path}")
async def get_skill_file_admin(
    source: str,
    name: str,
    path: str,
    current_user: User = Depends(require_permission("skills.manage")),
    db: AsyncSession = Depends(get_db),
):
    import posixpath

    from fastapi.responses import Response

    _admin_skill_source(source), _admin_skill_name(name)
    svc = await _skills_service()
    content = await svc.admin_read_file(source, name, path)
    if content is None:
        raise HTTPException(status_code=404, detail="File not found")
    images = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
    media = images.get(posixpath.splitext(path)[1].lower(), "text/plain; charset=utf-8")
    return Response(
        content=content,
        media_type=media,
        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"},
    )


@router.post("/skills/import")
async def import_skill_admin(
    request: Request,
    current_user: User = Depends(require_permission("skills.manage")),
    db: AsyncSession = Depends(get_db),
):
    from servers.chat.routes import skills as skills_routes

    try:
        pkg = await skills_routes.package_from_request(request)
    except skills_routes.SkillChoice as exc:
        return skills_routes.choice_response(exc)
    svc = await _skills_service()
    return {
        "name": pkg.name,
        "description": pkg.description,
        "skill_md": pkg.skill_md,
        "files": pkg.file_list(),
        "warnings": pkg.warnings,
        "source": pkg.source,
        "source_ref": pkg.source_ref,
        "total_bytes": pkg.total_bytes,
        "replaces": "built-in" if pkg.name in svc.disk_skills("built-in") else None,
        "exists": pkg.name in svc.disk_skills("server"),
        "pinned_url": pkg.pinned_url,
    }


@router.post("/skills", status_code=201)
async def create_skill_admin(
    request: Request,
    current_user: User = Depends(require_permission("skills.manage")),
    db: AsyncSession = Depends(get_db),
):
    from servers.chat.routes import skills as skills_routes
    from sparky.skills.service import SkillNameTaken

    try:
        pkg = await skills_routes.package_from_request(request)
    except skills_routes.SkillChoice as exc:
        return skills_routes.choice_response(exc)
    svc = await _skills_service()
    try:
        await svc.server_save(pkg, replace=False)
    except SkillNameTaken:
        raise HTTPException(status_code=409, detail=f"There is already a server skill named '{pkg.name}'") from None
    except OSError as exc:
        raise _skill_write_error(exc) from None
    logger.info("Admin %s added the server skill %s", current_user.id, pkg.name)
    await audit_now(
        current_user, "skill.create", target_type="skill", target_id=f"server/{pkg.name}",
        target_name=pkg.name, request=request, details={"scope": "server"},
    )
    return await svc.admin_get("server", pkg.name) or {"name": pkg.name}


@router.put("/skills/server/{name}")
async def update_skill_admin(
    name: str,
    body: Dict[str, Any],
    http: Request,
    current_user: User = Depends(require_permission("skills.manage")),
    db: AsyncSession = Depends(get_db),
):
    from servers.chat.routes import skills as skills_routes
    from sparky.skills import spec

    _admin_skill_name(name)
    svc = await _skills_service()
    files = svc.server_files(name)
    if files is None:
        raise HTTPException(status_code=404, detail="Skill not found")
    try:
        edit = skills_routes.EditBody.model_validate(body)
        if edit.url.strip():
            pkg = await skills_routes.package_from_url_body(edit, name)
        else:
            pkg = skills_routes.apply_edit(name, files, edit)
    except skills_routes.SkillChoice as exc:
        return skills_routes.choice_response(exc)
    except (spec.SkillError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    try:
        await svc.server_save(pkg, replace=True)
    except OSError as exc:
        raise _skill_write_error(exc) from None
    logger.info("Admin %s changed the server skill %s", current_user.id, name)
    await audit_now(
        current_user, "skill.update", target_type="skill", target_id=f"server/{name}",
        target_name=name, request=http, details={"scope": "server"},
    )
    return await svc.admin_get("server", name) or {"name": name}


@router.patch("/skills/{source}/{name}")
async def set_skill_enabled_admin(
    source: str,
    name: str,
    body: SkillEnabledBody,
    http: Request,
    current_user: User = Depends(require_permission("skills.manage")),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    _admin_skill_source(source), _admin_skill_name(name)
    svc = await _skills_service()
    if not await svc.set_enabled_for_everyone(source, name, body.enabled, str(current_user.id)):
        raise HTTPException(status_code=404, detail="Skill not found")
    logger.info(
        "Admin %s turned the %s skill %s %s for everyone",
        current_user.id, source, name, "on" if body.enabled else "off",
    )
    await audit_now(
        current_user, "skill.enable" if body.enabled else "skill.disable", target_type="skill",
        target_id=f"{source}/{name}", target_name=name, request=http,
        details={"scope": source, "for": "everyone"},
    )
    return await svc.admin_get(source, name) or {"name": name}


@router.delete("/skills/{source}/{name}")
async def delete_skill_admin(
    source: str,
    name: str,
    http: Request,
    current_user: User = Depends(require_permission("skills.manage")),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    _admin_skill_source(source), _admin_skill_name(name)
    if source != "server":
        raise HTTPException(
            status_code=422, detail="Built-in skills ship with Sparky and cannot be deleted; turn them off instead"
        )
    svc = await _skills_service()
    try:
        deleted = await svc.server_delete(name, str(current_user.id))
    except OSError as exc:
        raise _skill_write_error(exc) from None
    if not deleted:
        raise HTTPException(status_code=404, detail="Skill not found")
    logger.info("Admin %s deleted the server skill %s", current_user.id, name)
    await audit_now(
        current_user, "skill.delete", target_type="skill", target_id=f"server/{name}",
        target_name=name, request=http, details={"scope": "server"},
    )
    return {"deleted": True, "name": name}
