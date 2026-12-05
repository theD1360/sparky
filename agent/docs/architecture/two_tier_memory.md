# Two-tier memory

This is the reference for how Sparky remembers things. Read it before changing
anything under `src/sparky/checkpointing.py`, `src/sparky/context_assembler.py`,
`src/knowledge_graph/` or the `CompileGraph` command.

Where this document and older docs disagree, this one matches the code. It
describes behaviour and configuration, not line numbers; check the code for
exact signatures.

## Overview

Memory has two tiers. The foreground tier is the chat server or a worker task
run. It keeps the conversation of each chat in a LangGraph checkpoint stored in
PostgreSQL and, before every turn, builds a small context block from static core
directives, a per-user persona and relevant shared knowledge. The background
tier is a Redis worker job that reads a checkpoint later, extracts structured
knowledge with an LLM and writes it to the `kg_nodes` and `kg_edges` tables. The
foreground never writes to those tables; the background never answers users.

A chat turn:

```
user message
   |
   v
AgentOrchestrator.send_message
   |-- "/research <question>" ?  -> research mode (prompt from prompts/research_prompt.md)
   |-- ContextAssembler.assemble(user_id, message)        (3 s budget, never raises)
   |      core directives  +  persona (Redis cache -> Postgres)  +  domain knowledge (pgvector)
   |-- provider.send_message(thread_id = chat id, system_context = block)
   |      Deep Agents graph, state restored from / saved to the Postgres checkpoint
   |-- ChatMessage rows written to nodes/edges (UI history only)
   '-- after the answer: maybe enqueue CompileGraphCommand (fire and forget)
```

A compile job:

```
CompileGraphCommand(thread_id, checkpoint_id, mode, user_id)  --Redis stream-->  worker
   |
   v
GraphCompiler.compile
   |-- claim sparky:compiled:<checkpoint_id> (lease)   -> skip if done / in progress
   |-- load checkpoint messages, slice after sparky:compile:cursor:<thread_id>
   |-- LLM extracts a GraphDelta, normalised and capped
   |-- embed new nodes, then ONE transaction: upsert nodes (merge > 0.88), upsert edges
   |-- advance cursor, mark key done
   |-- gap discovery: up to 2 "proposal" nodes (best effort, separate transactions)
   '-- if persona changed: delete sparky:persona:active:<user_id>
```

The design only applies when `SPARKY_DB_URL` is a PostgreSQL URL. With any other
database (for example SQLite) the orchestrator uses an in-process `InMemorySaver`,
the context block contains only the core directives, and no compile job is ever
enqueued.

## Foreground turn, step by step

Code: `src/sparky/agent_orchestrator.py`, `src/sparky/context_assembler.py`,
`src/sparky/providers/langchain_provider.py`, `src/sparky/checkpointing.py`.

1. **Start the chat.** `start_chat` sets the LangGraph thread id to the chat id
   (or `<user_id>:<UTC timestamp>` when there is no chat id). It makes sure the
   user and `Chat` nodes exist, then calls `ensure_checkpointer_ready()`, which
   returns the process-wide `AsyncPostgresSaver` after running its idempotent
   table setup, and builds the Deep Agents graph with that saver. Worker task
   runs use the same orchestrator; the thread id is the task's chat id, and the
   user id is the chat owner's when the task is linked to a chat, otherwise the
   synthetic user `agent`.
2. **Detect research mode.** A message that starts with `/research ` (case
   insensitive, leading whitespace ignored) and has a non-empty question runs in
   research mode. `/research` with no question is treated as a normal message.
   The decision is made before middleware so the command is not mistaken for an
   MCP prompt. The middleware chain sees only the question. In research mode the
   text sent to the model is the template in `prompts/research_prompt.md` with
   `{question}` replaced; the saved `ChatMessage` is the original message.
3. **Seed legacy chats.** On the first turn of a thread that has no checkpoint,
   up to 50 earlier visible user and model text messages from the `ChatMessage`
   rows are placed ahead of the new message. This is done once per thread.
