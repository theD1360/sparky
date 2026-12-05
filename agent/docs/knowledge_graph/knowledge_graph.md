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

| Namespace | Scope |
|-----------|-------|
| `domain` | shared, `user_id` NULL (cited knowledge); PRIVATE to one user when `user_id` is set (conversation-derived knowledge, see below) |
| `persona` | per user |
| `self` | global (one Sparky), `user_id` NULL |

Node types and relations come from one code registry,
`knowledge_graph/kg_types.py`; the constants in `schema.py`, `self_model.py` and
`store.py` and the type/relation lists in the extraction prompt are derived from
it. This table is generated from it (a test keeps them in sync). "Extractor may
emit" is `no` for what only the compiler or gap discovery writes: `episode`, the
`user` anchor, `proposal` and `BRIDGES_GAP`; the cleaner drops those from
extractor output. The `self` namespace has no relations.

<!-- kg-registry:begin (generated from knowledge_graph/kg_types.py) -->
| Namespace | Node type | Extractor may emit | Merge target | Anchor relation | Meaning |
|-----------|-----------|--------------------|--------------|-----------------|---------|
| `domain` | `concept` | yes | yes | - | an idea, technology or topic |
| `domain` | `fact` | yes | yes | - | a specific verifiable claim |
| `domain` | `proposal` | no | no | - | a generated hypothesis bridging two concepts (gap discovery only) |
| `domain` | `entity` | no | no | - | a person, project, organisation, product, system, place or file the notes are about (written by the compiler; private to one user unless it comes from cited knowledge) |
| `persona` | `preference` | yes | yes | `PREFERS` | something the user prefers |
| `persona` | `trait` | yes | yes | `HAS_TRAIT` | a stable characteristic of the user |
| `persona` | `goal` | yes | yes | `WORKS_ON` | something the user is working towards |
| `persona` | `style` | yes | yes | `ADOPTS_STYLE` | how the user likes to communicate or be answered |
| `persona` | `fact` | yes | yes | `HAS_FACT` | a personal fact the user stated: their name, pets, family, location, job, tools, units... |
| `persona` | `episode` | no | no | - | rolling summary of one chat (written by the compiler only) |
| `persona` | `user` | no | no | - | the per-user anchor node persona edges start from |
| `self` | `lesson` | yes | no | - | a behavioural lesson, phrased as a general rule such as "Match reply length to the message; a one-word message gets a short reply" |
| `self` | `self_trait` | yes | no | - | a stable characteristic |
| `self` | `self_fact` | yes | no | - | a fact about its own system, architecture or capabilities |
| `self` | `value` | yes | no | - | - |

| Namespace | Relation | Extractor may emit | Meaning |
|-----------|----------|--------------------|---------|
| `domain` | `RELATES_TO` | yes | - |
| `domain` | `SUPPORTS` | yes | - |
| `domain` | `CONTRADICTS` | yes | - |
| `domain` | `PART_OF` | yes | - |
| `domain` | `DEPENDS_ON` | yes | - |
| `domain` | `BRIDGES_GAP` | no | links a generated proposal to the two concepts it bridges |
| `domain` | `ABOUT` | no | links a note to the entity it is about (stored on the domain namespace even when the note is a persona note) |
| `persona` | `PREFERS` | yes | - |
| `persona` | `ADOPTS_STYLE` | yes | - |
| `persona` | `WORKS_ON` | yes | - |
| `persona` | `HAS_TRAIT` | yes | - |
| `persona` | `HAS_FACT` | yes | - |
<!-- kg-registry:end -->

### The `persona` namespace: facts about the owner, notes about others

Persona nodes describe the account owner ("the user"). Because the owner's chat
also contains other people (a named third party, "my sister", a visitor, another AI
relaying its own preferences), the extractor sets two fields on every persona item:
`subject_name` (who the statement is ABOUT, empty when it is the user) and
`speaker` (`user` | `other` | `unclear`, who SAID it). Missing `speaker` means
`user`; malformed values become `unclear`; subject names are sanitised and capped at
80 characters. Both survive `GraphDelta.normalized()`.

