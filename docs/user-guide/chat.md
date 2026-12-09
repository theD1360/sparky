# Chatting with Sparky

This page describes the chat screen: the sidebar, the message box, slash commands, resource references, attachments, the model picker, the Stop button and the chat menu.

![The chat screen with the sidebar, a reply that used tools, and the message box](../assets/screenshots/chat-turn-tools.png)

## The sidebar

At the top of the sidebar is **New chat**, followed by **Tasks** (see [Scheduled tasks](scheduled-tasks.md)) and **Brain** (see [The Brain map](brain.md)). Below them your chats are listed, newest first, grouped by when you last used them, with an **Archived** group at the end. At the bottom is your account row. Choose it to open a menu with **Settings**, **Account**, **Help** and, for admins, **Admin**.

A chat with replies you have not seen shows a small dot and a bold title. When it holds more than one unseen reply, a count follows the title (`9+` from ten on). The browser tab title also shows how many chats have unread replies, for example "(2) Sparky". A chat you are looking at is never shown as unread, and a chat that existed before this feature counts as read. Scheduled-task chats collect under **Scheduled**, which shows the dot when any of them is unread.

![The sidebar with an unread dot, a bold title and a New message toast](../assets/screenshots/chat-unread.png)

When Sparky writes in a chat that is not open, for example the result of a [scheduled task](scheduled-tasks.md) or a long turn you left running, a toast appears at the top right: "New message in Plan the Q1 release notes", with **Open chat** and **Dismiss**. If several chats get a message at once it reads "New messages in 3 chats". It closes by itself after a few seconds. Opening a chat marks it read about a second later, only while the tab is visible and focused.

To mark a chat unread again, open its menu in the sidebar or the header and choose **Mark as unread**. The dot stays until you leave the chat and come back or Sparky writes again. The option is not offered for archived chats. The state is stored on the server, so it is the same on every device.

A chat is created when you send its first message. Its name is taken from that message until the server names it.

## The message box

