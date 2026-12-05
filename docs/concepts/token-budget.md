# Token budget and summarization

This page explains how Sparky keeps long chats inside the model's context window: the two settings that control it, how the window size is found, and when history is summarized.

Two environment variables control how much of the model's context window is used. Conversation history itself is stored in LangGraph checkpoints (see [How Sparky remembers](memory.md)).

## `SPARKY_TOKEN_BUDGET_PERCENT`

Sets `ProviderConfig.token_budget_percent` (default `0.8`, clamped to 0.1 to 1.0; an invalid value is ignored with a warning). `AgentOrchestrator.get_effective_token_budget()` returns `context_window * token_budget_percent`.

In the current code nothing else uses this value to cut history: the old loading of messages "within the token budget" is gone. Only the summarization threshold below affects how much history is kept.

## `SPARKY_SUMMARY_TOKEN_THRESHOLD`

Fraction of the model's context window at which LangChain's `SummarizationMiddleware` compacts the checkpointed conversation. It is clamped to 0.5 to 0.95. The code default is `0.90`; `docker-compose.yml` and `.env.example` set `0.85`, so Docker deployments use 0.85 unless overridden. The middleware keeps the newest 10 percent of the context window and replaces older messages with a summary.

The summary model is `SPARKY_SUMMARY_MODEL` if set; otherwise a Gemini `pro` model summarizes with the matching `flash` model and any other model summarizes itself.

A turn that compacts history also triggers a background knowledge-graph compile (see [How Sparky remembers](memory.md#triggers)).

## Context window

`get_model_context_window()` resolves the window in this order:

1. `ProviderConfig.context_window`
2. `SPARKY_MODEL_CONTEXT_WINDOW` (positive integer)
3. the LangChain model profile (`max_input_tokens`)
4. for Google models, a small built-in table, then 1,048,576 tokens
5. 128,000 tokens, with a warning

Models without a profile (for example gateway aliases such as `openai:auto`) are built with the resolved window so the fraction-based summarization still works.

## Docker Compose

```yaml
- SPARKY_SUMMARY_TOKEN_THRESHOLD=${SPARKY_SUMMARY_TOKEN_THRESHOLD:-0.85}
- SPARKY_TOKEN_BUDGET_PERCENT=${SPARKY_TOKEN_BUDGET_PERCENT:-0.8}
```

Override them in the root `.env` file.

## Removed

`SPARKY_SUMMARY_EVERY`, the turn-based summarization parameters and summary nodes stored in the knowledge graph no longer exist.
