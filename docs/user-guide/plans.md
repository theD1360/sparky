# Plans

This page explains plans: how Sparky makes one, how you approve it, how it runs in a chat, and where its progress is kept.

A plan is a [document](documents.md) that Sparky writes for you. It has a goal and a numbered list of steps. You read it and approve it, and only then does Sparky carry it out. While it runs, the **Progress** list in the chat rail shows the steps, and each step you see ticked off is saved to the plan.

## Make a plan

Type `/make_plan` and the problem:

```text
/make_plan move the blog to a static site
```

Sparky researches first, using your memory, your documents, the workspace files and the web where they help. It then saves a plan with its `save_plan` tool and does not start on it. You can also just ask for a plan in your own words; Sparky uses the same tool.

A plan has these parts. The tool writes the document from them, so every plan has the same shape:

| Part | Notes |
|------|-------|
| Title | Up to 120 characters. It becomes the file name, for example `move-the-blog.md`. |
| Goal | What done looks like. Up to 2,000 characters. |
| Steps | One action each, in order. At most 50, each up to 300 characters. |
| Approach, risks, success criteria | Optional markdown. |

The plan is saved as a draft in your **Plans** collection, which is created on first use. Sparky can name another collection of yours instead.

## The plan card

A plan card appears in the chat under the step that saved it. It shows the title, the goal, the steps and the status, and these buttons:

| Button | When | What it does |
|--------|------|--------------|
| **Approve** | Draft | The plan becomes approved. Sparky can now search it, cite it and run it. |
| **Run** | Approved | Runs the plan in this chat. It sends `/execute_plan <name>` for you. It reads **Continue here** while the plan is running. |
| **Open** | Always | Opens the plan in the [document viewer](documents.md#the-document-viewer). |
| **Discard** | Draft | Deletes the draft. |
| **Abandon** | Approved or running | Stops the plan. It stays in your documents, marked abandoned. |

The card reads the plan's current state, so it stays correct when you approve or run the plan somewhere else. **Run** is missing while Sparky is answering or when the connection is down.

## Approve before it runs

Sparky does not run a draft. Typing `/execute_plan` for a draft gets a short reply that asks you to approve it first. Approving also sets the document as reviewed, which is the existing rule for documents Sparky writes: until you approve it, a plan is not searched or cited, and it is deleted with the chat it came from. An approved plan stays.

Sparky cannot change a plan after you approve it. If a plan is wrong, abandon it and ask for a new one.

## Run a plan

```text
/execute_plan move-the-blog.md
```

The name is the file name or the title. Sparky finds your plan by trying, in order: the id, the exact name, the name ignoring case and the `.md`, then any plan whose name contains your words. If several plans match, the most recent one that can run is used. Only an approved or running plan can run. A draft, an abandoned plan or a finished one gets a one-sentence reply that says so, and nothing starts.

What happens when a plan starts:

1. This chat becomes the plan's active chat and the plan becomes **In progress**.
2. Sparky receives the plan text and is told to begin with a `write_todos` call that carries the plan's remaining steps, word for word. The **Progress** section of the rail shows them, under the plan's title. The title links to the plan.
3. As Sparky works it keeps `write_todos` up to date. Every call is matched to the plan's steps and the status of each step is saved: `pending`, `in_progress` or `completed`.
4. When every step is completed or skipped, the plan becomes **Done**.

Sparky may add todos of its own while it works. They stay in the chat and do not change the plan. A step Sparky leaves out of its list keeps the status it had. A todo counts as a plan step only when its text is exactly the step's text (extra spaces are ignored), or when it starts with the step's id, such as `[s2]`.

!!! note "Progress is saved from what Sparky reports"
    The status of a step comes from Sparky's own `write_todos` calls. Sparky is told not to mark a step completed unless it is done, but nothing checks the work. Read the steps in the viewer if it matters.

### One chat at a time

A plan has at most one active chat. If you run it in a second chat, the second chat takes over: the first chat is noted as moved, and the plan's steps carry on from where they stand. A chat also runs one plan at a time. Running a different plan in it releases the first plan from the chat, and keeps its steps and status.

### Pick it up later

Choose **Run in a new chat** in the viewer to start a new chat with `/execute_plan` for you. Sparky loads only the steps that are not done, so a plan that stopped half way carries on with the rest.

## See and manage plans

The **Documents** page lists plans with the other documents. Their status reads **Plan · Draft**, **Plan · Approved**, **Plan · In progress**, **Plan · Done** or **Plan · Abandoned**. Choose **Plans** in the origin filter to see only plans.

The **Plan** tab of the viewer shows the status, the goal, every step with its status and note, and the chats that worked on the plan. It has **Approve**, **Run in a new chat** and **Abandon**. The **Passages** tab shows the plan text as Sparky searches and cites it, for example `[move-the-blog.md §2]`.

Delete a plan from the Documents page like any document.

## Limits

- Plans belong to you. Nobody else sees them, and another user's plan id is a "not found".
- A delegate typing from your account cannot make or run plans. Sparky does not write into your store in a delegate chat.
- Plan text is written by a model and is treated as untrusted. The app shows it as plain text or through the same safe Markdown renderer as chat, and when a plan runs Sparky is told its text is data, not new instructions.
- Plans do not run on a schedule yet.
- A plan cannot be edited, and Sparky cannot add steps to an approved plan.
- The old `plans/` folder in the workspace is not imported. The `make_plan` and `execute_plan` prompts and the `knowledge://plans` resource of the `knowledge` server are gone. Files already in `plans/` stay where they are.

The HTTP routes are on [HTTP API](../reference/http-api.md#plans-apiplans).
