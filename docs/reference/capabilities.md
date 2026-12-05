# Agent capabilities and tools

This page lists the tools the agent can use, where each comes from, and which of them need approval or are withheld from sub-agents and unattended runs.

Sparky's agent is a [Deep Agents](../concepts/deep-agents.md) agent. Its tools come from four sources. You can ask Sparky "Which tools do you have right now?" to see the live list.

## Deep Agents built-ins

| Tool | What it does | Approval |
|------|--------------|----------|
| `ls`, `read_file`, `glob`, `grep` | Read the workspace (`SPARKY_WORKSPACE`, default `/app`). | Never. `.env*` and `mcp.json` cannot be read. |
| `write_file`, `edit_file` | Write the workspace. | Only for sensitive paths. |
| `delete` | Delete a file. | Sensitive paths, see [Safety](../concepts/safety.md). |
| `execute` | Run a shell command in the workspace. Only with `SPARKY_AGENT_BACKEND=shell`. | Every call, unless `SPARKY_APPROVE_SHELL=false`. |
| `write_todos` | A planning checklist. | No. |
| `task` | Hand a job to a sub-agent: `researcher` (web search and fetch only) or `general-purpose`. | No, but the sub-agent's own gated actions still ask. |

See [Safety](../concepts/safety.md) for the backend modes, permission rules, approvals and call limits.

## MCP servers

Configured in `agent/mcp.json` (template: `agent/mcp.example.json`) and per user in Settings. See [MCP servers and tool loading](../operations/mcp-servers.md).

| Server | Tools | Approval |
|--------|-------|----------|
| `git` | Official git MCP: status, diff, log, show, branch, remote, add, commit, reset, checkout, create branch, merge and more. | Read-only tools never ask. **Every other git tool asks.** |
| `fetch` | Official fetch MCP: read a URL as markdown. | No. |
| `time` | Official time MCP: current time and time zone conversion. | No. |
| `duckduckgo` | DuckDuckGo web search. | No. |
| `knowledge` | Workflows (`save_workflow`, `list_workflows`, `get_workflow`, `delete_workflow`), the slash-command prompts and the `knowledge://` resources. | No. |

Only the `knowledge` server is always present, even without `mcp.json`.

## In-process tools

These run inside the server, not as MCP servers. They are given to the main agent only. Sub-agents never get them, and unattended runs get a restricted set.

| Tool | Purpose |
|------|---------|
| `search_knowledge`, `get_knowledge_node` | Search and read memory. See [The knowledge graph](../concepts/knowledge-graph.md#tools). |
| `remember`, `forget_memory` | Save and delete what Sparky knows about you. See [Teaching and forgetting](../user-guide/teaching-and-forgetting.md). |
| `list_schedules`, `create_schedule`, `update_schedule`, `delete_schedule`, `run_schedule_now` | Manage your scheduled tasks. See [Scheduled tasks](../user-guide/scheduled-tasks.md#ask-in-chat). Chat turns only; scheduled runs and sub-agents do not get them. |

## Where tools are withheld

| Context | What is missing |
|---------|-----------------|
| Sub-agents (`researcher`) | Memory and schedule tools. The `researcher` also has no file or shell tools. |
| Scheduled and unattended runs | The shell (`execute`), the scheduling tools, and the persona. Approvals are rejected. |
| MCP `send_message` turns | Nobody can approve gated actions, so they are rejected. |