4. **Assemble the context block.** `ContextAssembler.assemble(user_id, message)`
   returns text in this order:
   - Core directives: `prompts/identity_prompt.md` plus a short hard-coded
     safety section. Never derived from learned data.
   - About this user: persona items for the user. Skipped when there is no real
     user (see below). Read from the Redis key `sparky:persona:active:<user_id>`
     and, on a miss, from Postgres through `KGStore.active_persona`, then
     cached.
   - Possibly relevant knowledge: the message is embedded and `KGStore.domain_context`
     returns the top 5 domain nodes with cosine similarity at or above
     `SPARKY_CONTEXT_MIN_SIMILARITY` (default 0.5), each with up to 3 neighbours
     shown. Nodes of type `proposal` or with `provenance.generated` are marked
     `(unverified hypothesis)`. At most 2 source URLs are shown per node.

   The two optional sections run in parallel under one timeout
   (`SPARKY_CONTEXT_TIMEOUT_SECONDS`, default 3.0). A section that fails or
   times out is omitted with a warning. The whole block is capped at 11000
   characters (`SPARKY_CONTEXT_MAX_BLOCK_CHARS`). The core directives with the
   runtime lines and the self-model stay whole; the rest is shared out in whole
   entries (one over-long entry is clipped with an ellipsis): the persona gets at
   most 2500 characters while retrieved material is squeezed (facts the user
   stated first, then items relevant to the message when an embedding exists,
   then by evidence); each retrieved section that exists is guaranteed a floor
   (relevant knowledge 700, conversation notes 400, at least one episode capped
   at 800); budget a section does not use goes to the retrieved sections first
   (knowledge, conversation notes, episodes), then to the persona. Measured for
   the dev user before: cap 8000, directives+runtime about 4.0K, self 0.8K,
   persona 2.5-3.2K, so retrieved knowledge, notes and episodes were all cut to
   zero (uncapped 13.2K). If Postgres is not configured only the core directives
   are returned.
   Users with the ids `agent` or `default` are synthetic: no persona is read for
   them and none is learned.
5. **Run the graph.** The provider passes only the new `HumanMessage`;
   LangGraph restores the rest from the checkpoint of the thread. The context
   block is held in a `ContextVar` and prepended to the system message by
   `TurnContextMiddleware` on every model call of the turn. It is never written
   to the graph state, so it is not checkpointed, summarised or replayed.
   Other middleware: tool retry (2 retries) and, when the threshold is set,
   `SummarizationMiddleware` (trigger at a fraction of the context window,
   keeping the newest 10 percent). Deep Agents adds file-system tools and a
   `task` tool that delegates to sub-agents.
6. **Research sub-agent.** The graph registers a `researcher` sub-agent. If the
   agent has tools whose names contain `fetch`, `search`, `duckduckgo` or
   `http_get`, the sub-agent gets only those; if none match it inherits every
   tool. The research prompt tells the main agent to delegate searching and
   reading to `researcher` with the `task` tool, cite a source URL for every
   finding and finish with `Summary`, `Findings` and `Open questions` sections.
   The code wires this up; whether a given model follows the prompt and
   delegates is not enforced anywhere.
7. **Store UI history.** Event handlers write `ChatMessage` rows (user message,
   model message, and background-written tool use, tool result and thought rows)
   into `nodes`/`edges`. These rows only feed the UI history and the one-time
   legacy seed; the model reads the checkpoint, not these rows.
