# Tool names

`sparky/tool_names.py` is the single place that decides the name the model sees for an MCP
tool; the toolchain keeps a `registry` (exposed name -> server, original tool name) used for
gating, audit and labels. `SPARKY_MCP_TOOL_NAME_PREFIX` no longer exists.

Tools get their bare name. Resolution order: stock Deep Agents tools and in-process tools
(`remember`, `search_knowledge`, schedule tools) > built-in servers (server name order) >
user-added servers (server name order). The loser of a collision is exposed as
`<server>_<tool>` (never doubled: `git_status` stays `git_status`); if that is taken too the
tool is skipped with a warning. A user-added server can never take a git read-only name.

Gates decide by (server, original name) identity, not by the exposed string: only the built-in
git server's own `git_status`, ... are read-only; a user tool called `git_status` is exposed as
`<server>_git_status` and is gated.

| Server | Tool as the server names it | Old name | New name |
| --- | --- | --- | --- |
| git | `git_*` (status, diff, add, commit, ...) | `git_git_*` | `git_*` |
| fetch | `fetch` | `fetch_fetch` | `fetch` |
| time | `get_current_time`, `convert_time`, `get_time_ago` | `time_*` | same, no prefix |
| duckduckgo | `search` | `duckduckgo_search` | `web_search` |
| knowledge | `save_workflow`, `list_workflows`, `get_workflow`, `delete_workflow` | `knowledge_*` | same, no prefix |

Old chats keep their old tool names in history; the UI maps them to labels. An approval that
was pending under an old name is rejected on resume, never approved against another tool.
The MCP server Sparky exposes to others keeps its own tool names.