**Owner test** (`schema.subject_is_owner`, one pure function used by the compiler,
`remember` and the store guards). The subject is the owner only when the normalised
`subject_name` (NFKC, casefold, trimmed, surrounding punctuation and possessive
removed) is empty, one of `user`, `the user`, `me`, `i`, `myself`, or equals the
owner's username, display name or alias (username plus `display_name`, `name`,
`full_name`, `nickname` and `aliases` from the user record's `extradata`; see
`KGStore.owner_names` and `schema.owner_name_variants`), **or the FIRST word of each**
(the first name, at least 2 characters once normalised; a leading title such as "Dr." is
skipped, and particles and titles such as de, da, del, della, der, van, von, la, le, el,
al, bin, ibn, mr, mrs, ms, dr, sir, the never count): a username "Ada Lovelace" is also
"Ada", but NOT "Lovelace". Any other name is somebody else, even when the model set
`speaker="user"`. It fails closed: if the user record cannot be read only the generic
references count. **Trade-off:** a third party who shares the owner's FIRST name is
treated as the owner; the LAST name alone is deliberately not enough (a spouse or relative
who shares it is a third party, not the owner).

**Explicit** needs owner subject AND `speaker == "user"` AND the existing verified
quote from a "User:" line. Anything else is inferred at best.

**Third-party notes.** A non-owner subject is stored as a private persona note of
type `fact` (the extractor's `preference`/`trait`/... is coerced) with `provenance.subject = {name, key}`
and `provenance.speaker`. It gets NO anchor edge from the owner's `user` node (an
anchor edge the extractor supplied is dropped, as is any persona edge to or from
it), so it never counts toward the evidence gate, never appears in
`active_persona`, `persona_search` or the "about you" prompt section, and is never
explicit. Repeated sightings only add provenance sources; they can never promote it
to an owner fact. An empty subject with `speaker == "other"` is not the owner: it is
stored as a third-party note about "Unknown speaker" (`unclear` with an empty subject
stays an inferred owner item). Known limitation: a third party whose name exactly
equals the owner's username/alias is treated as the owner; "Walken" and "Christopher
Walken" are separate subjects. The per-turn context block includes them only when the
message names the person (see Entities below) and the tools reach them at any time.

**Merge guard.** `KGStore.upsert_node` / `find_similar` only merge persona nodes of
the SAME subject key (owner with owner, `walken` with `walken`), so a note about a
third party never merges into, or overwrites the label/summary of, an owner node.

**Exact-label merge.** Embedding similarity alone (threshold 0.88, computed on
`label + summary` at creation) does not merge two notes that carry the same label
but differently worded summaries: measured 0.79 to 0.87 for three "realtypad.ai
project" notes and two "Sparky project" goals, so each stayed at one sighting
and never reached the evidence gate. A persona node whose normalised label (NFKC,
casefold, whitespace collapsed) equals an existing node's label of the same owner,
type and subject key now merges into it whatever the similarity (summary merged by
the usual rule, evidence reinforced on the anchor edge); the oldest such node
wins. The global threshold is unchanged. Existing duplicates are merged once with
`sparky db merge-persona-duplicates --user-id <id> [--dry-run]`
(`knowledge_graph.maintenance.merge_persona_duplicates`): oldest node kept,
provenance sources and URLs unioned, summaries merged, edges re-pointed, duplicate
edges' evidence summed (weight capped at 5.0, as everywhere), the rest deleted,
persona and brain caches invalidated. Idempotent.
The compiler's in-delta de-duplication key is `(node_type, label, subject key)`.
Nodes without `provenance.subject` (all data written before this change) are owner
nodes and behave as before; nothing is rewritten.

