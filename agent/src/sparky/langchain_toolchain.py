"""LangChain toolchain wrapper for MCP servers using langchain-mcp-adapters."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Dict, Iterable, List, Optional

from badmcp.config import MCPServerConfig
from langchain_core.tools import BaseTool

from sparky.tool_names import (
    BUILTIN_ALIASES,
    ORIGIN_METADATA_KEY,
    ToolEntry,
    ToolRegistry,
    assign_tool_names,
    reserved_names,
)
from sparky.gemini_schema import tools_with_gemini_safe_arg_schemas
from sparky.mcp_toolkit import (
    clear_mcp_tool_cache,
    load_mcp_langchain_tools_async,
    mcp_config_to_connections,
)

logger = logging.getLogger(__name__)

# Per-server discovery timeout (stdio cold start can be slow; unbounded waits look hung).
_DEFAULT_SERVER_LOAD_TIMEOUT_S = float(
    os.getenv("SPARKY_MCP_SERVER_LOAD_TIMEOUT_SECONDS", "120")
)
# Cap parallel stdio startups — launching all servers at once thrashs and times out.
_DEFAULT_SERVER_LOAD_CONCURRENCY = max(
    1, int(os.getenv("SPARKY_MCP_SERVER_LOAD_CONCURRENCY", "2"))
)

ProgressCallback = Callable[[str, str, str], Awaitable[None]]

# Lazy import - only import when actually needed
if TYPE_CHECKING:
    from langchain_mcp_adapters.client import MultiServerMCPClient


def _import_mcp_client():
    """Lazy import of MultiServerMCPClient with better error handling."""
    try:
        from langchain_mcp_adapters.client import MultiServerMCPClient

        return MultiServerMCPClient
    except ImportError as e:
        error_msg = str(e)
        if (
            "langchain_core.messages.content" in error_msg
            or "ModuleNotFoundError" in error_msg
        ):
            import sys

            print(
                "\n" + "=" * 80 + "\n"
                "ERROR: Version incompatibility detected!\n"
                "The langchain_mcp_adapters package requires a newer version of langchain_core.\n"
                "\n"
                "To fix this, please update your dependencies:\n"
                "  pip install --upgrade 'langchain-core>=0.3.20' 'langchain-mcp-adapters>=0.1.0'\n"
                "\n"
                "Or if using poetry:\n"
                "  poetry update langchain-core langchain-mcp-adapters\n"
                "\n"
                "Original error: " + error_msg + "\n" + "=" * 80 + "\n",
                file=sys.stderr,
            )
        raise


# Which built-in MCP server each loaded tool came from: tool name as the model sees it
# -> (server name, tool name as the server defines it, whether the server is the git
# server). The approval gates use it to find the git tools however the server is named
# in mcp.json. Tools of user-added servers are never recorded here (they are never
# trusted); every toolchain also keeps its own full ``registry``.
_TOOL_ORIGINS: Dict[str, tuple] = {}


def mcp_tool_origins() -> Dict[str, tuple]:
    """Snapshot of ``tool name -> (server, raw tool name, is_git_server)``."""
    return dict(_TOOL_ORIGINS)


def _is_git_server(name: str, connection: Any) -> bool:
    if (name or "").strip().lower() == "git":  # (built-in servers only: see _expose)
        return True
    parts: List[str] = []
    if isinstance(connection, dict):
        parts.append(str(connection.get("command") or ""))
        parts.extend(str(a) for a in (connection.get("args") or []))
    text = " ".join(parts).lower().replace("_", "-")
    return "mcp-server-git" in text


def _git_path_update(tool: BaseTool) -> Dict[str, Any]:
    """Make ``repo_path`` of a git tool optional and path-translating (see
    ``sparky.workspace_paths``): the schema and description say so, and the call maps the
    path into the workspace repository or refuses it, before the server sees it."""
    import copy
    import functools

    from langchain_core.tools import ToolException

    from .workspace_paths import ROOT_NOTE, PathRefused, translate_git_args

    update: Dict[str, Any] = {}
    schema = getattr(tool, "args_schema", None)
    has_repo = not isinstance(schema, dict) or "repo_path" in (schema.get("properties") or {})
    if isinstance(schema, dict) and has_repo:
        schema = copy.deepcopy(schema)
        schema["required"] = [r for r in schema.get("required", []) if r != "repo_path"]
        schema["properties"]["repo_path"]["description"] = (
            "Optional. Omit it for the workspace repository. " + ROOT_NOTE
        )
        update["args_schema"] = schema
        update["description"] = f"{tool.description or ''} {ROOT_NOTE}".strip()
    coroutine = getattr(tool, "coroutine", None)
    if coroutine is not None:

        @functools.wraps(coroutine)
        async def run(*args: Any, **kwargs: Any) -> Any:
            try:
                kwargs = translate_git_args(kwargs, fill_repo=has_repo)
            except PathRefused as exc:
                raise ToolException(str(exc)) from exc  # TOOL_RESULT status "error"
            return await coroutine(*args, **kwargs)

        update["coroutine"] = run
    return update


class LangChainToolchain:
    """Wrapper around MultiServerMCPClient for LangChain integration.

    Provides a unified interface for tools, prompts, and resources from MCP servers.
    One instance per websocket connection for stateful sessions.
    """

    def __init__(self, mcp_client: Any, user_servers: Iterable[str] = ()):
        """Initialize the LangChain toolchain.

        Args:
            mcp_client: MultiServerMCPClient instance with configured MCP servers
            user_servers: names of user-added (untrusted) servers; all others are
                built-in. See ``sparky.tool_names`` for how tools are named.
        """
        self.client = mcp_client
        self._user_servers = frozenset(user_servers or ())
        self.registry = ToolRegistry()
        self._cached_tools: Optional[List[BaseTool]] = None
        self._cached_prompts: Optional[List[tuple]] = None
        self._cached_resources: Optional[List[tuple]] = None
        self._catalog_unsupported: set[tuple[str, str]] = set()
        self._load_lock = asyncio.Lock()
        self._catalog_lock = asyncio.Lock()
        self._catalog_warm_task: Optional[asyncio.Task] = None
        # server -> {"status": "connected"|"failed", "error": str|None, "tools": [{name,
        # description}]} from the last full discovery; servers never attempted are absent.
        self.server_status: Dict[str, Dict[str, Any]] = {}

    @classmethod
    def from_mcp_config(
        cls,
        servers: Dict[str, MCPServerConfig],
        *,
        tool_interceptors: Optional[list] = None,
        user_servers: Iterable[str] = (),
    ) -> "LangChainToolchain":
        """Create a LangChainToolchain from MCP server configurations.

        Args:
            servers: Dictionary mapping server names to MCPServerConfig instances
            tool_interceptors: Optional langchain-mcp-adapters tool interceptors
            user_servers: names in ``servers`` that the user added (untrusted)

        Returns:
            LangChainToolchain instance
        """
        raw_servers: Dict[str, Dict[str, Any]] = {}
        for name, config in servers.items():
            if config.disabled:
                logger.info("Skipping disabled MCP server: %s", name)
                continue
            if config.is_stdio:
                entry: Dict[str, Any] = {
                    "command": config.command,
                    "args": config.args or [],
                }
                if config.env:
                    entry["env"] = config.env
                raw_servers[name] = entry
            elif config.is_http:
                entry = {"url": config.url}
                if config.transport:
                    entry["transport"] = config.transport
                elif config.type:
                    entry["type"] = config.type
                if config.headers:
                    entry["headers"] = config.headers
                if config.bearerToken:
                    entry["bearerToken"] = config.bearerToken
                if config.env and not config.headers:
                    entry["headers"] = config.env
                raw_servers[name] = entry
            else:
                logger.warning(
                    "Skipping server %s: unknown server type (not stdio or http)",
                    name,
                )

        from badmcp.mcp_json import parse_mcp_json_to_connections

        connections = parse_mcp_json_to_connections({"mcpServers": raw_servers})
        if not connections:
            raise ValueError("No usable MCP server connections configured")

        # HTTP transports must not follow redirects to hosts the URL guard never saw.
        from services.url_guard import no_redirect_httpx_client_factory

        for conn in connections.values():
            if conn.get("transport") in ("http", "streamable_http", "sse"):
                conn["httpx_client_factory"] = no_redirect_httpx_client_factory

        MultiServerMCPClient = _import_mcp_client()
        client_kwargs: Dict[str, Any] = {}
        # Tool names are decided by sparky.tool_names, not by the adapter prefix.
        if tool_interceptors:
            client_kwargs["tool_interceptors"] = tool_interceptors

        client = MultiServerMCPClient(connections=connections, **client_kwargs)
        return cls(client, user_servers=user_servers)

    @classmethod
    def from_connections(
        cls,
        connections: Dict[str, Dict[str, Any]],
        *,
        tool_interceptors: Optional[list] = None,
        user_servers: Iterable[str] = (),
    ) -> "LangChainToolchain":
        """Create a toolchain directly from langchain-mcp-adapters connection dicts."""
        MultiServerMCPClient = _import_mcp_client()
        client_kwargs: Dict[str, Any] = {}
        # Tool names are decided by sparky.tool_names, not by the adapter prefix.
        if tool_interceptors:
            client_kwargs["tool_interceptors"] = tool_interceptors
        client = MultiServerMCPClient(connections=connections, **client_kwargs)
        return cls(client, user_servers=user_servers)

    async def _load_one_server_tools(
        self,
        name: str,
        *,
        timeout_s: float,
        on_progress: Optional[ProgressCallback] = None,
    ) -> List[BaseTool]:
        """Load tools from one MCP server with a hard timeout."""
        if on_progress:
            await on_progress(name, "loading", f"Loading tools from {name}…")
        started = time.monotonic()
        try:
            server_tools = await asyncio.wait_for(
                self.client.get_tools(server_name=name),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError as exc:
            if on_progress:
                await on_progress(
                    name,
                    "error",
                    f"Timed out loading {name} after {timeout_s:.0f}s",
                )
            raise TimeoutError(
                f"MCP server {name!r} tool load timed out after {timeout_s:.0f}s"
            ) from exc
        except Exception:
            if on_progress:
                await on_progress(name, "error", f"Failed to load {name}")
            raise

        elapsed = time.monotonic() - started
        logger.info(
            "Loaded %d tool(s) from MCP server %s in %.1fs",
            len(server_tools),
            name,
            elapsed,
        )
        if on_progress:
            await on_progress(
                name,
                "loaded",
                f"Loaded {len(server_tools)} tool(s) from {name}",
            )
        return list(server_tools)

    def _expose(self, loaded: Dict[str, List[BaseTool]], *, replace: bool) -> List[BaseTool]:
        """Give every loaded tool its exposed name and fill the registry.

        ``loaded``: server -> tools under the names the servers define. The model sees
        the renamed copies; each copy still calls the server's original tool.
        """
        connections = getattr(self.client, "connections", None) or {}
        builtin = [n for n in loaded if n not in self._user_servers]
        taken = set(reserved_names())
        if not replace:
            # One server loaded alone: it cannot see the others, so it may not take any name
            # the registry already holds, nor (a user server) a name that a built-in server
            # not loaded right now would give its tool: fail closed.
            taken |= {n for n, e in self.registry.entries.items() if e.server not in loaded}
            for n, ts in loaded.items():
                if n in self._user_servers:
                    taken |= set(BUILTIN_ALIASES.values())
                    taken |= {t.name for t in ts}  # prefixed names only
        mapping, _skipped = assign_tool_names(
            {n: [t.name for t in ts] for n, ts in loaded.items()}, builtin, reserved=taken
        )
        if replace:
            self.registry = ToolRegistry()
        out: List[BaseTool] = []
        for server, tools in loaded.items():
            is_builtin = server not in self._user_servers
            is_git = is_builtin and _is_git_server(server, connections.get(server))
            done: set = set()
            for tool in tools:
                exposed = mapping.get((server, tool.name))
                if exposed is None or tool.name in done:
                    continue
                done.add(tool.name)
                # The tool carries its identity (server, original name, built-in or
                # user-added) so later code can decide by identity, not by name.
                meta = dict(getattr(tool, "metadata", None) or {})
                meta[ORIGIN_METADATA_KEY] = {
                    "server": server,
                    "tool": tool.name,
                    "builtin": is_builtin,
                }
                update: Dict[str, Any] = {"name": exposed, "metadata": meta}
                if is_git:
                    update.update(_git_path_update(tool))
                out.append(tool.model_copy(update=update))
                self.registry.add(
                    ToolEntry(exposed, server, tool.name, is_builtin, is_git)
                )
                if is_builtin:
                    _TOOL_ORIGINS[exposed] = (server, tool.name, is_git)
        return out

    async def get_langchain_tools(
        self,
        server_name: Optional[str] = None,
        *,
        gemini_safe: bool = False,
        timeout_s: Optional[float] = None,
        on_progress: Optional[ProgressCallback] = None,
    ) -> List[BaseTool]:
        """Get LangChain tools from MCP servers.

        Loads servers in parallel with per-server timeouts so one slow/broken
        stdio process cannot hang discovery (polywatch hang lesson). Failures are
        skipped; remaining servers still contribute tools.

        Args:
            server_name: Optional single server. If None, loads all connections.
            gemini_safe: When True, strip JSON Schema noise for Gemini. Off by
                default: the provider strips it itself when the model is Gemini.
            timeout_s: Per-server timeout (default SPARKY_MCP_SERVER_LOAD_TIMEOUT_SECONDS).
            on_progress: Optional async callback(server, status, message).
        """
        if server_name is None and self._cached_tools is not None:
            return self._cached_tools

        per_server_timeout = (
            _DEFAULT_SERVER_LOAD_TIMEOUT_S if timeout_s is None else float(timeout_s)
        )

        # Single-flight so background WS preload and start_chat don't double-load.
        if server_name is None:
            async with self._load_lock:
                if self._cached_tools is not None:
                    return self._cached_tools
                return await self._discover_tools(
                    server_name=None,
                    gemini_safe=gemini_safe,
                    per_server_timeout=per_server_timeout,
                    on_progress=on_progress,
                )

        return await self._discover_tools(
            server_name=server_name,
            gemini_safe=gemini_safe,
            per_server_timeout=per_server_timeout,
            on_progress=on_progress,
        )

    async def _discover_tools(
        self,
        *,
        server_name: Optional[str],
        gemini_safe: bool,
        per_server_timeout: float,
        on_progress: Optional[ProgressCallback],
    ) -> List[BaseTool]:
        if server_name is not None:
            tools = await self._load_one_server_tools(
                server_name,
                timeout_s=per_server_timeout,
                on_progress=on_progress,
            )
        else:
            names = list(self.client.connections.keys())
            tools = []
            loaded_by_server: Dict[str, List[BaseTool]] = {}
            failed: List[str] = []
            failures: Dict[str, str] = {}
            semaphore = asyncio.Semaphore(_DEFAULT_SERVER_LOAD_CONCURRENCY)

            async def _safe_load(name: str) -> tuple[str, List[BaseTool] | Exception]:
                async with semaphore:
                    try:
                        loaded = await self._load_one_server_tools(
                            name,
                            timeout_s=per_server_timeout,
                            on_progress=on_progress,
                        )
                        return name, loaded
                    except Exception as exc:
                        return name, exc

            results = await asyncio.gather(
                *[_safe_load(name) for name in names],
                return_exceptions=False,
            )
            for name, outcome in results:
                if isinstance(outcome, Exception):
                    failed.append(name)
                    failures[name] = self._describe_failure(name, outcome)
                    logger.warning(
                        "Skipping MCP server %s during tool load: %s: %s",
                        name,
                        type(outcome).__name__,
                        outcome,
                    )
                else:
                    loaded_by_server[name] = outcome
                    tools.extend(outcome)

            if failed:
                logger.warning(
                    "MCP tool load completed with %d/%d server(s) skipped: %s",
                    len(failed),
                    len(names),
                    ", ".join(failed),
                )

        if server_name is None:
            tools = self._expose(loaded_by_server, replace=True)
            self._record_status(loaded_by_server, failures, tools)
        else:
            tools = self._expose({server_name: list(tools)}, replace=False)
        if gemini_safe:
            tools = tools_with_gemini_safe_arg_schemas(tools) or tools
        if server_name is None:
            self._cached_tools = tools
            # Warm prompts/resources after tools so Help UI does not race stdio.
            self._schedule_catalog_warm()
        return tools

    def _describe_failure(self, name: str, exc: BaseException) -> str:
        from services.user_mcp import definition_secrets, describe_load_error

        conn = (getattr(self.client, "connections", None) or {}).get(name) or {}
        return describe_load_error(exc, definition_secrets(conn if isinstance(conn, dict) else {}))

    def _record_status(
        self,
        loaded_by_server: Dict[str, List[BaseTool]],
        failures: Dict[str, str],
        exposed: List[BaseTool],
    ) -> None:
        """Fill ``server_status`` after a full discovery (tools under their exposed names)."""
        from services.user_mcp import tool_summaries
        from sparky.tool_names import tool_origin

        by_server: Dict[str, List[BaseTool]] = {n: [] for n in loaded_by_server}
        for tool in exposed:
            origin = tool_origin(tool) or {}
            by_server.setdefault(str(origin.get("server")), []).append(tool)
        status: Dict[str, Dict[str, Any]] = {}
        for name in loaded_by_server:
            status[name] = {
                "status": "connected",
                "error": None,
                "tools": tool_summaries(by_server.get(name, [])),
            }
        for name, err in failures.items():
            status[name] = {"status": "failed", "error": err, "tools": []}
        self.server_status = status

    async def call_tool(self, tool_name: str, args: dict) -> Any:
        """Execute a tool by name.

        Note: This is primarily for middleware compatibility. LangChain tools
        are typically executed directly by the LLM provider.

        Args:
            tool_name: Name of the tool to call
            args: Arguments for the tool

        Returns:
            Tool execution result
        """
        tools = await self.get_langchain_tools()
        for tool in tools:
            if tool.name == tool_name:
                try:
                    result = await tool.ainvoke(args)
                    return result
                except Exception as e:
                    logger.error("Error executing tool %s: %s", tool_name, e)
                    raise
        raise ValueError(f"Tool {tool_name} not found")

    async def get_prompt(
        self, server_name: str, prompt_name: str, arguments: Optional[dict] = None
    ) -> str:
        """Get a prompt from an MCP server."""
        if arguments:
            async with self.client.session(server_name) as session:
                result = await session.get_prompt(prompt_name, arguments or {})
                if hasattr(result, "messages"):
                    return "\n".join(
                        msg.content if hasattr(msg, "content") else str(msg)
                        for msg in result.messages
                    )
                return str(result)
        return await self.client.get_prompt(server_name, prompt_name)

    async def get_resources(
        self, server_name: Optional[str] = None, uris: Optional[List[str]] = None
    ) -> List[Any]:
        """Get resources from MCP servers."""
        return await self.client.get_resources(server_name=server_name, uris=uris)

    def _schedule_catalog_warm(self) -> None:
        """Fill prompt/resource caches in the background; never block HTTP handlers."""
        if self._cached_prompts is not None and self._cached_resources is not None:
            return
        # Do not compete with tool discovery stdio startups.
        if self._cached_tools is None:
            return
        task = self._catalog_warm_task
        if task is not None and not task.done():
            return

        async def _warm() -> None:
            async with self._catalog_lock:
                if self._cached_prompts is None:
                    self._cached_prompts = await self._list_mcp_catalog("prompts")
                if self._cached_resources is None:
                    self._cached_resources = await self._list_mcp_catalog("resources")

        self._catalog_warm_task = asyncio.create_task(
            _warm(), name="mcp-catalog-warm"
        )

    async def list_prompts(self) -> List[tuple]:
        """List available prompts (cached; warms in background on first miss).

        Tools-only servers often do not implement prompts/list; those are skipped
        quietly. Returns [] immediately until the background warm completes so
        Help UI / reconnect never blocks the event loop on stdio MCP sessions.
        """
        if self._cached_prompts is not None:
            return self._cached_prompts
        self._schedule_catalog_warm()
        return []

    async def list_resources(self) -> List[tuple]:
        """List available resources (cached; warms in background on first miss).

        Tools-only servers often do not implement resources/list; those are skipped
        quietly. Returns [] immediately until the background warm completes (see
        list_prompts).
        """
        if self._cached_resources is not None:
            return self._cached_resources
        self._schedule_catalog_warm()
        return []

    @staticmethod
    def _exception_indicates_method_not_found(exc: BaseException) -> bool:
        """True when an MCP server lacks prompts/list or resources/list."""
        msg = str(exc).lower()
        if "method not found" in msg:
            return True
        # stdio adapters often wrap McpError in ExceptionGroup / TaskGroup.
        sub = getattr(exc, "exceptions", None)
        if sub:
            return any(
                LangChainToolchain._exception_indicates_method_not_found(child)
                for child in sub
            )
        cause = getattr(exc, "__cause__", None)
        if cause is not None and cause is not exc:
            return LangChainToolchain._exception_indicates_method_not_found(cause)
        return False

    async def _list_mcp_catalog(self, kind: str) -> List[tuple]:
        """Collect prompt names or resource URIs from MCP connections.

        Uses bounded concurrency so listing never launches every stdio server at
        once (that previously starved the event loop and made the API hang).
        """
        timeout_s = float(os.getenv("SPARKY_MCP_CATALOG_TIMEOUT_SECONDS", "5"))
        concurrency = max(
            1, int(os.getenv("SPARKY_MCP_CATALOG_CONCURRENCY", "2"))
        )
        server_names = [
            name
            for name in self.client.connections.keys()
            if (name, kind) not in self._catalog_unsupported
        ]
        if not server_names:
            return []

        sem = asyncio.Semaphore(concurrency)

        async def _one(server_name: str) -> List[tuple]:
            async with sem:
                try:
                    async with self.client.session(server_name) as session:
                        if kind == "prompts":
                            result = await asyncio.wait_for(
                                session.list_prompts(), timeout=timeout_s
                            )
                            items = getattr(result, "prompts", None) or []
                            return [(server_name, prompt.name) for prompt in items]
                        result = await asyncio.wait_for(
                            session.list_resources(), timeout=timeout_s
                        )
                        items = getattr(result, "resources", None) or []
                        return [
                            (server_name, resource.uri) for resource in items
                        ]
                except asyncio.TimeoutError:
                    logger.debug(
                        "Timed out listing %s from MCP server %s after %.0fs",
                        kind,
                        server_name,
                        timeout_s,
                    )
                    return []
                except Exception as e:
                    if self._exception_indicates_method_not_found(e):
                        self._catalog_unsupported.add((server_name, kind))
                        logger.debug(
                            "MCP server %s has no %s support",
                            server_name,
                            kind,
                        )
                    else:
                        logger.warning(
                            "Failed to list %s from %s: %s",
                            kind,
                            server_name,
                            e,
                        )
                    return []

        results = await asyncio.gather(
            *(_one(name) for name in server_names), return_exceptions=False
        )
        catalog: List[tuple] = []
        for batch in results:
            catalog.extend(batch)
        return catalog

    async def read_resource(self, uri: str) -> str:
        """Read a resource by URI."""
        resources = await self.get_resources()
        for blob in resources:
            if hasattr(blob, "metadata") and blob.metadata.get("uri") == uri:
                if hasattr(blob, "as_string"):
                    return blob.as_string()
                return str(blob)

        for server_name in self.client.connections.keys():
            try:
                async with self.client.session(server_name) as session:
                    result = await session.read_resource(uri)
                    if result.contents:
                        return "\n".join(
                            item.text if hasattr(item, "text") else str(item)
                            for item in result.contents
                        )
            except Exception:
                continue

        raise ValueError(f"Resource {uri} not found")

    async def cleanup(self):
        """Clean up the MCP client and close all sessions."""
        task = self._catalog_warm_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._catalog_warm_task = None
        self._cached_tools = None
        self._cached_prompts = None
        self._cached_resources = None
        self._catalog_unsupported.clear()


__all__ = [
    "LangChainToolchain",
    "clear_mcp_tool_cache",
    "load_mcp_langchain_tools_async",
    "mcp_config_to_connections",
]
