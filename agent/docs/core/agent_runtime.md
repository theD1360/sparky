# Agent runtime: backend, permissions and call limits

`src/sparky/agent_runtime.py` configures three standard Deep Agents / LangChain
facilities. `LangChainProvider.initialize_model` passes the result to
`create_deep_agent`.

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
| `**/.git`, `**/.git/**` | write |
| `**/migrations/**`, `**/alembic.ini`, `*.sql`, `*.db`, `*.sqlite`, `*.sqlite3` | write |

Everything else in the source tree stays writable. In `state` mode there are no
rules (nothing real to protect).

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
isolation of `execute` would need a sandbox backend or human-in-the-loop approval
(`interrupt_on`).

## Sub-agents

* `researcher` (reads untrusted web pages): web search/fetch tools only. Its
  filesystem middleware is replaced by one bound to a throw-away in-state backend
  that only exposes `read_file` (to page evicted tool results). No `execute`, no
  writes, no workspace.
* `general-purpose`: same tools as the main agent without the memory tools, so it
  can use the backend (including `execute`) like the main agent.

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
