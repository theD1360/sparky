# Skills: design

Status: phases 1 to 4 are built. This page is kept as the design and its reasoning; the user guide ([Skills](../user-guide/skills.md)) describes what exists.

Built differently from the text below, or not built:

- A server skill an admin adds is **on for everyone at once** (the admin reads the review screen first). Only a user's own skills, uploads, URL imports and Sparky's drafts start switched off.
- A built-in or server skill an admin turns off is **hidden from users completely**, not shown as a locked row. The setting is in the new `server_settings` table (migration 026).
- Scheduled runs read the owner through a separate context variable (`SKILLS_SCOPE`), because a scheduled run publishes no user to the memory tools by design. The owner's own switches for built-in and server skills still apply to the run.
- `draft_skill` only works when the user's own message mentions a skill, and at most 20 drafts can wait for review.
- "Check for update" is a button the user presses; there is no background check or "update available" badge. Updating switches the skill off again.
- When the prompt budget is exceeded, user skills are left out by least recently changed, not by last use (use is not recorded).
- Not built: skills tagged for sub-agents, publishing a user skill to the server ("publish to server"), reading `.claude/skills` from the workspace, and skills from private GitHub repositories (the GitHub fetch is unauthenticated and subject to GitHub's rate limit).

This page proposes how Sparky should load skills: folders of instructions and supporting files, in the [Agent Skills](https://agentskills.io) format that Claude Code, claude.ai, Codex and other agents use. A user should be able to add a skill they found or wrote, and Sparky should pick it up when a task calls for it.

## Today

Sparky has no skills. The nearest things are:

| | What it is | Limits |
|---|---|---|
| MCP prompts as slash commands | `/deep_dive`, `/solve_problem`, `/make-plan`, … were prompts on the `knowledge` MCP server. `message_middlewares.py` replaces the message with the rendered prompt. | Only an admin can add them (they are code on an MCP server). The user has to know and type the command; Sparky never reaches for one on its own. |
| Workflows | Step lists in the knowledge graph (`knowledge://workflows`, `execute_workflow`). | Tool-call sequences, not instructions. No supporting files. |
| The "How I work" sheet | Generated description of Sparky's own tools and rules (`sparky/self_sheet.py`). | Not user-extendable. |

The agent library already supports skills. Deep Agents 0.7 (installed: 0.7.46) has `SkillsMiddleware`, enabled by passing `skills=[source paths]` to `create_deep_agent`. Sparky does not pass it. The middleware gives us:

- **Progressive disclosure.** Only each skill's `name` and `description` go into the system prompt. The model reads `SKILL.md` with `read_file` when a task matches, and supporting files only when the instructions point to them.
- **Layered sources.** Several folders, loaded in order; a later skill with the same name replaces an earlier one.
- **Pinning.** Passing `pinned_skills=["name"]` appends that skill's `SKILL.md` to the conversation before the next model call, so a skill the user names is always followed.
- **Reloading.** Skills are cached per thread; setting `skills_metadata` to `None` reloads them on the next run.
- **Skill tools.** `metadata.include_tools` in the frontmatter names tools that the model sees only after reading the skill.
- **Any backend.** It reads through the backend protocol, so skills can come from disk, state or a custom store.

So most of the work is where skills come from, how users add them, and the safety rules, not the loading itself.

## Skill format

Unchanged from the spec, so skills written for other agents work as they are.

```text
pdf-forms/
├── SKILL.md        # required: YAML frontmatter + markdown instructions
├── reference.md    # optional, read when SKILL.md points to it
└── scripts/fill.py # optional, run with `execute` where allowed
```

```markdown
---
name: pdf-forms
description: Fill in and flatten PDF forms. Use when the user asks to complete a PDF form or extract its fields.
license: MIT
metadata:
  include_tools: search_documents
---

# Filling PDF forms
...
```

`name` is 1 to 64 lowercase letters, digits and hyphens and matches the folder name. `description` is up to 1,024 characters and is what Sparky uses to decide when a skill applies.

## Sources

Loaded in this order; later sources win on a name clash.

| Source | Backend path | Where it lives | Who manages it |
|---|---|---|---|
| **Built-in** | `/skills/built-in/` | `agent/skills/` in the repository, read-only | Sparky's maintainers |
| **Server** | `/skills/server/` | `SPARKY_SKILLS_DIR` (default `agent/uploads/skills/server/`), read-only to the agent | Admins, on the admin page |
| **Yours** | `/skills/user/` | Per user, in the database (see [Storage](#storage)) | Each user, in Settings |

A user's skill can override a built-in or server skill of the same name for that user only. Admins can turn that off (`SPARKY_SKILLS_USER_OVERRIDE=false`).

Not proposed for now: reading `.claude/skills` from the workspace. The workspace is shared and is the repository by default, so a skill there would apply to every user. It could come later as an admin opt-in.

### Wiring

`build_backend()` in `sparky/agent_runtime.py` already returns a `CompositeBackend` with routes. Add three routes, all read-only to the agent's file tools:

- `/skills/built-in/` → `FilesystemBackend(root_dir=agent/skills, virtual_mode=True)`
- `/skills/server/` → `FilesystemBackend(root_dir=SPARKY_SKILLS_DIR, virtual_mode=True)`
- `/skills/user/` → `UserSkillsBackend(user_id)`, a small read-only backend over the user's skills in Postgres

Then pass `skills=["/skills/built-in/", "/skills/server/", "/skills/user/"]` to `create_deep_agent`. Writes to any `/skills/` path are refused by a `FilesystemPermission` rule, so the agent cannot edit a skill and have it apply on the next run.

The route is per user because agents are already built per user (`langchain_toolchains[user_id]`). A delegate chat uses the owner's skills, read-only, like other owner data.

Skills disabled for a user are left out of `/skills/user/` listings and, for built-in and server skills, filtered by a thin wrapper backend that hides disabled names.

## Adding a skill

Settings gets a **Skills** section, laid out like the redesigned Tools section: built-in, server and your skills, each row with name, description, source and an on/off switch. Expanding a row shows `SKILL.md` and the file list.

Ways to add one:

1. **Upload** a `.zip` or `.skill` file (a zip with one skill folder, as claude.ai exports), or a single `SKILL.md`.
2. **From a URL**: a GitHub repository or folder URL, or a direct `.zip` URL. The server fetches it through the same outbound URL guard as MCP servers (public `https` only).
3. **Write one**: a small editor with the frontmatter fields and the markdown body.
4. **Ask Sparky**: "make a skill from what we just did". Sparky drafts it with a `draft_skill` tool; it appears in Settings as a draft the user reviews and enables. Sparky cannot enable a skill itself.

Every path ends in the same review screen: the parsed name and description, the full `SKILL.md`, the list of files with sizes, and any warnings. The skill is saved disabled until the user turns it on.

Admins add server skills the same way on the admin page, and can turn built-in skills off for everyone.

### Validation

- Frontmatter parses, `name` and `description` are valid, `name` matches the folder.
- At most 100 files and 5 MB per skill; text files only, plus images; no symlinks, no paths outside the folder, no executables marked as such in the zip.
- Name clashes with an existing skill of the same source are refused; clashes with a lower source are shown ("replaces the built-in `pdf-forms` for you").
- At most 50 enabled skills per user (`SPARKY_SKILLS_MAX`), and the list Sparky sees is capped at about 8,000 characters of descriptions; beyond that, the oldest-used skills are left out with a warning in Settings.

## Using skills

- **Automatically.** The skill list is in every main-agent request (not sub-agents, unless later needed). Sparky reads a skill when its description matches the task, as in other agents.
- **By name.** `/pdf-forms fill this in` pins the skill for that turn. The slash-command middleware checks skill names before MCP prompt names, and the composer's slash autocomplete lists enabled skills with their descriptions.
- **Seen in the chat.** A skill read or pinned in a turn shows as a chip in the turn's tool list ("Used skill: pdf-forms"), and in the chat rail.
- **Changes apply next turn.** Enabling, disabling or editing a skill resets `skills_metadata` for the user's open chats, so the next run reloads.

## Safety

A skill is instructions plus files, so it is as powerful as anything the user could paste into a chat, and a third-party skill is untrusted.

- **Disabled until reviewed.** Nothing from an upload, URL or Sparky draft runs before the user reads it and turns it on.
- **Read-only to the agent.** The `/skills/` routes refuse writes, so a skill cannot rewrite itself or another skill.
- **Scripts follow the existing rules.** A skill's scripts run only through `execute`, which exists only in shell backend mode and keeps its approval gate. Skill files are not copied into the workspace.
- **No new tools from a skill.** `include_tools` can only reveal tools Sparky already has; a skill cannot add an MCP server or a tool.
- **Not learned.** Skill text is guidance, not facts. It is not compiled into the Brain, like documents.
- **Attribution.** Each skill records its source (upload file name, URL and commit, or "written by Sparky in <chat>") and who added it.
- **Unattended runs.** Scheduled tasks use only built-in and server skills plus user skills the user has marked "allow in scheduled tasks".

## Storage

User skills live in Postgres, not on disk, so they follow the user, are backed up with the database, and never land in the shared workspace.

- `user_skills`: `id`, `user_id`, `name`, `description`, `enabled`, `source` (`upload`, `url`, `editor`, `sparky`), `source_ref`, `allow_unattended`, `created_at`, `updated_at`, `version`.
- `user_skill_files`: `skill_id`, `path`, `content` (bytes), `size`, `sha256`.

`UserSkillsBackend` implements the read side of the backend protocol (`ls`, `read`, `glob`) over these tables for one user. Server skills stay on disk because admins may want to manage them with git.

## Relation to other work

- **MCP prompts.** `deep_dive`, `solve_problem` and `execute_workflow` become built-in skills, so Sparky can reach for them without the user typing a command. `report_issue` and `request_feature` can stay prompts or become skills; either way `/name` keeps working.
- **Planning.** [Planning](planning-design.md) replaces `/make-plan` and `/execute-plan` with plan documents and built-in commands. A built-in `planning` skill can hold the guidance for writing a good plan, with `save_plan` in its `include_tools`.
- **"How I work".** The self sheet lists enabled skills by name and source.

## Interfaces

### HTTP API

| Endpoint | Purpose |
|---|---|
| `GET /api/skills` | Built-in, server and the user's skills, each with source, enabled, overridden-by, and whether it is in the list Sparky sees. |
| `GET /api/skills/{source}/{name}` | `SKILL.md` and the file list. `GET …/files/{path}` for one file. |
| `POST /api/skills/import` | Multipart upload or `{url}`. Returns a parsed preview and warnings; nothing is saved yet. |
| `POST /api/skills` | Save a reviewed import or an editor skill, disabled. |
| `PUT /api/skills/user/{name}` | Edit a user skill (new version). |
| `PATCH /api/skills/{source}/{name}` | `{enabled, allow_unattended}` for this user. |
| `DELETE /api/skills/user/{name}` | Remove a user skill. |
| `GET|POST|DELETE /api/admin/skills…` | The same for server skills, admins only. |

### Agent tools

| Tool | Purpose |
|---|---|
| `draft_skill(name, description, body, files?)` | Save a disabled user skill draft for review. |
| `read_file` on `/skills/…` | Reading skills, as Deep Agents expects. No new tool. |

## Phases

1. **Built-in and server skills.** Wire `SkillsMiddleware`, the two read-only routes and the write refusal; move `deep_dive` and `solve_problem` to built-in skills; skill chips in the turn's tool list.
2. **Your skills.** Tables, `UserSkillsBackend`, Settings → Skills with upload and the review screen, enable/disable, `/name` pinning and autocomplete.
3. **From a URL and from Sparky.** GitHub and zip URLs through the URL guard; `draft_skill`.
4. **Admin and unattended.** Admin page for server skills, turning built-ins off, `allow_unattended`.

## Open questions

| Question | Recommendation |
|---|---|
| Per-user only, or shared with other users on the server? | Per user, plus server skills from admins. Sharing between users can come later as "publish to server", admin-approved. |
| Read `.claude/skills` from the workspace? | Not by default; later as an admin opt-in. |
| Should a URL skill update itself? | No. Show "update available" and re-run the review. |
| Sub-agents? | Main agent only at first. The researcher sub-agent may get skills tagged for it later. |
| Enabled by default after upload? | No. Every new skill starts disabled until reviewed. |
