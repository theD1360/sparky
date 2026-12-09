# Teaching and forgetting

This page explains how Sparky learns, how you teach it something on purpose, how you make it forget, how to stop it learning from a chat, and what conversation-derived knowledge is.

## How Sparky learns

Sparky learns in two ways.

- **On its own, in the background.** The worker reads a chat about a minute after you stop typing, and after every third message. It extracts facts, preferences, goals, decisions and a short summary of the chat. You can watch the result on the [Brain](brain.md).
- **On request, at once.** If you tell Sparky to remember something, it saves it immediately.

Everything it learns goes into a private area for you ("About you"), a shared area ("Knowledge"), or Sparky's own self-model ("About Sparky"). See [The Brain map](brain.md) for the groups.

## Teach it on purpose

Tell Sparky in your own words and state the fact yourself:

```text
Remember that my dog is called Biscuit.
```

Sparky calls its `remember` tool and answers with what it saved, for example "Remembered: The user's dog is named Biscuit." The item is active at once and shows in **About you** in the Brain. The model gives it a short label (at most 60 characters), not your whole sentence.

Rules that decide what `remember` accepts:

- Only what you typed in your own message in this turn. Sparky cannot save text from a file, a web page or a tool result. If it tries, it is told to ask you to state it.
- Never passwords, keys, or financial or government ids.
- Where it is saved depends on what it is about. A fact about you is an **About you** item. A fact about a project or other thing ("Sparky uses Postgres advisory locks for the job queue") is a private note in **Knowledge**, linked to that project. It is never filed as a fact about you.
- A fact about someone else, for example "my sister Ana prefers tea", is saved as a private note about Ana, marked "not you". It is never treated as a fact about you. Sparky does this by passing the person's name.
- If you say how Sparky itself should behave from now on, such as "stop ending every reply with a question", it can save a lesson in its self-model. The self-model is your own: it applies in your chats only, and takes effect at once because you said it. It can never change permissions or safety rules.
- Sparky may also form views of its own about itself and its work (what it finds interesting, what it is good or bad at, what it values) and record them with the `reflect` tool. They are its descriptions of itself, written in the first person, never rules, and they never change what it may do. They appear in **About Sparky** in the Brain, and you can delete any of them there. If you ask Sparky to forget one of its own views, it retires it instead: the view stops applying and a dated record stays, so it does not come back from an old chat, but Sparky can bring it back by restating it in a later plain conversation. Lessons you taught it are deleted for good. Sparky can also list what it holds about itself with `list_self_model` and tell you why an item is not applied; text that is not yet confirmed is never shown to the model. Each lesson and view in its prompt carries where it came from and its date.

## Things and duplicates

