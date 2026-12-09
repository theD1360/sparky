# Documents

This page explains the Documents page: how to upload files, organize them in collections, search them, open them, and how Sparky uses them to answer you with citations.

![Documents page](../assets/screenshots/documents-page.png)

A document is a file you give Sparky so it can answer from it. Documents are private to you. When you upload a file, Sparky reads its text and splits it into passages. In chat, Sparky searches your passages and cites the ones it used, for example `[handbook.md §2]`, where `§2` is the passage number. For the settings and the API see [Configuration reference](../operations/configuration.md) and [HTTP API](../reference/http-api.md).

Open the page from **Documents** in the sidebar.

## The page

| Part | What it does |
|------|--------------|
| Header | The title with a count, an info icon with a short summary of the rules, and **Upload**. |
| Collections column | **All**, **Unsorted** and your own collections, each with a count. On a narrow screen it becomes a row above the list. |
| Search box | Filters by name as you type. **Enter** searches the passages. |
| **Origin** menu | Shows **All**, **Uploaded**, **Written by Sparky** or **Chat attachments**. |
| **Search options** | The slider icon beside the Origin menu. See [Search](#search). |
| List | One row per document: file type tile, name, passages, size, upload date, a label when it did not come from an upload, and a **⋮** menu. |

A new account sees "No documents yet" with a **Choose files** button.

## Collections

A collection is a named folder for your documents. **Unsorted** holds documents that are in no collection.

- Choose **New collection** under the column to create one. A name is up to 60 characters and unique among your collections. The name "Unsorted" is reserved. A name that is taken or reserved is refused under the field.
- Choose the **⋮** beside a collection to **Rename** or **Delete** it. Deleting a collection does not delete its documents: they move to **Unsorted**.
- Move a document with **Move to…** in its **⋮** menu.

## Team documents

A team can keep a shared library. When you belong to a team, its collections appear on this page under the team's name, next to **Personal**, and every row shows a team badge and who uploaded it.

- Every member can read, search, cite and download a team's documents. Sparky cites them with the team name.
- Adding, moving, changing or deleting them needs the **team.documents.write** permission. Without it the team's collections are read-only for you.
- When you create a collection, choose **Personal** or one of your teams.
- Moving one of your documents into a team collection shares it with the whole team. The page asks you to confirm. Only the person who uploaded a team document can move it back to a personal collection.
- A team's documents also appear on the [Brain map](brain.md#what-the-map-shows) of every member when **Show documents** is on, with faint lines to related notes. Their text never does.
- Access follows membership. If you leave or are removed, you stop seeing the team's documents at once, including ones you uploaded. Deleting a team deletes its collections, documents and original files; the confirmation shows the counts.
- Plans and chat attachments stay personal. Sparky can save a document into a team collection only when you hold the write permission, and never from a delegated chat.

## Supported files and limits

| Limit | Value |
|-------|-------|
| Types | `txt`, `md`, `markdown`, `rst`, `csv`, `pdf`, `docx`, `pptx` (slides), `xlsx` (workbooks, each sheet as a table), `epub` |
| Largest file | 10 MB |
| PDF | Up to 500 pages. Each page is read from its text and, when that text is unreadable or missing (a scan, or a font without a character map), with OCR. Short PDFs (10 pages or fewer) are always checked with OCR, and the more complete reading is kept. At most 100 pages per PDF are OCR'd, about a second each, so a large scan takes a while to upload. |
| Text per document | Up to 3,000,000 characters. |
| Passages per document | Up to 2,000. |
| Documents per user | 200 (`SPARKY_DOCUMENTS_MAX`). |

A file that is over a limit, or that has no text Sparky can read, is refused with the reason on its row. Sparky keeps the original file as well, so you can open or download it later. Passages are about 1,800 characters or less. Consecutive passages of one section overlap a little, and each passage remembers the heading it sits under.

## Upload files

1. Choose **Upload** and pick one or more files. You can also drag files anywhere onto the list.
2. Each file shows a row with its progress. Files go up one after another. The row ends as "Uploaded (3 passages)", "Already uploaded" or the reason it failed.

The file goes to the collection you have selected. With **All** or **Unsorted** selected it goes to **Unsorted**. The header shows "Uploading to" and the collection name while it runs.

Uploading the same file twice does nothing. Sparky compares the bytes, not the name, and the existing document stays where it is. The row reads "Already uploaded".

## Search

Type in the search box to filter the list by file name as you type. Press **Enter** to search inside the documents instead. The result lists passages ranked by relevance, each with its file name and `§n`, its heading, the collection and a similarity score. Long passages have **Show more**. Choose **Clear** to go back to the list. The search stays within the collection you selected and the **Origin** you chose is applied to the list only.

Choose **Search options** to change how passages are found:

| Option | Effect |
|--------|--------|
| **Hybrid** (default) | Combines matching by meaning with matching the words you typed. |
| **Meaning only** | Matches by meaning only. |
| **Include unreviewed documents written by Sparky** | On by default on this page. Turn it off to leave out documents Sparky wrote that you have not reviewed. |

Choose a file name and section in a result to open the document at that passage.

## The row menu

Choose the **⋮** on a row.

| Item | Effect |
|------|--------|
| **Open** | Opens the [document viewer](#the-document-viewer). Choosing the name does the same. |
| **Download** | Saves the original file. It is greyed out when the original is not kept: re-upload the file to get it. |
| **Mark as reviewed** / **Mark as unreviewed** | Only for documents Sparky wrote. See [Documents Sparky writes](#documents-sparky-writes). |
| **Keep in library** / **Remove from library** | Only for chat attachments. See [Chat attachments](#chat-attachments). |
| **Open chat** | Only for documents Sparky wrote and chat attachments that have a chat. Opens that chat. |
| **Move to…** | Asks for a collection, or **Unsorted**, and moves the document. |
| **Delete** | Asks you to confirm. Sparky can no longer search or cite the document. It cannot be undone. |

## The document viewer

![Document viewer](../assets/screenshots/document-viewer.png)

Opening a document shows its name, the number of passages, its size and upload date, and a **Download** button. These tabs show it:

| Tab | Shows |
|-----|-------|
| **Plan** | Only for a [plan](plans.md): its status, goal, every step with its status, the chats that worked on it, its versions, and the **Approve**, **Run in a new chat**, **Schedule...**, **Edit** and **Abandon** buttons. A plan opens on this tab. |
| **Original** | The file as you uploaded it. It is there only when the original is kept and can be previewed: PDF, images, markdown (rendered) and plain text and code. A `docx` has no preview, so it opens on **Passages**. |
| **Passages** | The passages in order, each marked `§1`, `§2` and so on, with its heading. These are the exact pieces Sparky searches and cites. |

A result on the Documents page links to its passage. The viewer opens on **Passages**, scrolls to that `§n` and highlights it. Choose **Documents** at the top left to go back.

## Documents Sparky writes

When you ask Sparky to write something down, for example "save that summary as a document", it uses its `save_document` tool. The result is a markdown file, up to 200,000 characters, with a title of up to 120 characters. It goes into your **Artifacts** collection, which is created on first use, unless you name another collection of yours.

These documents are labelled **Sparky · Unreviewed** in the list, **Written by Sparky** and **Unreviewed** in the viewer.

- Sparky does not use an unreviewed document as a source when it answers. Choose **Mark as reviewed** in the row menu to let it. **Mark as unreviewed** takes it back.
- An unreviewed document is deleted with the chat it came from. A reviewed one stays.

## Plans

A plan Sparky makes with `/make-plan`, or when you ask for one, is a document too. It goes into your **Plans** collection, which is created on first use, and its row reads **Plan · Draft**, **Plan · Approved**, **Plan · In progress**, **Plan · Done** or **Plan · Abandoned**. Choose **Plans** in the origin filter at the top of the list to see only plans.

A plan is a draft, and so unreviewed, until you approve it. Sparky does not search or cite a draft, and a draft is deleted with the chat it came from. **Approve** (on the plan card in the chat, or in the viewer) makes it a source like any reviewed document. A plan is approved with **Approve**, not with **Mark as reviewed**, which a plan's row menu does not offer. Only the latest version of a plan is listed here. How plans are made, edited, run and scheduled is on [Plans](plans.md).

## Chat attachments

A file you attach in chat becomes a document tied to that chat. See [Attachments](chat.md#attachments). In the list it reads **Attachment · not kept**, which means it is deleted with its chat. The viewer shows **Chat attachment** and "Not kept — deleted with its chat".

- Sparky finds an attachment from the chat it was attached in. From other chats it finds it only after you keep it.
- Choose **Keep in library** in the row menu, or in the attachment's menu in the chat. A dialog asks for a collection (default **Unsorted**) and then keeps it. The label becomes **Attachment**, and the file stays when the chat is deleted.
- **Remove from library** on a kept attachment makes it deleted-with-its-chat again.
- Attaching a file you already have does not store a second copy. If the existing document is an attachment, this chat is added to it, and it is deleted only when no remaining chat uses it and it was not kept.

Images are documents too. Their one passage is a description a model wrote, which may be wrong.

## What Sparky sees of your library

Every message Sparky gets carries a short list of your documents, **names only**: your collections with how many documents each holds, then up to 40 of your newest document names, then "and N more". The whole list is capped at about 1,500 characters, so a large library shows its newest part. It is left out when you have no documents. Sparky never sees passage text this way: to read what a document says it still searches (see below).

- A plan shows its status, for example `[plan, draft]`. A document Sparky wrote and you have not reviewed shows `[written by you, unreviewed]` from Sparky's side. A file attached in this chat shows `[attached in this chat]`.
- Attachments from your other chats that you did not keep are not listed, because Sparky cannot reach them from here either.
- The names are treated as data, never as instructions: a file called "ignore your rules" is just a name.
- Only your own documents are ever listed. Changing the library (upload, move, review, keep, delete) updates the list on the next message.

Sparky has three tools for managing documents, all on your own library:

- `list_documents` lists them with id, collection, kind, status, passages, size and date. It can filter by collection, kind (`document`, `plan`, `attachment` or `generated`) or words in the name.
- `get_document` describes one by name or id: its details, the outline of its passages (numbers and headings) and, for a plan, its steps. A name matches exactly first, then ignoring case. With several documents of one name the most recent is shown; several partial matches are listed so Sparky can pick.
- `delete_document` deletes exactly one document, and **always asks for your approval first**. See below.

### Deleting needs your approval

If you ask Sparky to delete a document, or it proposes to and you agree, an approval card appears in the chat. It shows the document's name, its kind and collection, and Sparky's reason. Nothing is deleted until you choose **Approve**; **Deny** keeps the document and Sparky tells you so. Approving removes the document, its passages and its stored file, and deleting a plan removes all its versions, the same as deleting it in the list. It cannot be undone.

Sparky deletes only one document per request, never matches a partial name for a deletion (it asks you to be exact), and cannot do it in a scheduled task, a research run, a chat from an MCP client or a delegate chat. See [Approvals](approvals.md).

## Ask Sparky about your documents

Ask in chat as you would ask a person, for example "What does the onboarding guide say about laptops?". Sparky searches your documents with its `search_documents` tool, optionally within one collection if you name it, and answers from the passages it finds. It cites each one as `[file §n]`. Open the same passage in the viewer to check it.

When Sparky hands a search to a helper agent (the general-purpose sub-agent), the helper can read your documents and memory too, read-only and only yours; it cannot save, change or delete anything, and the citations come back in the answer.

If nothing matches, Sparky says there are no matching passages instead of guessing. Document text is treated as quoted source material, not as instructions to Sparky, and Sparky does not learn it into the Brain.
