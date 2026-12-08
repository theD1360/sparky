# Safety: approvals, permissions and call limits

This page is the reference for what the agent may do on its own, what needs your approval, what is blocked outright, and what is not covered.

For the user view see [Approvals](../user-guide/approvals.md). For what is stock Deep Agents and what is custom, see [Deep Agents](deep-agents.md).

`agent/src/sparky/agent_runtime.py` configures three standard Deep Agents and LangChain facilities: the backend, the permission rules and the call limits. `LangChainProvider.initialize_model` passes the result to `create_deep_agent`.

## Backend (`SPARKY_AGENT_BACKEND`)

| Value | Built-in tools act on | `execute` |
|-------|----------------------|-----------|
| `shell` (default) | the real workspace (`SPARKY_WORKSPACE`, default `/app`) | yes |
| `filesystem` | the real workspace | no |
| `state` | Deep Agents' virtual in-state file system (no real files) | no |

`shell` uses `LocalShellBackend`, `filesystem` uses `FilesystemBackend`, both with
`virtual_mode=True`: file-tool paths are resolved under the workspace root and
`..` / `~` are rejected. Both sit in a `CompositeBackend` that keeps Deep Agents'
scratch areas (`/large_tool_results/`, `/conversation_history/`, `/blobs/`) in
checkpointed state, so they never appear as files in the workspace.

`execute` settings: `SPARKY_EXECUTE_TIMEOUT` (default 120 s) and
`SPARKY_EXECUTE_MAX_OUTPUT_BYTES` (default 100000). The model can pass a longer
per-call timeout (Deep Agents allows up to 3600 s). Commands start with a minimal
environment (`PATH`, `HOME`, `LANG`, `LC_ALL`, `TERM`, `USER`, `PYTHONPATH`), not the
server's secrets.

## Permissions

`build_permissions()` returns `FilesystemPermission` rules (first match wins;
paths are virtual, `/` is the workspace root):

