# Glossary

This page defines the terms the rest of the documentation uses.

Each term has one meaning and one name.

| Term | Meaning |
|------|---------|
| **Agent** | The Deep Agents graph that answers a message. It uses tools, can plan, and can hand work to sub-agents. See [Deep Agents: stock and custom](concepts/deep-agents.md). |
| **Approval** | A pause where Sparky asks you to allow or reject one action before it runs. See [Approvals](user-guide/approvals.md). |
| **Brain** or **Brain map** | The page at `/brain` that shows what Sparky has learned as an interactive map. In this documentation "Brain" always means that page. See [The Brain map](user-guide/brain.md). |
| **Chat** | One conversation. Each chat has its own saved state (a checkpoint). |
| **Checkpoint** | The saved state of one chat in PostgreSQL. The agent reads it on every turn. |
| **Chat attachment** | A file attached in a chat. It becomes a document tied to that chat and is deleted with the chat unless you keep it. See [Documents](user-guide/documents.md#chat-attachments). |
| **Compile** | The background job that reads a chat and writes what it learned into the knowledge graph. See [How Sparky remembers](concepts/memory.md). |
| **Collection** | A named folder for your documents. Documents in none are in **Unsorted**. See [Documents](user-guide/documents.md#collections). |
| **Connection strength** | How strong a link between two items is. It combines how often the link was seen, how recently, and how close in meaning the two items are. Shown as Strong, Moderate or Weak. The Minimum connection strength slider in the Brain hides weaker links. |
| **Context block** | The text Sparky adds in front of every turn: its directives, what it knows about itself and you, and relevant knowledge. You never see it, and it is not saved in the chat. |
| **Conversation-derived note** | A private fact or decision about your own projects that Sparky learned from your chats. Only you can see it. |
| **Document** | A file you uploaded or attached, kept private to you and split into passages that Sparky searches and cites. See [Documents](user-guide/documents.md). |
| **Domain knowledge** | Shared knowledge with a source URL. Every user of the server sees it. Called **Knowledge** in the Brain. |
| **Entity** or **thing** | A person, project, organization, product, system, place or file that notes are about, such as "Priya Raman". Shown as a diamond in the Brain. Notes link to it, so everything known about it is in one place. See [The knowledge graph](concepts/knowledge-graph.md#entities-the-things-notes-are-about). |
| **Episode** | A short rolling summary of one chat. Hidden in the Brain unless you turn on Show episodes. |
| **Evidence** | The number of separate times Sparky saw the same thing. Inferred items become active at 3. |
| **Knowledge graph** | The tables `kg_nodes` and `kg_edges`: everything Sparky learned, as items (nodes) and links (edges). See [The knowledge graph](concepts/knowledge-graph.md). |
| **Namespace** | One of three parts of the knowledge graph: `domain`, `persona`, `self`. |
| **Passage** | One searchable piece of a document, numbered `§1`, `§2` and so on. Sparky cites it as `[file.md §2]`. |
| **Persona** | What Sparky has learned about one user: preferences, facts, goals. Private to that user. Called **About you** in the Brain. |
| **Reviewed** | A document Sparky wrote that you have marked as reviewed. Sparky uses it as a source only after that. See [Documents](user-guide/documents.md#documents-sparky-writes). |
| **Research mode** | A turn started with `/research <question>`. See [Research mode](user-guide/research.md). |
| **Scheduled task** | A prompt that Sparky runs for you later or on a repeat, without you present. See [Scheduled tasks](user-guide/scheduled-tasks.md). |
| **Self-model** | What Sparky has learned about itself with one user: lessons about reply style, facts about its own system, and its own views (opinions, interests, traits, values). Kept per user. Called **About Sparky** in the Brain. |
| **Slash command** | A message that starts with `/` and names a prompt, such as `/research`. |
| **Sub-agent** | A helper agent the main agent can start for one job, such as the `researcher`. |
| **Turn** | One message from you and everything Sparky does to answer it. |
| **Worker** | The background process that compiles chats, runs scheduled tasks and runs agent tasks. It is the `worker` service in Docker Compose. |
