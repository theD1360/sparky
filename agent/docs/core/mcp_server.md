# Remote MCP server

Moved to the documentation site: [Remote MCP server](https://thed1360.github.io/sparky/reference/mcp-server/) (source: `docs/reference/mcp-server.md`).

Connected apps have a per-app "Sparky learns from this app's chats" switch (`PATCH /api/oauth/apps/{client_id}`, stored per user in `mcp_client_trust`); `SPARKY_TRUSTED_MCP_CLIENTS` is an admin override. See the page above.