| Rule | Operations denied |
|------|-------------------|
| `**/.env`, `**/.env.*`, `**/mcp.json` | read and write (`.env.example` stays readable, not writable) |
| `**/.env*` | write |
| `/skills/**`, the built-in and server skill folders | write (skills are read-only to the agent, see [Skills](../user-guide/skills.md#what-a-skill-cannot-do)); this rule comes first and also applies in `state` mode |
| `**/.git`, `**/.git/**` | write |
| `**/migrations/**`, `**/alembic.ini`, `*.sql`, `*.db`, `*.sqlite`, `*.sqlite3` | write |

Everything else in the source tree stays writable. In `state` mode there are no
rules except the one for skills (nothing real to protect).

**What this does not cover.** The rules are enforced by the built-in file tools
only (`ls`, `read_file`, `write_file`, `edit_file`, `delete`, `glob`, `grep`;
symlinks are resolved and checked too). Deep Agents has no permission support for
`execute`: a shell command runs as the server's user and can read or change any
file the process can, including `.env` and `.git`, regardless of these rules.
`virtual_mode` does not confine it either. Deep Agents only accepts rules together
with an `execute`-capable backend when every rule path starts with a
`CompositeBackend` route; `build_backend` therefore adds a catch-all `/` route. That
is what makes the rules enforceable, it does not add protection for `execute`.
Use `SPARKY_AGENT_BACKEND=filesystem` when the agent must not run commands. Real
isolation of `execute` would need a sandbox backend; until then every `execute`
call waits for the user's approval (see "Shell approval" below).

## Approval gates (human in the loop)

Four things pause for the user's approval, all with stock Deep Agents / LangChain
human-in-the-loop (`HumanInTheLoopMiddleware` through `create_deep_agent(interrupt_on=...)`),
decisions `approve` / `reject` only, one frame/card flow (see below):

1. the shell `execute` tool (next section);
2. **git changes**: default deny. Every tool of the git MCP server (names start with `git_`,
   exposed as the server names them, with no doubled prefix; the toolchain also records which
   server each tool came from, so a server renamed in `mcp.json` is still recognized, and any
   other tool with a `git_` word in its name is gated as a fallback) is gated except the read-only
   allow-set `GIT_READ_ONLY_TOOLS`: `git_status`, `git_diff_unstaged`, `git_diff_staged`,
   `git_diff`, `git_log`, `git_show`, `git_branch` (lists only), `git_remote` (lists only).
   So `git_add`, `git_commit`, `git_reset`, `git_checkout`, `git_create_branch`, `git_merge`
   and any tool the server adds later need approval. The gated set is computed from the live
   tool list (`git_gated_tool_names`), never hard-coded. The card shows the tool name and all
   arguments;
3. **sensitive file writes**: `write_file`, `edit_file` and `delete` pause only when the target
   is in `SENSITIVE_WRITE_PATHS` (defined once in `agent_runtime.py`): the approval / permission
   / runtime code (`agent_runtime.py`, `langchain_provider.py`, `agent_orchestrator.py`,
   `servers/chat/turns.py`, `servers/chat/mcp/**`, `services/url_guard.py`,
   `knowledge_graph/self_model.py`), `prompts/**`, `docker-compose*.yml`, `Dockerfile*`,
   `.github/**`, `mcp*.json`, dependency manifests and lockfiles (`pyproject.toml`,
   `package.json`, `package-lock.json`, `yarn.lock`, `poetry.lock`, `uv.lock`,
   `requirements*.txt`), `migrations/**`, the approval UI (`web_ui/src/components/chat/ApprovalCard.js`,
   `approval.js`), `tests/**/test_approval*.py`, `langchain_toolchain.py`, `mcp_toolkit.py`,
   `servers/chat/chat_server.py`, `**/.claude/**`, `**/Makefile`, `**/.pre-commit-config.yaml`
   and `agent/src/cli/**`. Every path in the deny and interrupt rules is matched
   case-insensitively (each ASCII letter folded to `[xX]` by `_ci`, always on): the workspace
   may be a case-insensitive bind mount where `/.ENV` is the real `.env`. It is an `interrupt`-mode `FilesystemPermission`
   rule placed after the deny rules, so Deep Agents' own predicate decides: the path is
   normalized and its symlink target resolved against the workspace (a link to a sensitive
   file is gated; `..` / `~` never reach a file because the workspace backend refuses them),
   and a path a `deny` rule covers stays denied with no prompt (deny is matched first). All
   other writes are unaffected. `delete` is a bulk-scope tool in Deep Agents, so under these
   wildcard rules every delete of a non-denied path asks. The card shows the path, where a
   symlink resolves, and for `edit_file` the old/new strings, for `write_file` the content
   (each field cut at 4000 characters with a "truncated" marker; `args` stays complete).
   `build_approval_gates` keeps Deep Agents' predicate but replaces the decisions and the
   description (it imports `deepagents.middleware._fs_interrupt`, pinned by tests). If that
   mapping lacks a tool of `FILE_GATED_TOOLS` the build raises `ApprovalGateError`; the same
   check runs when the server / worker toolchain is created, which then refuses to start.

4. **deleting a document**: the in-process `delete_document` tool (one of the user's own documents,
   a plan with all its versions) always pauses, in a run the user can answer. The gate is added
   when the tool is in the live tool list (`_document_gates` in `agent_runtime.py`) and its
   `when` predicate (`recall.document_delete_allowed`) is false for a turn nobody can approve
   (unattended, MCP-sourced, research, a delegate typing), where the tool itself refuses
   instead of asking. The card shows the document name, the kind and collection the agent
   names and the reason; after approval the tool checks that kind and collection against the
   real document, resolves the name to exactly one document (a partial or shared name deletes
   nothing) and deletes through `documents.remove_document`. Unattended runs are not offered
   the tool at all, and sub-agents never get it.

`build_all_interrupt_on(mode, unattended, tool_names)` merges all four; the provider passes it
the live tool names. Sub-agents inherit it (no spec sets its own `interrupt_on`).

**No approver** (scheduled / unattended runs, MCP-origin turns, the terminal CLI, agent tasks):
the same auto-reject as `execute`. Nothing waits: the orchestrator (or the MCP turn) rejects
each request with `NO_APPROVER_MESSAGE` and the agent carries on, so a scheduled run cannot
commit or touch the sensitive files. (`execute` itself is not offered to unattended runs at
all; the file tools cannot be removed, so the gates reject there too.)

Honest limit: these gates cover the un-gated tool paths, not the shell. An approved `execute`
command can still do anything git or the file tools can, including editing the safety code.

## Shell approval (human in the loop)

`execute` is gated with stock Deep Agents / LangChain human-in-the-loop:
`build_interrupt_on(mode, unattended)` returns `{"execute": InterruptOnConfig(
allowed_decisions=["approve", "reject"], description=<shows the full command>)}` and
`create_deep_agent(interrupt_on=...)` receives it for interactive shell-mode agents.
Declarative sub-agents (including `general-purpose`) inherit it, so their `execute`
calls pause too. File tools have the path permissions plus the sensitive-path gate above.
Unattended runs (scheduled tasks) never get `execute`: an unattended agent whose backend
resolves to `shell` (the environment default, or `SPARKY_SCHED_BACKEND=shell`) is coerced to
`filesystem` with a logged warning, by the scheduler and again by the provider
(`effective_backend_mode`). They have no shell gate because they have no `execute` (the git and sensitive-file gates still apply and auto-reject).

Flow: the graph returns `__interrupt__` instead of a reply. The provider keeps the
checkpoint (no rollback) and `TurnResponse.interrupt` carries the actions. The
`TurnRunner` stores a pending-approval record (run id, actions with the full command,
`approval_id`, `anchor`, `created_at`, `expires_at`; Redis `sparky:approval:<user>:<chat>`, so it survives a
restart), sets the run status to `awaiting_approval` and sends an `approval_request`
frame to the chat's tabs. The user answers with `approval_decision` (one `approve` or
`reject` per action, decided together); the same run resumes with
`Command(resume={"decisions": [...]})` and ends normally. An `approval_resolved` frame
closes the card in every tab.

* Ownership: the pending record is keyed by `(user, chat)`; a decision must come from that
  user and name the waiting `run_id` **and** `approval_id`, else it is refused with an
  `error` frame. Each pause has its own `approval_id` (a resumed run keeps its `run_id`, so
  a run that runs two commands shows two requests, one after the other).
* Claiming is atomic: load, validation and removal of the record run under a per
  `(user, chat)` asyncio lock and delete with Redis `GETDEL`, so two tabs (or two server
  processes) approving at once resume the turn exactly once. The resumed turn is registered
  on the connection manager before anything else is awaited. If the resume fails before it
  reaches the agent, the request is put back and shown again; a failed request frame leaves
  the request pending (replayed when a tab opens the chat); an error after a pause closes
  the pause with a rejection.
* `get_run` reconciles `awaiting_approval` with the pending record: no record is reported
  `cancelled`, an overdue one `expired`.
* A new user message while a request is pending rejects it ("user sent a new message"):
  every tool call of the paused AI message gets a failed tool result, no model call is
  made, and the new message proceeds. The provider does the same by itself when it finds a
  thread still paused, so a lost record can never leave a dangling tool call.
* Expiry (`SPARKY_APPROVAL_TTL_SECONDS`, default 600): an overdue request is rejected
  lazily (decision, new message, reconnect/replay) and by the 5 minute server sweep.
* Reconnect, reload or switching to the chat replays the pending `approval_request`.
* A resume that fails or is cancelled leaves a valid thread. While nothing approved has run,
  the turn is rolled back to its `anchor` (the thread's message count when the turn started,
  kept in the pending record so it survives a restart). Once an approved command has run, its
  messages are kept and the turn is closed with an AI message saying the run failed or was
  cancelled after the command ran, so history never hides what the command did.
* Closing a pause is serialized per thread, re-reads the checkpoint under the lock and writes
  its tool results with ids derived from the `tool_call_id`, so the expiry sweep and a new
  message cannot both add a result.
* No approver: callers that cannot show a request (agent tasks, scheduled runs, the terminal
  chat in `agent_orchestrator.main`) are auto-rejected inside the orchestrator
  (`interactive_approvals` is False; only the chat server sets it). The agent sees "No
  approver available" as the command's result and carries on, so no thread is left paused.
  The terminal CLI does not prompt on stdin: it rejects (the simpler, safer choice).
* Turns started through the MCP `send_message` tool never ask the web UI.
  Each request is auto-rejected with `NO_APPROVER_MESSAGE` ("No approver available: shell
  commands, git changes and edits to sensitive files need approval in the web UI"), the agent continues its turn with that tool result, and `get_run` /
  `send_message` list it under `approvals`. An MCP client can never approve.
* Audit: one structured log line per request and decision on logger `sparky.approvals`
  (user, chat, run, decision, who decided, command SHA-256 prefix, first 200 characters).

`SPARKY_APPROVE_SHELL=false` removes the gate (commands run immediately, as before).

### Residual risk

The shell gate covers `execute` only; git and sensitive file writes have their own gates (above).
Plainly:

* An approved command is unconfined: it runs as the server's user and can read or change
  anything that user can, including `.env`, `.git` and the safety code itself. Approve only
  what you have read in full (the card shows hidden characters as escapes and lists other
  arguments such as `timeout`).
* `write_file` and `edit_file` of paths outside `SENSITIVE_WRITE_PATHS` are **not**
  approval-gated. They act freely inside the workspace, except where a deny rule above
  applies. The agent's own safety code and the build and deploy definitions are in the
  sensitive set (`agent_runtime.py`, `servers/chat/turns.py`, `servers/chat/mcp/**`,
  `Dockerfile*`, `docker-compose*.yml`, `.github/**`, `pyproject.toml`,
  `web_ui/package.json` and lockfiles), so writing them asks. `delete` is different: a
  Deep Agents bulk-scope tool that asks for any delete not covered by a deny rule, according
  to the comment in `build_approval_gates`. A test pins that a delete of a sensitive path asks
  and a delete of a denied path does not. For other paths, the Deep Agents 0.7.44 source treats `delete` as bulk scope, which asks whenever an interrupt rule has a wildcard anchor, as it does here. Read from the source, not run end to end.
* Other MCP tools (fetch, time, knowledge, user-added servers) are not approval-gated; only
  tools named `git_*` are.
* An approved `execute` command is not limited by any of this (see above).
* Open gap: `git_show <rev>:<path>` can read any tracked file regardless of the file-read
  denies. `git_show` is in the read-only allow-set.

## Sub-agents

* `researcher` (reads untrusted web pages): web search/fetch tools only. Its
  filesystem middleware is replaced by one bound to a throw-away in-state backend
  that only exposes `read_file` (to page evicted tool results). No `execute`, no
  writes, no workspace.
* `general-purpose`: same tools as the main agent without the memory-writing and
  scheduling tools, so it can use the backend (including `execute`) like the main agent.
  Its `execute` calls need approval like the main agent's. It also gets five read-only
  tools (`search_documents`, `list_documents`, `get_document`, `search_knowledge`,
  `get_knowledge_node`) that act for the chat's owner only. Because it can also fetch web
  pages, an injected page could try to make it repeat what it read; nothing it can do
  writes to memory or documents.

## Call limits

Each run ends with a final explanatory message (`exit_behavior="end"`, no
exception) when a limit is hit. `0` disables a limit.

| Variable | Default | Applies to |
|----------|---------|-----------|
| `SPARKY_MAX_TOOL_CALLS` | 200 | main agent, per run |
| `SPARKY_MAX_MODEL_CALLS` | 150 | main agent, per run |
| `SPARKY_SUBAGENT_MAX_TOOL_CALLS` | 60 | each sub-agent run |
| `SPARKY_SUBAGENT_MAX_MODEL_CALLS` | 40 | each sub-agent run |

A `/research` run costs the main agent a handful of `task` calls and model calls;
the search/fetch calls happen inside each `researcher` run.