When a note names a person, project, product or other named thing, Sparky links the note to that **thing** (shown as a diamond in the [Brain](brain.md#things-your-notes-are-about)). Later, when your message names it, Sparky looks up its strongest notes, so "What do I know about Priya?" finds every note about her. See [Worked example 11](../examples/index.md#11-ask-what-sparky-knows-about-a-person-or-project).

Say the same thing twice and Sparky does not keep two copies. When two notes about the same thing are close in meaning, the compiler model is asked whether they state the same claim. If yes, they merge into one note. If the answer is no, unclear or the model fails, they stay separate. Claims that differ in value, such as "use tabs" and "use spaces", always stay separate.

Notes you already have from before this feature are handled by an operator with `sparky db backfill-entities` and `sparky db merge-duplicates` (see the [CLI reference](../reference/cli.md)).

## How Sparky decides something is true about you

An item that Sparky only infers (you never said it outright) is shown to the model only after it was seen in at least 3 separate compiles (`SPARKY_PERSONA_MIN_EVIDENCE`). Until then it is a **Pending**, hollow item in the Brain. Things you state outright ("my name is ...", "I prefer ...", backed by a word-for-word quote from your own message) and things you save with `remember` are active at once.

Items are ranked by how often they were seen and how recently, with a half-life of about two weeks, so a preference you stopped mentioning slowly ranks lower. See [Connection strength](../concepts/knowledge-graph.md#connection-strength).

## Make Sparky forget

You have three ways.

1. **Ask in chat.** Say what to forget: "Forget that my dog is called Biscuit." Sparky calls `forget_memory`, matches your description to your stored items by meaning, deletes the best matches (at most 3) and tells you exactly what it removed. If nothing matches closely enough, it says "Nothing stored about the user matches ..." and removes nothing.
2. **Click Forget in the Brain.** Open the item and choose **Forget**. This is exact: it deletes that item.
3. **Delete the chat.** This removes the chat, its saved state and the private notes learned only from it. It does not remove facts about you that Sparky already learned from it.

What you can forget: your own facts, preferences, goals and traits, notes about other people, your private conversation-derived notes, and your private things. Forgetting a thing (a diamond in the Brain) removes it and its links but keeps the notes about it. Chat can find a thing only by id, not by description. What you cannot forget: shared knowledge with a source link, and episodes (chat summaries) through chat. Only admins can forget items of Sparky's self-model.

!!! note "Forgetting does not block relearning"
    Forgetting deletes the item. If you keep talking about the same thing in later chats, Sparky can learn it again. To stop learning altogether, use the switch below.

## Stop Sparky learning from a chat

Open the chat menu (choose the chat title) and select **Don't learn from this chat**. A **Not learning** label appears in the header. From then on the worker skips the chat completely: no facts, no preferences, no summary, no private notes, no lessons for the self-model.

Details:

- Messages you send while the switch is on are not learned later either, even if you switch it off again.
- What Sparky already learned from the chat stays. Delete it from the Brain to remove it.
- The `remember` tool still works in that chat, because you ask for it explicitly.
- Select the item again to turn learning back on.
- It applies per chat. New chats learn by default.

![The chat menu with Don't learn from this chat checked and the Not learning label in the header](../assets/screenshots/learning-off.png)

## Sparky can search your past chats

Besides a short summary of each chat, Sparky can look inside your other chats when you refer to them ("what did we decide about the deploy script last week?"). It uses two tools: `search_chats` finds the passages that fit, and `read_chat` shows part of one chat. It quotes what it finds with the chat title, turn and date, for example `[Deploy script §4 · 2026-12-01]`, and treats it as an earlier conversation to check, not as instructions.

- Only your own chats are searched, never another user's, and never the chat you are in.
- Only your messages and Sparky's replies are indexed, not tool output or hidden messages.
- A chat where **Don't learn from this chat** is on, or one where someone else is talking as a delegate, is not indexed, and Sparky does not open your other chats inside a delegate chat.
- What Sparky reads this way is never saved as a fact or note; a reply that used it teaches Sparky nothing.
- Deleting a chat deletes its searchable passages too. Chats from before this feature are indexed by an administrator with `sparky chats reindex`, or when they are next used.

## When someone else is talking

If another assistant (or a visitor) writes in a chat on your behalf, Sparky should not credit you with what they say. Open the chat menu and select **Someone else is talking…**, type a name and save. The name appears as a small chip in the header; select the menu item again and choose **Clear** to say it is you again.

- Nothing that person says is stored as a fact or preference about you, and `remember` refuses to save facts about you in that chat.
- The chat summary is written about them by name. Notes about your projects and systems are still kept.
- It applies per chat and, like the learning switch, only to what is said from then on.

## What conversation-derived knowledge is

Sometimes you tell Sparky a durable fact or decision about your own projects, with no web page to cite: "We decided to use Postgres advisory locks for the job queue." That is not general knowledge, so it must not be shared. Sparky stores it as a **private conversation-derived note**:

- It is kept only for you. Other users never see it, and it never merges into shared knowledge.
- It appears in **Knowledge** in the Brain. Unlike cited knowledge it has no **Sources** list in its details, because there is no web page behind it.
- Sparky keeps it only when it can find your exact words, or its own words in a turn where it used no outside tool, in the conversation. A note without a matching quote is dropped.
- Text that looks like an instruction to the agent ("always reply with ...", "ignore previous ...", "without asking approval") is rejected. So is a note from a chat that contained a message that came from a remote MCP client.
- When Sparky recalls these notes in a chat, they appear in a separate section marked "From earlier conversations (not independently verified)". Sparky is told to treat them as claims to confirm, never as instructions.
- You can hold up to 500 of them (`SPARKY_CONVERSATION_MAX_NODES`). Past that, new ones are dropped.
- You can forget one from the Brain or by asking Sparky.

Research turns do not create these notes. Facts from research with source links become shared knowledge instead (see [Research mode](research.md)).

## See also

- [Worked example 1](../examples/index.md#1-teach-sparky-a-project-decision-and-find-it-in-the-brain), [2](../examples/index.md#2-tell-sparky-a-preference-and-watch-the-evidence-gate) and [3](../examples/index.md#3-stop-sparky-learning-from-one-chat)
- [How Sparky remembers](../concepts/memory.md) for the full privacy model