8. **Maybe enqueue a compile.** After the answer is returned, a background
   asyncio task decides whether to enqueue a `CompileGraphCommand` (see "Compile
   triggers"). It is not awaited on the response path.

If the model call fails, the orchestrator logs the error and asks the model once
for a text-only answer; if that also fails the user gets an error string.

## What is stored where

| Store | Name | Written by | Read by | Contents |
|-------|------|------------|---------|----------|
| Postgres, LangGraph | `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations` | `AsyncPostgresSaver` during turns | the agent graph, the compiler | Conversation state per `thread_id` (chat id), including summaries. Created by `AsyncPostgresSaver.setup()`, not by Alembic. |
| Postgres, operational | `nodes`, `edges` | services and repository | UI, task queue, workflow tools | Chats, `ChatMessage`s, users, tasks, files, workflows. The legacy memory node types are gone (see migration 010). |
| Postgres, knowledge | `kg_nodes` | compiler only | context assembler, `knowledge` MCP server | `namespace` (`domain` or `persona`), `node_type`, `label`, `summary`, `embedding vector(N)`, `provenance` JSONB, `user_id` (NULL for domain), timestamps. |
| Postgres, knowledge | `kg_edges` | compiler only | context assembler, `knowledge` MCP server | `source_id`, `target_id`, `namespace`, `relation`, `weight` (default 1.0), `evidence_count` (default 1), `last_reinforced_at`, `provenance`. Unique on `(source_id, target_id, relation)`. |
| Redis | `sparky:persona:active:<user_id>` | context assembler | context assembler | JSON list of the user's active persona items. TTL `SPARKY_PERSONA_CACHE_TTL_SECONDS` (3600). Deleted by the compiler when persona changed. |
| Redis | `sparky:compile:turns:<thread_id>` | orchestrator (`INCR`) | orchestrator | Turns since the last compile was enqueued. No TTL. Deleted after a successful enqueue. Falls back to an in-process counter when Redis is unreachable. |
| Redis | `sparky:compiled:<checkpoint_id>` | compiler | compiler | Idempotency key: `processing:<ISO time>` (lease, TTL `SPARKY_COMPILE_LEASE_SECONDS`, 600) or `done:<ISO time>` (TTL `SPARKY_COMPILED_TTL_SECONDS`, 604800 = 7 days). |
| Redis | `sparky:compile:cursor:<thread_id>` | compiler | compiler | Id of the last message already compiled for the thread (chat mode only). TTL `SPARKY_COMPILE_CURSOR_TTL_SECONDS` (2592000 = 30 days). |
| Redis | `REDIS_QUEUE_NAME` (default `sparky:commands`) | producers | worker | Command bus Redis Stream carrying `RunAgentTaskCommand` and `CompileGraphCommand`. |
| Redis | `<REDIS_QUEUE_NAME>:response:<id>` | bus | bus | Responses for `wait=True` dispatches. TTL `REDIS_COMMAND_BUS_RESPONSE_TTL_SECONDS` (3600). |
| Redis | pub/sub `REDIS_EVENTS_CHANNEL` (default `sparky:events`) | worker | chat server | Task events fanned out to WebSocket clients. Not storage. |

The `kg_*` tables exist only on PostgreSQL (pgvector). `kg_nodes.embedding` has the
dimension that `SPARKY_EMBEDDING_DIM` had when migration 009 ran. Migration 009
creates an HNSW cosine index on it unless the dimension is above 2000.

Node and edge vocabulary (`knowledge_graph/schema.py`):

| Namespace | Node types | Relations |
|-----------|-----------|-----------|
| `domain` (shared) | `concept`, `fact`, `proposal` (generated by gap discovery only) | `RELATES_TO`, `SUPPORTS`, `CONTRADICTS`, `PART_OF`, `DEPENDS_ON`, `BRIDGES_GAP` (generated only) |
| `persona` (per user) | `preference`, `trait`, `goal`, `style`, plus one `user` anchor node per user | `PREFERS`, `ADOPTS_STYLE`, `WORKS_ON`, `HAS_TRAIT`, always from the `user` anchor |

## The compile job, step by step

Code: `src/knowledge_graph/compiler.py`, `store.py`, `schema.py`,
`src/commands/handlers/compile_graph.py`, `src/commands/enqueue.py`.

### Triggers

The orchestrator calls `enqueue_graph_compile(thread_id, checkpoint_id, mode, user_id)`
after a turn when any of these holds:

- the turn was in research mode (always);
- the turn compacted the history (some earlier message ids disappeared from the
  checkpoint, which is what summarisation does);
- `SPARKY_COMPILE_EVERY_TURNS` (default 8) is greater than 0 and the thread's turn
  counter has reached it. Setting it to 0 disables only this periodic trigger;
  a negative or invalid value is treated as 0 or the default respectively.

`checkpoint_id` is the id of the latest checkpoint of the thread at that moment.
If there is none, no job is enqueued. The call never raises; on failure it
returns False and the turn counter is not reset.

### Steps

1. **Claim the idempotency key.** `SET sparky:compiled:<checkpoint_id>
   processing:<time> NX EX <lease>`. If the key already exists: value starting
   with `done` returns `{"status": "skipped", "reason": "already_compiled"}`; any
   other value returns `{"status": "skipped", "reason": "in_progress"}`.
2. **Load the checkpoint.** The messages are read by `thread_id` and
   `checkpoint_id` through a compiled Deep Agents graph (`aget_state`), not from
   the raw checkpoint: this LangGraph version does not store the `messages`
   channel in `channel_values`, it rebuilds it from writes. The compiler builds
   that reader graph once per event loop (a never-invoked stand-in model, no
   tools) and the loader is injectable (`state_loader`). A missing checkpoint
   raises `CompileError`; an existing one without text is `skipped/empty`.
   Summaries injected by `SummarizationMiddleware` are ignored.
3. **Apply the message cursor (chat mode only).** The newest message id in the
   checkpoint is remembered as the new cursor. If `sparky:compile:cursor:<thread_id>`
   holds an id that is still in the message list, only messages after it are
   used. If the id is not found (expired, or the message was summarised away)
   the whole current message list is used. Research mode ignores the cursor and
   never writes it.
4. **Build the text.** Only human and AI messages are used (tool and system
   messages are skipped) and tool-call-only AI messages have no text.
   Chat mode: `User: ...` and `Assistant: ...` blocks; if longer than
   `SPARKY_COMPILER_MAX_CHARS` (60000) the newest part is kept. Research mode:
   the last human message as `Question:` (at most half the budget) and the last
   AI message as `Report:`, cut to the budget. In research mode the human
   message in the checkpoint is the full research prompt, so it is that text that
   is passed as the question. Empty text returns `skipped` with reason `empty`,
   or `no_new_messages` when the cursor sliced everything away.
5. **Extract.** `default_extractor` calls the model named by `SPARKY_COMPILER_MODEL`
   (default: `AGENT_MODEL`) with structured output for `GraphDelta`
   (`method="function_calling"`), so the model must support tool calling. The call
   is bounded by `SPARKY_COMPILER_LLM_TIMEOUT_SECONDS` (120). The extractor and
   gap-hypothesis functions can be injected for tests. The default LLM extractor
   has been unit-tested with fakes; this document makes no claim about its
   quality against a live model.
6. **Normalise.** `GraphDelta.normalized()` never raises. It lower-cases and
   validates node types, truncates label to 200 characters, summary to 2000,
   snippet to 500, URL to 2000, keeps at most 10 distinct URLs per node, keeps at
   most 40 nodes and 80 edges per namespace, drops nodes with a duplicate key or
   a duplicate `(type, lower-case label)`, drops the reserved key `user` as a node
   key, and drops edges with an unknown relation, unknown keys, identical
   endpoints or duplicates. Domain nodes must have at least one source URL or a
   snippet; persona nodes do not. The extractor cannot emit `proposal` nodes.
   If the compile has no `user_id`, persona nodes and edges are discarded.
   If everything is empty after this, the cursor is advanced and the result is
   `compiled` with zero counts.
7. **Embed.** All candidate nodes are embedded in one batch (text is
   `label\nsummary`) before any transaction starts, bounded by
   `SPARKY_COMPILER_EMBED_TIMEOUT_SECONDS` (60). Every vector must have the
   provider's dimension, be non-zero and finite; otherwise `CompileError` and
   nothing is written.
8. **Write in one transaction.** Advisory locks (`pg_advisory_xact_lock`) serialise
   writers per scope: one lock for `domain`, one per user for `persona`, taken
   in that order. Then:
   - **Dedup and merge.** For each node, `find_similar` looks in the same
     namespace and scope (domain: `user_id IS NULL`; persona: the same user) for
     the nearest node of type `concept`, `fact`, `preference`, `trait`, `goal` or
     `style` with cosine similarity strictly greater than 0.88. If one exists the
     new node is merged into it: label and type of the existing node stay, the
     new summary is appended after a newline unless it is already contained
     (capped at 2000 characters), the provenance gets a new entry in `sources`
     (the newest 20 are kept) and new URLs are added to `source_urls`,
     `updated_at` is set. Otherwise a new node is inserted. The type is not part
     of the match, so a `fact` can merge into a `concept`.
   - **Edges.** Persona edges start at the user's anchor node, which is created
     on first use. Each distinct `(source, target, relation)` of a compile is
     upserted once. A new edge has `weight` 1.0 and `evidence_count` 1. An
     existing edge is reinforced: `evidence_count` + 1, `weight = min(weight + 0.25, 5.0)`,
     `last_reinforced_at = now()`, and the sources list (newest 20) gets the new
     entry.
   - On any exception the transaction is rolled back and nothing is written.
9. **Advance the cursor and mark done.** After the commit the cursor is set
   (chat mode, TTL 30 days) and the idempotency key becomes `done:<time>` with a
   7 day TTL. If the job fails before the commit the key is deleted so the same
   checkpoint can be compiled again; if it fails after the commit the key is set
   to done so the same checkpoint is never written twice.
10. **Gap discovery.** Runs only when this compile created at least one new domain
    node (merged nodes do not count), after the commit, and never fails the job.
    `find_gaps` looks for pairs of embedded `concept` or `fact` domain nodes with
    one node among the new ones, with cosine similarity between 0.75 and 0.88
    (inclusive), with no edge between them in either direction and not already
    bridged by a proposal. It returns the 2 most similar pairs (`MAX_PROPOSALS`
    is 2). For each pair the model is asked for one hypothesis of at most two
    sentences, or to decline with an empty label (bounded by the 120 second LLM
    timeout); declined or failed pairs are skipped. Each hypothesis is embedded and
    then, in a short transaction under the domain lock, inserted as a `proposal`
    node with `provenance` `{generated: true, bridges: [a, b], similarity, thread_id,
    checkpoint_id}` and two `BRIDGES_GAP` edges from the proposal to the two
    nodes. Proposals are never merge targets and never part of later gap pairs,
    but they are returned by knowledge search, marked as unverified.
11. **Invalidate the persona cache.** If the result is `compiled` and persona
    nodes or edges were written, `sparky:persona:active:<user_id>` is deleted.
    A failure to delete is logged; the stale entry then lives until its TTL.

The handler `CompileGraphHandler` wraps all of this, never raises and returns
`{"status": "failed", "error": ...}` on exception. The result statuses are
`compiled`, `skipped` and `failed`.

### Persona gating and decay

A persona item reaches the prompt only through `KGStore.active_persona`:

- the edge must start at the user's own anchor node and be in the `persona`
  namespace;
- `evidence_count >= 3`, so the signal must be extracted in at least three
  separate compiles (the first creates the edge with count 1, each later
  compile that extracts it again adds 1);
- items are ordered by `score = weight * exp(-0.05 * days)` where `days` is the
  time since `last_reinforced_at`; that is a half-life of about 13.9 days, and the
  weight is capped at 5.0;
- the top 20 are returned.

The context assembler renders each as `- <label> (<relation>): <summary>` under a
header that says persona items govern tone, pacing and framing only and are not
facts.

## Privacy model

- **Per user.** Persona nodes carry `user_id`, and persona edges connect only the
  user's own anchor to the user's own nodes. Dedup and the advisory lock are
  scoped by user, and `active_persona` filters on the anchor's `user_id`.
  The `knowledge` MCP server never returns persona data. The persona Redis cache
  key is per user.
- **Shared.** Domain nodes have no `user_id` and are visible to every user: they
  are injected into every user's context block when similar to the message and
  are returned by `search_knowledge` and `get_knowledge_node` (including
  `proposal` nodes).
- **What user text can reach shared knowledge.** The compiler gives the extractor
  the conversation text, which contains the user's messages. The prompt tells the
  model to put in the domain only cited, objective items and to keep opinions and
  one-off remarks out, but this is an instruction, not a filter. Code-level checks
  are only: a SHARED domain node needs a source URL (a node with only a snippet is
  no longer shared: in chat mode it is kept as a private, owner-only
  conversation-derived node when the snippet is verified in the conversation, see
  `knowledge_graph.md`, else dropped), and caps on lengths. Text from the
  user's message can still reach a shared node through a cited node's `label`,
  `summary` and `provenance` (`snippet`, `thread_id`, `checkpoint_id`), and other
  users then see the label and summary through context injection or search.
  `get_knowledge_node` and the context block expose source URLs, labels, summaries
  and neighbours; the raw snippet and thread id are stored in `provenance` but are
  not rendered by those paths.
- **Legacy data.** Migration 010 deliberately does not move per-chat memories
  (`memory:chat:<id>:<key>`, `memory:episode:*`) into the shared namespace. It
  does move general `Concept` and `Memory` rows as domain nodes.
- **Deletion.** No code removes `kg_nodes` rows or LangGraph checkpoint threads.
  Deleting a chat does not delete its checkpoints or what was compiled from them.

## Failure behaviour

"No retry" below means the job is not re-enqueued by anything in the code; a
later turn that triggers a new compile covers the same messages again because
the cursor did not move.

| Dependency down | Foreground | Compile trigger | Compile job |
|-----------------|-----------|-----------------|-------------|
| **Redis** | Persona section is omitted with a warning (the persona read of Redis is not guarded, and there is no fallback to Postgres). Knowledge and core directives are unaffected. The turn proceeds. | Turn counter falls back to a per-process in-memory counter (lost on restart). Enqueue fails: a warning is logged, nothing is enqueued, counter not reset. | If it never was enqueued, nothing runs. If Redis fails inside the job: claiming the key raises and the job returns `failed`; cursor read or write failures and a failed `done` write only log a warning. If `done` cannot be written after a commit the key stays `processing` until the lease expires (600 s default). |
| **Postgres** | `start_chat` raises (`ensure_checkpointer_ready` is not guarded there). Mid-conversation, a failing checkpoint read or write fails the turn: the orchestrator tries the text-only recovery once and then returns an error string. Context assembly omits persona (unless cached in Redis) and knowledge. At server or worker startup, checkpoint setup is retried with a 10 second timeout and failure is only a warning. | The checkpoint id lookup fails; a warning is logged and no job is enqueued. | `failed`. Before the commit the key is released; a failed commit rolls back. Gap discovery failures after the commit only log a warning and the compile is still `compiled`. |
| **Embedding provider** | The query embedding retries transient errors (503, 429, timeouts and similar) up to 4 attempts with exponential backoff; the assembler gives up after its 3 s budget and omits the knowledge section. When the provider fails, `embed_batch` returns zero vectors and the section is omitted. The turn proceeds. `search_knowledge` returns an error result. | Not involved. | Timeout (60 s) or a zero, wrong-size or non-finite vector raises `CompileError`: nothing is written, the key is released, status `failed`, no retry. In gap discovery an embedding failure skips that pair. |
| **LLM (chat model)** | The turn fails as described under Postgres (recovery attempt, then an error string). | Not involved. | Extractor error, unparseable output or the 120 s timeout raises `CompileError`: `failed`, key released, no retry. A failing gap hypothesis skips that pair. |
| **Worker not running** | Chat works. | Jobs wait in the Redis stream. | They run when a worker starts. |

Other notes on failure:

- The worker loop awaits each dispatched command and then acknowledges it both on
  success and on a handler exception, so it never retries a failed command.
  `CompileGraphHandler` catches everything anyway. If a worker process dies while
  handling a command, the stream entry stays un-acked and can be reclaimed by
  another worker after `REDIS_COMMAND_BUS_VISIBILITY_TIMEOUT_SECONDS` (900)
  according to the bus configuration; the 600 s default lease will have expired
  by then, so the job would run again.
- A compile job runs inside the worker's command loop, so while it runs that
  worker process does not read the next command.

## Configuration

All variables are read from the process environment. In Docker Compose the
server and worker containers load the root `.env` file, so any variable set
there reaches them even if `docker-compose.yml` does not list it.

| Variable | Default | Meaning |
|----------|---------|---------|
| `SPARKY_DB_URL` | none | Database URL. A `postgresql://`, `postgres://` or SQLAlchemy `postgresql+...://` URL turns on checkpoints, persona/knowledge context and compile jobs; the checkpointer converts it to a plain libpq URL. Anything else: in-memory checkpoints and directives only. |
| `SPARKY_CHECKPOINT_POOL_SIZE` | `5` | Maximum connections in the checkpoint pool of each process. Values below 2 are raised to 2 (setup needs two). The pool checkout timeout is a fixed 30 seconds. |
| `SPARKY_CONTEXT_TIMEOUT_SECONDS` | `3.0` | Time budget for the persona and knowledge sections together. |
| `SPARKY_PERSONA_CACHE_TTL_SECONDS` | `3600` | TTL of the persona cache in Redis (minimum 1). |
| `SPARKY_CONTEXT_MAX_BLOCK_CHARS` | `11000` | Size cap of the whole per-turn context block (minimum 1000); see the budget rules above. |
| `SPARKY_CONVERSATION_MAX_NODES` | `500` | Private conversation-derived notes one user may hold; at the cap new ones are dropped (`conversation_user_cap`). |
| `SPARKY_CONTEXT_MIN_SIMILARITY` | `0.5` | Minimum cosine similarity for a domain node to enter the context block. Empty, invalid or 0 give the default. |
| `SPARKY_COMPILE_EVERY_TURNS` | `8` | Enqueue a compile every N turns of a thread; `0` disables the periodic trigger (research and compaction triggers remain). |
| `SPARKY_SUMMARY_TOKEN_THRESHOLD` | `0.90` in code | Fraction of the context window at which `SummarizationMiddleware` triggers; clamped to 0.5 to 0.95. `docker-compose.yml` and `.env.example` set 0.85. |
| `SPARKY_TOKEN_BUDGET_PERCENT` | `0.8` | Sets `ProviderConfig.token_budget_percent` (clamped 0.1 to 1.0). Only used to report `get_effective_token_budget()`; see the token budget note below. |
| `SPARKY_SUMMARY_MODEL` | derived | Model for conversation summaries. By default a Gemini `pro` model summarises with the matching `flash` model; any other model summarises itself. |
| `SPARKY_MODEL_CONTEXT_WINDOW` | model profile, else `128000` | Context window in tokens for models that do not report one (used if `ProviderConfig.context_window` is not set). |
| `SPARKY_GEMINI_DISABLE_AFC` | `false` | `1`, `true` or `yes` disables Gemini automatic function calling (Google models only). |
| `SPARKY_GEMINI_AFC_MAX_REMOTE_CALLS` | `10` | Maximum automatic function calls for Gemini (invalid value falls back to 10). |
| `AGENT_MODEL` | `gemini-2.5-flash` | Chat model as `provider:model`. Also the default for the compiler. |
| `SPARKY_MODEL_PROVIDER` | none | Provider used for model names that have no `provider:` prefix and are not `gemini*`. |
| `GOOGLE_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` | none | API key for the matching provider, checked at startup for the chat model. Other provider settings, such as `OPENAI_BASE_URL`, are read by LangChain. |
| `SPARKY_COMPILER_MODEL` | `AGENT_MODEL` | Model used by the extractor and the gap hypothesiser. |
| `SPARKY_COMPILER_LLM_TIMEOUT_SECONDS` | `120` | Timeout per extractor or hypothesis call. Values that are not positive give the default. |
| `SPARKY_COMPILER_EMBED_TIMEOUT_SECONDS` | `60` | Timeout per embedding batch in the compiler. |
| `SPARKY_COMPILER_MAX_CHARS` | `60000` | Maximum characters of conversation text sent to the extractor. |
| `SPARKY_COMPILE_LEASE_SECONDS` | `600` | TTL of the `processing:` idempotency key. |
| `SPARKY_COMPILED_TTL_SECONDS` | `604800` | TTL of the `done:` idempotency key (7 days). |
| `SPARKY_COMPILE_CURSOR_TTL_SECONDS` | `2592000` | TTL of the per-thread message cursor (30 days). |
| `SPARKY_EMBEDDING_MODEL` | `google_genai:gemini-embedding-001` | Embedding model as `provider:model`. A name without a prefix is Google GenAI. |
| `SPARKY_EMBEDDING_DIM` | `768` | Embedding dimension requested from the provider. Migration 009 also reads it once to size the `vector` column. |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis connection (Compose sets `redis://redis:6379/0`). |
| `REDIS_QUEUE_NAME` | `sparky:commands` | Command bus stream key. |
| `REDIS_EVENTS_CHANNEL` | `sparky:events` | Pub/sub channel for task events. |
| `REDIS_COMMAND_BUS_RESPONSE_TTL_SECONDS` | `3600` | TTL of `wait=True` response keys. |
| `REDIS_COMMAND_BUS_VISIBILITY_TIMEOUT_SECONDS` | `900` | Time before an un-acked command can be reclaimed by another worker. |

The persona and knowledge limits (top 5 nodes, 3 neighbours, 2 sources, the
budget floors and the persona cap of 2500, similarity 0.88, gap band 0.75 to 0.88, 2 proposals, edge step 0.25
and cap 5.0, persona minimum evidence 3, limit 20 and decay 0.05 per day) are
constants in code, not environment variables.

Token budget note: `SPARKY_TOKEN_BUDGET_PERCENT` is read and stored, but nothing
else in the code reads it to limit history. History size is controlled by the
checkpoint plus `SummarizationMiddleware`.

## Operations

### Run migrations

```bash
# Docker Compose
docker compose exec server sparky db migrate

# Local
cd agent && poetry run sparky db migrate
```

`sparky db migrate` runs `alembic upgrade head` and then creates or upgrades the
LangGraph checkpoint tables (PostgreSQL only). The server and worker also try to
run the checkpoint setup at startup, but they do not run Alembic: run the
command after every pull that adds a migration. Migration 009 reads
`SPARKY_EMBEDDING_DIM` from the environment of the process running it, and it
requires the `vector` extension (`CREATE EXTENSION IF NOT EXISTS vector`).

### Migration 010 is a one-way data move

Revision 010 copies legacy knowledge into `kg_nodes` and then deletes rows from
`nodes`; its downgrade does nothing and the deleted rows are not restored. Take a
database backup first.

- Copied as `domain` nodes with a NULL embedding: `Concept` rows (type `concept`)
  except the structural ids `concept:self`, `concept:tasks`, `concept:conversation`,
  `concept:session`, `concept:learning`, `concept:planning`, `concept:goals`,
  `concept:capabilities`; and `Memory` rows (type `fact`) except ids matching
  `memory:core:%`, `memory:episode:%` and `memory:chat:%:%`. The old `properties`
  are kept in `provenance.legacy_properties`. Edges between copied nodes are copied
  with their old `edge_type` as relation, weight 1.0 and evidence count 1.
- Deleted from `nodes` (with their edges): every `Concept`, `Memory`, `Ontology`,
  `Relation`, `MemoryCategory`, `Session` and `ToolCall` row, whether or not it was
  copied. Edges between surviving operational nodes (`Chat`, `Task`, `Workflow`,
  and so on) and those rows are dropped.
- Legacy embeddings are not carried over.

Run it only together with the code of this design, since the old code would
recreate or miss these rows.

### Redis 7 to 8

`docker-compose.yml` now uses `redis:8-alpine`, started with `--appendonly yes`
and a named volume `redis_data` mounted at `/data`. The previous Redis 7 service
had no volume, so after `docker compose up` the new container starts with an
empty Redis. Consequences:

- Commands that were queued but not consumed are gone. Pending `Task` nodes live in
  Postgres and the worker re-dispatches pending tasks at startup and periodically.
- Persona caches, turn counters, compile cursors and idempotency keys are gone.
  A thread's next compile reads its whole checkpoint (up to the last 60000
  characters), and re-enqueuing an already compiled checkpoint would reinforce
  its edges a second time.
