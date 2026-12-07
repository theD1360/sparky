# Sparky

Sparky is a self-hosted AI assistant with a web interface. It keeps every conversation, learns from them in the background, and uses what it learned to answer you better over time.

This site documents how to install, use, run and extend it.

![The Brain map, which shows what Sparky has learned](assets/screenshots/brain-overview.png)

## What Sparky does

- **Chats with tools.** It plans, reads and edits files in its workspace, runs shell commands, searches the web, and shows every step.
- **Asks before it acts.** Shell commands, git changes and edits to sensitive files wait for your approval. See [Approvals](user-guide/approvals.md).
- **Learns in the background.** A worker turns your chats into a knowledge graph. Facts about you stay private. Cited knowledge is shared. See [How Sparky remembers](concepts/memory.md).
- **Shows what it knows.** The [Brain map](user-guide/brain.md) draws the graph live and lets you delete anything. You can also [switch learning off per chat](user-guide/teaching-and-forgetting.md).
- **Answers from your documents.** Upload files or attach them in chat, and Sparky cites the passages it used. See [Documents](user-guide/documents.md).
- **Researches with sources.** [Research mode](user-guide/research.md) returns a report with cited URLs.
- **Runs tasks on a schedule.** See [Scheduled tasks](user-guide/scheduled-tasks.md).
- **Works with any model.** Gemini by default, any other provider through OmniRoute. See [Choosing a model](getting-started/choosing-a-model.md).
- **Speaks MCP both ways.** It uses MCP tool servers and is itself a remote MCP server that [Claude can connect to](user-guide/connect-claude.md).

## Where to start

| If you want to | Go to |
|----------------|-------|
| Run Sparky | [Quick start](getting-started/quick-start.md) |
| Learn the interface | [Chatting with Sparky](user-guide/chat.md) |
| See it in action | [Worked examples](examples/index.md) |
| Understand how it works | [Architecture overview](concepts/architecture.md) |
| Set it up for other people | [Production and hardening](operations/hardening.md) |
| Look up a setting | [Configuration reference](operations/configuration.md) |
| Change the code | [Code map](development/code-map.md) and [Contributing](development/contributing.md) |

New terms are defined once on the [glossary](glossary.md).

## Source and license

The code is at [github.com/theD1360/sparky](https://github.com/theD1360/sparky) under the [PolyForm Noncommercial License 1.0.0](https://github.com/theD1360/sparky/blob/main/LICENSE). Noncommercial use is allowed, with attribution: keep the license terms and the `Required Notice:` line from `LICENSE` with every copy you share. Commercial use needs a separate license from the copyright holder; see [COMMERCIAL.md](https://github.com/theD1360/sparky/blob/main/COMMERCIAL.md). Versions published before this change remain under the MIT License. Report problems in the [issue tracker](https://github.com/theD1360/sparky/issues).
