# Research mode

This page explains `/research`: what it does, how to start it, what the answer looks like, and the privacy consequence of research.

## What it does

Research mode makes Sparky plan a research job, send the web searching and reading to a helper called the `researcher`, and answer with a report that cites its sources.

The steps, in order:

1. Sparky lists the sub-questions it must answer.
2. For each one it starts the `researcher` with a single focused task. The `researcher` can only search the web and fetch pages. It cannot read your files, run commands or use your memory.
3. Sparky collects the findings. Every finding carries the URL it came from. A finding without a URL is labelled unverified.
4. Where sources disagree, the report says so.

The report always has three sections: **Summary**, **Findings** and **Open questions**.

!!! note "Needs web tools"
    The `researcher` exists only if the agent has a tool whose name contains `fetch`, `search` or `duckduckgo`. The example tool configuration provides them. Create it once with `cp agent/mcp.example.json agent/mcp.json`. Without them there is no `researcher`, and the agent has no tool to search the web.

## How to start it

Either way works:

- Start your message with `/research` and a question:

    ```text
    /research How do HNSW indexes work in pgvector?
    ```

- Or turn on the **Research** button in the message box and type the question without the slash command. While the button is on, every message you send that does not start with `/` becomes a research request. Turn it off to chat normally.

`/research` with no question after it is treated as an ordinary message.

## Limits

A research turn can run much longer than a chat turn. The time limit is 3 hours (`SPARKY_RESEARCH_TIMEOUT_SECONDS`, `10800`), against 30 minutes for chat turns (`SPARKY_TURN_TIMEOUT_SECONDS`, `1800`). Set either to `0` to remove its limit. Call limits also apply: the main agent may make at most 200 tool calls and 150 model calls per run, and each `researcher` run at most 60 tool calls and 40 model calls (`SPARKY_MAX_TOOL_CALLS`, `SPARKY_MAX_MODEL_CALLS`, `SPARKY_SUBAGENT_MAX_TOOL_CALLS`, `SPARKY_SUBAGENT_MAX_MODEL_CALLS`). When a limit is hit, the run ends with a message that says which one.

You can press **Stop** at any time.

## What research adds to Sparky's memory

A research turn always queues a background compile, so the cited findings can become **shared knowledge**: items in the Knowledge part of the [Brain](brain.md) with source URLs. Every user of the server can then see those items and Sparky can use them in any user's chat.

!!! warning "Research questions are not private"
    Text from your question can end up in a shared item. Do not put anything you want to keep private into a `/research` question. For private work, use a normal chat. The privacy rules are described on [How Sparky remembers](../concepts/memory.md#privacy-model).

The background compile for a research turn reads the question and the final report only, and it creates no private conversation-derived notes.

## See also

- [Worked example 4: Research with citations](../examples/index.md#4-research-with-citations)
- [Message middleware and slash commands](../concepts/message-middleware.md)
