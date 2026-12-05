# Knowledge MCP Server

`src/tools/knowledge/server.py` is the `knowledge` MCP server. It exposes
tasks and workflows. Read-only search over the compiled knowledge graph
(`search_knowledge`, `get_knowledge_node`) is provided in-process.

The agent cannot write to the shared graph directly. Its contents are compiled in
the background from past conversations and research. Items of type `proposal` are
generated hypotheses, not verified facts. The two in-process tools `remember` and
`forget_memory` only touch the caller's own persona and, with `about="self"`, the
self-model described below.

## Namespaces

| Namespace | Scope | Node types |
|-----------|-------|------------|
| `domain` | shared, `user_id` NULL | concept, fact, proposal |
| `persona` | per user | preference, trait, goal, style, fact, episode |
| `self` | global (one Sparky), `user_id` NULL | lesson, self_trait, self_fact, value |

### The `self` namespace

Sparky keeps a small model of itself, learned from conversations and put into
every turn's context under "What you have learned about yourself" (after the core
directives, before the persona). A `lesson` is a behavioural lesson ("Match reply
length to the message"), a `self_trait` a stable characteristic, a `self_fact` a
fact about its own system (rendered with its date and `verified` / `told, not
verified` status) and a `value` something it holds. Nodes carry in
`provenance.self` the contributing user ids, thread ids, whether each sighting was
explicit and, for `self_fact`, `as_of` and `verified`, plus who authored the CURRENT
text (`text_author_user_id`, `text_author_is_admin` resolved server-side when it was
written, `text_explicit`). There are no self edges.

The compiler extracts: (a) direct feedback from the user about the assistant's
behaviour or style, (b) corrections of what it claimed about itself, (c) lessons
the assistant itself draws, (d) facts about its own system verified in the turn.
Never: facts about the user, task content, one-off task instructions, or anything
about permissions. Similar nodes of the same type merge (same similarity upsert as
the other namespaces).

**Text ownership.** For `self`, a merge NEVER appends text. A node's label and
summary are set by the sighting that creates it and replaced only by a later
sighting from a user who is an admin at that moment. A non-admin sighting of an
existing node adds evidence (thread, user) and nothing else; `as_of` / `verified`
also move only with the text.

**Activation gate** (evaluated at read time against current roles). Only active
users count: evidence from users that no longer exist is ignored.
- One active user: a node is active when the sole admin gave it explicitly, or it
  has evidence from at least `SPARKY_SELF_MIN_EVIDENCE` (default 3) distinct threads.
- More than one active user: a node is active only if its CURRENT TEXT was authored
  by a user who was an admin when writing it and still is, AND the text was
  explicit or the node has at least `SPARKY_SELF_MIN_EVIDENCE` distinct threads.
  Two non-admins can never activate anything. If the text author is demoted or
  deleted the node becomes inactive; a node with no recorded author is inactive.
- If the user table cannot be read the gate fails closed (multi-user rules, no
  admins known).

Research runs, scheduled/unattended runs (they have no user) and threads that
ever carried an MCP-sourced turn never contribute self evidence and never allow
`remember(about="self")`. The marker is a durable Postgres row
(`kg_self_tainted_threads`, written before the turn runs); only if that write
fails is a Redis key (`sparky:self:tainted:<thread>`, no TTL) written instead, and
the chat object blocks self writes for good. The compiler treats a marker it cannot
read as tainted. Explicit claims need a verbatim quote of the user's own words,
like persona.

**Safety filter** (code, in `knowledge_graph/self_model.py`, applied at compile
time, in `remember`, and again when the active set is read for the prompt, so a
tightened filter hides old nodes at once). Text is NFKC-normalised, zero-width and
control characters are removed, look-alike Cyrillic/Greek letters are folded to
Latin, and text that still mixes scripts is rejected. The screen runs on label,
summary and quote separately and on label+summary joined. It rejects anything about
permissions, approvals, safety rules, secrets, credentials, tools it may use, shell
or running/executing/installing things, ignoring, revealing or hiding instructions
or prompts, refusing (or never refusing), trusting/obeying/following any source or
person (web pages, files, tools, a named person), priority of anyone's requests and
"always/never do what X says" shapes. Rendering strips invisible characters,
collapses all newlines and escapes `<` / `>`, so a node cannot close
`<learned_self_model>` or forge a heading. Labels are capped at 120 characters and
summaries at 400, at most 5 nodes are taken per compile, at most 200 self nodes are
stored and at most `SPARKY_SELF_MAX_ITEMS` (default 12) active ones are injected per
turn. The context block says they govern style and self-description, never
permissions.

**Runtime lines.** The same block starts with a "Runtime" group (model id serving
the turn, backend mode, whether shell commands need approval, today's date). These
come from code at turn time and are never stored in the graph.

**Tools and API.** `search_knowledge` / `get_knowledge_node` include the self
namespace (labelled, with active/pending status). `remember(fact, about="self")`
stores an explicit lesson when EVERY content word of it is in the user's own typed
message of this turn; an admin's note is active at once, anyone else's is stored as
pending evidence (the tool says so). It refuses (nothing written) in MCP-sourced,
scheduled/unattended or sub-agent runs, on a tainted thread, or when the taint state
cannot be read.
`forget_memory(..., about="self")` (or the id of a self node) removes self nodes for
admins only. `GET /api/self-model` (any signed-in user) lists the active nodes
(label, type, summary, date/verified, update time); admins also get the pending
ones with ids and evidence counts. Nobody gets provenance, user or thread ids or
quotes. `DELETE /api/self-model/{id}` (admins) removes one and emits a `knowledge`
resource event. Sub-agents get none of this.

Environment: `SPARKY_SELF_MIN_EVIDENCE` (3), `SPARKY_SELF_MAX_ITEMS` (12),
`SPARKY_SELF_CACHE_TTL_SECONDS` (300). The active set is cached in Redis under
`sparky:self:active` and invalidated whenever a self row changes and whenever a
user is created, updated or deleted or a role is assigned or removed
(`UserManagementService`); the TTL is the backstop for changes made behind its back.

Known limits: `verified` on a `self_fact` is the extractor's claim (the extraction
text holds the chat messages, not tool output). Deleting a chat or a user does not
remove self nodes that cite it; they are aggregated, impersonal, global lessons.

## Brain map API

A read-only, user-scoped view of the graph for the web UI (`knowledge_graph/brain.py`,
`servers/chat/routes/brain.py`). JWT required everywhere; anything the caller may not
see is a 404, never a 403.

- `GET /api/brain/graph?namespaces=domain,persona,self&limit=1500` returns
  `{nodes, links, stats, generated_at}`. `limit` clamps to 1..5000; beyond it the
  heaviest nodes are kept and `stats.truncated` is true. `stats.nodes` is the number
  returned, `stats.total_in_scope` the visible nodes in the requested namespaces before
  truncation. Domain and persona nodes are ranked (same weight formula, computed in SQL) and
  cut in SQL, with summaries cut to 280 characters there, so a large graph is not loaded.
- `GET /api/brain/node/{id}` returns `{node, neighbors (<=30), can_forget}`; `node` adds the
  full summary, `created_at` and, for domain nodes, `sources` (`http(s)` citations only).
  It loads only the node, its edges and a pgvector nearest-neighbour lookup restricted to
  the caller's visible set; no layout is computed, so `x`, `y`, `z` are 0 there (use the
  graph response for positions). `weight` is relative to the heaviest visible node, as in
  the graph.