- From then on the AOF file in `redis_data` survives restarts. `docker compose down -v`
  also removes this volume (and the Postgres one; see `DOCKER_SETUP.md`).

### Integration tests

The tests that need a real PostgreSQL with pgvector are marked `integration` and
skip themselves when `SPARKY_TEST_DB_URL` is not set. They run Alembic migrations
against that database and truncate `kg_edges` and `kg_nodes`, so use a throwaway
database.

```bash
cd agent
export SPARKY_TEST_DB_URL=postgresql://metamcp_user:<password>@localhost:9433/sparky_test
poetry run pytest tests/knowledge_graph tests/sparky/test_checkpoint_postgres.py
```

The database name must contain `test`: the knowledge-graph fixtures fail if it
does not (and always refuse `sparky_db`), and the checkpoint test skips. The
database must already exist, and the tests assume a 768 dimension embedding column.
Tests that do not need Postgres run with plain `poetry run pytest`.

## Known limitations

- **Embedding dimension is fixed.** The `kg_nodes.embedding` column takes its size
  from `SPARKY_EMBEDDING_DIM` when migration 009 runs. Changing the variable later
  needs a new migration that alters the column and a re-embed of every row. The
  compiler only checks that a vector has the configured length; changing the
  embedding model while keeping the same dimension silently mixes vectors from two
  models.