**Tools.** `remember(fact, kind, about, subject_name="")`: with a non-owner
`subject_name` the fact is stored as a third-party note under the rules above (the
grounding check against the user's message still applies). `search_knowledge` lists
these notes in their own section, each labelled `About <name> (said by the user)`
(or `said by someone other than the user` / `speaker unclear`); `get_knowledge_node`
prefixes the same label and states that it is not a fact about the user.

**Deletion.** Notes have no edge, so every delete path works from the node itself:
`forget_memory`, `DELETE /api/brain/node/{id}` (owner only) and user deletion
(`delete_persona`) find them by owner and type, and `purge_chat` also removes
third-party notes learned only from the deleted chat (`third_party_notes_deleted`).
Owner facts still outlive their chat, as before, and so does a third-party note
the user explicitly saved with `remember` (any provenance source with
`source == "remember"`). A note cited by several chats is deleted only once all of
them are purged.

**Brain map.** Third-party notes are visible to their owner only, in the persona
namespace, labelled `<subject>: <label>` with summary `About <subject> (not you). ...`,
with `can_forget` true.

### Conversation-derived domain knowledge (private)

The extractor may also return a domain `concept`/`fact` with NO source URL but a
verbatim `snippet`: a durable fact or decision about the user's own projects and
systems, a definition they settled on, a conclusion reached (not chit-chat, transient
task state, speculation, or anything already a persona item; at most 8 per compile).
This is provenance, not a new type: the registry above is unchanged.

* **Kept only when verified.** The compiler checks the snippet against the chunk's own
  text (same normalisation as persona quotes; attachments and tool output are not
  text); where it occurs decides `provenance.speaker` (`user` first, else
  `assistant`). The snippet needs at least 25 normalised characters (a 3-letter snippet
  such as "the" would match any text; other uses of `snippet_in_text`, e.g. explicit
  persona quotes, keep their minimum of 3). A snippet found only in ASSISTANT text counts
  only when no tool, or only a local read/knowledge tool (`ls`, `read_file`, `grep`,
  `glob`, `search_knowledge`, `get_knowledge_node`, `remember`, `forget_memory`; exact
  names, `compiler.CONVERSATION_SAFE_TOOLS`), ran between the previous user message and
  that assistant message: fetch, web search, any MCP tool, shell `execute`, sub-agent
  `task` and unknown names make that turn's assistant text ineligible (`tool_derived_text`;
  assistant text may paraphrase fetched content, and the MCP taint only marks MCP-sourced
  turns). It fails closed when the message structure cannot be determined. No quote, or an
  unverifiable one, is dropped as `no_citation`. A node
  WITH a source URL is cited knowledge and works exactly as before (shared,
  `user_id` NULL). Research mode keeps its old rule (nothing is conversation-derived).
  Behaviour change: in chat mode a snippet-only node used to be shared
  unverified; it is now private-and-verified or dropped.
