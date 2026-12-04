# Conversation history (HistoryManager removed)

`HistoryManager` and `SPARKY_MAX_TURNS` no longer exist. Conversation state is stored in LangGraph checkpoints in PostgreSQL, keyed by chat id, and long conversations are compacted by `SummarizationMiddleware`.
See [two_tier_memory.md](../architecture/two_tier_memory.md).