- **Migrated nodes have no embeddings and nothing backfills them.** `KGStore`
  has `nodes_missing_embeddings` and `set_embedding`, but no production code calls
  them (only tests). Nodes copied by migration 010 therefore do not appear in
  similarity search, are not dedup targets and are not gap candidates. The
  migration text says they are re-embedded later; the code to do so is not there.
- **Compile jobs are not retried.** A failed job leaves the cursor where it was,
  so the next triggered compile covers the same messages, but nothing re-enqueues
  the failed one. Research compiles have no cursor, so a failed research compile is
  lost unless the user repeats the question.
- **Gap discovery cost.** `find_gaps` joins each new node against every other
  embedded `concept` or `fact` domain node with a similarity band filter. It is not
  written as an ordered nearest-neighbour query, so the HNSW index is unlikely to
  help and the cost grows with the size of the shared graph. This has not been
  measured.
- **Source URLs in the context block.** The assembler reads URLs from
  `provenance.sources[].url` (or a top-level `source_urls` when `sources` is
  empty), while the store writes `provenance.sources[]` entries with a `source_urls`
  list and `source_urls` at top level. For nodes written by the compiler `sources`
  is never empty and its entries have no `url`, so the `sources:` line is not
  expected to appear in the context block. `search_knowledge` reads the top-level
  `source_urls` and is not affected.
- **Compaction loses detail.** Only the latest checkpoint is compiled. Messages
  summarised away before a compile ran are visible only through the summary text.
- **Cursor and idempotency overlap.** Idempotency is per checkpoint and the cursor
  is per thread. If the cursor is lost or expires, an overlapping compile of a
  later checkpoint re-extracts old messages and reinforces edges again.
- **Shared knowledge is not reviewed.** There is no tool or API that edits or
  deletes `kg_nodes`; text from one user's conversation can be stored in shared
  nodes (see Privacy model).
- **Checkpoints grow without bound.** Nothing prunes LangGraph checkpoint rows.
- **Turn counter has no TTL** and is per thread, so abandoned threads leave small
  keys in Redis.
- **Deep Agents defaults.** The `researcher` sub-agent selects tools by name
  substring; any tool whose name contains `search`, such as `search_knowledge`
  (possibly with a server prefix), matches. Research delegation and the default
  LLM extractor have not been exercised against a live model in tests.
- **Gap proposals** are model-generated hypotheses and can be wrong; they are
  labelled as such in prompts and tool results, but they share a table with
  cited knowledge.