| Control | What it does |
|---------|--------------|
| Text area | Type your message. **Enter** sends it. **Shift+Enter** starts a new line. **Ctrl+S** also sends. |
| **+** (Attach files) | Attach files or images to the message. You can also drag them onto the box. See [Attachments](#attachments). |
| **Research** | Turns research mode on for the next messages. See [Research mode](research.md). |
| Model picker | Chooses the model for this chat. |
| Microphone | Dictates a message. See [Voice input and output](voice.md). |
| Send / **Stop** | The send button becomes **Stop** while Sparky is working. |

A small status line near the box reads **Reconnecting** or **Disconnected** when the connection to the server is down.

## What you see while Sparky works

Sparky shows its work. Tool calls appear grouped in one card that reads "Used 3 tools" when finished. Open it to see each tool, the arguments and the result. A group with a failure reads "3 steps, 1 failed".

If a step needs your permission, an approval card appears. See [Approvals](approvals.md).

The header shows how much of the model's context is in use, as "12% of context". Hover it for the exact input, output and cached token counts. When a chat gets long, Sparky summarizes older messages automatically (see [Token budget](../concepts/token-budget.md)).

## Slash commands

![The slash command list after typing a slash](../assets/screenshots/slash-autocomplete.png)

Type `/` at the start of a message to see your [skills](skills.md) (marked **skill**, with their descriptions) and then the commands that Sparky's tool servers offer (names only). Every command is shown with dashes, such as `/report-issue`, and picking one inserts that spelling. The older underscore spellings (`/report_issue`, `/execute-plan`) still work if you type them; they are just not listed. The list filters as you type. `/deep-dive black holes` makes Sparky follow the skill for that message; a skill wins over a prompt of the same name. Use the arrow keys to move through it and **Enter** to insert the choice. With the list open, **Enter** inserts the choice instead of sending, and **Esc** closes it.

Sparky ships these prompts (from the `knowledge` server):

`ask`, `execute-workflow`, `report-issue`, `request-feature`

(`/deep-dive` and `/solve-problem` are built-in [skills](skills.md).)

Give a prompt its arguments as `name=value` pairs. For example:

```text
/report-issue prompt=The export button does nothing
```

A value ends at the first space, so `concept_name=Machine learning` sends only `Machine`. Use one word per value. The argument names are the ones in the table on [Message middleware and slash commands](../concepts/message-middleware.md#prompts-bundled-with-sparky). If you type plain text after the command instead, it is sent as one argument named `input`, which the bundled prompts do not accept. Sparky then tells you the command failed and answers your text as a normal message.

Two more commands are built into Sparky and appear first in the list:

- `/make-plan <problem>` has Sparky research the problem and save a draft plan for you to approve.
- `/execute-plan <name or id>` runs an approved plan in this chat. A [scheduled task](scheduled-tasks.md#run-a-plan-on-a-schedule) can use it as its prompt.

They take plain text, not `name=value` pairs. See [Plans](plans.md).

`/research <question>` is separate: it is built into Sparky and is not in the list. See [Research mode](research.md).

## Resource references

Type `@` to see resources your tool servers offer, for example `@knowledge://workflows`. Pick one with the arrow keys and **Enter**. When you send the message, Sparky reads the resource and appends its content to your message. An `@` that does not match any resource is left as ordinary text.

## Attachments

Choose **+** or drag files onto the box. Each file is uploaded when you add it and shows as a tile above the text area:

- An image shows as a thumbnail. Choose it, in the box or in a sent message, to see it full size.
- Any other file shows as a small card with a file-type tile, its name, type and size.
- A spinner shows while it uploads. Remove a file with the **x** on its tile before you send.
- A tile that failed is marked "(failed)" or shows an error icon. Hover it to see the reason.

| Limit | Value |
|-------|-------|
| Largest file | 10 MB |
| Documents and text | `txt`, `md`, `markdown`, `rst`, `csv`, `pdf`, `docx`, `pptx`, `xlsx`, `epub` |
| Data and config | `json`, `xml`, `yaml`, `yml`, `toml`, `ini`, `cfg`, `conf`, `log` |
| Code and markup | `py`, `js`, `ts`, `java`, `c`, `cpp`, `h`, `hpp`, `go`, `rs`, `rb`, `php`, `sh`, `sql`, `html`, `css` |
| Images | `png`, `jpg`, `jpeg`, `gif`, `webp`, `bmp` |

Other types, such as audio, video and archives, are refused.

An attachment becomes a [document](documents.md) tied to this chat. Sparky can search it and cite it in this chat. When you delete the chat, the attachment is deleted with it, unless you keep it. Kept attachments are found from every chat. See [Chat attachments](documents.md#chat-attachments).

Sparky can use images. A model writes a short description of each image, and Sparky searches that description. The description may be wrong, so it is labelled "Model-written description — may be wrong". If the description could not be made, the image has none. Read it in the full-size preview, or choose **View description** in the attachment's menu.

Once uploaded, each attachment has a **⋮** menu, in the message box and in the sent message:

| Item | Effect |
|------|--------|
| **View description** | Shows the model-written description. Only when the file has one. |
| **Keep in library** | Asks for a collection, then keeps the file after the chat is deleted. It reads "Kept in library" once kept. |
| **Open** | Opens the file in the [document viewer](documents.md#the-document-viewer). |
| **Download** | Saves the original file. |

Attachments from before the document library have no menu, because they are not documents.

## Model picker

The picker in the message box lists the models available to this server and has a search field. Your choice applies to the current chat. Your browser remembers it so new chats start with it. Models come from the providers you configured, see [Choosing a model](../getting-started/choosing-a-model.md).

## The chat menu

Choose the chat title in the header to open the chat menu.

| Item | Effect |
|------|--------|
| **Rename** | Gives the chat a name. |
| **Archive** / **Unarchive** | Moves the chat out of the main list. Archived chats appear under **Archived** in the sidebar. |
| **Mark as unread** | Puts the dot back on the chat, so you remember to return to it. Not shown for archived chats. |
| **Don't learn from this chat** | Stops Sparky learning from this chat. A checked item and a **Not learning** label in the header show that it is on. See [Teaching and forgetting](teaching-and-forgetting.md). |
| **Delete** | Deletes the chat, its saved state and the private notes learned only from it. Facts about you that Sparky already learned stay until you forget them. |

## Stop

**Stop** cancels the running turn. It works from any tab you have open. Tool calls that already finished stay in the history, because they did run. Sparky keeps a note in its own history that the turn was cancelled. If a turn waits for an approval, Stop closes it and rejects the action.

Sending a new message while Sparky is still working cancels the running turn and starts the new one.

If you close the browser, the running turn is not cancelled. It finishes and the reply is there when you return.

## Keyboard shortcuts

| Keys | Action |
|------|--------|
| **Enter** or **Ctrl+S** | Send the message. |
| **Shift+Enter** | New line. |
| **Ctrl+H** | Open Help. |
| **Ctrl+Shift+A** | Open the admin page (admins). |
| **Esc** | Close a dialog, menu or suggestion list. |
| **Up** and **Down** | Move through suggestions. |

The **Help** dialog also lists the commands and resources available to you and your last tool calls.
