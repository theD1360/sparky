# Skills

This page explains skills: what they are, where they come from, how to add your own and how Sparky uses them. For the settings and the API see [Configuration reference](../operations/configuration.md) and [HTTP API](../reference/http-api.md).

A skill is a folder of instructions that teaches Sparky one kind of task, such as filling in a PDF form or running a research routine you like. Skills use the open [Agent Skills](https://agentskills.io) format, so a skill written for Claude Code, claude.ai or another agent works as it is. Sparky reads a skill when a task matches it, or when you ask for it by name.

!!! warning "A skill is text from someone else"
    Sparky follows a skill the way it follows a message you wrote. Read a skill before you switch it on. A skill cannot add tools or open anything Sparky cannot already reach, and Sparky cannot change a skill, but a careless skill can still make Sparky do the wrong thing with the tools it has.

## What a skill contains

```text
pdf-forms/
├── SKILL.md        # required: a short header, then the instructions
├── reference.md    # optional: read only when SKILL.md points to it
└── notes/tips.md   # optional
```

`SKILL.md` starts with a header between two `---` lines and continues with the instructions in markdown:

```markdown
---
name: pdf-forms
description: Fill in and flatten PDF forms. Use when the user asks to complete a PDF form or extract its fields.
---

# Filling PDF forms
1. ...
```

| Field | Rule |
|-------|------|
| `name` | 1 to 64 characters: lowercase letters, digits and single hyphens. It must match the folder name. You type it after a slash to use the skill. |
| `description` | 1 to 1,024 characters. Say what the skill does **and when to use it**: Sparky reads only this line to decide whether the skill applies. |

Other fields of the format (`license`, `compatibility`, `metadata`) are accepted. `allowed-tools` and `metadata.include_tools` are ignored with a warning: a skill cannot give itself tools.

## Where skills come from

| Source | What it is | Who manages it |
|--------|------------|----------------|
| **Built-in** | Skills that ship with Sparky, such as `deep-dive` and `solve-problem`. | Sparky's maintainers |
| **Server** | Skills the administrator added on the admin page, or put in the folder set by `SPARKY_SKILLS_DIR`. | The administrator |
| **Yours** | Skills you added. They are stored with your account and nobody else sees them. | You |

The administrator can also turn a built-in or server skill **off for everyone**. It then disappears from your list and Sparky does not use it. What stays on is still yours to switch off for yourself.

When two sources have a skill with the same name, the later source wins for you: yours over server, server over built-in. Your skill replaces the other one only for you. The list says so on both rows. An administrator can turn this off with `SPARKY_SKILLS_USER_OVERRIDE=false`.

## Team skills

A team manager (permission **team.skills.manage**) can add skills in **Settings, Teams**, on the team's **Skills** tab. A new team skill is switched off; the manager switches it on for the whole team. Members see team skills in **Settings, Skills** under **Team**, read-only, with the team's name.

Order of precedence: your own skill, then a team skill, then a server skill, then a built-in one. If two of your teams have a skill with the same name, the team that comes first alphabetically wins, and the other one shows a note saying so. Slash commands follow the same order.

## Manage skills in Settings

Open **Settings**, then **Skills**. The list has the groups **Built-in**, **Server** (when the administrator added some) and **Yours**. Each row shows the name, the description and where the skill came from, with a switch on the right.

- The **switch** turns a skill on or off **for you**. Turning off a built-in or server skill does not affect other users.
- Choose a row to read its `SKILL.md` and see its files. Your own skills also have **Allow in scheduled tasks**, **Edit** and **Delete** there, **Check for update** when you imported them from a URL, and **Open the chat** when Sparky drafted them.
- A note under a skill says when it is switched on but Sparky does not see it: another skill of the same name replaces it, or too many skills are on and it did not fit the list Sparky reads (about 8,000 characters of descriptions, `SPARKY_SKILLS_PROMPT_CHARS`).

You can have at most 50 skills switched on at once (`SPARKY_SKILLS_MAX`).

Changes apply from your **next message**, in every chat you have open.

## Add a skill

Choose **Add skill** (or the button under **Yours** when it is empty). There are four ways: upload, a URL, write one, or ask Sparky.

**Upload.** Choose a `.zip` or `.skill` file that holds one skill folder (this is what claude.ai exports), or a single `SKILL.md`. Sparky reads it and shows the review screen. Nothing is saved yet.

**From URL.** Paste the address of a GitHub repository or folder (`https://github.com/owner/repo`, or a `…/tree/<branch>/<folder>` link) or a direct link to a `.zip` or `.skill` file. Sparky fetches it once and shows the review screen. Only public `https` addresses work, the same rule that protects [MCP server URLs](../operations/mcp-servers.md#the-outbound-url-guard): a private or internal address, and any redirect to one, is refused. A download over 10 MB is cut off.

- For GitHub, Sparky resolves the branch (or the default branch) to a **commit**, lists the commit's files and downloads only the files of the one skill folder, from exactly that commit. The repository itself is never downloaded whole, so a large repository works; a folder link (`…/tree/<branch>/<folder>`) is the quickest. Anything over the skill limits (100 files, 1 MB a file, 5 MB in all), a symbolic link or a Git submodule in the skill is refused before any file is fetched. A repository with many skills lists up to 50 folders to choose from. GitHub's unauthenticated rate limit applies; when it is reached Sparky says so and you try again later. The review screen shows the commit, and Save fetches that same commit again, so what you read is what you save. If the file changed in between, Save fails and you review again.
- If the repository holds one skill folder anywhere in it, that one is used. If it holds several, Sparky lists them and asks which one. A link to a folder (`…/tree/main/skills/pdf-forms`) picks it directly.
- A skill from a URL is **never updated by itself**. Its row says where it came from (`Imported from <url> (<commit>)`). **Check for update** fetches the URL again: if the version is the same it says so; if not, you see the new text on the review screen and can **Replace, switched off**. The updated skill is off until you switch it on again.

**Write.** Fill in the **Name**, the **Description** and the **Instructions** (markdown), then choose **Review**.

The **review screen** shows what Sparky found: the name and description, the whole `SKILL.md`, the list of files with their sizes and any warnings (files that were left out, header fields that are ignored, a built-in skill the new one would replace). Choose **Save, switched off** to keep it, or **Back** to change it. A name you already use cannot be saved.

A new skill is **always saved switched off**. Read it on the list, then turn the switch on.

**Ask Sparky.** Say "make a skill from what we just did" (the word *skill* has to be in your message). Sparky writes the skill with its `draft_skill` tool and tells you where to find it. The draft is saved **switched off**, with the note **Drafted by Sparky in <chat name>** and an **Open the chat** button. Sparky cannot switch a draft on, change a skill you already have, or draft one in a scheduled task or a delegate chat, and at most 20 drafts can wait for review. Read it, edit it if you like, then turn it on.

### What is refused

| Limit | Value |
|-------|-------|
| Files per skill | 100 |
| Size per skill | 5 MB, counted after unpacking |
| Size per file | 1 MB (`SKILL.md`: 256 KB) |
| Upload | 10 MB |
| File types | Text files and images (`png`, `jpg`, `gif`, `webp`). Other files are left out with a warning. |

An archive with a symbolic link, a file path that leaves the skill folder (`../x`, an absolute path, a backslash), an encrypted member or more than one skill is refused. Executable bits are not kept. Archives are read in memory and never unpacked to disk.

### Edit and delete

**Edit** opens the whole `SKILL.md`, header included. The name cannot change: save a new skill instead. Each save is a new version of the skill. Its other files stay as they are. **Delete** removes the skill and its files after you confirm.

## Use a skill

- **Automatically.** Sparky sees the name and description of every skill that is on. When your request matches one, it reads that skill's `SKILL.md` (and other files only if the instructions point to them) and follows it.
- **By name.** Type `/` in the composer: the menu lists your skills, marked **skill**, with their descriptions, before the commands from the tool servers. `/pdf-forms fill in the attached form` makes Sparky follow that skill for the message. A skill wins over a command of the same name, and `/deep_dive` finds the skill `deep-dive`.
- **In the chat.** A skill Sparky reads, or one you name, shows in the turn's list of tools as **Used skill: pdf-forms**.

Sub-agents do not get your skills, except the general-purpose one.

### Scheduled tasks

A [scheduled task](scheduled-tasks.md) runs while you are away, so it is stricter. It uses the built-in and server skills that are on (for everyone, and for you), plus **your own skills that you marked "Allow in scheduled tasks"**. Open one of your skills in Settings and turn the switch on. A skill you did not mark is not read in a scheduled run, even if it is switched on for your chats. Skills Sparky drafted and skills you imported start with the switch off.

## What a skill cannot do

- **It cannot change itself.** The agent's file tools refuse every write under `/skills/`, and the folders the built-in and server skills sit in on disk. Only you change your skills, in Settings.
- **It cannot add tools or MCP servers.**
- **It is not learned.** Skill text is guidance, not a fact: it is never compiled into the [Brain](brain.md).
- **Its scripts do not run by themselves.** A skill may mention a script. Running one needs the `execute` tool, which exists only in shell mode and always asks for your [approval](approvals.md). Skill files are not copied to the workspace.
- **It is yours alone.** Nobody else sees or changes your skills, and a skill of yours is never read in another user's chat.

## For administrators

Open **Admin** (see [Accounts, roles and the admin page](accounts-and-admin.md#skills)) and choose **Skills**. You can:

- **Add a server skill** by upload, URL or by writing one, with the same review screen and the same checks as users get. A server skill is written to `SPARKY_SKILLS_DIR` and is **on for every user as soon as you save it**, so read it first. Users can still switch it off for themselves. A server skill with the name of a built-in skill replaces the built-in one for everyone.
- **Edit** or **delete** a server skill. Built-in skills cannot be edited or deleted.
- **Turn a built-in or server skill off for everyone** with its switch. The setting is stored in the database, so it applies to every process and survives a restart.

## Not built yet

Sharing a skill between two users ("publish to server") and reading skills from a project's `.claude/skills` folder are not built.
