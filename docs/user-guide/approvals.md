# Approvals: shell, git and sensitive files

This page explains when Sparky stops to ask your permission, what the approval card shows, and what happens when you approve, deny or ignore it.

![An approval card for a shell command](../assets/screenshots/approval-shell.png)

## When Sparky asks

Sparky pauses and shows an approval card before it does any of these:

| Action | Card label | Notes |
|--------|-----------|-------|
| Run a shell command (`execute`) | Shell command | Shown with the full command. The setting `SPARKY_APPROVE_SHELL=false` turns this off. |
| Change a git repository: commit, add, reset, checkout, create a branch, merge, or any other git tool that is not read-only | Git action | Reading tools (`git_status`, `git_diff*`, `git_log`, `git_show`, `git_branch`, `git_remote`) never ask. |
| Delete one of your documents (`delete_document`) | Delete document | The card shows the document, its kind and collection, and the reason. See [Documents](documents.md#deleting-needs-your-approval). |
| Write, edit or delete a sensitive file | File change | See the list below. Deleting any file that is not blocked outright also asks. |

Sensitive files include: the code that enforces approvals and permissions; the agent's prompts (`prompts/**`); `docker-compose*.yml`, `Dockerfile*` and `.github/**`; MCP configuration (`mcp*.json`); dependency files and lockfiles (`pyproject.toml`, `package.json`, `package-lock.json`, `poetry.lock`, `requirements*.txt` and similar); migrations; the approval card itself; `Makefile` and `.pre-commit-config.yaml`; the CLI. The full list is in [Safety](../concepts/safety.md#approval-gates-human-in-the-loop).

Some files Sparky cannot touch at all, with or without approval: `.env*` files and `mcp.json` (it cannot read or write them), `.git`, migration files, `*.sql` and database files. The built-in file tools refuse. Shell commands are not covered by these file rules, which is why every shell command asks.

## The approval card

![An approval card for editing a sensitive file, showing the old and new text](../assets/screenshots/approval-file-edit.png)

The card is titled for the kind of action, for example "Sparky wants to run a command". It shows:

- **Tool**: the tool name.
- **Target**: the file path or the git arguments.
- For a shell command, the full command, never shortened. Hidden characters appear as escapes.
- For a file edit, the old and new text. For a new file, its content. Each part is cut after 4000 characters with a marker.
- A line "Description written by the agent, not checked": text the agent wrote about the action. Treat it as a claim, not as proof.

Choose **Approve** to let the action run or **Deny** to refuse it. Read the action itself, not only the description.

An approved shell command is not confined. It runs as the server's user and can read and change anything that user can, including `.env` and the code that guards approvals. Approve only commands you have read in full.

## What happens next

| You | Result |
|-----|--------|
| Approve | The action runs. The same turn continues and ends with Sparky's answer. |
| Deny | The agent gets "rejected" as the tool result and carries on, usually by explaining or trying another way. |
| Do nothing | After 10 minutes (`SPARKY_APPROVAL_TTL_SECONDS`, `600`) the request expires and is rejected. The card reads "Expired". |
| Send a new message | The waiting request is cancelled ("Cancelled by your next message") and the new message is handled. |
| Close the tab or reload | The request is kept. It shows again when you open the chat, and survives a server restart. |

If you have the chat open in two tabs, the first decision wins and the card closes in both. Only the chat's owner can decide.

If a resumed turn fails after an approved command ran, Sparky keeps what the command did in the history and says that the turn failed or was cancelled after the command ran.

## When nobody can approve

Some turns have no one to ask: [scheduled tasks](scheduled-tasks.md), messages sent through the [remote MCP server](connect-claude.md), the terminal chat, and agent tasks. In those runs every approval is rejected automatically with the message "No approver available". The agent sees the rejection and continues. Scheduled runs are not given the shell at all.

## For administrators

- Every request and decision is logged on the logger `sparky.approvals` with the user, chat, run, decision, who decided, the first 200 characters and a SHA-256 prefix of the command.
- To remove the shell approval, set `SPARKY_APPROVE_SHELL=false`. That runs commands without asking. Do not do this on a shared server.
- To stop the agent running commands at all, set `SPARKY_AGENT_BACKEND=filesystem`.

See [Worked example 5](../examples/index.md#5-approve-and-reject-a-shell-command).
