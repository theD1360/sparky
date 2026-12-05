"""Shared initialization logic for Sparky components.

This module provides common initialization routines used by both the chat server
and the agent to ensure consistent toolchain setup.
"""

import asyncio
import os
import traceback
from logging import getLogger
from typing import Any, Dict, List, Optional, Tuple

from badmcp.config import MCPConfig
from sparky.langchain_toolchain import LangChainToolchain
from sparky.mcp_toolkit import log_mcp_startup_diagnostics

logger = getLogger(__name__)


async def create_langchain_toolchain(
    tools: List[str] = None,
    log_prefix: str = "startup",
    extra_servers: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[LangChainToolchain], Optional[str]]:
    """Create a LangChain toolchain with all configured MCP servers.

    Args:
        tools: List of server names to include. If None, all servers will be included.
        log_prefix: Prefix for log messages (e.g., "startup", "agent")
        extra_servers: Optional user-provided remote MCP server definitions
            (dict name → config dict). Merged on top of system mcp.json;
            system names always win on collision.

    Returns:
        Tuple of (toolchain, error_message)
        - toolchain: LangChainToolchain instance or None on failure
        - error_message: Error message if initialization failed, None on success
    """
    try:
        # Approval gates must be buildable before anything runs: refuse to start
        # (no toolchain, so no agent) rather than run file tools ungated.
        from sparky.agent_runtime import ApprovalGateError, verify_approval_gates

        try:
            verify_approval_gates()
        except ApprovalGateError as exc:
            error_msg = f"Approval gate startup check failed: {exc}"
            logger.error(f"[{log_prefix}] {error_msg}")
            return None, error_msg
        logger.info(f"[{log_prefix}] Creating LangChain toolchain...")
        mcp_config = MCPConfig()
        all_servers = mcp_config.get_all_servers()

        # Filter servers if tools list is provided
        if tools is not None:
            servers = {
                name: config for name, config in all_servers.items() if name in tools
            }
        else:
            servers = all_servers

        # Merge user extras (remote only); never override system servers
        user_server_names: set = set()
        if extra_servers:
            from badmcp.config import MCPServerConfig

            for name, cfg in extra_servers.items():
                if not name or not isinstance(cfg, dict):
                    continue
                if name in servers:
                    logger.info(
                        f"[{log_prefix}] Ignoring user MCP '{name}' "
                        "(collides with system server)"
                    )
                    continue
                if cfg.get("command") or cfg.get("args"):
                    logger.warning(
                        f"[{log_prefix}] Rejecting user MCP '{name}': stdio not allowed"
                    )
                    continue
                if not cfg.get("url"):
                    logger.warning(
                        f"[{log_prefix}] Rejecting user MCP '{name}': url required"
                    )
                    continue
                user_server_names.add(name)
                servers[name] = MCPServerConfig(
                    name=name,
                    command=None,
                    args=None,
                    type=cfg.get("type"),
                    transport=cfg.get("transport"),
                    url=cfg.get("url"),
                    env=cfg.get("env"),
                    headers=cfg.get("headers"),
                    bearerToken=cfg.get("bearerToken"),
                    description=cfg.get("description"),
                    disabled=bool(cfg.get("disabled", False)),
                )

        # Re-check every url-based server right before connecting: covers entries stored
        # before the guard existed and DNS changes after registration.
        from services.url_guard import avalidate_outbound_url, safe_url_label

        to_check = [(n, c) for n, c in servers.items() if c.url and not c.command]
        results = await asyncio.gather(
            *(avalidate_outbound_url(c.url) for _, c in to_check), return_exceptions=True
        )
        for (name, cfg), res in zip(to_check, results):
            if isinstance(res, ValueError):
                logger.warning(
                    f"[{log_prefix}] Skipping MCP server '{name}' "
                    f"({safe_url_label(cfg.url)}): {res}"
                )
                del servers[name]
                user_server_names.discard(name)
            elif isinstance(res, BaseException):
                raise res

        if not servers:
            error_msg = "No MCP servers configured"
            logger.error(f"[{log_prefix}] {error_msg}")
            return None, error_msg

        logger.info(
            f"[{log_prefix}] Creating toolchain with {len(servers)} server(s): "
            f"{', '.join(servers.keys())}"
        )

        toolchain = LangChainToolchain.from_mcp_config(
            servers, user_servers=user_server_names
        )
        await log_mcp_startup_diagnostics()
        logger.info(f"[{log_prefix}] LangChain toolchain created successfully")

        return toolchain, None

    except Exception as e:
        error_msg = f"Error creating LangChain toolchain: {type(e).__name__}: {e}"
        logger.error(f"[{log_prefix}] {error_msg}")
        logger.error(f"[{log_prefix}] Traceback: {traceback.format_exc()}")
        return None, error_msg