* **Private.** Stored with the chat owner's `user_id`, `provenance.origin =
  "conversation"`, `speaker`, `uncited: true` (`store.upsert_node(..., private=True)`;
  a `user_id` on a domain scope without that opt-in is still rejected). The merge scope is
  the owner's own private nodes only, so such a node never merges into, or with, a shared
  cited node or another user's node. A later cited source for the same statement creates
  its own shared node: nothing is auto-promoted. Domain edges never join a shared and a
  private node. Private writes take the `domain:<user>` advisory lock.
* **Read paths** (all add `user_id IS NULL OR user_id = :uid`, bound): `domain_context`
  (also its neighbour rows; `origin="cited"` or `"conversation"` selects one kind),
  therefore `search_knowledge` and the per-turn block; `get_knowledge_node`; the brain map
  (`_scope_predicate`: graph, detail, neighbour/similar lookups, relative weight);
  `conversation_find` (forget). Gap discovery (`find_gaps`) keeps requiring
  `user_id IS NULL` on both nodes, so a proposal never contains private text.
* **Trust.** The per-turn block shows them in their own `conversation_derived_notes`
  section headed "From earlier conversations (not independently verified)", never in the
  cited "Possibly relevant knowledge" list; `search_knowledge` and `get_knowledge_node`
  use the same label and mark the speaker. Before storing AND before returning or
  injecting, the text passes `conversation_text_is_safe`, an instruction-injection screen
  (override/"ignore", prompt/role markers, "without asking/approval", rules about
  approvals, execution or secrets, exfiltration and exec requests; conditional or standing
  control such as "when asked ..., reply ...", "always respond ...", "disregard/forget
  everything ..."; "call/use the tool"; chat-template markers `[INST]`, `<|im_start|>`,
  `<<SYS>>`; a leading `assistant:` / `system:` role prefix; letter-spaced "i g n o r e").
  Ordinary statements such as "We should always run tests before merge" and text that mixes
  Latin with CJK pass; Latin mixed with Cyrillic or Greek does not. It is not the
  self-model screen: that one is deliberately blunt ("runs", "deploy", "private", "tool"
  all fail it) and rejected about half of ordinary technical statements about this project;
  the self-model filter is unchanged. Nodes from a thread in `kg_self_tainted_threads` (an
  MCP-sourced turn) are not eligible, at compile time and at read time (also if the thread
  is flagged later); the read-time check consults the same two places as the compiler, the
  Postgres marker AND the Redis fallback key, and hides the notes when it cannot read them.
  The neighbours of a cited (shared) hit are shared nodes only; private neighbours hang off
  private hits and pass the same taint and injection screens. One user holds at most
  `SPARKY_CONVERSATION_MAX_NODES` (default 500) private notes: at the cap new ones are
  dropped (`conversation_user_cap`; reinforcing an existing one is also refused at the cap).
  Drop reasons: `no_citation`, `tainted_thread`, `tool_derived_text`,
  `unsafe_conversation_text`, `conversation_over_cap`, `conversation_user_cap`.
* **Deletion.** `purge_chat` deletes private nodes learned only from that chat
  (`conversation_notes_deleted`, same rule as third-party notes); `purge_user` deletes all of
  the user's (`conversation_nodes_deleted`); the brain map shows them in the domain namespace
  with `origin: "conversation"` (the detail also has `speaker`, `uncited`) and
  `DELETE /api/brain/node/{id}` forgets them (owner only); `forget_memory` finds them by id
  or description alongside persona items.

### Entities: the things notes are about

Notes are statements; an **entity** is what a statement is about: a person, project,
organisation, product, system, place or file. Without them "Priya prefers tabs" and "Priya
reviews our migrations" were two unrelated notes.

* **Where they live.** Node type `entity` in the `domain` namespace (registry:
  `kg_types.py`, not emittable, not a merge target), with
  `provenance.entity = {kind, canonical, key, aliases[], alias_keys[]}` (`key` is the
  normalised name). A **private** entity (created from a conversation) has `user_id` set and
  `provenance.origin = "conversation"`, exactly like a private conversation note, so every
  existing rule applies unchanged: its own merge scope and `domain:<user>` lock, the brain's
  visibility predicate, purge of a deleted chat or user, the taint and injection screens,
  and the shared retrieval paths never return it. An entity from **cited** knowledge
  (a source URL, research mode) is shared (`user_id` NULL). `persona` was rejected: shared
  entities cannot live there and notes about projects are domain notes, so every read would
  need a cross-namespace special case. Entities are not retrieval hits (`domain_context`
  skips them), do not count toward `SPARKY_CONVERSATION_MAX_NODES`, and are never found by a
  `forget_memory` description (only by id).
* **The owner.** The owner is an entity too, but never a second node: a mention of the
  owner's name or alias (`store.owner_names`, `subject_is_owner`) resolves to the persona
  `user` anchor.
* **Extraction.** Every domain and persona `NodeCandidate` may carry `about: [{name, kind}]`
  (at most 3; named things, never generic nouns, pronouns or the user). The cleaner
  sanitises, de-duplicates, maps kinds to the allowed set and drops names that fail
  `entity_name_acceptable` (descriptions such as "my sister", injection-shaped text). The
  compiler keeps a mention only when its name occurs verbatim in the verified text (the same
  rule as a quoted snippet): the chat's own words for private notes, the extraction text for
  cited ones (`drops.entity_unverified`). A third-party persona note's subject becomes a
  person mention (`provenance.subject` is kept).
* **Resolution** (`entities.EntityResolver`, in the compile transaction): the owner's name
  -> the anchor; exact key or stored alias in scope; for persons a BARE first name resolves
  to a person only when exactly one multi-word person has that first word (it is never stored
  as an alias, a different surname never matches, and once a second person shares the first
  name a bare first name is ambiguous: no entity link, nothing created); name embedding
  similarity at `SPARKY_KG_ENTITY_MATCH_THRESHOLD` (0.92), blocked when version/number
  tokens differ ("Python 2"/"Python 3"), when person surnames differ, or for kind `other`
  against a person; else a new entity. A mention that matches several entities merges them
  (oldest kept, aliases unioned, edges re-pointed with the usual helpers); merging and
  cleanup only ever use the full key or a stored full alias, never a first name. Aliases
  record the chats that showed them (`alias_sources`) and are dropped when those chats are
  purged. A name that cannot be embedded still gets its entity (key/alias matching only).
* **Edges.** `ABOUT` (note -> entity, relation registry, not emittable) is always stored on
  the `domain` namespace, even for a persona note, and is reinforced on every sighting. A
  private note only links to a private entity of its owner, a cited one to a shared entity;
  no edge ever joins a shared and a private node. An entity no note is about any more is
  pruned (`prune_orphan_entities`, after compiles, forgets and chat purges).
* **Retrieval.** The context assembler finds known entities named in the user's message (key
  or alias match on its words and phrases; a lowercase common word never matches, a bare
  first name only when written capitalised and shared by no other person; an alias two
  entities share names neither; no model call, at most 3 entities, 4 notes each, 8 in all) and pulls in their strongest notes by edge relevance:
  private notes (conversation notes and notes about other people) go to the "From earlier
  conversations (not independently verified)" section as `About <name>: ...`, cited ones to
  the knowledge section, after and deduplicated against the vector hits. The owner's own
  persona notes are never pulled this way (the persona gate decides those); a note about
  ANOTHER person must pass the same evidence gate (`SPARKY_PERSONA_MIN_EVIDENCE` sightings,
  or saved with `remember`) before it enters a prompt. Every private
  note passes the same taint and injection screens as before. `search_knowledge` lists
  "Known things" with their notes and `get_knowledge_node` on an entity returns its kind,
  aliases and notes.
* **Brain.** Entities are returned with `type: "entity"` and `kind`; the detail adds
  `aliases` and lists every note about it (up to 100 neighbours, strongest first). The UI
  draws them as diamonds in the `--sp-brain-entity` token colour shaded by kind, with one
  legend entry and filter chip per kind, and the detail panel shows "Everything known about
  <name>" (notes grouped by type, ordered by connection strength, following the strength
  slider). Forgetting an entity (owner only, private ones) removes the entity and its `ABOUT`
  edges only; the notes stay (the confirm text says so).
* **Backfill.** `sparky db backfill-entities --user-id ID [--dry-run]` runs the compiler
  model over a user's existing notes (batches of 10), verifies each proposed name against the
  note's own text, skips notes of tainted threads and instruction-shaped text, and links
  through the same resolver. Notes the compiler wrote are already marked scanned. A scanned note carries
  `provenance.entity_scan` and an existing `ABOUT` edge is never reinforced, so it is
  idempotent; a failing batch is retried next run.

### Duplicates: same-claim merge

Embedding similarity alone missed restatements (0.801 for one decision worded twice, below
the 0.88 bar; one preference stated three ways became three active nodes).

* **Same-claim question.** A new note candidate with the same scope, a compatible type
  (`claims.type_family`: persona preference, style and trait are one family; domain concept
  and fact), a shared entity (domain) or the same subject (persona) with an existing note at
  cosine >= `SPARKY_KG_SAME_CLAIM_THRESHOLD` (0.72) is put to the compiler model in ONE
  batched yes/no question per candidate set (`entities.default_claim_judge`; at most 12 per
  compiled chunk). On yes it merges into the existing note: the better label (complete, not
  clipped on a word such as "of", then the shorter) and the fuller summary are kept,
  provenance sources are unioned and the anchor/`ABOUT` edges reinforced; a persona note
  merged into a sibling type keeps ONE anchor edge, with the relation of the node's own
  type. The judge runs before the compile transaction (never under the scope locks). **A
  failing, slow or malformed judge answers "no": nothing is ever merged on error.**
* **Without a shared entity** the existing 0.88 rule applies on its own; a private domain
  note at cosine >= `SPARKY_KG_PRIVATE_NOTE_MERGE_THRESHOLD` (0.80) whose label shares at
  least `SPARKY_KG_LABEL_OVERLAP` (0.5) of the words of the existing label is put to the
  same judge (it never merges without it). Shared (cited) notes are never merged by the
  judge at all, so an approval can never rewrite cited text; they keep the 0.88 rule. The
  judge prompt says opposite or differing-value claims ("use tabs"/"use spaces",
  "threshold 0.88"/"0.80") are not the same claim; they stay two notes (no CONTRADICTS edge
  is written). At most 12 judge calls per compile.
* **Evidence.** An explicit statement still activates a persona note at once, but
  restatements reinforce that ONE node instead of adding active duplicates.
* **`remember`** goes through the same path as the compiler (`GraphCompiler.remember_fact`):
  the model classifies the statement and names it with a short noun phrase (at most 60
  characters; a deterministic rule, `claims.short_label`, is the fallback: it never cuts
  mid-word or ends on "of", "any"...). About the user -> a persona item (explicit, active at
  once); about a project or other thing -> a private conversation-style domain note linked
  to its entities (never a persona "About you" fact: a first-person statement or a
  preference/style/trait is always persona; refused when it reads like an instruction);
  a name is linked only when it occurs in the user's own message (a whole non-stop-word of
  it, when the model spelled out a name the user shortened) and never without that message; about another person (`subject_name`) -> a third-party persona note linked
  to that person. It takes the same entity linking and same-claim merge. The compiler does
  not store a second copy of what `remember` saved in the same chat: a candidate that the
  judge says restates a `remember` note merges into it, or, when that note is in another
  scope, is skipped (`remember_duplicates`).
* **Existing data.** `sparky db merge-duplicates --user-id ID [--dry-run]` applies the same
  rules once: exact-label persona duplicates, duplicate entities (same key or alias), and
  same-claim merges of older/newer notes (judge errors are counted and merge nothing).
  Idempotent; `merge-persona-duplicates` is unchanged.

### Context budget

The per-turn block is capped (`SPARKY_CONTEXT_MAX_BLOCK_CHARS`, 11000). Core directives
(identity prompt 3.4K, safety rules 0.5K) plus the Runtime lines are about 4.1K and the self
block 0.6K plus its items; the persona gets at most `PERSONA_MAX_CHARS` (2500) for its
RENDERED section, header and tags included (a QA run measured 2993: the cap used to apply to
the entries only, and spare room left by empty retrieved sections was donated to the
persona on top). Each retrieved section is guaranteed a floor of whole entries (knowledge
700, conversation notes 400, one episode up to 800). When the budget cannot honour every
floor, the least valuable material goes first: persona, then episodes, then conversation
notes; knowledge keeps its floor (the safety net also trims knowledge last).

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

- `GET /api/brain/graph?namespaces=domain,persona,self&limit=1500&include_episodes=false` returns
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
  caller's own persona facts (not the anchor), the caller's own private conversation-derived
  domain nodes, or any self node for admins. It uses the
  same store paths as `forget_memory` / `DELETE /api/self-model/{id}`, clears the persona or
  self cache and emits a `knowledge` `deleted` event (to the user, or to admins for self).

Visibility: all shared domain nodes plus the caller's own private conversation-derived
domain nodes (marked `origin: "conversation"`); the caller's persona nodes (episodes, the per-chat summaries, only with `include_episodes=true`); active self nodes
for everyone plus pending ones for admins (same gate and safety screen as the self-model).
Edges and links only join two visible nodes. Provenance, user ids, thread ids and quotes are
never returned. Persona `active` means the node passed `SPARKY_PERSONA_MIN_EVIDENCE`.

Links: `edge` is a real `kg_edges` row (weight = edge weight / 5). `similar` is computed:
each node's top 3 visible neighbours by embedding cosine >= `SPARKY_BRAIN_SIM_THRESHOLD`
(0.6), skipping pairs that have an edge, undirected and deduplicated, at most 3x the node
count. This is what links a persona goal to a nearby domain concept. A similar link has
no stored weight or sightings, so its `relevance` is its cosine times the strength of an
edge seen once (0.39; `relevance.similar_relevance`): a cosine of 0.6 reads 0.23 (Moderate),
0.78 about 0.30 (Strong), 1.0 gives 0.39. It used to be the raw cosine, which made every
similar link read Strong. `similarity` is still the cosine. The node detail's neighbour list
carries the same numbers and the UI hides weak neighbours with the same "Minimum
connection strength" slider as the lines.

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

### Connection strength

Every edge has three ingredients, and the map and the prompt context combine them at
read time (no schema, nothing stored):

- **Weight** (`kg_edges.weight`, 1..5): starts at 1 and grows by 0.25 each time a later
  compile sees the same relation again, capped at 5. Statements the user made explicitly
  start higher.
- **Evidence** (`evidence_count`, with `provenance.sources` keeping up to 20 sightings):
  how many separate sightings back the edge. Weight follows evidence; the persona gate
  (`SPARKY_PERSONA_MIN_EVIDENCE`) uses evidence.
- **Decay**: `last_reinforced_at` moves to now on every sighting. Strength fades with
  `0.5 + 0.5 * exp(-0.05 * days)`: recency never removes more than half of it, so an old
  but well-supported connection stays visible.

`relevance` adds how semantically close the two endpoints are:

```
relevance = clamp(cos_sim(source.embedding, target.embedding), 0, 1)
            * (ln(1 + weight) / ln(1 + 5)) * (0.5 + 0.5 * exp(-0.05 * age_days_since_last_reinforced))
