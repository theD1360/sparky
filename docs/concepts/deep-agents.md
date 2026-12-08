# Deep Agents: what is stock and what is custom

This page separates what Sparky gets from the Deep Agents library as it ships from what Sparky adds or changes.

Read it before you upgrade the library or change the agent's behavior.

[Deep Agents](https://github.com/langchain-ai/deepagents) is a LangChain library that builds an agent graph with planning, a file system, shell access and sub-agents. Sparky calls its `create_deep_agent` function in `agent/src/sparky/providers/langchain_provider.py`.

## Version

`agent/pyproject.toml` pins `deepagents (>=0.7.44,<0.8.0)`, together with `langgraph (>=1.2.24,<2.0.0)`, `langchain (>=1.5.2,<2.0.0)`, `langchain-mcp-adapters (>=0.3.2,<0.4.0)`, `langchain-google-genai (>=4.4.3,<5.0.0)` and `langchain-openai (>=1.0.0,<2.0.0)`. `poetry.lock` is ignored by git, so two installs can resolve different patch versions inside those ranges. Read the version a given image holds with:

```bash
docker compose exec server pip show deepagents
```

## Stock: what Deep Agents provides unchanged

| Capability | Where you see it |
|------------|------------------|
| Planning checklist (`write_todos`) | Tool calls in the chat. |
| File tools: `ls`, `read_file`, `write_file`, `edit_file`, `delete`, `glob`, `grep` | Act on the workspace with the default backend. |
| `execute` (shell) through the local shell backend | Shell commands, each gated by approval. |
| The `task` tool and the `general-purpose` sub-agent | Delegating a job to a helper agent. |
| Eviction of large tool results to `/large_tool_results/` | Long outputs are stored as virtual files and read back on demand. |
| History summarization (`SummarizationMiddleware`) | Long chats are compacted. See [Token budget](token-budget.md). |
| Human-in-the-loop interrupts (`interrupt_on`) and filesystem permission rules | The mechanism behind [approvals](safety.md). |
| LangGraph checkpointing (PostgreSQL saver) | Each chat's state lives in `checkpoints*` tables. |
| Tool-call and model-call limit middleware | The call limits end a run with a message instead of raising. |

## Custom: what Sparky adds or changes

| Addition | Code | Purpose |
|----------|------|---------|
| Backend composition | `sparky/agent_runtime.py` (`build_backend`) | The workspace backend sits in a composite that keeps Deep Agents' scratch areas in checkpointed state, so they never appear as files. A catch-all route lets permission rules apply to the shell backend. |
| Permission rules | `build_permissions` | Denies reading `.env*` and `mcp.json`, and writing `.env*`, `.git`, migrations and database files. |
| Sensitive-path gate | `SENSITIVE_WRITE_PATHS` | Asks before writes and deletes to the code and files that guard safety. |
| Approval gates | `build_approval_gates`, `build_all_interrupt_on` | One approval flow for shell commands, git changes and sensitive file edits. It reuses Deep Agents' own path predicate and replaces the decisions and the text of the request. |
| Git gating | `git_gated_tool_names` | Every git MCP tool needs approval unless it is read-only. |
| `researcher` sub-agent | `langchain_provider.py` | A read-only helper for web search and fetch, with a throw-away file backend. See [Research mode](../user-guide/research.md). |
| `general-purpose` sub-agent | `langchain_provider.py` (`general_purpose_spec`, `_resolve_subagents`) | Sparky's own spec of the stock helper: the main agent's file, shell and MCP tools, plus the five read-only document and knowledge tools. See [Sub-agents and your documents](#sub-agents-and-your-documents). |
| Turn context | `TurnContextMiddleware`, `context_assembler.py` | Adds the context block (directives, self-model, persona, past chats, knowledge) to every model call without saving it. |
| Memory and schedule tools | `knowledge_graph/recall.py`, `services/schedule_tools.py` | `search_knowledge`, `get_knowledge_node`, `remember`, `forget_memory`, the document tools and the scheduling tools. Main agent only, except the five read-only tools in `SUBAGENT_READ_TOOL_NAMES` that `general-purpose` also gets. |
| MCP toolchain | `sparky/langchain_toolchain.py`, `mcp_toolkit.py` | Per-user tool loading, name prefixes, allowlist, the outbound URL guard, and a tool that remembers which server each tool came from. |
| Turn runner | `servers/chat/turns.py` | Runs turns detached from the socket: stop, replay on reconnect, timeouts, approval records and turn notes. |
| Turn notes | `sparky/turn_notes.py` | A marked note in the checkpoint when a turn is cancelled or fails, so the agent knows what happened. |
| Background compiler | `knowledge_graph/compiler.py` | Turns a checkpoint into the knowledge graph in the worker. |
| Limits per unattended run | `build_call_limits` | Lower model-call limit for scheduled runs. |

### One root for file and git tools

`/` is the workspace for both. The git server works on real paths, so `sparky.workspace_paths` translates the model's arguments: for `repo_path`, an empty value, `.`, `/`, a relative path, a virtual path (`/agent`) and the real path (`/app/agent`) all resolve inside the workspace. `git_add` `files` are handled the same way. Paths that escape the workspace, and entries that start with `-` or `:`, are refused and recorded as a failed tool call. File tools given a real `/app/...` path get it rewritten to `/...`.

A middleware applies this to tool calls before the approval gates and the file permission rules run, so the gate, the deny rules and the approval card all see the path that is really used. Sub-agents get the same middleware.

## Sub-agents and your documents

The main agent delegates with the `task` tool. Sparky registers two sub-agents:

| Sub-agent | Tools |
|-----------|-------|
| `researcher` | Web search and fetch only, with no memory, file or shell tools. |
| `general-purpose` | The main agent's file, shell and MCP tools, plus five read-only tools: `search_documents`, `list_documents`, `get_document`, `search_knowledge` and `get_knowledge_node`. |

The `general-purpose` sub-agent has no tool that writes or changes state in your memory or documents: no `save_document`, `save_plan`, `update_plan_text`, `note_plan_step`, `delete_document`, `draft_skill`, `remember`, `forget_memory`, `note_finding`, `reflect`, self-model or scheduling tool. The description the main agent reads when it picks a sub-agent says so, and its prompt asks it to keep `[file §n]` citations exactly as the tools print them, because the main agent sees only the sub-agent's final message and the citation chips in the web UI depend on that format.

The read tools are the same objects the main agent uses, so the same rules apply:

- **Same user.** They read the asking user from the `CURRENT_USER_ID` context variable, which the sub-agent run inherits (also when sub-agents run in parallel, and when two chats run at once). Without a user they return their usual "no user" text. Nothing of another user is reachable.
- **Same chat.** A thread id such as `<chat>:task:<n>` counts as its chat: this chat's attachments are visible, other chats' unkept attachments are not, and Sparky's unreviewed drafts show only when `search_documents` is called with `include_generated`.
- **Same turn kind.** Delegate chats, research turns and scheduled runs behave as for the main agent (read access is allowed; the writing tools stay withheld everywhere).
- **Taint.** The sub-agent's own calls are not in the chat's checkpoint. The `task` call is, and `task` is not a conversation-safe tool, so a turn that used a sub-agent is not local: no self-model change, no conversation note and no clean-chat credit follow from it, whatever the sub-agent read.

Honest limit: `general-purpose` can also fetch web pages and call MCP tools, so a prompt-injected page could ask it to repeat what it read from your documents in a request. The `researcher`, which only reads the web, has none of these tools for that reason.

## Upgrade risks

- **A private module.** `build_approval_gates` imports `deepagents.middleware._fs_interrupt`, which is not public API. Tests pin its behavior. If the library renames it, the server and worker refuse to start with an `ApprovalGateError` instead of running tools without a gate. This is intended. Do not upgrade `deepagents` without running `agent/tests/sparky/test_approval_gates_git_files.py`.
- **Default behavior changes.** Several Deep Agents defaults carry safety weight: that `delete` asks under wildcard rules, how the permission predicate resolves symlinks, and the sub-agent tool inheritance. Re-read [Safety](safety.md) after an upgrade.
- **Floating patch versions.** Because the lock file is ignored, pin the version yourself in a deployment you care about.

## Where the documentation of the library ends

This page says what Sparky uses. For the library itself, read its own documentation. Behavior described here as "stock" is taken from the library's public interface and Sparky's tests; it was not re-verified against a specific installed version.
