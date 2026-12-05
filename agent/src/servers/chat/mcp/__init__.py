"""Remote MCP server for Sparky: OAuth 2.1 authorization server + audited tools.

See ``agent/docs/core/mcp_server.md``.
"""

from .app import McpRuntime, build_fastmcp, install_mcp
from .tooling import ToolError, mcp_tool, principal

__all__ = [
    "McpRuntime",
    "ToolError",
    "build_fastmcp",
    "install_mcp",
    "mcp_tool",
    "principal",
]
