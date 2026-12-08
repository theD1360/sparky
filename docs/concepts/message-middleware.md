# Message middleware and slash commands

This page explains the chain that rewrites your message before the model sees it, the three built-in middlewares (attachments, `@` resources, `/` commands), the prompts Sparky ships, and how to write your own middleware.

## How it works

The orchestrator passes every user message through a chain of message middlewares. Each one receives a `MessageContext`, may change the text the model will get, and calls the next one. The chain ends, and the possibly changed text goes to the model. The text you typed is what is saved in the chat history. Only the model sees the rewritten text.

The chat server registers three middlewares, in this order (`agent/src/servers/chat/chat_server.py`):

1. `FileAttachmentMiddleware`
2. `ResourceFetchingMiddleware`
3. `CommandPromptMiddleware`

`/research` is not middleware. The orchestrator recognizes it before the chain runs, so it is never mistaken for a prompt command. See [Research mode](../user-guide/research.md).

## FileAttachmentMiddleware

When a message has an attached file, it looks up the file, and appends a section to the text:

```text
---
[File Attachment: report.txt (12.5 KB)]
<file content>
```

Text and code files (up to 10 MB) have their content included. Other files get their name, size, type and location on the server, and for images a note that Sparky cannot view them. A message that already contains `[File Attachment:` is not changed again.

## ResourceFetchingMiddleware

It finds `@<resource>` in the message, for example `@knowledge://workflows`. The pattern is `@` followed by letters, digits, `:`, `/`, `-`, `.` or `_`, and not followed by `(`, so a decorator such as `@cache()` is ignored. If the name matches a resource that one of your MCP servers offers, by full URI or by its path after `://`, Sparky reads the resource and appends its content:

```text
---
[Resource: knowledge://workflows]
<content>
```

A read error is appended as `[Error fetching resource ...]`. An `@word` that matches nothing stays as ordinary text and causes no error.

## CommandPromptMiddleware

A message of the form `/<command> <input>` is looked up first among your enabled [skills](../user-guide/skills.md) and then among the prompts of your MCP servers.

**Skills first.** If the command is the name of a skill that is on for you (lowercase letters, digits and hyphens), the skill is *pinned* for the turn: Sparky adds its `SKILL.md` to the conversation before the model call and your text after the command is sent as the message (with no text, the message is "Use the 'name' skill."). The turn's tool list shows **Used skill: name**. A skill wins over a prompt of the same name, and `/deep_dive` finds the skill `deep-dive`: the built-in skills `deep-dive` and `solve-problem` take plain text and are no longer prompts of the `knowledge` server. If a skill lookup fails, the message goes on as an ordinary command.

If no skill matches, the command is looked up among the prompts of your MCP servers. The command name is letters, digits, `-` and `_`. Dashes are the spelling Sparky shows and lists (`/report-issue`); the underscore spelling (`/report_issue`, the server's real prompt name) still works as a hidden alias, and Sparky calls the server with the real name. If a prompt with that name exists, Sparky renders the prompt and sends the result to the model in place of your message.

- **Arguments.** If the input contains `=`, each `key=value` token becomes a named argument. Otherwise the whole input is passed as a single argument named `input`.
- **Unknown command.** The model receives a note that the command does not exist, with similar names or the list of available commands, followed by your text.
- **Error.** If rendering fails, the model receives a note with the error and your text.

!!! note "Use `key=value` for the bundled prompts"
    The bundled prompts name their arguments (`concept_name`, `question`, ...), not `input`. Type `/report-issue prompt=The export button does nothing`. A plain word after the command is sent as `input`, which these prompts do not accept, so the command falls back to the error note. This is how the code behaves; it has not been run against a live server for this page.

### Built-in commands

Some commands are not MCP prompts. `CommandPromptMiddleware` handles them itself (`agent/src/sparky/plan_commands.py`) after skills and before it looks at the prompts, and they take plain text. `/make_plan` and `/execute_plan` (underscores) still work as hidden aliases, so saved scheduled tasks keep running, and no skill can take over either spelling. The order is: a skill of that name (`_` read as `-`), then a built-in plan command, then an MCP prompt (either spelling).


| Command | Input | What happens |
|---------|-------|--------------|
| `/make-plan` | the problem | The message the model sees tells it to research, then call `save_plan` once. The plan is saved as a draft. |
| `/execute-plan` | a plan name or id | Finds your approved plan by name or id (the id of any version names the plan, and its latest version runs), makes this chat its active chat, and tells the model to start with `write_todos` carrying the plan's steps. A draft, an unknown name or a delegate chat gets a one-sentence reply instead. In a scheduled (unattended) run the message also says nobody can answer, a finished plan starts over, and a plan another chat is running is not taken over. |

Your own message stays in the chat history; only what the model receives is rewritten. `/research` is also built in, but it is decided earlier, by the orchestrator. See [Plans](../user-guide/plans.md).

### Prompts bundled with Sparky

These come from the `knowledge` MCP server (`agent/src/tools/knowledge/server.py`):

| Command | Arguments | What it asks the agent to do |
|---------|-----------|------------------------------|
| `ask` | `question` | Answer a question after searching the knowledge graph, and cite what it used. |
| `execute-workflow` | `workflow_name`, `context` (optional) | Run a stored workflow. |
| `report-issue` | `prompt` | Write up an issue clearly and hand it to you. |
| `request-feature` | `prompt` | Write up a feature request and hand it to you. |

Any MCP server you add can offer more prompts. They appear in the `/` list after the tools reload.

## Write your own middleware

A middleware is a class with a `middleware_type` and an async `__call__`. There are three types: `MESSAGE` (before the model), `TOOL` (around a tool call) and `RESPONSE` (after the model). The chat server only registers message middleware.

```python
from sparky.middleware import BaseMiddleware, MessageContext, MiddlewareType


class ShoutMiddleware(BaseMiddleware):
    middleware_type = MiddlewareType.MESSAGE

    async def __call__(self, context: MessageContext, next_call):
        context.modified_message = (context.modified_message or context.message).upper()
        return await next_call(context)
```

`MessageContext` has `message` (the original text), `modified_message` (what the model will receive), `skip_model` and `response` (set `skip_model=True` and a `response` to answer without calling the model), and `bot_instance` (the orchestrator, for access to the toolchain). Register it by adding an instance to the `middlewares` list of `AgentOrchestrator`, in `chat_server.py`. Order matters: each middleware sees the output of the one before it.

The classes live in `agent/src/sparky/middleware/` (`base.py`, `dispatchers.py`, `registry.py`, `message_middlewares.py`). Tests are in `agent/tests/middleware/`.
