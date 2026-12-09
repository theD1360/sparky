# The Brain map

This page explains the Brain: the page at `/brain` that shows what Sparky has learned, how to read it, how to search and filter it, how live updates work, and how to delete items from it.

![The Brain map: dots for notes and diamonds for the people, projects and things they are about](../assets/screenshots/brain-overview.png)

Open it from **Brain** in the sidebar. It is empty until Sparky has learned something. The empty page reads "Sparky hasn't learned anything yet". Learning happens in the background about a minute after you stop chatting, so give it time (see [How Sparky remembers](../concepts/memory.md#triggers)).

## What the map shows

Each dot is one item Sparky knows. Each line is a link between two items. The map has three groups, each in its own color:

| Group in the Brain | What it holds | Who sees it |
|--------------------|---------------|-------------|
| **Knowledge** | Facts and concepts with a source link, from research and from conversations. Also your private notes about your own projects. | Items with a source: every user of the server. Private notes: only you. |
| **About you** | Preferences, facts, goals and traits Sparky learned about you, and notes about other people you mentioned. | Only you. |
| **About Sparky** | What Sparky has learned about itself **with you**: lessons about its behavior (reply style), facts about its own system, and its own views: opinions, interests, traits and values. | Only you. Another user, an admin included, has their own and never sees yours. |

The color shade shows the type of the item (a concept, a fact, a preference, a goal, and so on). In **About Sparky** the types are **Lesson**, **Self fact**, **Self trait**, **Value**, **Opinion** and **Interest**: the last four are Sparky's own views of itself, in its own first-person words ("I find the Brain map fascinating"). The legend at the bottom left lists them. A bigger dot means a stronger item: one that was seen more often, has more links and was seen recently. A **hollow** dot is waiting for confirmation: Sparky inferred it but has not seen it often enough yet (see [Teaching and forgetting](teaching-and-forgetting.md#how-sparky-decides-something-is-true-about-you)).

Some items are diamonds. A diamond is a **thing**: a person, project, organization, product, system, place or file that your notes are about, such as "Priya Raman" or "Sparky". Sparky links each note to the thing it is about, so you can see everything it knows about one person or project in one place (see [Things your notes are about](#things-your-notes-are-about)).

Lines are of two kinds. A solid line is a relation Sparky recorded, such as "supports" or "depends on". A faint line joins items with similar meaning; it is what ties Sparky's views of itself together into one cluster. A view that is about a thing you share with Sparky, such as a project, also has a solid **about** line to that thing. Switch faint lines off with **Similar links**.

Turn on **Show documents** to add your documents to the map as cubes: your personal ones and those of teams you belong to (see [Team documents](documents.md#team-documents)). A team document shows the team name in its details. Faint lines join a document to the notes and other documents closest in meaning, measured from its first passage. The map never shows a document's text or passages. If you leave a team, its documents and their lines disappear from your map at once.

Private notes appear in the Knowledge group. They are the items there with no **Sources** list in the details panel, because they came from a conversation rather than a web page. The API marks them `origin: "conversation"`, but the page does not show that label.

![The details panel for a note about a person, with Pending, its connections and Forget](../assets/screenshots/brain-detail.png)

## Move around

- **Drag** to rotate the map, scroll to zoom. **Reset view** brings the camera back.
- **Hover** an item to highlight it and its links. **Click** an item to open its details panel.
- Choose **List view** to see the same items as a list grouped by group. Sparky switches to the list on its own, with a note, when your browser has no WebGL. The list and the map hold the same items.
- If the server holds more than 1,500 items, the page shows the strongest 1,500 and says so, for example "Showing the 1,500 strongest of 2,310 things Sparky knows."

## Search and filter

![The controls: search, Similar links, Show episodes, minimum connection strength, and the group and type chips](../assets/screenshots/brain-controls.png)

- **Search what Sparky knows** matches the title first, then the summary. Matches stay bright and the rest dims. The counter shows how many matched. Press **Enter** to fly to the best match. **Esc** clears the search.
- The group chips (**Knowledge**, **About you**, **About Sparky**) with their counts hide or show a whole group. The type chips below hide single types. Each kind of thing (person, project, and so on) has its own chip. Both choices are remembered in your browser.
- **Show episodes** adds your episodes: a short rolling summary of each chat. They are hidden by default because there are many. Your choice is remembered.
- **Similar links** shows or hides the faint lines.

## Connection strength

Every link has a strength. The map draws weaker links fainter and thinner. In the details panel each connection is labelled **Strong**, **Moderate** or **Weak**. Hover the label for the number.

The strength combines three things:

- how many times Sparky saw the link again in later chats (more sightings, stronger),
- how recently it was last seen (old links fade, but never below half),
- how close in meaning the two items are.

Use the **Minimum connection strength** slider to hide links weaker than a value. It works on the map you already loaded. It does not delete anything. The same strength decides which neighbors Sparky mentions when it recalls an item in a chat: links weaker than `SPARKY_KG_MIN_EDGE_RELEVANCE` (default `0.05`) are left out.

The formula and thresholds are in [The knowledge graph](../concepts/knowledge-graph.md#connection-strength).

## Things your notes are about

Click a diamond to open it. Its panel is headed with the kind, for example **Entity: person**, and shows:

- **Also called ...**: other names Sparky has seen for it (for example "Priya" for "Priya Raman"),
- **Everything known about Priya Raman**: every note linked to it, grouped by type (preference, fact, decision and so on) with a count per group, strongest first. Click a note to jump to it.

The list follows the **Minimum connection strength** slider. Notes below it are hidden, and the panel says how many ("2 weaker connections are hidden by the strength slider").

![The details panel of a person: Everything known about them, grouped by type](../assets/screenshots/brain-entity.png)

A thing appears when a note mentions it by name and the name occurs word for word in the conversation. Sparky matches names carefully. A bare first name ("Priya") joins a person only when exactly one person has that first name. "Python 2" and "Python 3" stay separate things.

To ask about a thing in chat, see [Worked example 11](../examples/index.md#11-ask-what-sparky-knows-about-a-person-or-project).

## The details panel

Click an item to open its panel. It shows:

- the group and type, and **Pending** when the item is not active yet,
- the summary,
- "Seen 3 times", when it was updated and when it was learned,
- **Sources**: links to the pages it came from (for items with citations),
- **Connected to**: its neighbors with the relation and the connection strength. Click one to jump to it,
- a **Forget** button, when you are allowed to delete the item. For a thing, Forget removes the diamond and its links only. The notes about it stay, and the confirmation says so.

## Live updates

The map updates while you watch. When Sparky learns or forgets something, the server sends a signal and the page fetches the changes and merges them in place. New items pulse, removed items fade out, and a small note says "+3 new, -1 removed". The label at the top left reads **Live**. If the connection drops, it reads **Reconnecting** and the page checks for changes every 30 seconds until the connection returns.

Changes made by other people to shared knowledge reach your map too. The signal carries no content; your browser asks the server for what you are allowed to see.

## Forget

**Forget** deletes the item you opened, after a confirmation that says it cannot be undone. You can forget:

- your own facts, preferences, goals and traits in **About you**, and notes about other people (not the "You" anchor),
- your private notes in **Knowledge**,
- your private things (the diamonds). The notes about them stay,
- your own items in **About Sparky**: a lesson, or one of Sparky's views about itself. Sparky may write it again in other words later, so a view you delete can come back if Sparky forms it again.

You cannot delete shared items with a source link, and you cannot delete another user's items. The button does not appear for them. Asking Sparky in chat to forget something does the same, see [Teaching and forgetting](teaching-and-forgetting.md).

## See also

- [Worked example 1: Teach Sparky a decision and find it in the Brain](../examples/index.md#1-teach-sparky-a-project-decision-and-find-it-in-the-brain)
- [The knowledge graph](../concepts/knowledge-graph.md) for the formal description
- [Brain page internals](../development/brain-internals.md) for developers
