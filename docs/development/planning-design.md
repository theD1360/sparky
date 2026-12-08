# Planning: design

Status: phases 1 to 4 built. Where the build differs from the proposal, or is not done:

- `PUT /api/plans/{id}` takes the structured fields and the whole step list (`{id?, text}`), not edited markdown. The editor and `update_plan_text(plan, title?, goal?, steps?, approach?, risks?, success_criteria?, note?)` use the same fields; the markdown is always rendered from them. Plans keep these fields in their state so an edit does not have to parse markdown (plans saved earlier are parsed once).
- A version of a plan is a document with `plan_id`, `previous_version_id` and `superseded_by` in its provenance, and no migration. A proposed edit of an approved plan is a draft version hidden by `proposed_for` until approved.
- Step ids are `s1`, `s2`, ... and never reused. A reworded step keeps its earlier wordings (`aliases`), so a chat that started before the edit still reports progress for it.
- A run in progress goes on with the new version's state, but its chat is not told about steps added by an edit. The user sends `/execute-plan <name>` again in that chat to hand over the remaining steps. Not built: telling the chat on its own.
- A scheduled task runs a plan with the prompt `/execute-plan <plan id>`, not with a `plan_id` field. A finished plan starts over in an unattended run so a recurring task works; an attended `/execute-plan` still refuses a finished plan.
- Not built: `POST /api/plans/{id}/run`, `/execute-plan` asking whether to move a plan that runs in another chat (an attended run takes it over and notes the move), and importing the old `plans/` files.

This page proposes how Sparky should make, keep and carry out plans. It replaces the `/make-plan` and `/execute-plan` prompts with plans that live in the user's document store and drive the progress list in the chat.

## Today

Sparky has two unrelated ideas of a plan.

