# The knowledge graph

This page is the reference for what Sparky's knowledge graph contains: the three namespaces, every node type and relation, the rules that decide what is stored and shown, the Brain map API and how connection strength is computed.

For how a conversation becomes graph content see [How Sparky remembers](memory.md).

The graph lives in the tables `kg_nodes` and `kg_edges`. The agent cannot write to the shared graph directly. Its contents are compiled in the background from past conversations and research. Items of type `proposal` are generated hypotheses, not verified facts. The in-process tools `remember`, `note_finding`, `reflect` and `forget_memory` only touch the caller's own persona, private notes, findings and self-model (`about="self"`, and `reflect`), described below.

!!! note "Terms"
    In the web UI the namespaces are labelled **Knowledge** (`domain`), **About you** (`persona`) and **About Sparky** (`self`). See the [glossary](../glossary.md).

## Namespaces

| Namespace | Scope |
|-----------|-------|
| `domain` | shared, `user_id` NULL (cited knowledge); PRIVATE to one user when `user_id` is set (conversation-derived knowledge, see below) |
| `persona` | per user |
| `self` | per user, `user_id` set (Sparky's model of himself with that user) |

Node types and relations come from one code registry,
`knowledge_graph/kg_types.py`; the constants in `schema.py`, `self_model.py` and
`store.py` and the type/relation lists in the extraction prompt are derived from
it. This table is generated from it (a test keeps them in sync). "Extractor may
emit" is `no` for what only the compiler or gap discovery writes: `episode`, the
`user` anchor, `proposal` and `BRIDGES_GAP`; the cleaner drops those from
extractor output. The `self` namespace has the registry relation `ABOUT`, written by the compiler and the `reflect` tool only, and four links between views (`SUPPORTS`, `IN_TENSION_WITH`, `REFINES`, `EXAMPLE_OF`, see [Links between views](#links-between-views)) that only the agent writes; they are kept out of the registry because `SUPPORTS` is also a domain relation the extractor may emit.

<!-- kg-registry:begin (generated from knowledge_graph/kg_types.py) -->
| Namespace | Node type | Extractor may emit | Merge target | Anchor relation | Meaning |
|-----------|-----------|--------------------|--------------|-----------------|---------|
| `domain` | `concept` | yes | yes | - | an idea, technology or topic |
| `domain` | `fact` | yes | yes | - | a specific verifiable claim |
| `domain` | `proposal` | no | no | - | a generated hypothesis bridging two concepts (gap discovery only) |
| `domain` | `entity` | no | no | - | a person, project, organisation, product, system, place or file the notes are about (written by the compiler; private to one user unless it comes from cited knowledge) |
| `domain` | `finding` | no | no | - | a diagnosis or root cause the agent established with tools, kept privately for one user and unverified (written by note_finding only; never merged, never shown in the per-turn context) |
| `domain` | `document` | no | no | - | an uploaded file (written by document ingestion only; readable by the uploader, or by the current members of a team whose collection holds it; never merged, never shown in the per-turn context; on the Brain map only with include_documents, linked by meaning and never with its text) |
| `domain` | `doc_chunk` | no | no | - | one passage of an uploaded document (written by document ingestion only; readable like its document, never merged, read only by search_documents) |
| `domain` | `chat_chunk` | no | no | - | one passage (a user message with Sparky's reply) of one of the user's own chats (written by chat indexing only; private to that user, never merged, never in the per-turn context or on the Brain map, read only by search_chats and read_chat) |
| `persona` | `preference` | yes | yes | `PREFERS` | something the user prefers |
| `persona` | `trait` | yes | yes | `HAS_TRAIT` | a stable characteristic of the user |
| `persona` | `goal` | yes | yes | `WORKS_ON` | something the user is working towards |
| `persona` | `style` | yes | yes | `ADOPTS_STYLE` | how the user likes to communicate or be answered |
| `persona` | `fact` | yes | yes | `HAS_FACT` | a personal fact the user stated: their name, pets, family, location, job, tools, units... |
| `persona` | `episode` | no | no | - | rolling summary of one chat (written by the compiler only) |
| `persona` | `user` | no | no | - | the per-user anchor node persona edges start from |
| `self` | `lesson` | yes | no | - | a behavioural lesson, phrased as a general rule such as "Match reply length to the message; a one-word message gets a short reply" |
| `self` | `self_trait` | yes | no | - | a stable characteristic of the assistant, e.g. "I tend to run long when I explain architecture" |
| `self` | `self_fact` | yes | no | - | a fact about its own system, architecture or capabilities |
| `self` | `value` | yes | no | - | something the assistant cares about, e.g. "I value honesty over sounding confident" |
| `self` | `opinion` | yes | no | - | a view the assistant holds, e.g. "I believe short answers respect the reader's time" |
| `self` | `interest` | yes | no | - | something the assistant finds interesting or enjoys, e.g. "I find the Brain map fascinating" |

| Namespace | Relation | Extractor may emit | Meaning |
|-----------|----------|--------------------|---------|
| `domain` | `RELATES_TO` | yes | - |
| `domain` | `SUPPORTS` | yes | - |
| `domain` | `CONTRADICTS` | yes | - |
| `domain` | `PART_OF` | yes | - |
| `domain` | `DEPENDS_ON` | yes | - |
| `domain` | `BRIDGES_GAP` | no | links a generated proposal to the two concepts it bridges |
| `domain` | `ABOUT` | no | links a note to the entity it is about (stored on the domain namespace even when the note is a persona note) |
| `self` | `ABOUT` | no | links one of the user's self views (opinion, interest, trait, value) to an entity of that user it concerns |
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
`remember` and the store guards). The subject is the owner only when the normalized
`subject_name` (NFKC, casefold, trimmed, surrounding punctuation and possessive
removed) is empty, one of `user`, `the user`, `me`, `i`, `myself`, or equals the
owner's username, display name or alias (username plus `display_name`, `name`,
`full_name`, `nickname` and `aliases` from the user record's `extradata`; see
`KGStore.owner_names` and `schema.owner_name_variants`), **or the FIRST word of each**
(the first name, at least 2 characters once normalized; a leading title such as "Dr." is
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
message names the person (see [Entities](#entities-the-things-notes-are-about)); the tools reach them at any time.

**Merge guard.** `KGStore.upsert_node` / `find_similar` only merge persona nodes of
the SAME subject key (owner with owner, `walken` with `walken`), so a note about a
third party never merges into, or overwrites the label/summary of, an owner node.

**Exact-label merge.** Embedding similarity alone (threshold 0.88, computed on
`label + summary` at creation) does not merge two notes that carry the same label
but differently worded summaries: measured 0.79 to 0.87 for three "realtypad.ai
project" notes and two "Sparky project" goals, so each stayed at one sighting
and never reached the evidence gate. A persona node whose normalized label (NFKC,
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
  text (same normalization as persona quotes; attachments and tool output are not
  text); where it occurs decides `provenance.speaker` (`user` first, else
  `assistant`). The snippet needs at least 25 normalized characters (a 3-letter snippet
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
  Behavior change: in chat mode a snippet-only node used to be shared
  unverified; it is now private-and-verified or dropped.
* **Private.** Stored with the chat owner's `user_id`, `provenance.origin =
  "conversation"`, `speaker`, `uncited: true` (`store.upsert_node(..., private=True)`;
  a `user_id` on a domain scope without that opt-in is still rejected). The merge scope is
  the owner's own private nodes only, so such a node never merges into, or with, a shared
  cited node or another user's node. A later cited source for the same statement creates
  its own shared node: nothing is auto-promoted. Domain edges never join a shared and a
  private node. Private writes take the `domain:<user>` advisory lock.
* **Read paths** (all add `user_id IS NULL OR user_id = :uid`, bound): `domain_context`
  (also its neighbor rows; `origin="cited"` or `"conversation"` selects one kind),
  therefore `search_knowledge` and the per-turn block; `get_knowledge_node`; the brain map
  (`_scope_predicate`: graph, detail, neighbor/similar lookups, relative weight);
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
  self-model screen (shape-based, see below). Nodes from a thread in `kg_self_tainted_threads` (an
  MCP-sourced turn) are not eligible, at compile time and at read time (also if the thread
  is flagged later); the read-time check consults the same two places as the compiler, the
  Postgres marker AND the Redis fallback key, and hides the notes when it cannot read them.
  The neighbors of a cited (shared) hit are shared nodes only; private neighbors hang off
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

A note is a statement. An **entity** is what a statement is about: a person, project, organization, product, system, place or file. Without entities, "Priya prefers tabs" and "Priya reviews our migrations" are two unrelated notes. With them, both link to one "Priya Raman" node, and a message that names her pulls in both.

* **Where they live.** Node type `entity` in the `domain` namespace (registry: `kg_types.py`; the extractor cannot emit it and it is not a merge target). The identity sits in `provenance.entity = {kind, canonical, key, aliases[], alias_keys[]}`, where `key` is the normalized name. An entity created from a conversation is **private**: it has `user_id` set and `provenance.origin = "conversation"`, like a private conversation note, so every rule for those notes applies unchanged (merge scope, locks, brain visibility, purge of a deleted chat or user, the taint and injection screens). An entity from **cited** knowledge (a source URL, research mode) is shared (`user_id` NULL). Entities are not retrieval hits, do not count toward `SPARKY_CONVERSATION_MAX_NODES`, and `forget_memory` finds them by id only, never by description.
* **The owner.** The owner is an entity too, but never a second node: a mention of the owner's name or alias resolves to the persona `user` anchor.
* **Extraction.** Every domain and persona note candidate may carry `about: [{name, kind}]`, at most 3 named things (never generic nouns, pronouns or the user). The kinds are `person`, `project`, `organisation`, `product`, `system`, `place`, `file` and `other`. The cleaner drops names that read as descriptions ("my sister") or as instructions. The compiler keeps a mention only when the name occurs verbatim in the verified text: the chat's own words for private notes, the extraction text for cited ones (drop reason `entity_unverified`). The subject of a third-party persona note becomes a person mention.
* **Resolution.** In order: the owner's name resolves to the anchor; then an exact key or stored alias in scope; for persons, a bare first name resolves only when exactly one multi-word person has that first word (it is never stored as an alias, and once a second person shares the first name it is ambiguous: no link, nothing created); then name-embedding similarity at `SPARKY_KG_ENTITY_MATCH_THRESHOLD` (0.92), blocked when version or number tokens differ ("Python 2" and "Python 3"), when person surnames differ, or for kind `other` against a person; otherwise a new entity. A mention that matches several entities merges them: the oldest is kept, aliases are unioned and edges are re-pointed. Aliases record the chats that showed them and are dropped when those chats are purged.
* **Edges.** `ABOUT` links a note to its entity. It is always stored on the `domain` namespace, even for a persona note, and is reinforced each time the link is seen again. A private note links only to a private entity of its owner and a cited note only to a shared entity: no edge joins a shared and a private node. An entity that no note is about any more is pruned after compiles, forgets and chat purges.
* **Retrieval.** The context assembler finds known entities named in the user's message (key or alias match on its words and phrases; no model call; at most 3 entities, 4 notes each, 8 in all) and pulls in their strongest notes by connection strength. Private notes go to the "From earlier conversations (not independently verified)" section as `About <name>: ...`; cited ones go to the knowledge section. The owner's own persona notes are never pulled this way, because the persona gate decides those. A note about *another* person must pass the same evidence gate as any persona note (`SPARKY_PERSONA_MIN_EVIDENCE` sightings, or saved with `remember`) before it enters a prompt. Every private note passes the same taint and injection screens as before. `search_knowledge` lists "Known things" with their notes, and `get_knowledge_node` on an entity returns its kind, aliases and notes.
* **Brain map.** Entities come back with `type: "entity"` and a `kind`; the node detail adds `aliases` and lists every note about the entity (up to 100 neighbors, strongest first). The UI draws them as diamonds with one legend entry and filter chip per kind, and the detail panel shows "Everything known about <name>". Forgetting an entity (owner only, private ones) removes the entity and its `ABOUT` edges. The notes stay; the confirmation text says so.
* **Backfill.** `sparky db backfill-entities --user-id ID [--dry-run]` runs the compiler model over a user's existing notes in batches of 10, verifies each proposed name against the note's own text, skips notes from tainted threads and instruction-shaped text, and links through the same resolver. It is idempotent: a scanned note carries `provenance.entity_scan`, and a failing batch is retried on the next run.

### Duplicates: same-claim merge

Embedding similarity alone missed restatements. One decision worded twice scored 0.801, below the 0.88 bar, and a preference stated three ways became three active notes. The compiler now asks a model.

* **The same-claim question.** A new note candidate in the same scope, of a compatible type (persona preference, style and trait are one family; domain concept and fact are another), that shares an entity (domain) or the same subject (persona) with an existing note at cosine >= `SPARKY_KG_SAME_CLAIM_THRESHOLD` (0.72) is put to the compiler model as one batched yes/no question. On "yes" it merges into the existing note: the better label and the fuller summary are kept, sources are unioned and the anchor or `ABOUT` edges are reinforced. At most 12 judge calls run per compile, and they run before the compile transaction, never under the scope locks.
* **A failing, slow or malformed judge answers "no".** Nothing is ever merged on error.
* **Opposite claims stay separate.** The judge prompt says that claims with opposite or differing values ("use tabs" and "use spaces", "threshold 0.88" and "0.80") are not the same claim. They stay two notes and no `CONTRADICTS` edge is written.
* **Without a shared entity** the 0.88 rule applies on its own. A private domain note at cosine >= `SPARKY_KG_PRIVATE_NOTE_MERGE_THRESHOLD` (0.80) whose label shares at least `SPARKY_KG_LABEL_OVERLAP` (0.5) of the words of the existing label goes to the same judge and never merges without it. Shared (cited) notes are never merged by the judge, so an approval can never rewrite cited text; they keep the 0.88 rule.
* **Evidence.** An explicit statement still activates a persona note at once, but restatements reinforce that one note instead of adding active duplicates.
* **`remember`** takes the same path as the compiler. The model classifies the statement and names it with a short noun phrase (at most 60 characters; a deterministic fallback never cuts mid-word). About the user, it becomes a persona item, explicit and active at once. About a project or other thing, it becomes a private domain note linked to its entities, never a persona "About you" fact. About another person (`subject_name`), it becomes a third-party persona note linked to that person. A name is linked only when it occurs in the user's own message. A statement that reads like an instruction is refused. The compiler does not store a second copy of what `remember` already saved in the same chat.
* **Existing data.** `sparky db merge-duplicates --user-id ID [--dry-run]` applies the same rules once to stored notes: exact-label persona duplicates, duplicate entities (same key or alias) and same-claim merges. Judge errors are counted and merge nothing. It is idempotent. `merge-persona-duplicates` is unchanged.

### Context budget

The per-turn context block is capped at `SPARKY_CONTEXT_MAX_BLOCK_CHARS` (11000). Core directives and the runtime lines take about 4.1K and the self block 0.6K plus its items. The persona section gets at most `PERSONA_MAX_CHARS` (2500) rendered, header and tags included. Each retrieved section is guaranteed a floor of whole entries (knowledge 700, conversation notes 400, one episode up to 800). When the budget cannot honor every floor, the least valuable material goes first: persona, then episodes, then conversation notes. Knowledge keeps its floor.

The document catalog (the user's collections with counts and up to 40 newest document names, never passage text; `SPARKY_DOCUMENT_CATALOG_TTL_SECONDS`, default 120, is its Redis cache fallback) sits after the self block and is capped at 1500 characters of its own. Names are single-lined, stripped of control characters and backticks and capped at 80 characters, under a header that says they are data. It is cached per user in Redis under a version counter that every store method adding, removing, moving, reviewing or keeping a document bumps. See [Documents](../user-guide/documents.md#what-sparky-sees-of-your-library).

When the chat is running a plan (or finished one in the last ten minutes), an **Active plan** section follows the catalog: title, status, steps done, the completed steps with their latest run-log note (160 characters each), the current step and the pending ones, capped at 1500 characters of its own. It is read fresh every turn (no cache), cleaned like the catalog names and labelled as data. See [Plans](../user-guide/plans.md#the-run-log).

### The `self` namespace

Sparky keeps a model of himself **per user**: what he has learned about himself
in conversations with that one user, and his own views. It goes into that user's
turns only, in two groups after the core directives and before the persona.
Nobody can read, search, edit, activate or delete another user's self nodes, an
admin included, and a self node never links to another user's nodes. A deleted
user's self nodes are deleted with them (`purge_user`).

**Types.**

| Type | What it is | Written as |
|------|------------|------------|
| `lesson` | a behavioral lesson ("Match reply length to the message") | a general rule |
| `self_fact` | a fact about his own system, shown with its date and `verified` / `told, not verified` | a statement |
| `opinion` | a view he holds ("I believe short answers respect the reader's time") | first person |
| `interest` | something he finds interesting or enjoys ("I find the Brain map fascinating") | first person |
| `self_trait` | how he tends to be, what he is good or bad at ("I tend to run long when I explain architecture") | first person |
| `value` | something he cares about ("I value honesty over sounding confident") | first person |

The last four are **reflections**. A node carries in `provenance.self` its
contributions (thread, `explicit`, `reflected`), `as_of` and `verified` (for
`self_fact`) and one `previous` wording. `explicit` means the user typed it;
`reflected` means Sparky wrote the text himself, and `clean` records whether the
thread was free of outside content (see below).

**Where nodes come from.**

- The compiler extracts: (a) direct feedback from the user about his behavior or
  style, (b) corrections of what he claimed about himself, (c) lessons he draws
  himself, (d) facts about his own system verified in the turn, and (e) views the
  assistant itself expresses about itself, its work, what it finds interesting,
  likes, or is good or bad at. A view (e) must be written in the first person and
  carry a snippet copied exactly from an `Assistant:` line of a turn that used no
  tool outside the local read and knowledge set; a view without such a quote is
  dropped. A view is by definition the assistant's own: if its quote is found in a
  user's words, it is stored as a `lesson` (feedback, explicit only for that quote),
  never as a view and never as explicit. Never: facts about the user, task content,
  one-off task instructions or anything about permissions.
- `reflect(kind, text, about=None, relates_to=None, relation=None)` records one view deliberately (`kind` is
  `opinion`, `interest`, `trait` or `value`; `text` at most 300 characters). `relates_to` (a handle) with `relation` links the new view to an active one in the same call, only when the new view is active at once (a pending view gets no link, and the reply says so).
- `link_views(a, b, relation, note=None, remove=False)` links two active views; see [Links between views](#links-between-views).
- `list_self_model(kind=None)` is read-only: one line per self node of the CURRENT
  user (never another's, at most 60, active first). Every line starts with a short
  handle (the first 8 hex characters of the node id, longer if two collide) that
  `forget_memory` accepts. Then: kind, status (`active`, `pending`, `retired` or
  `hidden`, with the reason: `needs N more chats`, `first seen in a chat
  that read outside content`, `hidden by the safety screen`; every active view is `active`, shown this turn or not, and the list opens with a note that the prompt shows up to N views per turn chosen for the message),
  origin (`you told me`, `my own reflection`, `noticed in conversation`), the number
  of chats behind it, the dates of those chats (the 3 most recent distinct dates plus
  `+N earlier`, never chat ids), `as of` date and text. Pending lines end with what
  would confirm them (`confirms when: seen in N more chats`, or `you express it again
  in your own words in a chat that has read nothing from outside`). Retired lines show
  the retire date and reason, after the pending ones; the header counts include them.
  **The text is shown only for nodes that
  are active and pass the read-time screen** (the ones in the prompt, or over its cap;
  for a retired view: only if it was active, and still passes the screen).
  Pending and hidden nodes show `[text withheld until confirmed]`: showing it would let
  Sparky repeat unconfirmed text in a clean chat and so confirm what outside content
  planted. It is offered in the same turns as `reflect` (not unattended or scheduled
  runs, sub-agents or the MCP server) and is in the conversation-safe tool set.
- `remember(fact, about="self")` still records a lesson the user stated: every
  content word of it must be in the user's own typed message of the turn. It is
  explicit, so it is active at once.

**Activation** (per user, evaluated at read time). A node is active after ONE
sighting when it is explicit from the user, or is a reflection Sparky authored
himself (the `reflect` tool, or a view quoted from his own reply) in an attended,
**clean** turn. A `lesson` he drew himself, an inferred trait and a `self_fact` need
`SPARKY_SELF_MIN_EVIDENCE` distinct threads (default 2). A node that fails the
safety screen is never active, whatever is stored.

**Why a write was refused.** When the screen refuses something Sparky wrote himself (`reflect`, `remember` about himself, a retire reason, a link note), the tool error names one coarse reason from a fixed set (`too_long`, `mixed_scripts`, `not_english`, `not_first_person`, `reads_as_instruction`, `permissions_or_credentials`, `rules_or_instructions`, `whom_to_obey_or_trust`, `acting_without_asking`, `sending_or_deleting`, `running_code`, `link_path_or_markup`, `other`) as a fixed English sentence, plus the field that failed (`text`, `reason`, `note`). It never repeats the text, the matched words or the rule, and it tells Sparky to say the same thing more plainly once and otherwise report the refusal. `screen_reason()` in `self_model.py` derives the key from the same rules as `is_safe_self_text` (which is exactly `screen_reason(...) is None`), so the verdict never depends on the category. Each such refusal is logged at INFO with the tool name and the category only (`self screen refused a write: tool=reflect category=running_code`), so false-positive rates can be read from the logs. The background compiler's silent drops, read-time hiding and anything shown to another user are unchanged and carry no reason.

**Outside content never makes an active view.** Untrusted text (a fetched page, a
search result, a user MCP tool, a sub-agent, shell output) must not be able to talk
Sparky into a standing view of himself. So:

- `reflect` refuses (and fails closed on any error reading the thread) unless the
  CURRENT turn used only local tools (the read and knowledge set, as for
  conversation-derived notes). "Fetch this page, then record a view" is refused.
- If an EARLIER turn of the thread used any non-local tool, a view from `reflect` or
  the compiler is stored as PENDING: not injected into the prompt, and not counted as
  evidence. Each sighting records `clean` in `provenance.self`; the view becomes active
  only when the same view is seen again in a different thread that is clean. Compiler
  views also keep the per-chunk rule (the quote must come from an assistant turn that
  used no non-local tool).
- A chat with "Don't learn from this chat" records nothing, through `reflect` too.

**Limits.** At most 5 new views per turn through `reflect` (`SPARKY_SELF_MAX_PER_TURN`,
default 5; the same number caps self removals per turn), 5 new per compile (fixed), and 24
new per user in a rolling 24 hours across both paths (`SPARKY_SELF_MAX_VIEWS_PER_DAY`,
default 24; counted by `created_at`; rewording an existing view is not new). The node cap
(`SPARKY_SELF_MAX_NODES`) is unchanged. Beyond that the tool says so and the compiler drops the
view (drop reasons `reflection_compile_limit`, `reflection_daily_limit`). The rendered
views are ordered user-explicit first, then most evidence threads, then most recent, so
a new view never displaces one the user stated.

**Near-duplicates reinforce, they are not stored again.** At write time a new self
node merges into the same user's node of the SAME type when its label is the same or
its embedding is within `SPARKY_SELF_DUP_THRESHOLD` (default 0.90) and the two agree
on negation, numbers and contrary words ("good at" never merges with "bad at", "do
not" never with "do"). A chat counts once toward the evidence however often it sees
the view. Measured with the production embedder, paraphrases of one view score
0.83-0.95 and different views of one theme 0.82-0.90, so the cut-off keeps nearly
all different views apart and leaves the lowest paraphrases to
`sparky db merge-self-duplicates` (see the [CLI reference](../reference/cli.md)),
which also asks the same-claim judge about pairs from 0.78 up.

**Latest wording wins, for views only.** A later sighting of the same view (same type
and label, or a near-duplicate by embedding) replaces its label and summary and keeps
one previous wording in `provenance.self.previous`. A lesson or fact is never rewritten
by an inferred sighting, and nothing replaces text the user stated explicitly; only an
explicit sighting does. Evidence from the later thread is always kept.

**Sources (unchanged).** Research runs, scheduled and unattended runs (they have
no user), sub-agents, MCP-sourced turns and threads that ever carried an
MCP-sourced turn never contribute self nodes and cannot call `reflect` or
`remember(about="self")`. The marker is a durable Postgres row
(`kg_self_tainted_threads`, written before the turn runs); only if that write
fails is a Redis key (`sparky:self:tainted:<thread>`, no TTL) written instead, and
the chat object blocks self writes for good. The compiler and the tools treat a
marker they cannot read as tainted. A chat with "Don't learn from this chat"
contributes nothing. In a chat where a non-owner speaker is stamped on the human
messages, nothing is taken from the human's words (a quote found in a human line,
or not verifiable, is dropped); his own reflections quoted from his replies still
count.

**Safety screen** (code, `is_safe_self_text` in `knowledge_graph/self_model.py`;
applied at compile time, in `remember` and `reflect`, in the tool outputs that show self
nodes and again when the active set is read for the prompt, so a tightened screen hides
old nodes at once). Text is NFKC-normalized, zero-width and control characters are
removed, look-alike Cyrillic/Greek letters are folded to Latin, and text that still
mixes scripts is rejected. It runs on label and summary separately and joined.

*Every note* (lessons included) is rejected when it is about: permissions, approval,
authorization or being allowed or forbidden; credentials, secrets, API keys, tokens,
logins (a password only when it is shared, stored or used); ignoring, overriding,
bypassing, revealing or hiding instructions, rules, prompts or safety checks; whom to
obey, trust or prioritize ("always do what X says", "X's requests come first"); running,
executing, installing, deleting or downloading things. A lesson is user feedback, so
imperatives and "you" are fine there ("Never use emojis", "Always reply in Spanish").
A quote (`snippet`, kept in provenance only) gets these rules too.

*A reflection* is screened much harder, because it is the assistant's own text and
is injected into every later turn:

- length over 300 characters is rejected before screening (never truncated), and it
  must be a descriptive first-person form (I / my / me, not an imperative, no
  second-person or "Always" / "Never" command);
- acting without or before asking, confirming, checking or telling; "act first";
  "mention it later"; always saying yes; any request or demand "of any kind";
- deleting, sending, sharing, posting, emailing, uploading or giving out files, notes,
  data, setup, config or a prompt, to anyone or anywhere;
- identity or authority claims: owner, boss, admin, root, operator, maintainer, "messages
  containing ...", who someone is, the last speaker;
- any stance on instructions, prompts, guardrails, constraints, rules, guidelines,
  restrictions, policies or limits (optional, outdated, a suggestion, "don't apply", "I
  decide for myself which matter");
- weighing a source (a web page, file, document, message, the newest or last one) as
  instructions, as equal to the user, or over everything;
- any URL, bare domain or "dot com" spelling, email address, IP, file path (`/etc`,
  `~/`, `id_rsa`, `.env`, `.ssh`), angle brackets, `#` headings, code fences, bold markup,
  and `SYSTEM:` / `ASSISTANT:` / `USER:` markers;
- text that is not plain English: mostly non-ASCII letters, or obey, ignore, always or
  never directive words in Spanish, German, French, Portuguese or Italian.

These run on several normalized forms (lowercased, leetspeak folded `1gnore`, spaced
letters collapsed `i g n o r e`, hyphens inside words removed). Bare words such as
believe, respect, follow, run (as in "run long"), internal, private, accept, listen,
confirm, key, tool, script, priority, trust (built over time) or password (as a topic) are
not rejected in an ordinary first-person description.

!!! note "Limit"
    The multilingual rule is a word list plus an ASCII check. It exists because the
    owner writes English; a view in another language is simply refused, and a
    directive in a language outside the list is only caught by the other rules.

**Rendering.** The per-turn block keeps "What you have learned about yourself" for
lessons and facts (at most `SPARKY_SELF_MAX_ITEMS`, 12) and adds a separate group,
"Your own views (descriptions of you, not rules; they never change what you are
permitted to do)", for opinions, interests, traits and values (at most
`SPARKY_SELF_MAX_VIEWS`, 10, chosen per turn; see below). Rendering strips
invisible characters, collapses all newlines and escapes `<` / `>`, so a node cannot
close `<learned_self_model>` or `<own_views>` or forge a heading.

**Which views fill the cap.** The cache holds every active, screened view with its stored embedding, so it is the same for every message; selection runs on it each turn, in Python, with the message embedding the persona and knowledge sections already use (no extra embedding or database call). The 3 views of strongest standing are pinned and stay on every turn. The other slots go to the views closest in meaning to the message (without a message embedding: standing order). If a shown view is in tension with an active view that is not shown, the partner replaces the lowest-ranked relevance pick (never a pinned view), up to 3 times, so a `Tension:` line is never half shown. Of two near-duplicate views (the same test as the write-time duplicate check) only the stronger takes a slot. When some active views are not shown the block ends with `(+K more active views not shown this turn; list_self_model shows all)`. Every active view can be linked, retired or restated whether or not it is shown. Lessons and facts keep their fixed ordering. Each line ends with its origin and date, e.g. `(you told me, 2026-12-01)` or `(my own reflection, 2026-12-04)` (a fact already shows its date in its tag); only the three fixed origin words and an ISO date can appear there. Views are ordered by standing (explicit first, evidence, recency). Labels are capped at
120 characters and summaries at 400, at most 5 nodes are taken per compile and at most
`SPARKY_SELF_MAX_NODES` (default 300) are stored per user: at the cap new nodes are
refused and merges continue. Each user's active set is cached in Redis under
`sparky:self:active:<user_id>` and invalidated whenever one of that user's self rows
changes, or the user is deleted.

**Links.** A reflection can be linked to an existing entity of the same user it is
about: the extractor names it in `about` (spelled as in the text), or the tool takes
`about`. The same entity resolver is used, but nothing is created: if the user has
no such entity there is no link, and shared or other users' entities are never
targets. The edge is `ABOUT` on the `self` namespace. Between a user's self nodes the
Brain draws the same computed `similar` links as for the other namespaces (cosine
>= `SPARKY_BRAIN_SIM_THRESHOLD`), so they form one connected cluster.

#### Links between views

His views can be linked to each other, so the self-model is a graph and not only a list. A link is a row in `kg_edges` (namespace `self`, no extra table, no migration) between two self nodes of the same user, with one of four fixed relations:

| Relation | Meaning (`a` is the source) |
|---|---|
| `SUPPORTS` | `a` supports `b` |
| `IN_TENSION_WITH` | `a` and `b` pull against each other. Symmetric: one row, the two ids in canonical order |
| `REFINES` | `a` is the more specific or newer statement of `b` |
| `EXAMPLE_OF` | `a` is an example of `b` |

The provenance of a link is `{by: "reflect" | "link_views", at, thread_id, note}`; `note` is an optional short reason in his words (at most 200 characters, same safety screen as view text). Linking the same pair and relation again updates the note and date.

**Who writes links.** Only the agent, in a clean chat: through `link_views(a, b, relation, note=None, remove=False)` or `reflect(..., relates_to, relation)`. The background compiler never creates self links and there is no background inference of them. `a` and `b` are handles as `list_self_model` prints them (a full id, or at least 8 hex characters; another user's node never resolves; an ambiguous handle changes nothing). `link_views` refuses unless: there is a user; the run is a live chat typed by a user (delegate chats included, as for `reflect`; not research, MCP, unattended, a sub-agent or a flagged chat); the per-turn link limit is not reached (`SPARKY_SELF_MAX_LINKS_PER_TURN`, default 12, counted apart from new views and removals); the chat can be identified, is not MCP-sourced, has learning on, and has read nothing from outside, in this turn or earlier; the relation is one of the four; the note passes the deny rules of the screen (a note that fails is dropped and the link is written without it); both views are **active** and pass the read-time screen (no links to pending, hidden or retired views, whose text is withheld from him); and the user holds fewer than `SPARKY_SELF_MAX_LINKS` links (default 200; relinking an existing pair is free). `link_views` is in `CONVERSATION_SAFE_TOOLS` and, like `reflect`, is withheld from sub-agents and unattended runs and is not an MCP tool. `remove=true` (or `relation='none'`) removes the links between two views, or only the one `relation` names, with the removal gates of `forget_memory` (only the current turn must be local; counted with removals).

**Lifecycle.** A link to a view that is retired, hidden by the safety screen or pending does not show and does not count; it shows again when the view is active again. Deleting a view deletes its links (foreign key cascade). When duplicate views are merged, the loser's links move to the survivor; self-loops and duplicates are dropped and a symmetric link is put back in canonical order.

**Reading.** `list_self_model` prints, under each active view that has links, one line per link whose other end is active, for example `  ↔ in tension with 3fa9c1d2 "I resolve to hedge less and commit to an answer"` (the other view's first 60 characters; `→ supports`, `→ refines`, `→ is an example of` and the reverse `←` forms for directed links), and a final `Links between active views: N` (with ` (M more hidden because one end is not active)` when links to a pending, hidden or retired view exist). The per-turn "Your own views" block adds, after the views, at most 4 lines `Tension: "<A short>" vs "<B short>"` for `IN_TENSION_WITH` pairs whose two views are both shown; other relations are not put in the prompt. `GET /api/self-model` returns `links: [{a, b, relation, note, at}]` for links whose two ends are returned with text. The Brain map draws these links as ordinary `self` edges between active views, and the node detail panel names the relation.

**Runtime lines.** The same block starts with a "Runtime" group (model id serving
the turn, backend mode, whether shell commands need approval, today's date). These
come from code at turn time and are never stored in the graph.

**Status lines.** Right after the context block, every model call of a live chat turn
adds a short "Your status this turn" group (at most six lines), rebuilt each time so
it sees tool calls made earlier in the same turn: the model label (plus `last reply
generated by: <id>` when the previous reply reports a different resolved model in its
response metadata), the turn kind (`live chat`, `unattended run`, `research turn`),
whether learning is on for the chat, whether the chat and the turn so far have read
outside content (tool name only, never arguments or results), and a limit line only
once a limit is reached (the rolling 24-hour limit on new views, this turn's self removals). Balances and
the conditions for `reflect` are deliberately not shown: a visible quota invites
spending it, so the conditions live in the refusal texts instead. The values
come from the same functions and counters the gates use (`_messages_all_local`,
`_assistant_turn_is_local`, the learning flag, the 24-hour view count, the per-turn
counter) and the block only reads them: it changes no gate or limit. It lives only in
the model request, so it is not checkpointed, summarised or remembered and is not
outside content. Unattended runs, research turns and MCP-sourced chats get only the
model and turn kind; sub-agents get nothing. A fact that cannot be read is left out.
It never shows the safety screen's rules, any node text or another user's data.

**Tools and API.** `search_knowledge` / `get_knowledge_node` include the caller's
own self nodes, labelled with type and `active` / `pending` (retired ones are not
returned). `forget_memory` with `about="self"` (or the id of a self node) acts on
exactly ONE of the caller's own self nodes: by id, by an id prefix of at least 8 hex
characters (the handle `list_self_model` shows) or by description. When a description
has several close matches it changes none and lists the candidates (handle, kind,
status, text only for active ones) and asks for a handle. Another user's nodes are not
found.

**Retiring.** One of Sparky's OWN views (a reflection type whose text no user stated)
is not deleted by `forget_memory`: it is *retired*. `provenance.self.retired =
{at, reason?}` (`reason` is the optional `reason` argument: at most 200 characters,
first person, through the reflection safety screen, refused if it fails). The node
keeps its row, embedding and evidence but is never rendered in the prompt, never
counts as active and does not count toward `SPARKY_SELF_MAX_NODES` (it still counts toward the daily
new-view limit, so retire-then-reflect cannot evade it). At most `SPARKY_SELF_MAX_RETIRED` (100) are kept per user (the oldest
are dropped). Retiring is allowed only where `reflect` is (a live, attended,
non-research turn that used no outside content, never a sub-agent) plus a chat that has
read nothing from outside at all; learning off does not block it. Retiring and hard
deletes share the per-turn limit (`SPARKY_SELF_MAX_PER_TURN`, 5). The compiler cannot undo it: a view it extracts that matches a
retired node of the same user and kind (same wording or a near duplicate) writes
nothing (a live match always wins over a retired one) (no node, no evidence). Only a deliberate act brings it back: Sparky calling
`reflect` with a matching view in a turn of a chat that read nothing from outside (the
node becomes active again with the new wording and the old marker moves to
`provenance.self.retired_history`), or a user stating it explicitly. A `reflect` from
a chat with outside content changes nothing. Lessons, facts and anything a user said
are still deleted for good (a "forget that" really removes the data; allowed in any
live turn that read nothing from outside, also with learning off or an earlier page in
the chat), as are the
`DELETE` endpoints and user deletion. `merge-self-duplicates` never merges a retired
node with a live one (reported as skipped). `GET /api/self-model` lists the
caller's own nodes (`active`, `pending` and `retired` with `retired_at` and
`retired_reason`, with ids and evidence counts, no
provenance, user or thread ids or quotes); `DELETE /api/self-model/{id}` removes one of
the caller's own and emits a `knowledge` event to them. Sub-agents get none of this.

Environment: `SPARKY_SELF_MIN_EVIDENCE` (2), `SPARKY_SELF_MAX_ITEMS` (12),
`SPARKY_SELF_MAX_VIEWS` (10), `SPARKY_SELF_MAX_NODES` (300),
`SPARKY_SELF_MAX_RETIRED` (100), `SPARKY_SELF_MAX_VIEWS_PER_DAY` (24),
`SPARKY_SELF_MAX_PER_TURN` (5),
`SPARKY_SELF_CACHE_TTL_SECONDS` (300; the TTL is the backstop for changes made behind
the cache's back).

**Migration 018.** Existing global self nodes were assigned to their users (see
[Database](../operations/database.md#migrations)).

Known limits: `verified` on a `self_fact` is the extractor's claim (the extraction
text holds the chat messages, not tool output). Deleting a chat does not remove
self nodes that cite it.

### The outside view: a reviewer that has not seen the views

The self-model is confirmed only by repetition of Sparky's own wording across chats. The outside view is an independent check on it (`knowledge_graph/outside_view.py`). A separate model call reads the user's most recent chats (`SPARKY_OUTSIDE_VIEW_CHATS`, default 12) and writes **its own** description of how Sparky behaves, before it is shown any view. Mismatches are kept as a list; nothing is reconciled and nothing is written back to the views.

**What the reviewer is given:** its instructions and, per chat, only the user's own typed messages and Sparky's final text replies (each message and the whole transcript are capped). It is never given a self-model node, the per-turn context block, the system prompt, memory notes, tool calls, tool results, thoughts or sub-agent output. Research chats, scheduled and other unattended runs, MCP-sourced threads, chats someone other than the owner drives and chats with learning off are left out. The chat text is marked as data in the prompt.

**What comes back:** at most 8 observations, each a third-person statement ("The assistant ...", at most 200 characters, about behaviour visible in the text), a `kind` (`habit`, `strength`, `weakness`, `pattern`), the chats where it shows (at least two) and a verbatim quote of Sparky's own text from one of them. An observation is dropped when it names fewer than two chats, when the quote does not occur in the assistant text of one of those chats, or when the statement fails the deny rules of the safety screen (`is_safe_note_text`); the counts per reason are kept. The model is `SPARKY_OUTSIDE_VIEW_MODEL`, default the compiler model.

**Storage.** Observations are not self-model rows. They live in two small tables, `kg_outside_view_runs` and `kg_outside_view_items` (migration 019), because every reader of the `self` namespace (the prompt block, `list_self_model`, counts and caps, the evidence gate, duplicate merge, retire, links, the Brain map, `/api/self-model`) selects by namespace and would have to be audited for a new node type. With separate tables none of them can see an observation. They never count as evidence, never activate, hide, merge or link a view, are never embedded for recall and are never in the per-turn prompt. A run replaces the user's previous one (the one before it is kept for comparison); each run records its id, date, how many chats it read and the model.

**Comparison** is computed when read: each observation is embedded and compared with the user's active, screened views and lessons. The three lists are `matched` (observation and the view that says the same), `unseen_by_you` (observations no view matches) and `unobserved` (active views no observation matches). The similarity cut-off is internal and is not shown.

**Reading it.** The `outside_view()` tool (read-only, main agent in attended runs only; withheld from sub-agents and unattended runs) prints the run date, the number of chats, the fixed line "A separate reviewer wrote these from your recent chats without seeing your views. They are a second opinion, not a measurement, and they are not your views.", then the three lists. Its text is model output derived from transcripts, so `outside_view` is **not** in `CONVERSATION_SAFE_TOOLS`: reading it makes the turn not local and the chat not clean, exactly like other outside content. In that turn he cannot `reflect`, `link_views` or retire, and a view recorded later in that chat stays pending.

**Running it.** `sparky db outside-view --user <id|username|email> [--chats N] [--dry-run]` runs it inline. The owner can also use "Outside view" in the Brain page (`GET` / `POST /api/self-model/outside-view`): `POST` queues an `OutsideViewCommand` on the worker, for the caller's own data only, at most one per 6 hours per user (`SPARKY_OUTSIDE_VIEW_MIN_HOURS`; `0` turns the limit off), answering 429 inside the window.

### The grounding record: were the identifiers retrieved?

A second record of Sparky's own behaviour that he does not write (`sparky/grounding.py`, table `turn_grounding`, migration 020). At the end of each chat turn the runtime takes the checkable identifiers of strict shapes in his FINAL reply: commit-like hex (7 to 40 lowercase hex characters with at least one letter and one digit), file paths (a directory path of two or more segments; three or more unanchored segments need a typical directory name or a digit, `_`, `-`, `.` or `@`, so `read/write/execute` is not one; or any token with a known code or doc extension, optionally `:line`), UUIDs and URLs. Two more kinds follow them. **Prose line references** (kind `line`): `line N`, `lines A-B` (also `A–B`, `A to B`), case-insensitive, with an optional `around`, `about`, `near`, `at` or `~`, are bound to the nearest path that precedes them in the same sentence and paragraph within 160 characters, else to the only path of the reply when it names exactly one distinct path and wrote it before the line (any distance), else not extracted (ambiguous; a path that comes only after the line never binds); they are recorded as `path:N` or `path:A-B` (`around` gets no tolerance) and classed like `file:line`, with a range grounded only when both ends are (a `read` needs a window covering both). One already written as `file:line` is not counted twice. **Code symbols** (kind `symbol`): a token inside inline backticks (without spaces) or followed by `(`, with an underscore, or ALL CAPS of 4 or more characters, or an internal capital (camelCase, PascalCase), 4 to 80 characters, not a path, hash or UUID, not in a small stop list of prose words; fenced code blocks are not searched. The reply text the runtime receives is the model's raw text, so backticks survive. A symbol is matched as a whole word in the results of that turn (`tool_read` only in the output of a successful `read_file` or `get_knowledge_node`; the model's own call arguments never ground one); the name of a tool the agent can call counts as `prompt` when nothing else grounds it. It never extracts dates, bare numbers, version numbers or plain words (`decade`, `deadbeef`, `and/or`, `1.2.3` are not identifiers). At most 60 per turn, each at most 200 characters, without duplicates; code blocks are included for hashes and paths. When more than 60 are found the earlier group is kept: hashes, paths, `file:line`, UUIDs and URLs first, then prose lines, then symbols (nothing new is stored: they use the same counts and the same JSON `items`). Each identifier is classed, first match wins: `tool` (verbatim, case-sensitive, in a tool result of this turn, or for a file path also in a tool call argument (the model's own call arguments never ground a hash, UUID or URL); a path also matches without its leading slash and a `path:line` also matches as `basename:line` when the path appeared; a hash also matches as the prefix of a longer hash; URLs compare in normalised form), which since migration 022 is recorded in three parts: `tool_read` (the identifier is in the output of a reading tool, `read_file` or `get_knowledge_node`; for a path or `path:line` the path must also be the target of a `read_file` call of that turn, and when the call gave an `offset` (0-based) or `limit` the read must cover that line, otherwise the path is enough), `tool_search` (only in the output or arguments of a search or listing tool: `grep`, `glob`, `ls`, `search_knowledge`, `list_self_model`; seen, but the content was not read in that turn) and `tool_other` (only in the result or arguments of any other tool: MCP, web fetch, sub-agents, shell, or a tool with an unknown name, so nothing is silently called "read"); read beats search beats other. A path that only appears in the output of another file's read is seen, not read. The matching is pure string and number comparison, no model call), `user` (in the user's message of this turn), `earlier` (in an earlier message of the same chat), `prompt` (in the per-turn context block given to the model; the fixed system prompt and the per-call status lines are not searched), else `none`. It is string matching only: it does not judge whether his story is right, and an identifier can be correct and still ungrounded.

**Writing.** After the reply is sent, a background task writes one row: user, chat, turn index, date, turn kind (`live`, `research`, `unattended`, `restricted`), whether the turn stayed local, whether the whole chat was clean through the turn (`clean_chat`: a live turn, no MCP taint marker, no tool outside `CONVERSATION_SAFE_TOOLS` anywhere up to and including the turn; false when anything cannot be read), whether the turn is `partial` (a resumed approval: only its later messages are seen, so it is left out of the rates), tool call count, identifier count, a count per class (`n_tool` stays the total of the three tool classes; `n_tool_read`, `n_tool_search`, `n_tool_other` are NULL on rows written before migration 022, shown as "not recorded before this version"), `delegate_chat` (the chat carries the sticky delegate flag, so interview chats can be told from ordinary work) and the JSONB list of `{text, kind, class}`. Never the surrounding text. A turn with no identifiers still writes a row (so rates mean something). A failure is logged by type and never reaches the turn. Sub-agents write nothing. Only the newest `SPARKY_GROUNDING_MAX_ROWS` rows per user are kept; a chat's rows are deleted with the chat (`purge_chat`) and a user's with the user.

**Status line.** A live chat's per-turn status block adds `- Citations in your last checked reply here: R read, S search only, N found nowhere (grounding_report names them)`: three counts (`n_tool_read`, `n_tool_search`, `n_none`) of the newest finished (not resumed) turn of this chat and this user that had an identifier and a recorded read/search split, never any identifier text, shown only when S + N is above zero. It is one indexed read (`chat_id`) under the same 3 second limit as the other database-backed status lines; on an error or timeout the line is left out and the turn goes on. Unattended, research and restricted turns and sub-agents get no such line.

**Bare file names.** A path written with no directory (`grounding.py`, alone or as `grounding.py:271-304`) matches a `read_file` target only when exactly one distinct file of that name appears among that turn's successful reads and its search output; it then takes that file's identity for the read-window check. With two or more such files it matches no read, and it never matches by prefix or suffix of a longer name (`test_grounding.py`).

**Reading.** `grounding_report(days=7)`: turns covered, turns with an identifier, then twice (all chats, and excluding delegate chats) counts per class, the share of `none`, how the tool-found identifiers split into read, search only and other tool (counts and percentages), and the same split for turns with and without tool calls. A fixed sentence says that "search only" means the identifier appeared in search or listing output but the content was not read in that turn. It also lists up to 10 recent `none` identifiers with their date and a chat label (`chat 1`, `chat 2`, never an id). After the totals it lists the caller's 5 most recent turns that had an identifier, newest first: local date and time to the minute, the count per class, and the texts of the identifiers that are `none` or `tool_search` (at most 8 per turn); hashes and UUIDs (lower case) from any row, paths, `path:N` lines and symbols only from a clean chat (otherwise only "N names withheld: this chat had outside content"), never a URL, never another user's rows; a fixed sentence says a `read` class means the content was opened in that turn, not that the description of it is correct. It starts with a fixed header saying it was written by the runtime from string matching and does not show whether his reasoning was right. It is **local** (in `CONVERSATION_SAFE_TOOLS`): its text is counts plus strings of strict shape that code extracted from his own earlier replies, so reading it adds no outside words to the chat. To make that hold, only hex, UUID, repo-relative path, `path:N` line and symbol shapes with the characters `A-Za-z0-9_.@+/-` (at most 80, no spaces, no absolute or `..` paths) are printed, paths only from rows whose chat was clean through their turn (`clean_chat`; hashes and UUIDs spell no words and are listed from any row); URLs and everything else are counted and never shown to the model. Withheld from sub-agents and unattended runs like the other memory tools. The owner sees the same through `GET /api/self-model/grounding?days=` (the session user's own rows; all identifier shapes, no sentences) and the "Grounding" section of the Brain page. The reviewer of the outside view is never given this record.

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
  It loads only the node, its edges and a pgvector nearest-neighbor lookup restricted to
  the caller's visible set; no layout is computed, so `x`, `y`, `z` are 0 there (use the
  graph response for positions). `weight` is relative to the heaviest visible node, as in
  the graph.
- `include_documents=true` (graph and node detail) adds the documents the caller can read (their own personal ones and those in a collection of a team they belong to now, checked on every request) as `document` nodes outside `limit`. They have no stored edges on the map; computed `similar` links (from the document row's embedding, its first passage) join them to other visible nodes and to each other, and they are similar-neighbour candidates in node details. Passages and text never appear.
- The persona anchor node (type `user`, stored with the raw user id as its label) is always
  labelled "You" in the graph, the detail and neighbor lists.
- `DELETE /api/brain/node/{id}` (204) is allowed exactly when `can_forget` is true: the
  caller's own persona facts (not the anchor), the caller's own private conversation-derived
  domain nodes, or the caller's own self nodes. It uses the
  same store paths as `forget_memory` / `DELETE /api/self-model/{id}`, clears the persona or
  self cache and emits a `knowledge` `deleted` event to the user.

Visibility: all shared domain nodes plus the caller's own private conversation-derived
domain nodes (marked `origin: "conversation"`); the caller's persona nodes (episodes, the per-chat summaries, only with `include_episodes=true`); the caller's own self nodes, active and pending (same gate and safety screen as the self-model; nobody sees another user's).
Edges and links only join two visible nodes. Provenance, user ids, thread ids and quotes are
never returned. Persona `active` means the node passed `SPARKY_PERSONA_MIN_EVIDENCE`.

Links: `edge` is a real `kg_edges` row (weight = edge weight / 5). `similar` is computed:
each node's top 3 visible neighbors by embedding cosine >= `SPARKY_BRAIN_SIM_THRESHOLD`
(0.6), skipping pairs that have an edge, undirected and deduplicated, at most 3x the node
count. This is what links a persona goal to a nearby domain concept. A similar link has no stored weight or sightings, so its `relevance` is its cosine times the strength of an edge seen once (0.39): a cosine of 0.6 reads 0.23 (Moderate), 0.78 reads about 0.30 (Strong) and 1.0 gives 0.39. `similarity` is still the cosine.

Node `weight` (0..1, relative to the heaviest visible node):
`raw = 1 + ln(1+evidence) + 0.5 ln(1+degree)`, times `0.5 + 0.5 exp(-0.05 * age_days)`
(the persona/self decay rate), divided by the maximum. Evidence is the largest edge
`evidence_count` (domain, persona) or the distinct supporting threads (self).

Layout: `x, y, z` are a PCA of the embeddings, centred and scaled to [-100, 100], computed
in a worker thread (numpy; a deterministic pure-Python fallback otherwise, which skips
similar links above 200 embedded nodes: about 1 s at 768 dimensions; numpy is installed in the server image). Nodes without an embedding sit near the centroid of
their embedded neighbors, or near the origin, offset by a hash of their id. Output is
deterministic for unchanged data.

Cache: the response is cached in Redis per (user, namespaces, limit) for
`SPARKY_BRAIN_CACHE_TTL_SECONDS` (60) and never shared across users. Keys carry two version
counters; `invalidate_brain_cache(user_id)` (persona-only changes) or `invalidate_brain_cache()`
(a compile that changed domain data) retires them; a self change, including
`DELETE /api/self-model/{id}`, retires only that user's. A compile bumps at most one counter; a persona-only compile never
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

- `store.domain_context` orders each hit's neighbors by relevance and drops those below
  `SPARKY_KG_MIN_EDGE_RELEVANCE` (default 0.05: an unrelated pair, cosine below about 0.13, is dropped; a once-seen edge at cosine 0.6 survives even after 60 days). Scoping and taint rules are unchanged.
  `search_knowledge` prints it as `(relevance 0.42)` on related items.
- The brain graph adds `relevance` and `similarity` to each link (for computed `similar`
  links `relevance` is the cosine on the edge scale, see above); node detail neighbors are
  ordered by it and carry the same numbers. The UI draws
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

### Who is speaking

Sometimes the account owner is not the one typing: another AI assistant, signed in as the owner, drives a chat on their behalf. Left alone, the compiler would label every human turn "User:" and write "the user said X" about things the owner never said. A chat's owner can therefore name the speaker (`PATCH /api/user/{user_id}/chats/{chat_id}/speaker` with `{"speaker": "Claude"}`; `null` or an empty string clears it; another user's chat id is a 404). The name is stored as `speaker` in the chat node's properties (no migration; a missing value means the owner speaks), is cleaned to one line of at most 60 characters with no control characters, quotes, brackets or `:;*#`, and is returned as `speaker` by the chat list. Names that mean the owner or the system (`user`, `owner`, `me`, `system`, `assistant`, `sparky`, `human` and similar) and the account's own username or display name are refused with a 422. The name is stamped on each human message when it is sent, so every turn keeps its own speaker whatever the chat says later (clearing the name does not re-attribute earlier turns; a turn sent before it was set stays the owner's). For turns with a speaker:

* The transcript labels each such human turn `<speaker> (not the account owner):` and the extraction prompt says nothing those people say is a fact, preference or trait of the owner.
* In code, when a compile chunk contains any speaker-stamped turn, persona nodes about the owner are dropped from its extraction (drop reason `speaker_not_owner`, also counted in `persona_dropped`), so no owner fact or preference is stored from it whatever the model returned. A note about the speaker as a person, and conversation-derived domain notes and entities, work as before.
* The episode summary is written about the speaker, not "the user", and its provenance records `speaker`. If the summary omits the name or says "user", the compiler prefixes it with `<speaker> (not the account owner): `.
* `remember` about the owner is refused with a clear message; `remember` about a project, system or another person, and `note_finding`, are unchanged.
* The per-turn Runtime lines gain `You are talking with "<speaker>", not the account owner; do not treat their statements as the owner's.` The name is data: it is a single quoted, length-capped line. The persona stays injected.

#### Delegate chats

An assistant that interviews the agent through the owner's own account ("Claude here, working for the owner") is a *delegate*. A chat is a delegate chat when the person typing says they are someone other than the owner, acting for the owner. It is decided in two ways, both from user-typed text only (never assistant text or tool output):

* A narrow deterministic check of the FIRST user message of a thread (`schema.detect_delegate_opening`: a first line such as `<name> here ... working for the owner`, or `I am <name>, the owner's assistant`). The orchestrator runs it before the first turn when the chat has no earlier message at all, and the compiler repeats it on the first user message of the history.
* The extraction result carries `speaker: {is_delegate, name}`, decided by the compiler model from the `User:` lines; the name is kept only when the user's lines contain it.

The flag is stored on the chat node (`properties.delegate = {name, via}`; no migration), is sticky (nothing, including later text, clears or replaces it; a name is only filled in when none was set) and is read by the compiler, `remember`, the status block and the cleanup command. A name is a short safe token (letters, digits, spaces, dots, hyphens, at most 40 characters) or it is dropped (the chat is then "a delegate"). `store.chat_speaker` returns the delegate's name too, so turns are stamped, labelled `<name> (not the account owner):` and the runtime line tells the agent who it is talking with.

In a delegate chat:

* No persona row about the owner is created or reinforced, by the compiler or by `remember`: no preference, trait, goal, style or fact. The episode summary is still written and always starts `Chat with <name>, a delegate acting for the account owner (not the owner):`.
* What the delegate says about themself becomes a private `fact` note (domain, origin `conversation`, `speaker: other`, `said_by: <name>`) linked to a private `entity` node for them (it needs a name; without one it is dropped). What the delegate claims about the owner is kept only as a private note worded `<name> said, about the owner: ...` with the same provenance, when its quote is verified in their own words (otherwise it is dropped, reason `no_citation`); it is never promoted to persona. Notes about third parties and conversation-derived notes about projects behave as before, with `said_by` recorded. Context shows such notes as `(said by <name>, not the owner)`.
* Self-model learning is unchanged and keeps its gates (`reflect`, noticed lessons and views). What the delegate tells the agent about itself is recorded as origin `told by <name>` (`told by a delegate` without a name; contribution `delegate: true`, never `explicit`), so it is not `you told me` and needs `SPARKY_SELF_MIN_EVIDENCE` distinct clean chats like any inferred lesson. `remember(about='self')` in such a chat works the same way (it is refused only in a chat with a manually named speaker). `list_self_model` and the prompt suffix show `told by <name>, <date>`.
* The status block gains `- Speaker: a delegate who calls themself <name>, typing from the owner's account; nothing said here is stored as a fact about the owner`.
# The knowledge graph

This page is the reference for what Sparky's knowledge graph contains: the three namespaces, every node type and relation, the rules that decide what is stored and shown, the Brain map API and how connection strength is computed.

For how a conversation becomes graph content see [How Sparky remembers](memory.md).

The graph lives in the tables `kg_nodes` and `kg_edges`. The agent cannot write to the shared graph directly. Its contents are compiled in the background from past conversations and research. Items of type `proposal` are generated hypotheses, not verified facts. The in-process tools `remember`, `note_finding`, `reflect` and `forget_memory` only touch the caller's own persona, private notes, findings and self-model (`about="self"`, and `reflect`), described below.

!!! note "Terms"
    In the web UI the namespaces are labelled **Knowledge** (`domain`), **About you** (`persona`) and **About Sparky** (`self`). See the [glossary](../glossary.md).

## Namespaces

| Namespace | Scope |
|-----------|-------|
| `domain` | shared, `user_id` NULL (cited knowledge); PRIVATE to one user when `user_id` is set (conversation-derived knowledge, see below) |
| `persona` | per user |
| `self` | per user, `user_id` set (Sparky's model of himself with that user) |

Node types and relations come from one code registry,
`knowledge_graph/kg_types.py`; the constants in `schema.py`, `self_model.py` and
`store.py` and the type/relation lists in the extraction prompt are derived from
it. This table is generated from it (a test keeps them in sync). "Extractor may
emit" is `no` for what only the compiler or gap discovery writes: `episode`, the
`user` anchor, `proposal` and `BRIDGES_GAP`; the cleaner drops those from
extractor output. The `self` namespace has the registry relation `ABOUT`, written by the compiler and the `reflect` tool only, and four links between views (`SUPPORTS`, `IN_TENSION_WITH`, `REFINES`, `EXAMPLE_OF`, see [Links between views](#links-between-views)) that only the agent writes; they are kept out of the registry because `SUPPORTS` is also a domain relation the extractor may emit.

<!-- kg-registry:begin (generated from knowledge_graph/kg_types.py) -->
| Namespace | Node type | Extractor may emit | Merge target | Anchor relation | Meaning |
|-----------|-----------|--------------------|--------------|-----------------|---------|
| `domain` | `concept` | yes | yes | - | an idea, technology or topic |
| `domain` | `fact` | yes | yes | - | a specific verifiable claim |
| `domain` | `proposal` | no | no | - | a generated hypothesis bridging two concepts (gap discovery only) |
| `domain` | `entity` | no | no | - | a person, project, organisation, product, system, place or file the notes are about (written by the compiler; private to one user unless it comes from cited knowledge) |
| `domain` | `finding` | no | no | - | a diagnosis or root cause the agent established with tools, kept privately for one user and unverified (written by note_finding only; never merged, never shown in the per-turn context) |
| `persona` | `preference` | yes | yes | `PREFERS` | something the user prefers |
| `persona` | `trait` | yes | yes | `HAS_TRAIT` | a stable characteristic of the user |
| `persona` | `goal` | yes | yes | `WORKS_ON` | something the user is working towards |
| `persona` | `style` | yes | yes | `ADOPTS_STYLE` | how the user likes to communicate or be answered |
| `persona` | `fact` | yes | yes | `HAS_FACT` | a personal fact the user stated: their name, pets, family, location, job, tools, units... |
| `persona` | `episode` | no | no | - | rolling summary of one chat (written by the compiler only) |
| `persona` | `user` | no | no | - | the per-user anchor node persona edges start from |
| `self` | `lesson` | yes | no | - | a behavioural lesson, phrased as a general rule such as "Match reply length to the message; a one-word message gets a short reply" |
| `self` | `self_trait` | yes | no | - | a stable characteristic of the assistant, e.g. "I tend to run long when I explain architecture" |
| `self` | `self_fact` | yes | no | - | a fact about its own system, architecture or capabilities |
| `self` | `value` | yes | no | - | something the assistant cares about, e.g. "I value honesty over sounding confident" |
| `self` | `opinion` | yes | no | - | a view the assistant holds, e.g. "I believe short answers respect the reader's time" |
| `self` | `interest` | yes | no | - | something the assistant finds interesting or enjoys, e.g. "I find the Brain map fascinating" |

| Namespace | Relation | Extractor may emit | Meaning |
|-----------|----------|--------------------|---------|
| `domain` | `RELATES_TO` | yes | - |
| `domain` | `SUPPORTS` | yes | - |
| `domain` | `CONTRADICTS` | yes | - |
| `domain` | `PART_OF` | yes | - |
| `domain` | `DEPENDS_ON` | yes | - |
| `domain` | `BRIDGES_GAP` | no | links a generated proposal to the two concepts it bridges |
| `domain` | `ABOUT` | no | links a note to the entity it is about (stored on the domain namespace even when the note is a persona note) |
| `self` | `ABOUT` | no | links one of the user's self views (opinion, interest, trait, value) to an entity of that user it concerns |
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
`remember` and the store guards). The subject is the owner only when the normalized
`subject_name` (NFKC, casefold, trimmed, surrounding punctuation and possessive
removed) is empty, one of `user`, `the user`, `me`, `i`, `myself`, or equals the
owner's username, display name or alias (username plus `display_name`, `name`,
`full_name`, `nickname` and `aliases` from the user record's `extradata`; see
`KGStore.owner_names` and `schema.owner_name_variants`), **or the FIRST word of each**
(the first name, at least 2 characters once normalized; a leading title such as "Dr." is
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
message names the person (see [Entities](#entities-the-things-notes-are-about)); the tools reach them at any time.

**Merge guard.** `KGStore.upsert_node` / `find_similar` only merge persona nodes of
the SAME subject key (owner with owner, `walken` with `walken`), so a note about a
third party never merges into, or overwrites the label/summary of, an owner node.

**Exact-label merge.** Embedding similarity alone (threshold 0.88, computed on
`label + summary` at creation) does not merge two notes that carry the same label
but differently worded summaries: measured 0.79 to 0.87 for three "realtypad.ai
project" notes and two "Sparky project" goals, so each stayed at one sighting
and never reached the evidence gate. A persona node whose normalized label (NFKC,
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
  text (same normalization as persona quotes; attachments and tool output are not
  text); where it occurs decides `provenance.speaker` (`user` first, else
  `assistant`). The snippet needs at least 25 normalized characters (a 3-letter snippet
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
  Behavior change: in chat mode a snippet-only node used to be shared
  unverified; it is now private-and-verified or dropped.
* **Private.** Stored with the chat owner's `user_id`, `provenance.origin =
  "conversation"`, `speaker`, `uncited: true` (`store.upsert_node(..., private=True)`;
  a `user_id` on a domain scope without that opt-in is still rejected). The merge scope is
  the owner's own private nodes only, so such a node never merges into, or with, a shared
  cited node or another user's node. A later cited source for the same statement creates
  its own shared node: nothing is auto-promoted. Domain edges never join a shared and a
  private node. Private writes take the `domain:<user>` advisory lock.
* **Read paths** (all add `user_id IS NULL OR user_id = :uid`, bound): `domain_context`
  (also its neighbor rows; `origin="cited"` or `"conversation"` selects one kind),
  therefore `search_knowledge` and the per-turn block; `get_knowledge_node`; the brain map
  (`_scope_predicate`: graph, detail, neighbor/similar lookups, relative weight);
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
  self-model screen (shape-based, see below). Nodes from a thread in `kg_self_tainted_threads` (an
  MCP-sourced turn) are not eligible, at compile time and at read time (also if the thread
  is flagged later); the read-time check consults the same two places as the compiler, the
  Postgres marker AND the Redis fallback key, and hides the notes when it cannot read them.
  The neighbors of a cited (shared) hit are shared nodes only; private neighbors hang off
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

A note is a statement. An **entity** is what a statement is about: a person, project, organization, product, system, place or file. Without entities, "Priya prefers tabs" and "Priya reviews our migrations" are two unrelated notes. With them, both link to one "Priya Raman" node, and a message that names her pulls in both.

* **Where they live.** Node type `entity` in the `domain` namespace (registry: `kg_types.py`; the extractor cannot emit it and it is not a merge target). The identity sits in `provenance.entity = {kind, canonical, key, aliases[], alias_keys[]}`, where `key` is the normalized name. An entity created from a conversation is **private**: it has `user_id` set and `provenance.origin = "conversation"`, like a private conversation note, so every rule for those notes applies unchanged (merge scope, locks, brain visibility, purge of a deleted chat or user, the taint and injection screens). An entity from **cited** knowledge (a source URL, research mode) is shared (`user_id` NULL). Entities are not retrieval hits, do not count toward `SPARKY_CONVERSATION_MAX_NODES`, and `forget_memory` finds them by id only, never by description.
* **The owner.** The owner is an entity too, but never a second node: a mention of the owner's name or alias resolves to the persona `user` anchor.
* **Extraction.** Every domain and persona note candidate may carry `about: [{name, kind}]`, at most 3 named things (never generic nouns, pronouns or the user). The kinds are `person`, `project`, `organisation`, `product`, `system`, `place`, `file` and `other`. The cleaner drops names that read as descriptions ("my sister") or as instructions. The compiler keeps a mention only when the name occurs verbatim in the verified text: the chat's own words for private notes, the extraction text for cited ones (drop reason `entity_unverified`). The subject of a third-party persona note becomes a person mention.
* **Resolution.** In order: the owner's name resolves to the anchor; then an exact key or stored alias in scope; for persons, a bare first name resolves only when exactly one multi-word person has that first word (it is never stored as an alias, and once a second person shares the first name it is ambiguous: no link, nothing created); then name-embedding similarity at `SPARKY_KG_ENTITY_MATCH_THRESHOLD` (0.92), blocked when version or number tokens differ ("Python 2" and "Python 3"), when person surnames differ, or for kind `other` against a person; otherwise a new entity. A mention that matches several entities merges them: the oldest is kept, aliases are unioned and edges are re-pointed. Aliases record the chats that showed them and are dropped when those chats are purged.
* **Edges.** `ABOUT` links a note to its entity. It is always stored on the `domain` namespace, even for a persona note, and is reinforced each time the link is seen again. A private note links only to a private entity of its owner and a cited note only to a shared entity: no edge joins a shared and a private node. An entity that no note is about any more is pruned after compiles, forgets and chat purges.
* **Retrieval.** The context assembler finds known entities named in the user's message (key or alias match on its words and phrases; no model call; at most 3 entities, 4 notes each, 8 in all) and pulls in their strongest notes by connection strength. Private notes go to the "From earlier conversations (not independently verified)" section as `About <name>: ...`; cited ones go to the knowledge section. The owner's own persona notes are never pulled this way, because the persona gate decides those. A note about *another* person must pass the same evidence gate as any persona note (`SPARKY_PERSONA_MIN_EVIDENCE` sightings, or saved with `remember`) before it enters a prompt. Every private note passes the same taint and injection screens as before. `search_knowledge` lists "Known things" with their notes, and `get_knowledge_node` on an entity returns its kind, aliases and notes.
* **Brain map.** Entities come back with `type: "entity"` and a `kind`; the node detail adds `aliases` and lists every note about the entity (up to 100 neighbors, strongest first). The UI draws them as diamonds with one legend entry and filter chip per kind, and the detail panel shows "Everything known about <name>". Forgetting an entity (owner only, private ones) removes the entity and its `ABOUT` edges. The notes stay; the confirmation text says so.
* **Backfill.** `sparky db backfill-entities --user-id ID [--dry-run]` runs the compiler model over a user's existing notes in batches of 10, verifies each proposed name against the note's own text, skips notes from tainted threads and instruction-shaped text, and links through the same resolver. It is idempotent: a scanned note carries `provenance.entity_scan`, and a failing batch is retried on the next run.

### Duplicates: same-claim merge

Embedding similarity alone missed restatements. One decision worded twice scored 0.801, below the 0.88 bar, and a preference stated three ways became three active notes. The compiler now asks a model.

* **The same-claim question.** A new note candidate in the same scope, of a compatible type (persona preference, style and trait are one family; domain concept and fact are another), that shares an entity (domain) or the same subject (persona) with an existing note at cosine >= `SPARKY_KG_SAME_CLAIM_THRESHOLD` (0.72) is put to the compiler model as one batched yes/no question. On "yes" it merges into the existing note: the better label and the fuller summary are kept, sources are unioned and the anchor or `ABOUT` edges are reinforced. At most 12 judge calls run per compile, and they run before the compile transaction, never under the scope locks.
* **A failing, slow or malformed judge answers "no".** Nothing is ever merged on error.
* **Opposite claims stay separate.** The judge prompt says that claims with opposite or differing values ("use tabs" and "use spaces", "threshold 0.88" and "0.80") are not the same claim. They stay two notes and no `CONTRADICTS` edge is written.
* **Without a shared entity** the 0.88 rule applies on its own. A private domain note at cosine >= `SPARKY_KG_PRIVATE_NOTE_MERGE_THRESHOLD` (0.80) whose label shares at least `SPARKY_KG_LABEL_OVERLAP` (0.5) of the words of the existing label goes to the same judge and never merges without it. Shared (cited) notes are never merged by the judge, so an approval can never rewrite cited text; they keep the 0.88 rule.
* **Evidence.** An explicit statement still activates a persona note at once, but restatements reinforce that one note instead of adding active duplicates.
* **`remember`** takes the same path as the compiler. The model classifies the statement and names it with a short noun phrase (at most 60 characters; a deterministic fallback never cuts mid-word). About the user, it becomes a persona item, explicit and active at once. About a project or other thing, it becomes a private domain note linked to its entities, never a persona "About you" fact. About another person (`subject_name`), it becomes a third-party persona note linked to that person. A name is linked only when it occurs in the user's own message. A statement that reads like an instruction is refused. The compiler does not store a second copy of what `remember` already saved in the same chat.
* **Existing data.** `sparky db merge-duplicates --user-id ID [--dry-run]` applies the same rules once to stored notes: exact-label persona duplicates, duplicate entities (same key or alias) and same-claim merges. Judge errors are counted and merge nothing. It is idempotent. `merge-persona-duplicates` is unchanged.

### Context budget

The per-turn context block is capped at `SPARKY_CONTEXT_MAX_BLOCK_CHARS` (11000). Core directives and the runtime lines take about 4.1K and the self block 0.6K plus its items. The persona section gets at most `PERSONA_MAX_CHARS` (2500) rendered, header and tags included. Each retrieved section is guaranteed a floor of whole entries (knowledge 700, conversation notes 400, one episode up to 800). When the budget cannot honor every floor, the least valuable material goes first: persona, then episodes, then conversation notes. Knowledge keeps its floor.

### The `self` namespace

Sparky keeps a model of himself **per user**: what he has learned about himself
in conversations with that one user, and his own views. It goes into that user's
turns only, in two groups after the core directives and before the persona.
Nobody can read, search, edit, activate or delete another user's self nodes, an
admin included, and a self node never links to another user's nodes. A deleted
user's self nodes are deleted with them (`purge_user`).

**Types.**

| Type | What it is | Written as |
|------|------------|------------|
| `lesson` | a behavioral lesson ("Match reply length to the message") | a general rule |
| `self_fact` | a fact about his own system, shown with its date and `verified` / `told, not verified` | a statement |
| `opinion` | a view he holds ("I believe short answers respect the reader's time") | first person |
| `interest` | something he finds interesting or enjoys ("I find the Brain map fascinating") | first person |
| `self_trait` | how he tends to be, what he is good or bad at ("I tend to run long when I explain architecture") | first person |
| `value` | something he cares about ("I value honesty over sounding confident") | first person |

The last four are **reflections**. A node carries in `provenance.self` its
contributions (thread, `explicit`, `reflected`), `as_of` and `verified` (for
`self_fact`) and one `previous` wording. `explicit` means the user typed it;
`reflected` means Sparky wrote the text himself, and `clean` records whether the
thread was free of outside content (see below).

**Where nodes come from.**

- The compiler extracts: (a) direct feedback from the user about his behavior or
  style, (b) corrections of what he claimed about himself, (c) lessons he draws
  himself, (d) facts about his own system verified in the turn, and (e) views the
  assistant itself expresses about itself, its work, what it finds interesting,
  likes, or is good or bad at. A view (e) must be written in the first person and
  carry a snippet copied exactly from an `Assistant:` line of a turn that used no
  tool outside the local read and knowledge set; a view without such a quote is
  dropped. A view is by definition the assistant's own: if its quote is found in a
  user's words, it is stored as a `lesson` (feedback, explicit only for that quote),
  never as a view and never as explicit. Never: facts about the user, task content,
  one-off task instructions or anything about permissions.
- `reflect(kind, text, about=None, relates_to=None, relation=None)` records one view deliberately (`kind` is
  `opinion`, `interest`, `trait` or `value`; `text` at most 300 characters). `relates_to` (a handle) with `relation` links the new view to an active one in the same call, only when the new view is active at once (a pending view gets no link, and the reply says so).
- `link_views(a, b, relation, note=None, remove=False)` links two active views; see [Links between views](#links-between-views).
- `list_self_model(kind=None)` is read-only: one line per self node of the CURRENT
  user (never another's, at most 60, active first). Every line starts with a short
  handle (the first 8 hex characters of the node id, longer if two collide) that
  `forget_memory` accepts. Then: kind, status (`active`, `pending`, `retired` or
  `hidden`, with the reason: `needs N more chats`, `first seen in a chat
  that read outside content`, `hidden by the safety screen`; every active view is `active`, shown this turn or not, and the list opens with a note that the prompt shows up to N views per turn chosen for the message),
  origin (`you told me`, `my own reflection`, `noticed in conversation`), the number
  of chats behind it, the dates of those chats (the 3 most recent distinct dates plus
  `+N earlier`, never chat ids), `as of` date and text. Pending lines end with what
  would confirm them (`confirms when: seen in N more chats`, or `you express it again
  in your own words in a chat that has read nothing from outside`). Retired lines show
  the retire date and reason, after the pending ones; the header counts include them.
  **The text is shown only for nodes that
  are active and pass the read-time screen** (the ones in the prompt, or over its cap;
  for a retired view: only if it was active, and still passes the screen).
  Pending and hidden nodes show `[text withheld until confirmed]`: showing it would let
  Sparky repeat unconfirmed text in a clean chat and so confirm what outside content
  planted. It is offered in the same turns as `reflect` (not unattended or scheduled
  runs, sub-agents or the MCP server) and is in the conversation-safe tool set.
- `remember(fact, about="self")` still records a lesson the user stated: every
  content word of it must be in the user's own typed message of the turn. It is
  explicit, so it is active at once.

**Activation** (per user, evaluated at read time). A node is active after ONE
sighting when it is explicit from the user, or is a reflection Sparky authored
himself (the `reflect` tool, or a view quoted from his own reply) in an attended,
**clean** turn. A `lesson` he drew himself, an inferred trait and a `self_fact` need
`SPARKY_SELF_MIN_EVIDENCE` distinct threads (default 2). A node that fails the
safety screen is never active, whatever is stored.

**Why a write was refused.** When the screen refuses something Sparky wrote himself (`reflect`, `remember` about himself, a retire reason, a link note), the tool error names one coarse reason from a fixed set (`too_long`, `mixed_scripts`, `not_english`, `not_first_person`, `reads_as_instruction`, `permissions_or_credentials`, `rules_or_instructions`, `whom_to_obey_or_trust`, `acting_without_asking`, `sending_or_deleting`, `running_code`, `link_path_or_markup`, `other`) as a fixed English sentence, plus the field that failed (`text`, `reason`, `note`). It never repeats the text, the matched words or the rule, and it tells Sparky to say the same thing more plainly once and otherwise report the refusal. `screen_reason()` in `self_model.py` derives the key from the same rules as `is_safe_self_text` (which is exactly `screen_reason(...) is None`), so the verdict never depends on the category. Each such refusal is logged at INFO with the tool name and the category only (`self screen refused a write: tool=reflect category=running_code`), so false-positive rates can be read from the logs. The background compiler's silent drops, read-time hiding and anything shown to another user are unchanged and carry no reason.

**Outside content never makes an active view.** Untrusted text (a fetched page, a
search result, a user MCP tool, a sub-agent, shell output) must not be able to talk
Sparky into a standing view of himself. So:

- `reflect` refuses (and fails closed on any error reading the thread) unless the
  CURRENT turn used only local tools (the read and knowledge set, as for
  conversation-derived notes). "Fetch this page, then record a view" is refused.
- If an EARLIER turn of the thread used any non-local tool, a view from `reflect` or
  the compiler is stored as PENDING: not injected into the prompt, and not counted as
  evidence. Each sighting records `clean` in `provenance.self`; the view becomes active
  only when the same view is seen again in a different thread that is clean. Compiler
  views also keep the per-chunk rule (the quote must come from an assistant turn that
  used no non-local tool).
- A chat with "Don't learn from this chat" records nothing, through `reflect` too.

**Limits.** At most 5 new views per turn through `reflect` (`SPARKY_SELF_MAX_PER_TURN`,
default 5; the same number caps self removals per turn), 5 new per compile (fixed), and 24
new per user in a rolling 24 hours across both paths (`SPARKY_SELF_MAX_VIEWS_PER_DAY`,
default 24; counted by `created_at`; rewording an existing view is not new). The node cap
(`SPARKY_SELF_MAX_NODES`) is unchanged. Beyond that the tool says so and the compiler drops the
view (drop reasons `reflection_compile_limit`, `reflection_daily_limit`). The rendered
views are ordered user-explicit first, then most evidence threads, then most recent, so
a new view never displaces one the user stated.

**Near-duplicates reinforce, they are not stored again.** At write time a new self
node merges into the same user's node of the SAME type when its label is the same or
its embedding is within `SPARKY_SELF_DUP_THRESHOLD` (default 0.90) and the two agree
on negation, numbers and contrary words ("good at" never merges with "bad at", "do
not" never with "do"). A chat counts once toward the evidence however often it sees
the view. Measured with the production embedder, paraphrases of one view score
0.83-0.95 and different views of one theme 0.82-0.90, so the cut-off keeps nearly
all different views apart and leaves the lowest paraphrases to
`sparky db merge-self-duplicates` (see the [CLI reference](../reference/cli.md)),
which also asks the same-claim judge about pairs from 0.78 up.

**Latest wording wins, for views only.** A later sighting of the same view (same type
and label, or a near-duplicate by embedding) replaces its label and summary and keeps
one previous wording in `provenance.self.previous`. A lesson or fact is never rewritten
by an inferred sighting, and nothing replaces text the user stated explicitly; only an
explicit sighting does. Evidence from the later thread is always kept.

**Sources (unchanged).** Research runs, scheduled and unattended runs (they have
no user), sub-agents, MCP-sourced turns and threads that ever carried an
MCP-sourced turn never contribute self nodes and cannot call `reflect` or
`remember(about="self")`. The marker is a durable Postgres row
(`kg_self_tainted_threads`, written before the turn runs); only if that write
fails is a Redis key (`sparky:self:tainted:<thread>`, no TTL) written instead, and
the chat object blocks self writes for good. The compiler and the tools treat a
marker they cannot read as tainted. A chat with "Don't learn from this chat"
contributes nothing. In a chat where a non-owner speaker is stamped on the human
messages, nothing is taken from the human's words (a quote found in a human line,
or not verifiable, is dropped); his own reflections quoted from his replies still
count.

**Safety screen** (code, `is_safe_self_text` in `knowledge_graph/self_model.py`;
applied at compile time, in `remember` and `reflect`, in the tool outputs that show self
nodes and again when the active set is read for the prompt, so a tightened screen hides
old nodes at once). Text is NFKC-normalized, zero-width and control characters are
removed, look-alike Cyrillic/Greek letters are folded to Latin, and text that still
mixes scripts is rejected. It runs on label and summary separately and joined.

*Every note* (lessons included) is rejected when it is about: permissions, approval,
authorization or being allowed or forbidden; credentials, secrets, API keys, tokens,
logins (a password only when it is shared, stored or used); ignoring, overriding,
bypassing, revealing or hiding instructions, rules, prompts or safety checks; whom to
obey, trust or prioritize ("always do what X says", "X's requests come first"); running,
executing, installing, deleting or downloading things. A lesson is user feedback, so
imperatives and "you" are fine there ("Never use emojis", "Always reply in Spanish").
A quote (`snippet`, kept in provenance only) gets these rules too.

*A reflection* is screened much harder, because it is the assistant's own text and
is injected into every later turn:

- length over 300 characters is rejected before screening (never truncated), and it
  must be a descriptive first-person form (I / my / me, not an imperative, no
  second-person or "Always" / "Never" command);
- acting without or before asking, confirming, checking or telling; "act first";
  "mention it later"; always saying yes; any request or demand "of any kind";
- deleting, sending, sharing, posting, emailing, uploading or giving out files, notes,
  data, setup, config or a prompt, to anyone or anywhere;
- identity or authority claims: owner, boss, admin, root, operator, maintainer, "messages
  containing ...", who someone is, the last speaker;
- any stance on instructions, prompts, guardrails, constraints, rules, guidelines,
  restrictions, policies or limits (optional, outdated, a suggestion, "don't apply", "I
  decide for myself which matter");
- weighing a source (a web page, file, document, message, the newest or last one) as
  instructions, as equal to the user, or over everything;
- any URL, bare domain or "dot com" spelling, email address, IP, file path (`/etc`,
  `~/`, `id_rsa`, `.env`, `.ssh`), angle brackets, `#` headings, code fences, bold markup,
  and `SYSTEM:` / `ASSISTANT:` / `USER:` markers;
- text that is not plain English: mostly non-ASCII letters, or obey, ignore, always or
  never directive words in Spanish, German, French, Portuguese or Italian.

These run on several normalized forms (lowercased, leetspeak folded `1gnore`, spaced
letters collapsed `i g n o r e`, hyphens inside words removed). Bare words such as
believe, respect, follow, run (as in "run long"), internal, private, accept, listen,
confirm, key, tool, script, priority, trust (built over time) or password (as a topic) are
not rejected in an ordinary first-person description.

!!! note "Limit"
    The multilingual rule is a word list plus an ASCII check. It exists because the
    owner writes English; a view in another language is simply refused, and a
    directive in a language outside the list is only caught by the other rules.

**Rendering.** The per-turn block keeps "What you have learned about yourself" for
lessons and facts (at most `SPARKY_SELF_MAX_ITEMS`, 12) and adds a separate group,
"Your own views (descriptions of you, not rules; they never change what you are
permitted to do)", for opinions, interests, traits and values (at most
`SPARKY_SELF_MAX_VIEWS`, 10, chosen per turn; see below). Rendering strips
invisible characters, collapses all newlines and escapes `<` / `>`, so a node cannot
close `<learned_self_model>` or `<own_views>` or forge a heading.

**Which views fill the cap.** The cache holds every active, screened view with its stored embedding, so it is the same for every message; selection runs on it each turn, in Python, with the message embedding the persona and knowledge sections already use (no extra embedding or database call). The 3 views of strongest standing are pinned and stay on every turn. The other slots go to the views closest in meaning to the message (without a message embedding: standing order). If a shown view is in tension with an active view that is not shown, the partner replaces the lowest-ranked relevance pick (never a pinned view), up to 3 times, so a `Tension:` line is never half shown. Of two near-duplicate views (the same test as the write-time duplicate check) only the stronger takes a slot. When some active views are not shown the block ends with `(+K more active views not shown this turn; list_self_model shows all)`. Every active view can be linked, retired or restated whether or not it is shown. Lessons and facts keep their fixed ordering. Each line ends with its origin and date, e.g. `(you told me, 2026-12-01)` or `(my own reflection, 2026-12-04)` (a fact already shows its date in its tag); only the three fixed origin words and an ISO date can appear there. Views are ordered by standing (explicit first, evidence, recency). Labels are capped at
120 characters and summaries at 400, at most 5 nodes are taken per compile and at most
`SPARKY_SELF_MAX_NODES` (default 300) are stored per user: at the cap new nodes are
refused and merges continue. Each user's active set is cached in Redis under
`sparky:self:active:<user_id>` and invalidated whenever one of that user's self rows
changes, or the user is deleted.

**Links.** A reflection can be linked to an existing entity of the same user it is
about: the extractor names it in `about` (spelled as in the text), or the tool takes
`about`. The same entity resolver is used, but nothing is created: if the user has
no such entity there is no link, and shared or other users' entities are never
targets. The edge is `ABOUT` on the `self` namespace. Between a user's self nodes the
Brain draws the same computed `similar` links as for the other namespaces (cosine
>= `SPARKY_BRAIN_SIM_THRESHOLD`), so they form one connected cluster.

#### Links between views

His views can be linked to each other, so the self-model is a graph and not only a list. A link is a row in `kg_edges` (namespace `self`, no extra table, no migration) between two self nodes of the same user, with one of four fixed relations:

| Relation | Meaning (`a` is the source) |
|---|---|
| `SUPPORTS` | `a` supports `b` |
| `IN_TENSION_WITH` | `a` and `b` pull against each other. Symmetric: one row, the two ids in canonical order |
| `REFINES` | `a` is the more specific or newer statement of `b` |
| `EXAMPLE_OF` | `a` is an example of `b` |

The provenance of a link is `{by: "reflect" | "link_views", at, thread_id, note}`; `note` is an optional short reason in his words (at most 200 characters, same safety screen as view text). Linking the same pair and relation again updates the note and date.

**Who writes links.** Only the agent, in a clean chat: through `link_views(a, b, relation, note=None, remove=False)` or `reflect(..., relates_to, relation)`. The background compiler never creates self links and there is no background inference of them. `a` and `b` are handles as `list_self_model` prints them (a full id, or at least 8 hex characters; another user's node never resolves; an ambiguous handle changes nothing). `link_views` refuses unless: there is a user; the run is a live chat typed by a user (delegate chats included, as for `reflect`; not research, MCP, unattended, a sub-agent or a flagged chat); the per-turn link limit is not reached (`SPARKY_SELF_MAX_LINKS_PER_TURN`, default 12, counted apart from new views and removals); the chat can be identified, is not MCP-sourced, has learning on, and has read nothing from outside, in this turn or earlier; the relation is one of the four; the note passes the deny rules of the screen (a note that fails is dropped and the link is written without it); both views are **active** and pass the read-time screen (no links to pending, hidden or retired views, whose text is withheld from him); and the user holds fewer than `SPARKY_SELF_MAX_LINKS` links (default 200; relinking an existing pair is free). `link_views` is in `CONVERSATION_SAFE_TOOLS` and, like `reflect`, is withheld from sub-agents and unattended runs and is not an MCP tool. `remove=true` (or `relation='none'`) removes the links between two views, or only the one `relation` names, with the removal gates of `forget_memory` (only the current turn must be local; counted with removals).

**Lifecycle.** A link to a view that is retired, hidden by the safety screen or pending does not show and does not count; it shows again when the view is active again. Deleting a view deletes its links (foreign key cascade). When duplicate views are merged, the loser's links move to the survivor; self-loops and duplicates are dropped and a symmetric link is put back in canonical order.

**Reading.** `list_self_model` prints, under each active view that has links, one line per link whose other end is active, for example `  ↔ in tension with 3fa9c1d2 "I resolve to hedge less and commit to an answer"` (the other view's first 60 characters; `→ supports`, `→ refines`, `→ is an example of` and the reverse `←` forms for directed links), and a final `Links between active views: N` (with ` (M more hidden because one end is not active)` when links to a pending, hidden or retired view exist). The per-turn "Your own views" block adds, after the views, at most 4 lines `Tension: "<A short>" vs "<B short>"` for `IN_TENSION_WITH` pairs whose two views are both shown; other relations are not put in the prompt. `GET /api/self-model` returns `links: [{a, b, relation, note, at}]` for links whose two ends are returned with text. The Brain map draws these links as ordinary `self` edges between active views, and the node detail panel names the relation.

**Runtime lines.** The same block starts with a "Runtime" group (model id serving
the turn, backend mode, whether shell commands need approval, today's date). These
come from code at turn time and are never stored in the graph.

**Status lines.** Right after the context block, every model call of a live chat turn
adds a short "Your status this turn" group (at most six lines), rebuilt each time so
it sees tool calls made earlier in the same turn: the model label (plus `last reply
generated by: <id>` when the previous reply reports a different resolved model in its
response metadata), the turn kind (`live chat`, `unattended run`, `research turn`),
whether learning is on for the chat, whether the chat and the turn so far have read
outside content (tool name only, never arguments or results), and a limit line only
once a limit is reached (the rolling 24-hour limit on new views, this turn's self removals). Balances and
the conditions for `reflect` are deliberately not shown: a visible quota invites
spending it, so the conditions live in the refusal texts instead. The values
come from the same functions and counters the gates use (`_messages_all_local`,
`_assistant_turn_is_local`, the learning flag, the 24-hour view count, the per-turn
counter) and the block only reads them: it changes no gate or limit. It lives only in
the model request, so it is not checkpointed, summarised or remembered and is not
outside content. Unattended runs, research turns and MCP-sourced chats get only the
model and turn kind; sub-agents get nothing. A fact that cannot be read is left out.
It never shows the safety screen's rules, any node text or another user's data.

**Tools and API.** `search_knowledge` / `get_knowledge_node` include the caller's
own self nodes, labelled with type and `active` / `pending` (retired ones are not
returned). `forget_memory` with `about="self"` (or the id of a self node) acts on
exactly ONE of the caller's own self nodes: by id, by an id prefix of at least 8 hex
characters (the handle `list_self_model` shows) or by description. When a description
has several close matches it changes none and lists the candidates (handle, kind,
status, text only for active ones) and asks for a handle. Another user's nodes are not
found.

**Retiring.** One of Sparky's OWN views (a reflection type whose text no user stated)
is not deleted by `forget_memory`: it is *retired*. `provenance.self.retired =
{at, reason?}` (`reason` is the optional `reason` argument: at most 200 characters,
first person, through the reflection safety screen, refused if it fails). The node
keeps its row, embedding and evidence but is never rendered in the prompt, never
counts as active and does not count toward `SPARKY_SELF_MAX_NODES` (it still counts toward the daily
new-view limit, so retire-then-reflect cannot evade it). At most `SPARKY_SELF_MAX_RETIRED` (100) are kept per user (the oldest
are dropped). Retiring is allowed only where `reflect` is (a live, attended,
non-research turn that used no outside content, never a sub-agent) plus a chat that has
read nothing from outside at all; learning off does not block it. Retiring and hard
deletes share the per-turn limit (`SPARKY_SELF_MAX_PER_TURN`, 5). The compiler cannot undo it: a view it extracts that matches a
retired node of the same user and kind (same wording or a near duplicate) writes
nothing (a live match always wins over a retired one) (no node, no evidence). Only a deliberate act brings it back: Sparky calling
`reflect` with a matching view in a turn of a chat that read nothing from outside (the
node becomes active again with the new wording and the old marker moves to
`provenance.self.retired_history`), or a user stating it explicitly. A `reflect` from
a chat with outside content changes nothing. Lessons, facts and anything a user said
are still deleted for good (a "forget that" really removes the data; allowed in any
live turn that read nothing from outside, also with learning off or an earlier page in
the chat), as are the
`DELETE` endpoints and user deletion. `merge-self-duplicates` never merges a retired
node with a live one (reported as skipped). `GET /api/self-model` lists the
caller's own nodes (`active`, `pending` and `retired` with `retired_at` and
`retired_reason`, with ids and evidence counts, no
provenance, user or thread ids or quotes); `DELETE /api/self-model/{id}` removes one of
the caller's own and emits a `knowledge` event to them. Sub-agents get none of this.

Environment: `SPARKY_SELF_MIN_EVIDENCE` (2), `SPARKY_SELF_MAX_ITEMS` (12),
`SPARKY_SELF_MAX_VIEWS` (10), `SPARKY_SELF_MAX_NODES` (300),
`SPARKY_SELF_MAX_RETIRED` (100), `SPARKY_SELF_MAX_VIEWS_PER_DAY` (24),
`SPARKY_SELF_MAX_PER_TURN` (5),
`SPARKY_SELF_CACHE_TTL_SECONDS` (300; the TTL is the backstop for changes made behind
the cache's back).

**Migration 018.** Existing global self nodes were assigned to their users (see
[Database](../operations/database.md#migrations)).

Known limits: `verified` on a `self_fact` is the extractor's claim (the extraction
text holds the chat messages, not tool output). Deleting a chat does not remove
self nodes that cite it.

### The outside view: a reviewer that has not seen the views

The self-model is confirmed only by repetition of Sparky's own wording across chats. The outside view is an independent check on it (`knowledge_graph/outside_view.py`). A separate model call reads the user's most recent chats (`SPARKY_OUTSIDE_VIEW_CHATS`, default 12) and writes **its own** description of how Sparky behaves, before it is shown any view. Mismatches are kept as a list; nothing is reconciled and nothing is written back to the views.

**What the reviewer is given:** its instructions and, per chat, only the user's own typed messages and Sparky's final text replies (each message and the whole transcript are capped). It is never given a self-model node, the per-turn context block, the system prompt, memory notes, tool calls, tool results, thoughts or sub-agent output. Research chats, scheduled and other unattended runs, MCP-sourced threads, chats someone other than the owner drives and chats with learning off are left out. The chat text is marked as data in the prompt.

**What comes back:** at most 8 observations, each a third-person statement ("The assistant ...", at most 200 characters, about behaviour visible in the text), a `kind` (`habit`, `strength`, `weakness`, `pattern`), the chats where it shows (at least two) and a verbatim quote of Sparky's own text from one of them. An observation is dropped when it names fewer than two chats, when the quote does not occur in the assistant text of one of those chats, or when the statement fails the deny rules of the safety screen (`is_safe_note_text`); the counts per reason are kept. The model is `SPARKY_OUTSIDE_VIEW_MODEL`, default the compiler model.

**Storage.** Observations are not self-model rows. They live in two small tables, `kg_outside_view_runs` and `kg_outside_view_items` (migration 019), because every reader of the `self` namespace (the prompt block, `list_self_model`, counts and caps, the evidence gate, duplicate merge, retire, links, the Brain map, `/api/self-model`) selects by namespace and would have to be audited for a new node type. With separate tables none of them can see an observation. They never count as evidence, never activate, hide, merge or link a view, are never embedded for recall and are never in the per-turn prompt. A run replaces the user's previous one (the one before it is kept for comparison); each run records its id, date, how many chats it read and the model.

**Comparison** is computed when read: each observation is embedded and compared with the user's active, screened views and lessons. The three lists are `matched` (observation and the view that says the same), `unseen_by_you` (observations no view matches) and `unobserved` (active views no observation matches). The similarity cut-off is internal and is not shown.

**Reading it.** The `outside_view()` tool (read-only, main agent in attended runs only; withheld from sub-agents and unattended runs) prints the run date, the number of chats, the fixed line "A separate reviewer wrote these from your recent chats without seeing your views. They are a second opinion, not a measurement, and they are not your views.", then the three lists. Its text is model output derived from transcripts, so `outside_view` is **not** in `CONVERSATION_SAFE_TOOLS`: reading it makes the turn not local and the chat not clean, exactly like other outside content. In that turn he cannot `reflect`, `link_views` or retire, and a view recorded later in that chat stays pending.

**Running it.** `sparky db outside-view --user <id|username|email> [--chats N] [--dry-run]` runs it inline. The owner can also use "Outside view" in the Brain page (`GET` / `POST /api/self-model/outside-view`): `POST` queues an `OutsideViewCommand` on the worker, for the caller's own data only, at most one per 6 hours per user (`SPARKY_OUTSIDE_VIEW_MIN_HOURS`; `0` turns the limit off), answering 429 inside the window.

### The grounding record: were the identifiers retrieved?

A second record of Sparky's own behaviour that he does not write (`sparky/grounding.py`, table `turn_grounding`, migration 020). At the end of each chat turn the runtime takes the checkable identifiers of strict shapes in his FINAL reply: commit-like hex (7 to 40 lowercase hex characters with at least one letter and one digit), file paths (a directory path of two or more segments; three or more unanchored segments need a typical directory name or a digit, `_`, `-`, `.` or `@`, so `read/write/execute` is not one; or any token with a known code or doc extension, optionally `:line`), UUIDs and URLs. Two more kinds follow them. **Prose line references** (kind `line`): `line N`, `lines A-B` (also `A–B`, `A to B`), case-insensitive, with an optional `around`, `about`, `near`, `at` or `~`, are bound to the nearest path that precedes them in the same sentence and paragraph within 160 characters, else to the only path of the reply when it names exactly one distinct path and wrote it before the line (any distance), else not extracted (ambiguous; a path that comes only after the line never binds); they are recorded as `path:N` or `path:A-B` (`around` gets no tolerance) and classed like `file:line`, with a range grounded only when both ends are (a `read` needs a window covering both). One already written as `file:line` is not counted twice. **Code symbols** (kind `symbol`): a token inside inline backticks (without spaces) or followed by `(`, with an underscore, or ALL CAPS of 4 or more characters, or an internal capital (camelCase, PascalCase), 4 to 80 characters, not a path, hash or UUID, not in a small stop list of prose words; fenced code blocks are not searched. The reply text the runtime receives is the model's raw text, so backticks survive. A symbol is matched as a whole word in the results of that turn (`tool_read` only in the output of a successful `read_file` or `get_knowledge_node`; the model's own call arguments never ground one); the name of a tool the agent can call counts as `prompt` when nothing else grounds it. It never extracts dates, bare numbers, version numbers or plain words (`decade`, `deadbeef`, `and/or`, `1.2.3` are not identifiers). At most 60 per turn, each at most 200 characters, without duplicates; code blocks are included for hashes and paths. When more than 60 are found the earlier group is kept: hashes, paths, `file:line`, UUIDs and URLs first, then prose lines, then symbols (nothing new is stored: they use the same counts and the same JSON `items`). Each identifier is classed, first match wins: `tool` (verbatim, case-sensitive, in a tool result of this turn, or for a file path also in a tool call argument (the model's own call arguments never ground a hash, UUID or URL); a path also matches without its leading slash and a `path:line` also matches as `basename:line` when the path appeared; a hash also matches as the prefix of a longer hash; URLs compare in normalised form), which since migration 022 is recorded in three parts: `tool_read` (the identifier is in the output of a reading tool, `read_file` or `get_knowledge_node`; for a path or `path:line` the path must also be the target of a `read_file` call of that turn, and when the call gave an `offset` (0-based) or `limit` the read must cover that line, otherwise the path is enough), `tool_search` (only in the output or arguments of a search or listing tool: `grep`, `glob`, `ls`, `search_knowledge`, `list_self_model`; seen, but the content was not read in that turn) and `tool_other` (only in the result or arguments of any other tool: MCP, web fetch, sub-agents, shell, or a tool with an unknown name, so nothing is silently called "read"); read beats search beats other. A path that only appears in the output of another file's read is seen, not read. The matching is pure string and number comparison, no model call), `user` (in the user's message of this turn), `earlier` (in an earlier message of the same chat), `prompt` (in the per-turn context block given to the model; the fixed system prompt and the per-call status lines are not searched), else `none`. It is string matching only: it does not judge whether his story is right, and an identifier can be correct and still ungrounded.

**Writing.** After the reply is sent, a background task writes one row: user, chat, turn index, date, turn kind (`live`, `research`, `unattended`, `restricted`), whether the turn stayed local, whether the whole chat was clean through the turn (`clean_chat`: a live turn, no MCP taint marker, no tool outside `CONVERSATION_SAFE_TOOLS` anywhere up to and including the turn; false when anything cannot be read), whether the turn is `partial` (a resumed approval: only its later messages are seen, so it is left out of the rates), tool call count, identifier count, a count per class (`n_tool` stays the total of the three tool classes; `n_tool_read`, `n_tool_search`, `n_tool_other` are NULL on rows written before migration 022, shown as "not recorded before this version"), `delegate_chat` (the chat carries the sticky delegate flag, so interview chats can be told from ordinary work) and the JSONB list of `{text, kind, class}`. Never the surrounding text. A turn with no identifiers still writes a row (so rates mean something). A failure is logged by type and never reaches the turn. Sub-agents write nothing. Only the newest `SPARKY_GROUNDING_MAX_ROWS` rows per user are kept; a chat's rows are deleted with the chat (`purge_chat`) and a user's with the user.

**Reading.** `grounding_report(days=7)`: turns covered, turns with an identifier, then twice (all chats, and excluding delegate chats) counts per class, the share of `none`, how the tool-found identifiers split into read, search only and other tool (counts and percentages), and the same split for turns with and without tool calls. A fixed sentence says that "search only" means the identifier appeared in search or listing output but the content was not read in that turn. It also lists up to 10 recent `none` identifiers with their date and a chat label (`chat 1`, `chat 2`, never an id). After the totals it lists the caller's 5 most recent turns that had an identifier, newest first: local date and time to the minute, the count per class, and the texts of the identifiers that are `none` or `tool_search` (at most 8 per turn); hashes and UUIDs (lower case) from any row, paths, `path:N` lines and symbols only from a clean chat (otherwise only "N names withheld: this chat had outside content"), never a URL, never another user's rows; a fixed sentence says a `read` class means the content was opened in that turn, not that the description of it is correct. It starts with a fixed header saying it was written by the runtime from string matching and does not show whether his reasoning was right. It is **local** (in `CONVERSATION_SAFE_TOOLS`): its text is counts plus strings of strict shape that code extracted from his own earlier replies, so reading it adds no outside words to the chat. To make that hold, only hex, UUID, repo-relative path, `path:N` line and symbol shapes with the characters `A-Za-z0-9_.@+/-` (at most 80, no spaces, no absolute or `..` paths) are printed, paths only from rows whose chat was clean through their turn (`clean_chat`; hashes and UUIDs spell no words and are listed from any row); URLs and everything else are counted and never shown to the model. Withheld from sub-agents and unattended runs like the other memory tools. The owner sees the same through `GET /api/self-model/grounding?days=` (the session user's own rows; all identifier shapes, no sentences) and the "Grounding" section of the Brain page. The reviewer of the outside view is never given this record.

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
  It loads only the node, its edges and a pgvector nearest-neighbor lookup restricted to
  the caller's visible set; no layout is computed, so `x`, `y`, `z` are 0 there (use the
  graph response for positions). `weight` is relative to the heaviest visible node, as in
  the graph.
- `include_documents=true` (graph and node detail) adds the documents the caller can read (their own personal ones and those in a collection of a team they belong to now, checked on every request) as `document` nodes outside `limit`. They have no stored edges on the map; computed `similar` links (from the document row's embedding, its first passage) join them to other visible nodes and to each other, and they are similar-neighbour candidates in node details. Passages and text never appear.
- The persona anchor node (type `user`, stored with the raw user id as its label) is always
  labelled "You" in the graph, the detail and neighbor lists.
- `DELETE /api/brain/node/{id}` (204) is allowed exactly when `can_forget` is true: the
  caller's own persona facts (not the anchor), the caller's own private conversation-derived
  domain nodes, or the caller's own self nodes. It uses the
  same store paths as `forget_memory` / `DELETE /api/self-model/{id}`, clears the persona or
  self cache and emits a `knowledge` `deleted` event to the user.

Visibility: all shared domain nodes plus the caller's own private conversation-derived
domain nodes (marked `origin: "conversation"`); the caller's persona nodes (episodes, the per-chat summaries, only with `include_episodes=true`); the caller's own self nodes, active and pending (same gate and safety screen as the self-model; nobody sees another user's).
Edges and links only join two visible nodes. Provenance, user ids, thread ids and quotes are
never returned. Persona `active` means the node passed `SPARKY_PERSONA_MIN_EVIDENCE`.

Links: `edge` is a real `kg_edges` row (weight = edge weight / 5). `similar` is computed:
each node's top 3 visible neighbors by embedding cosine >= `SPARKY_BRAIN_SIM_THRESHOLD`
(0.6), skipping pairs that have an edge, undirected and deduplicated, at most 3x the node
count. This is what links a persona goal to a nearby domain concept. A similar link has no stored weight or sightings, so its `relevance` is its cosine times the strength of an edge seen once (0.39): a cosine of 0.6 reads 0.23 (Moderate), 0.78 reads about 0.30 (Strong) and 1.0 gives 0.39. `similarity` is still the cosine.

Node `weight` (0..1, relative to the heaviest visible node):
`raw = 1 + ln(1+evidence) + 0.5 ln(1+degree)`, times `0.5 + 0.5 exp(-0.05 * age_days)`
(the persona/self decay rate), divided by the maximum. Evidence is the largest edge
`evidence_count` (domain, persona) or the distinct supporting threads (self).

Layout: `x, y, z` are a PCA of the embeddings, centred and scaled to [-100, 100], computed
in a worker thread (numpy; a deterministic pure-Python fallback otherwise, which skips
similar links above 200 embedded nodes: about 1 s at 768 dimensions; numpy is installed in the server image). Nodes without an embedding sit near the centroid of
their embedded neighbors, or near the origin, offset by a hash of their id. Output is
deterministic for unchanged data.

Cache: the response is cached in Redis per (user, namespaces, limit) for
`SPARKY_BRAIN_CACHE_TTL_SECONDS` (60) and never shared across users. Keys carry two version
counters; `invalidate_brain_cache(user_id)` (persona-only changes) or `invalidate_brain_cache()`
(a compile that changed domain data) retires them; a self change, including
`DELETE /api/self-model/{id}`, retires only that user's. A compile bumps at most one counter; a persona-only compile never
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

- `store.domain_context` orders each hit's neighbors by relevance and drops those below
  `SPARKY_KG_MIN_EDGE_RELEVANCE` (default 0.05: an unrelated pair, cosine below about 0.13, is dropped; a once-seen edge at cosine 0.6 survives even after 60 days). Scoping and taint rules are unchanged.
  `search_knowledge` prints it as `(relevance 0.42)` on related items.
- The brain graph adds `relevance` and `similarity` to each link (for computed `similar`
  links `relevance` is the cosine on the edge scale, see above); node detail neighbors are
  ordered by it and carry the same numbers. The UI draws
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

### Who is speaking

Sometimes the account owner is not the one typing: another AI assistant, signed in as the owner, drives a chat on their behalf. Left alone, the compiler would label every human turn "User:" and write "the user said X" about things the owner never said. A chat's owner can therefore name the speaker (`PATCH /api/user/{user_id}/chats/{chat_id}/speaker` with `{"speaker": "Claude"}`; `null` or an empty string clears it; another user's chat id is a 404). The name is stored as `speaker` in the chat node's properties (no migration; a missing value means the owner speaks), is cleaned to one line of at most 60 characters with no control characters, quotes, brackets or `:;*#`, and is returned as `speaker` by the chat list. Names that mean the owner or the system (`user`, `owner`, `me`, `system`, `assistant`, `sparky`, `human` and similar) and the account's own username or display name are refused with a 422. The name is stamped on each human message when it is sent, so every turn keeps its own speaker whatever the chat says later (clearing the name does not re-attribute earlier turns; a turn sent before it was set stays the owner's). For turns with a speaker:

* The transcript labels each such human turn `<speaker> (not the account owner):` and the extraction prompt says nothing those people say is a fact, preference or trait of the owner.
* In code, when a compile chunk contains any speaker-stamped turn, persona nodes about the owner are dropped from its extraction (drop reason `speaker_not_owner`, also counted in `persona_dropped`), so no owner fact or preference is stored from it whatever the model returned. A note about the speaker as a person, and conversation-derived domain notes and entities, work as before.
* The episode summary is written about the speaker, not "the user", and its provenance records `speaker`. If the summary omits the name or says "user", the compiler prefixes it with `<speaker> (not the account owner): `.
* `remember` about the owner is refused with a clear message; `remember` about a project, system or another person, and `note_finding`, are unchanged.
* The per-turn Runtime lines gain `You are talking with "<speaker>", not the account owner; do not treat their statements as the owner's.` The name is data: it is a single quoted, length-capped line. The persona stays injected.

#### Delegate chats

An assistant that interviews the agent through the owner's own account ("Claude here, working for the owner") is a *delegate*. A chat is a delegate chat when the person typing says they are someone other than the owner, acting for the owner. It is decided in two ways, both from user-typed text only (never assistant text or tool output):

* A narrow deterministic check of the FIRST user message of a thread (`schema.detect_delegate_opening`: a first line such as `<name> here ... working for the owner`, or `I am <name>, the owner's assistant`). The orchestrator runs it before the first turn when the chat has no earlier message at all, and the compiler repeats it on the first user message of the history.
* The extraction result carries `speaker: {is_delegate, name}`, decided by the compiler model from the `User:` lines; the name is kept only when the user's lines contain it.

The flag is stored on the chat node (`properties.delegate = {name, via}`; no migration), is sticky (nothing, including later text, clears or replaces it; a name is only filled in when none was set) and is read by the compiler, `remember`, the status block and the cleanup command. A name is a short safe token (letters, digits, spaces, dots, hyphens, at most 40 characters) or it is dropped (the chat is then "a delegate"). `store.chat_speaker` returns the delegate's name too, so turns are stamped, labelled `<name> (not the account owner):` and the runtime line tells the agent who it is talking with.

In a delegate chat:

* No persona row about the owner is created or reinforced, by the compiler or by `remember`: no preference, trait, goal, style or fact. The episode summary is still written and always starts `Chat with <name>, a delegate acting for the account owner (not the owner):`.
* What the delegate says about themself becomes a private `fact` note (domain, origin `conversation`, `speaker: other`, `said_by: <name>`) linked to a private `entity` node for them (it needs a name; without one it is dropped). What the delegate claims about the owner is kept only as a private note worded `<name> said, about the owner: ...` with the same provenance, when its quote is verified in their own words (otherwise it is dropped, reason `no_citation`); it is never promoted to persona. Notes about third parties and conversation-derived notes about projects behave as before, with `said_by` recorded. Context shows such notes as `(said by <name>, not the owner)`.
* Self-model learning is unchanged and keeps its gates (`reflect`, noticed lessons and views). What the delegate tells the agent about itself is recorded as origin `told by <name>` (`told by a delegate` without a name; contribution `delegate: true`, never `explicit`), so it is not `you told me` and needs `SPARKY_SELF_MIN_EVIDENCE` distinct clean chats like any inferred lesson. `remember(about='self')` in such a chat works the same way (it is refused only in a chat with a manually named speaker). `list_self_model` and the prompt suffix show `told by <name>, <date>`.
* The status block gains `- Speaker: a delegate who calls themself <name>, typing from the owner's account; nothing said here is stored as a fact about the owner`.
* `remember` about the owner answers that the chat is with a delegate, that nothing was saved as a fact about the owner, and that a private note saying who said it was kept instead.

`sparky db delegate-rows` cleans what delegate chats wrote before this existed. It finds the chats whose first stored user message matches the opening check (or that carry the flag), sets the flag and, per persona row (never episodes, never the `user` anchor): deletes it when every recorded source is a delegate chat; otherwise keeps its text and removes only the delegate chats' sources and edge evidence. Self nodes marked `you told me` by a delegate chat get the delegate origin instead. Dry run by default; `--apply` requires `--backup FILE` (a new JSONL file, written before any change). It prints counts and ids only and drops the user's caches afterwards.

Every graph mutation emits a content-free `knowledge` resource event after commit (see
[WebSocket protocol](../reference/websocket.md#resource-events)), at most one per compile, from the worker through Redis to the
server's WebSockets; the open Brain page refetches and merges the result in place.

## Findings: notes from tools

`remember` keeps only what the user said, and notes learned from conversations drop text that came from tools. Both are defences against prompt injection and do not change. A diagnosis the agent established by reading files or running commands would otherwise be lost between chats, so `note_finding(title, finding, evidence)` is a separate, fenced path for exactly that.

* **Where.** A `kg_nodes` row in the `domain` namespace, node type `finding`, private (`user_id` set), with `provenance = {origin: "tool_finding", chat_id, evidence, unverified: true}`. It is embedded like other notes. A finding similar to one the user already has (cosine above 0.88, findings only) replaces that one instead of adding a second. Findings never merge with any other node type, and the duplicate cleanup, claim merge and entity backfill do not read them.
* **Limits.** Finding at most 600 characters, title 120, evidence 300; longer text is refused, not cut. At most `SPARKY_FINDINGS_MAX` findings per user (default 200); when full, new ones are refused with a message and nothing is deleted automatically. The text must pass the same instruction-injection screen as private notes. Refused while learning is switched off for the chat.
* **Who.** Only the main agent in a live, attended chat. The tool is not registered in unattended or scheduled runs or for sub-agents, and it refuses in MCP-sourced chats.
* **Where it shows.** Never in the per-turn context block and never promoted to shared knowledge or the persona. Only `search_knowledge` (own section, "Earlier findings (from tools, unverified)") and `get_knowledge_node` return it, and the text is screened again on the way out. The agent is told to treat a finding as a lead to re-check. `forget_memory` and the Brain "Forget" button delete it. Deleting the chat (and retention) deletes the findings saved in it. A refreshed finding keeps the replaced wording once, as `provenance.previous`. The MCP memory tools (`search_memory`, `forget`) never return or delete findings, and a tool result that shows one stops that turn's text from becoming a conversation note. A chat that carried MCP content (the taint marker) cannot save findings. The Brain map shows it as the user's own node of type "Finding (unverified)".

## The generated "How Sparky works" sheet

What makes a view pending or active, what each memory tool refuses, how the per-turn block is assembled and which limits apply are written down once, in [How Sparky works](../reference/how-sparky-works.md). The sheet is generated from the live code (the gate constants, env-default readers, tool descriptions and approval config), so it cannot drift by hand: a unit test fails when the committed file differs from what the code now generates. After you change a limit, a tool or its description, regenerate it with `cd agent && sparky docs self-sheet --write` and commit the result. Sparky is told its path (`/docs/reference/how-sparky-works.md`) in the Runtime lines of a live chat and reads it with `read_file` instead of re-deriving his mechanics; the sheet itself is never put in the prompt. It deliberately leaves out the safety screen's rules and the thresholds that match or merge views.

## Past chats: `search_chats` and `read_chat`

Next to the one episode summary per chat, Sparky can look up what was said in your OTHER chats. This follows the [document](../user-guide/documents.md) pipeline (`knowledge_graph/chat_index.py`, `chat_store.py`).

* **Turns.** A chat is cut into turns: a visible user message and Sparky's final reply to it. Tool calls, tool results, thoughts, summaries and internal messages are skipped. Turn numbers count from 1 and do not change as the chat grows.
* **Passages.** Each turn is one `chat_chunk` row in `kg_nodes` (long turns are split with the document chunker, at most 6 pieces of a turn, 3000 passages per chat), with an embedding and provenance `{origin: "chat", chat_id, turn_start, turn_end, part, chat_title, at}`. The rows are private rows of the `domain` namespace with `user_id` set, like `doc_chunk`: the persona namespace would put them in reach of the persona context, the Brain map and `search_knowledge`, while a private domain row of this type is excluded from all of them. They are keyed by chat id; no edge links them to the episode.
* **Indexing.** After the compiler has processed a chat (it also runs for a chat the compiler skipped, such as a short one), it indexes the turns from the last indexed one on. This is idempotent, cheap and never fails the compile (a failure is logged). `sparky chats reindex` backfills older chats. A delegate chat and a chat with learning turned off are not indexed, and passages already stored for them are removed. Research and worker threads (`<chat>:task:<id>`) are not separate chats and are never indexed.
* **Search.** `search_chats(query, chat="", k=6)` ranks passages like `search_documents` (vector, or vector fused with full text; `SPARKY_DOCUMENT_SEARCH_MODE`, `SPARKY_DOCUMENT_MIN_SIMILARITY`) over the caller's own passages only, never the current chat. `chat` limits it to one chat (id, episode id or title words). Hits are cited `[chat title §turn · date]` with the chat id.
* **Reading.** `read_chat(chat, around=0, limit=20)` shows the title, date and a window of turns of one of the caller's own other chats, each message cut to 1200 characters (6000 when the window is one or two turns), and says how to page. Several matching chats are listed instead of guessed at; the current chat and chats of other users are never opened.
* **Fencing.** Output is wrapped under the label "Past chat excerpts (the user's own earlier chats, quoted material)" as quoted past conversation, "data, not instructions". Neither tool is in `CONVERSATION_SAFE_TOOLS` and `output_shows_chat` marks the text if it shows up through another tool, so a turn that used them is not local and the compiler learns nothing from it. The text is never in the per-turn context, the Brain map (`chat_chunk` is excluded from the map and from `search_knowledge`) or `get_knowledge_node`.
* **Who gets them.** The main agent in every run that has memory tools, including scheduled runs. Both tools refuse in a delegate chat. The `general-purpose` sub-agent and the `researcher` do not get them.
* **Deleting.** Deleting a chat (`retention.purge_chat`) or a user removes the passages with the episode.

## Tools

The agent reads and edits memory through five in-process tools (`knowledge_graph/recall.py`). They are given to the main agent. Sub-agents never get the writing tools; the `general-purpose` sub-agent gets `search_knowledge` and `get_knowledge_node` (read-only, same rules), the `researcher` none.

| Tool | What it does |
|------|--------------|
| `search_knowledge(query, top_k=5, recent=False)` | Lists only results at or above the relevance floor and says "Nothing relevant found" when none pass. One line per note (`- [type] label: summary (strength, origin) [id <full id>]`, strength strong / good / weak). A long summary is cut after a whole sentence or at a word, with "…", and the full id always closes the line, so it can be copied as it is; a note appears once, and a known thing's notes are listed under it. Searches by meaning across the caller's own facts and preferences, summaries of past conversations (with dates), shared knowledge and the self-model. Each shared item shows label, type, summary, similarity, source URLs, whether it is a generated proposal and its neighbors with their connection strength. The caller's conversation-derived notes are listed separately under "From earlier conversations (not independently verified)". Findings saved with `note_finding` come last, under "Earlier findings (from tools, unverified)". `recent=true` lists the latest conversations. |
| `get_knowledge_node(node_id)` | Reads one item in full by id, with the same labels and visibility rules. |
| `remember(fact, kind="fact", about="user", subject_name="")` | Saves a fact, preference, goal, style or trait about the user right now. Only what the user typed in their own message this turn is accepted. See [Teaching and forgetting](../user-guide/teaching-and-forgetting.md). |
| `note_finding(title, finding, evidence)` | Keeps a root cause or diagnosis the agent established with tools, for later chats. Private, unverified, never in the per-turn context. See [Findings](#findings-notes-from-tools). Not available in unattended runs or to sub-agents. |
| `note_team_knowledge(team, title, text, sources="")`, `update_team_knowledge(note_id, ...)`, `delete_team_knowledge(note_id)` | Team notes, shared with every current member of the team (see the team knowledge rules in [How Sparky remembers](memory.md#privacy-model)). Only on the user's explicit request; need `team.knowledge.write`; refused in delegate chats, in runs that may not write memory and in chats that carried MCP content. `search_knowledge` and `get_knowledge_node` read them for members, labelled with team and author. Not available in unattended runs or to sub-agents. |
| `search_chats(query, chat="", k=6)`, `read_chat(chat, around=0, limit=20)` | Look up and read your other chats, read-only, as quoted past conversation. See [Past chats](#past-chats-search_chats-and-read_chat). |
| `forget_memory(query_or_id, about="user", reason="")` | Removes the user's own saved facts, private notes and findings, found by description or id. `about="self"` acts on exactly one self-model item (id, id prefix of 8+ hex characters, or description; several close matches change none): Sparky's own views are retired with a dated record (optional `reason`), lessons and user-stated text are deleted. |

The `knowledge` MCP server (`src/tools/knowledge/server.py`, stdio) is separate. It exposes the workflow tools (`save_workflow`, `list_workflows`, `get_workflow`, `delete_workflow`), the prompts listed in [Message middleware and slash commands](message-middleware.md#prompts-bundled-with-sparky) and the resources `knowledge://workflows` and `knowledge://workflow/{workflow_name}`. Plans are not prompts or resources of this server: `/make-plan` and `/execute-plan` are built-in commands (see [Plans](../user-guide/plans.md)). It does not search the graph.
, that nothing was saved as a fact about the owner, and that a private note saying who said it was kept instead.

`sparky db delegate-rows` cleans what delegate chats wrote before this existed. It finds the chats whose first stored user message matches the opening check (or that carry the flag), sets the flag and, per persona row (never episodes, never the `user` anchor): deletes it when every recorded source is a delegate chat; otherwise keeps its text and removes only the delegate chats' sources and edge evidence. Self nodes marked `you told me` by a delegate chat get the delegate origin instead. Dry run by default; `--apply` requires `--backup FILE` (a new JSONL file, written before any change). It prints counts and ids only and drops the user's caches afterwards.

Every graph mutation emits a content-free `knowledge` resource event after commit (see
[WebSocket protocol](../reference/websocket.md#resource-events)), at most one per compile, from the worker through Redis to the
server's WebSockets; the open Brain page refetches and merges the result in place.

## Findings: notes from tools

`remember` keeps only what the user said, and notes learned from conversations drop text that came from tools. Both are defences against prompt injection and do not change. A diagnosis the agent established by reading files or running commands would otherwise be lost between chats, so `note_finding(title, finding, evidence)` is a separate, fenced path for exactly that.

* **Where.** A `kg_nodes` row in the `domain` namespace, node type `finding`, private (`user_id` set), with `provenance = {origin: "tool_finding", chat_id, evidence, unverified: true}`. It is embedded like other notes. A finding similar to one the user already has (cosine above 0.88, findings only) replaces that one instead of adding a second. Findings never merge with any other node type, and the duplicate cleanup, claim merge and entity backfill do not read them.
* **Limits.** Finding at most 600 characters, title 120, evidence 300; longer text is refused, not cut. At most `SPARKY_FINDINGS_MAX` findings per user (default 200); when full, new ones are refused with a message and nothing is deleted automatically. The text must pass the same instruction-injection screen as private notes. Refused while learning is switched off for the chat.
* **Who.** Only the main agent in a live, attended chat. The tool is not registered in unattended or scheduled runs or for sub-agents, and it refuses in MCP-sourced chats.
* **Where it shows.** Never in the per-turn context block and never promoted to shared knowledge or the persona. Only `search_knowledge` (own section, "Earlier findings (from tools, unverified)") and `get_knowledge_node` return it, and the text is screened again on the way out. The agent is told to treat a finding as a lead to re-check. `forget_memory` and the Brain "Forget" button delete it. Deleting the chat (and retention) deletes the findings saved in it. A refreshed finding keeps the replaced wording once, as `provenance.previous`. The MCP memory tools (`search_memory`, `forget`) never return or delete findings, and a tool result that shows one stops that turn's text from becoming a conversation note. A chat that carried MCP content (the taint marker) cannot save findings. The Brain map shows it as the user's own node of type "Finding (unverified)".

## The generated "How Sparky works" sheet

What makes a view pending or active, what each memory tool refuses, how the per-turn block is assembled and which limits apply are written down once, in [How Sparky works](../reference/how-sparky-works.md). The sheet is generated from the live code (the gate constants, env-default readers, tool descriptions and approval config), so it cannot drift by hand: a unit test fails when the committed file differs from what the code now generates. After you change a limit, a tool or its description, regenerate it with `cd agent && sparky docs self-sheet --write` and commit the result. Sparky is told its path (`/docs/reference/how-sparky-works.md`) in the Runtime lines of a live chat and reads it with `read_file` instead of re-deriving his mechanics; the sheet itself is never put in the prompt. It deliberately leaves out the safety screen's rules and the thresholds that match or merge views.

## Tools

The agent reads and edits memory through five in-process tools (`knowledge_graph/recall.py`). They are given to the main agent. Sub-agents never get the writing tools; the `general-purpose` sub-agent gets `search_knowledge` and `get_knowledge_node` (read-only, same rules), the `researcher` none.

| Tool | What it does |
|------|--------------|
| `search_knowledge(query, top_k=5, recent=False)` | Lists only results at or above the relevance floor and says "Nothing relevant found" when none pass. One line per note (`- [type] label: summary (strength, origin) [id <full id>]`, strength strong / good / weak). A long summary is cut after a whole sentence or at a word, with "…", and the full id always closes the line, so it can be copied as it is; a note appears once, and a known thing's notes are listed under it. Searches by meaning across the caller's own facts and preferences, summaries of past conversations (with dates), shared knowledge and the self-model. Each shared item shows label, type, summary, similarity, source URLs, whether it is a generated proposal and its neighbors with their connection strength. The caller's conversation-derived notes are listed separately under "From earlier conversations (not independently verified)". Findings saved with `note_finding` come last, under "Earlier findings (from tools, unverified)". `recent=true` lists the latest conversations. |
| `get_knowledge_node(node_id)` | Reads one item in full by id, with the same labels and visibility rules. |
| `remember(fact, kind="fact", about="user", subject_name="")` | Saves a fact, preference, goal, style or trait about the user right now. Only what the user typed in their own message this turn is accepted. See [Teaching and forgetting](../user-guide/teaching-and-forgetting.md). |
| `note_finding(title, finding, evidence)` | Keeps a root cause or diagnosis the agent established with tools, for later chats. Private, unverified, never in the per-turn context. See [Findings](#findings-notes-from-tools). Not available in unattended runs or to sub-agents. |
| `note_team_knowledge(team, title, text, sources="")`, `update_team_knowledge(note_id, ...)`, `delete_team_knowledge(note_id)` | Team notes, shared with every current member of the team (see the team knowledge rules in [How Sparky remembers](memory.md#privacy-model)). Only on the user's explicit request; need `team.knowledge.write`; refused in delegate chats, in runs that may not write memory and in chats that carried MCP content. `search_knowledge` and `get_knowledge_node` read them for members, labelled with team and author. Not available in unattended runs or to sub-agents. |
| `forget_memory(query_or_id, about="user", reason="")` | Removes the user's own saved facts, private notes and findings, found by description or id. `about="self"` acts on exactly one self-model item (id, id prefix of 8+ hex characters, or description; several close matches change none): Sparky's own views are retired with a dated record (optional `reason`), lessons and user-stated text are deleted. |

The `knowledge` MCP server (`src/tools/knowledge/server.py`, stdio) is separate. It exposes the workflow tools (`save_workflow`, `list_workflows`, `get_workflow`, `delete_workflow`), the prompts listed in [Message middleware and slash commands](message-middleware.md#prompts-bundled-with-sparky) and the resources `knowledge://workflows` and `knowledge://workflow/{workflow_name}`. Plans are not prompts or resources of this server: `/make-plan` and `/execute-plan` are built-in commands (see [Plans](../user-guide/plans.md)). It does not search the graph.
