# My Capabilities

The agent is a Deep Agents agent. Its tools come from a few standard sources.

## Deep Agents built-ins

| Tool | What it does |
|------|--------------|
| `ls`, `read_file`, `write_file`, `edit_file`, `delete`, `glob`, `grep` | File tools. With the default backend they act on the real workspace (`SPARKY_WORKSPACE`, default `/app`). |
| `execute` | Runs a shell command in the workspace (default backend `shell` only). |
| `write_todos` | Planning checklist. |
| `task` | Delegates to a sub-agent: `researcher` (web search and fetch only, read-only) or `general-purpose`. |

See [agent_runtime.md](agent_runtime.md) for the backend modes, the path
permissions (and what they do not cover) and the call limits.

## MCP servers (`agent/mcp.json`, template `mcp.example.json`)

| Server | Tools |
|--------|-------|
| `git` | Official git MCP: status, diff, log, commit, branch, checkout. |
| `fetch` | Official fetch MCP: read a URL as markdown. |
| `time` | Official time MCP: current time and time-zone conversion. |
| `duckduckgo` | DuckDuckGo web search. |
| `knowledge` | Tasks (`add_task`, `list_tasks`, ...) and workflows (`save_workflow`, ...). |

## In-process memory tools

`search_knowledge`, `get_knowledge_node`, `remember` and `forget_memory` (see
[two_tier_memory.md](../architecture/two_tier_memory.md)). Sub-agents never get
them.