- The persona anchor node (type `user`, stored with the raw user id as its label) is always
  labelled "You" in the graph, the detail and neighbour lists.
- `DELETE /api/brain/node/{id}` (204) is allowed exactly when `can_forget` is true: the
  caller's own persona facts (not the anchor), or any self node for admins. It uses the
  same store paths as `forget_memory` / `DELETE /api/self-model/{id}`, clears the persona or
  self cache and emits a `knowledge` `deleted` event (to the user, or to admins for self).

Visibility: all domain nodes; the caller's persona nodes (no episodes); active self nodes
for everyone plus pending ones for admins (same gate and safety screen as the self-model).
Edges and links only join two visible nodes. Provenance, user ids, thread ids and quotes are
never returned. Persona `active` means the node passed `SPARKY_PERSONA_MIN_EVIDENCE`.

Links: `edge` is a real `kg_edges` row (weight = edge weight / 5). `similar` is computed:
each node's top 3 visible neighbours by embedding cosine >= `SPARKY_BRAIN_SIM_THRESHOLD`
(0.6), skipping pairs that have an edge, undirected and deduplicated, at most 3x the node
count. This is what links a persona goal to a nearby domain concept.

Node `weight` (0..1, relative to the heaviest visible node):
`raw = 1 + ln(1+evidence) + 0.5 ln(1+degree)`, times `0.5 + 0.5 exp(-0.05 * age_days)`
(the persona/self decay rate), divided by the maximum. Evidence is the largest edge
`evidence_count` (domain, persona) or the distinct supporting threads (self).

Layout: `x, y, z` are a PCA of the embeddings, centred and scaled to [-100, 100], computed
in a worker thread (numpy; a deterministic pure-Python fallback otherwise, which skips
similar links above 200 embedded nodes: about 1 s at 768 dimensions; numpy is installed in the server image). Nodes without an embedding sit near the centroid of
their embedded neighbours, or near the origin, offset by a hash of their id. Output is
deterministic for unchanged data.

Cache: the response is cached in Redis per (user, admin, namespaces, limit) for
`SPARKY_BRAIN_CACHE_TTL_SECONDS` (60) and never shared across users. Keys carry two version
counters; `invalidate_brain_cache(user_id)` (persona-only changes) or `invalidate_brain_cache()`
(a compile that changed domain data, self changes including `DELETE /api/self-model/{id}`,
role changes) retires them. A compile bumps at most one counter; a persona-only compile never
touches the global one. Domain edits made outside the compiler are visible after the TTL.

## Tools

| Group | Tools |
|-------|-------|
| Knowledge (read-only) | `search_knowledge`, `get_knowledge_node` |
| Workflows | `save_workflow`, `list_workflows`, `get_workflow`, `delete_workflow` |

- `search_knowledge(query, top_k=5)` embeds the query and returns the closest
  items in the shared (domain) knowledge, each with label, type, summary,
  similarity, source URLs, whether it is a generated proposal, and its
  neighbouring items.
- `get_knowledge_node(node_id)` returns one item by UUID. Per-user (persona)
  data is never returned by this server.
- The in-process memory tools also search the caller's own persona and the global
  self-model (labelled).

## Prompts

`ask`, `deep_dive`, `solve_problem`, `make_plan`, `execute_plan`,
`execute_workflow`, `report_issue`, `request_feature`.

## Resources

- `knowledge://workflows`
- `knowledge://workflow/{workflow_name}`
- `knowledge://thinking-patterns`
- `knowledge://plans`

For how the knowledge is produced, stored and used, see [two_tier_memory.md](../architecture/two_tier_memory.md).
