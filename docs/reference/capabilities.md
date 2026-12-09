# Agent capabilities and tools

This page lists the tools the agent can use, where each comes from, and which of them need approval or are withheld from sub-agents and unattended runs.

Sparky's agent is a [Deep Agents](../concepts/deep-agents.md) agent. Its tools come from four sources. You can ask Sparky "Which tools do you have right now?" to see the live list.

## Deep Agents built-ins

| Tool | What it does | Approval |
|------|--------------|----------|
| `ls`, `read_file`, `glob`, `grep` | Read the workspace (`SPARKY_WORKSPACE`, default `/app`). | Never. `.env*` and `mcp.json` cannot be read. |
| `write_file`, `edit_file` | Write the workspace. When `edit_file` cannot find `old_string` (or finds it more than once), the error adds a short hint read through the same backend: where a whitespace-insensitive match is, the closest region with its similarity, or the line numbers of each match. The file is never changed by the hint. | Only for sensitive paths. |
| `delete` | Delete a file. | Sensitive paths, see [Safety](../concepts/safety.md). |
| `execute` | Run a shell command in the workspace. Only with `SPARKY_AGENT_BACKEND=shell`. | Every call, unless `SPARKY_APPROVE_SHELL=false`. |
| `write_todos` | A planning checklist. | No. |
| `task` | Hand a job to a sub-agent: `researcher` (web search and fetch only) or `general-purpose` (files, shell, MCP tools, and read-only search of your documents and knowledge). | No, but the sub-agent's own gated actions still ask. |

See [Safety](../concepts/safety.md) for the backend modes, permission rules, approvals and call limits.

## MCP servers

Configured in `agent/mcp.json` (template: `agent/mcp.example.json`) and per user in Settings. See [MCP servers and tool loading](../operations/mcp-servers.md).

| Server | Tools | Approval |
|--------|-------|----------|
| `git` | Official git MCP: status, diff, log, show, branch, remote, add, commit, reset, checkout, create branch, merge and more. | Read-only tools never ask. **Every other git tool asks.** |
| `fetch` | Official fetch MCP: read a URL as markdown. | No. |
| `time` | Official time MCP: current time and time zone conversion. | No. |
| `duckduckgo` | DuckDuckGo web search (the tool is named `web_search`). | No. |
| `knowledge` | Workflows (`save_workflow`, `list_workflows`, `get_workflow`, `delete_workflow`), the slash-command prompts and the `knowledge://` resources. | No. |

Only the `knowledge` server is always present, even without `mcp.json`.

## Tool names

Each MCP tool is exposed to the model under its bare name: `fetch`, `git_status`, `web_search`. A server prefix is added only when the bare name is already taken. Sparky decides names in one place (`agent/src/sparky/tool_names.py`) and records, for every exposed name, which server and original tool it came from. The approval gates and the researcher's tool set use that record, not the string.

**Collisions.** The order of precedence is: the stock Deep Agents tools and Sparky's in-process tools (`remember`, `search_knowledge`, `note_finding`, the schedule tools), then built-in servers, then servers a user added (each in server-name order). The loser is exposed as `<server>_<tool>`, never doubled (`git_status` stays `git_status`). If that name is taken too, the tool is skipped with a warning. A user-added server can never take one of the git read-only names, so a user tool called `git_status` is exposed as `<server>_git_status` and is gated.

`SPARKY_MCP_TOOL_ALLOWLIST` matches the exposed names. The setting that added a server prefix to every name was removed (see the last row of the table); delete it from your `.env`.

| Server | Tool as the server names it | Old exposed name | New exposed name |
|--------|-----------------------------|------------------|------------------|
| `git` | `git_status`, `git_diff`, `git_add`, `git_commit`, ... | `git_git_status`, ... | `git_status`, ... |
| `fetch` | `fetch` | `fetch_fetch` | `fetch` |
| `time` | `get_current_time`, `convert_time`, `get_time_ago` | `time_get_current_time`, ... | unchanged by the server: `get_current_time`, ... |
| `duckduckgo` | `search` | `duckduckgo_search` | `web_search` |
| `knowledge` | `save_workflow`, `list_workflows`, `get_workflow`, `delete_workflow` | `knowledge_save_workflow`, ... | `save_workflow`, ... |
| setting | `SPARKY_MCP_TOOL_NAME_PREFIX` | `true` in Compose and `.env.example` | removed: no replacement |

Old chats keep the old names in their history, and the web UI maps them to readable labels. An approval that was pending under an old name is rejected when the chat resumes, never approved against a different tool. The remote MCP server that Sparky offers to other clients keeps its own tool names.

## In-process tools