| | `/make-plan`, `/execute-plan` | `write_todos` |
|---|---|---|
| What it is | Two prompt templates on the `knowledge` MCP server ([`tools/knowledge/server.py`](https://github.com/theD1360/sparky/blob/main/agent/src/tools/knowledge/server.py)). The slash command expands into instructions for the model. | The planning tool the main agent gets from `TodoListMiddleware` (`planning_middleware()` in `sparky/providers/langchain_provider.py`). |
| Where the plan lives | A markdown file the model writes with its file tools into `plans/` in the workspace. `SPARKY_WORKSPACE` defaults to `/app`, the repository itself. | The agent's graph state for that chat. The web UI shows the latest call as **Progress** in the chat rail (`deriveProgress` in `web_ui/src/utils/chatRail.js`). |
| Who can see it | Every user of the server, and anyone with the workspace. | That chat only. |
| Lifetime | Until someone deletes the file. | Until the chat is deleted. |
| Structure | Whatever the model writes. | `[{content, status}]`, status `pending`, `in_progress` or `completed`. |

Problems:

1. **Plans are not private.** They are files in a shared folder of the server, next to the code.
2. **The app does not know they exist.** No list, no status, no page. `/execute-plan` needs the file name from memory.
3. **The two plans never meet.** Running a saved plan does not fill the progress list, and ticking steps off does not reach the file. `/execute-plan` asks the model to "update the plan file with execution results" in free text.
4. **Plans cannot be found later.** They are not documents, so `search_documents` does not see them and Sparky cannot cite them.
5. **Nothing is checked.** No required structure, no approval before running, and progress depends on the model remembering to write it down.

## Goals

- A plan is the user's: private, listed, searchable and citable like any document.
- One plan, not two: running a saved plan *is* the progress list, and progress is saved without the model having to remember.
- The user approves a plan before Sparky carries it out.
- A plan can be picked up again in another chat, and later on a schedule.

Not goals for now: plans shared between users, plans with dependencies between steps, or estimating time.

## Model

A plan is a [document](../user-guide/documents.md) with `kind: plan`. It has two parts that change at different speeds.

- **The text.** A markdown document: title, goal, approach, risks, success criteria and a numbered list of steps. It is split into passages and embedded like any document, so it can be searched and cited as `[plan-name.md §n]`. It changes only when the plan is edited, and every edit makes a new version.
- **The state.** Status of the plan and of each step, which chats worked on it, and when. Stored in the plan's provenance (or a small `plan_steps` table, see [Storage](#storage)), not in the text. It changes many times during a run and is never re-embedded.

The split matters because documents are content-addressed: the same bytes are one document, and new bytes are a new document with new passages and embeddings. Ticking a box by rewriting the markdown would create a new document per tick.

### Plan status

| Status | Meaning | Searched and cited by Sparky |
|---|---|---|
| `draft` | Written, not yet approved. | No, like an unreviewed generated document. |
| `approved` | The user accepted it. Ready to run. | Yes. |
| `in_progress` | A chat is carrying it out. | Yes. |
| `done` | Every step is `completed` or `skipped`. | Yes. |
| `abandoned` | The user stopped it. | Yes, labelled abandoned. |

Approving a plan sets `reviewed = true`, reusing the existing rule that Sparky-written documents are not sources until reviewed.

### Steps

Each step has a stable id, its text (from the markdown list), and a status: `pending`, `in_progress`, `completed` or `skipped`. A step can carry a short note (what happened, a link to the chat message). Step ids survive edits that only reword a step; adding or removing steps makes a new version.

## How it works

### Making a plan

`/make-plan <problem>` becomes a built-in slash command handled in `message_middlewares.py`, not an MCP prompt.

1. Sparky researches as today (knowledge, documents, files), then calls a new tool `save_plan(title, goal, steps, notes)`. The tool builds the markdown from structured fields, so every plan has the same shape and the steps are parsed exactly.
2. The plan is stored as a `draft` in the **Plans** collection, created on first use, like **Artifacts**.
3. The chat shows a **plan card**: title, goal, the steps, and **Approve**, **Edit** and **Discard**.

Sparky can also call `save_plan` without the slash command when the user asks for a plan.

### Approving and editing

- **Approve** sets the status to `approved` and makes it a source.
- **Edit** opens the plan in the document viewer in an edit mode: change the text, reorder, add or remove steps. Saving makes a new version (new document text, steps matched by id where the text is unchanged or reworded).
- **Discard** deletes the draft.

A draft that is never approved is deleted with its chat, like other unreviewed generated documents.

### Running a plan

A plan runs in a chat. Start it from the plan card (**Run**), from the viewer (**Run in a new chat**), or with `/execute-plan <name>`, which becomes a built-in command that finds the plan by name with the same matching as citations.

1. The chat's agent state gets `active_plan_id`.
2. The plan's steps are loaded into the `write_todos` list, so the **Progress** section shows them.
3. A small middleware watches `write_todos` calls in a chat with an active plan and writes step status changes back to the plan state. The model keeps using `write_todos` as it does today; it does not need a second tool to report progress.
4. If the model adds todos that are not plan steps, they stay chat-only. If it marks a plan step `completed`, the plan step is completed. A plan step the model drops from its list is left as it was.
5. When every step is `completed` or `skipped`, the plan is `done` and the card says so.

A plan has at most one active chat at a time. Starting it in a second chat asks whether to move it.

### Picking it up later

The plan viewer shows status, steps with their status and notes, the chats that worked on it, and the versions. **Continue** starts a chat with the remaining steps. Later, a scheduled task can run a plan (see [Phases](#phases)).

## Interfaces

### Agent tools

| Tool | Purpose |
|---|---|
| `save_plan(title, goal, steps[], approach?, risks?, success_criteria?, collection?)` | Make a draft plan. Returns its name and id for the card. |
| `update_plan_text(plan, changes)` | Propose an edit. Saved as a new draft version the user approves, so Sparky cannot change an approved plan on its own. |
| `search_documents` | Unchanged. Finds approved plans like other documents. |

`write_todos` is unchanged. The sync is a middleware, not a tool.

### HTTP API

| Endpoint | Purpose |
|---|---|
| `GET /api/plans` | The user's plans with status and step counts. |
| `GET /api/plans/{id}` | Text, steps with status and notes, chats, versions. |
| `POST /api/plans/{id}/approve`, `/abandon` | Status changes by the user. |
| `PUT /api/plans/{id}` | Edit: new version from the edited markdown. |
| `POST /api/plans/{id}/run` | Start it in a chat (new or given). |

Plans also appear in `GET /api/documents` with `kind: "plan"`, so the Documents page can filter them.

### Web UI

- **Plan card** in the chat for `save_plan` results and runs.
- **Progress** in the chat rail shows the plan title and links to it when the list comes from a plan.
- **Documents page**: a Plans filter and a status label on plan rows.
- **Viewer**: a Plan tab with steps and status, alongside Original and Passages.

## Storage

Two options for the state:

1. **In provenance**: `plan_status`, `steps: [{id, text, status, note, updated_at}]`, `chats: [...]` on the document node. No migration. Every status change rewrites a JSON blob on one row.
2. **A `plan_steps` table** keyed by plan and step id, with the plan status on the document node. One migration. Step updates are row updates, history is easy to keep.

Recommendation: start with provenance (phase 1 has few writes per run) and move to a table if history or concurrency need it.

Versions: each edit is a new document node with `previous_version_id`; the plan's identity is the first version's id. Search returns only the latest version of a plan.

## Migration

- Remove the `make_plan` and `execute_plan` prompts from the `knowledge` server and the `knowledge://plans` resource, and replace them with the built-in commands.
- Existing files in `plans/`: list them on first use of `/make-plan` and offer to import each as a draft plan for the user who runs the command. Nothing is deleted from the workspace automatically.
- Docs: [Chatting with Sparky](../user-guide/chat.md) and [Message middleware](../concepts/message-middleware.md) list the commands; [Documents](../user-guide/documents.md) gains a Plans section.

## Phases

1. **Plans as documents.** `save_plan`, `kind: plan`, draft and approve, plan card, Plans filter, built-in `/make-plan`. No run sync yet.
2. **Running.** `/execute-plan`, `active_plan_id`, loading steps into `write_todos`, the sync middleware, status in the viewer and the rail.
3. **Editing and versions.** Edit mode in the viewer, `update_plan_text`, version history.
4. **Scheduling.** Run an approved plan from a scheduled task, unattended rules apply.

## Open questions

| Question | Recommendation |
|---|---|
| Must a plan be approved before it runs? | Yes. Running a draft asks the user to approve it first. Unattended runs (phase 4) only take approved plans. |
| May Sparky add steps during a run? | Not to the plan. Extra todos stay in the chat's list; Sparky can propose a plan edit with `update_plan_text`. |
| Import or drop existing `plans/` files? | Offer to import, never delete. |
| Should a plan's progress count as something Sparky learns? | No. Like other documents, plans are read through search, not compiled into the Brain. |
| Does a delegate (someone typing from the owner's account) get plans? | Same rule as `save_document`: no writes to the owner's store. |