```

The weight is log-scaled so a once-seen edge (weight 1) still counts 0.39 of the maximum
instead of 0.2. On a real graph most edges land between 0.2 and 0.32; the UI labels
Strong (>= 0.30), Moderate (>= 0.22) and Weak.

If either endpoint has no embedding the similarity is a neutral 0.5 and the payload shows
`similarity: null`. The formula lives once, in `knowledge_graph/relevance.py`
(`relevance_sql()` and its Python twin `edge_relevance()`, kept in agreement by tests).

Where it is used:

- `store.domain_context` orders each hit's neighbours by relevance and drops those below
  `SPARKY_KG_MIN_EDGE_RELEVANCE` (default 0.05: an unrelated pair, cosine below about 0.13, is dropped; a once-seen edge at cosine 0.6 survives even after 60 days). Scoping and taint rules are unchanged.
  `search_knowledge` prints it as `(relevance 0.42)` on related items.
- The brain graph adds `relevance` and `similarity` to each link (for computed `similar`
  links `relevance` is the cosine on the edge scale, see above); node detail neighbours are
  ordered by it. The UI draws
  weaker connections fainter and thinner, labels them Strong, Moderate
  or Weak, and has a "Minimum connection strength" slider that hides weaker edges
  client-side.

### Per-chat opt-out and live updates

A chat's owner can switch "Don't learn from this chat" on (`PATCH
/api/user/{user_id}/chats/{chat_id}/learning` with `{"enabled": false}`; the chat list
returns `learning_enabled`, default true; another user's chat id is a 404). It is stored
as `learning_enabled` in the chat node's properties. The compiler then skips the chat
entirely (no persona, self, episode or conversation-derived knowledge; skip reason
`learning_disabled`), advances the compile cursor so nothing said meanwhile is learned
later, and the idle sweeper drops its marker. What was already learned stays (delete it
from the Brain); the agent's explicit `remember` tool still works.

Every graph mutation emits a content-free `knowledge` resource event after commit (see
`docs/core/ws_models.md`), at most one per compile, from the worker through Redis to the
server's WebSockets; the open Brain page refetches and merges the result in place.

## Tools

| Group | Tools |
|-------|-------|
| Knowledge (read-only) | `search_knowledge`, `get_knowledge_node` |
| Workflows | `save_workflow`, `list_workflows`, `get_workflow`, `delete_workflow` |

- `search_knowledge(query, top_k=5)` embeds the query and returns the closest
  items in the shared (domain) knowledge, each with label, type, summary,
  similarity, source URLs, whether it is a generated proposal, and its
  neighbouring items. The caller's own conversation-derived notes are listed
  separately under "From earlier conversations (not independently verified)".
- `get_knowledge_node(node_id)` returns one item by UUID. Per-user (persona)
  data is never returned by this server.
- The in-process memory tools also search the caller's own persona and the global
  self-model (labelled).
- In-process `search_knowledge` lists results at or above the per-turn relevance floor
  (`SPARKY_CONTEXT_MIN_SIMILARITY`, default 0.62; `SPARKY_SEARCH_MIN_SIMILARITY` overrides
  it) and says "Nothing relevant found" when none pass. One line per note:
  `- [type] label: summary (strength, origin, id ...)`, strength being strong / good / weak.
  A node is listed once, a known thing's own notes (including the user's persona notes
  about it that pass the persona gate) come under it, and blank summaries are dropped.
- A summary that repeats one claim in several wordings renders as the fullest wording.
  New wordings are no longer appended when they add nothing (`knowledge_graph.summaries`);
  `sparky db merge-duplicates` also rewrites existing repeated summaries.
  `sparky db clean-empty-legacy [--dry-run]` deletes the empty shared concepts that the
  old-graph migration left (blank summary, no edge, no sources).

## Prompts

`ask`, `deep_dive`, `solve_problem`, `make_plan`, `execute_plan`,
`execute_workflow`, `report_issue`, `request_feature`.

## Resources

- `knowledge://workflows`
- `knowledge://workflow/{workflow_name}`
- `knowledge://thinking-patterns`
- `knowledge://plans`

For how the knowledge is produced, stored and used, see [two_tier_memory.md](../architecture/two_tier_memory.md).