These run inside the server, not as MCP servers. They are given to the main agent. Sub-agents get none of the writing ones; the `general-purpose` sub-agent gets the five read-only tools `search_documents`, `list_documents`, `get_document`, `search_knowledge` and `get_knowledge_node` (see [Sub-agents and your documents](../concepts/deep-agents.md#sub-agents-and-your-documents)). Unattended runs get a restricted set.

| Tool | Purpose |
|------|---------|
| `search_knowledge`, `get_knowledge_node` | Search and read memory. See [The knowledge graph](../concepts/knowledge-graph.md#tools). |
| `remember`, `forget_memory` | Save and delete what Sparky knows about you, and (`about="self"`) lessons in your own self-model. See [Teaching and forgetting](../user-guide/teaching-and-forgetting.md). |
| `reflect` | `reflect(kind, text, about=None)` records one view Sparky formed itself, in the first person: `kind` is `opinion`, `interest`, `trait` or `value`, `text` at most 300 characters, `about` optionally the name of a known thing it concerns. At most 3 new views per turn; a view from a thread that earlier used outside content is stored pending. Chat turns of a real user only, and only in a turn that used no tool bringing in outside content (web, MCP, sub-agents, shell): not in research, unattended or scheduled runs, MCP-sourced chats or for sub-agents. See [The `self` namespace](../concepts/knowledge-graph.md#the-self-namespace). |
| `list_self_model` | `list_self_model(kind=None)` lists your own self-model with this user, one line per node: a handle for `forget_memory`, status (active, pending, retired, hidden and why), origin, number of chats and their dates, and what would confirm a pending item. Read-only; text only for active nodes, `[text withheld until confirmed]` for the rest. Offered where `reflect` is. See [The `self` namespace](../concepts/knowledge-graph.md#the-self-namespace). |
| *(prompt, no tool)* | Each model call of a live chat turn carries a few "Your status this turn" lines: turn kind, learning on or off, whether the chat and the turn have read outside content, and the self-model allowances left. Read-only; see [The `self` namespace](../concepts/knowledge-graph.md#the-self-namespace). |
| `note_finding` | Keeps a root cause or diagnosis found with tools as a private, unverified note for later chats. Not in unattended runs or for sub-agents. See [Findings](../concepts/knowledge-graph.md#findings-notes-from-tools). |
| `note_team_knowledge`, `update_team_knowledge`, `delete_team_knowledge` | Add, change or delete a note that every member of one of your teams can read. Only when you explicitly ask Sparky to save something for the team; needs `team.knowledge.write` in that team; refused in a delegate chat, in runs that may not write memory (MCP clients, unattended runs, sub-agents) and in chats that carried MCP content. Not offered in unattended runs or to sub-agents. See [Team knowledge](../concepts/memory.md#privacy-model). |
| `search_documents`, `list_documents`, `get_document` | Read your documents: `search_documents` finds passages (cited as `[file §n]`), `list_documents(collection, kind, query, limit)` lists names with ids and status, `get_document(document)` shows one document's details and passage outline (a plan's steps too). Read-only, on your own documents. Every turn also carries a catalog of document names. See [Documents](../user-guide/documents.md#what-sparky-sees-of-your-library). |
| `search_chats`, `read_chat` | Read your other chats: `search_chats(query, chat, k)` finds passages (cited as `[chat title §turn · date]`), `read_chat(chat, around, limit)` shows a window of turns of one chat. Read-only, on your own chats only, never the current chat, as quoted past conversation. Refused in delegate chats; not given to sub-agents. See [Past chats](../concepts/knowledge-graph.md#past-chats-search_chats-and-read_chat). |
| `save_document`, `save_plan`, `update_plan_text` | Write a document or a draft plan, or a new draft version of a plan. See [Documents](../user-guide/documents.md) and [Plans](../user-guide/plans.md). |
| `note_plan_step` | `note_plan_step(step, note, status="")` records a note (at most 500 characters) on a step of the plan this chat is running, in the plan's run log, and optionally sets the step to `completed`, `skipped` or `in_progress`. Main agent only; refused in delegate chats; also available in a scheduled plan run. See [Plans](../user-guide/plans.md#the-run-log). |
| `delete_document` | `delete_document(document, reason, kind, collection)` deletes ONE of your documents (a plan with all its versions) after you approve it on a card. Never offered to unattended runs or sub-agents; refused in MCP-sourced, research and delegate chats. |
| `list_schedules`, `create_schedule`, `update_schedule`, `delete_schedule`, `run_schedule_now` | Manage your scheduled tasks. See [Scheduled tasks](../user-guide/scheduled-tasks.md#ask-in-chat). Chat turns only; scheduled runs and sub-agents do not get them. |

## Where tools are withheld

| Context | What is missing |
|---------|-----------------|
| Sub-agents | Every tool that writes or changes state: `remember`, `forget_memory`, `note_finding`, `note_team_knowledge`, `update_team_knowledge`, `delete_team_knowledge`, `reflect`, `save_document`, `save_plan`, `update_plan_text`, `note_plan_step`, `delete_document`, `draft_skill`, the self-model tools and the scheduling tools. `general-purpose` keeps the five read-only document and knowledge tools; the `researcher` has none of the memory tools and no file or shell tools. |
| Scheduled and unattended runs | The shell (`execute`), the scheduling tools, `delete_document` and the persona. Approvals are rejected. |
| MCP `send_message` turns | Nobody can approve gated actions, so they are rejected. |
