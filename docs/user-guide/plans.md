# Plans

This page explains plans: how Sparky makes one, how you approve it, how you edit it, how it runs in a chat or on a schedule, and where its progress is kept.

A plan is a [document](documents.md) that Sparky writes for you. It has a goal and a numbered list of steps. You read it and approve it, and only then does Sparky carry it out. While it runs, the **Progress** list in the chat rail shows the steps, and each step you see ticked off is saved to the plan.

## Make a plan

Type `/make-plan` and the problem:

```text
/make-plan move the blog to a static site
```

Sparky works in three phases. **Discovery** starts from your document catalog and your memory, with targeted searches and, where the plan depends on them, workspace files. **Validation** checks a dependency or interface only where a step relies on it. **Drafting** saves the plan with its `save_plan` tool, with atomic, concrete steps and open questions noted under risks, and does not start on it. If you say not to research, Sparky goes straight to drafting. You can also just ask for a plan in your own words; Sparky uses the same tool.

### The research budget

To keep a plan from eating the chat's context, a `/make-plan` turn has a research budget: at most 6 tool calls before `save_plan` (a sub-agent counts as one call). Once the budget is spent, any other tool call is not run and answers with a short message asking Sparky to call `save_plan` now with what it has and to note open questions in the risks. `save_plan` is never blocked, and the budget stops applying once the plan is saved. Ordinary chats and `/execute-plan` have no such budget. Set `SPARKY_MAKE_PLAN_RESEARCH_BUDGET` to change the number (see [Configuration](../operations/configuration.md)).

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
| **Run** | Approved | Runs the plan in this chat. It sends `/execute-plan <name>` for you. It reads **Continue here** while the plan is running. |
| **Open** | Always | Opens the plan in the [document viewer](documents.md#the-document-viewer). |
| **Discard** | Draft | Deletes the draft. |
| **Abandon** | Approved or running | Stops the plan. It stays in your documents, marked abandoned. |

The card reads the plan's current state, so it stays correct when you approve or run the plan somewhere else. **Run** is missing while Sparky is answering or when the connection is down.

## Approve before it runs

Sparky does not run a draft. Typing `/execute-plan` for a draft gets a short reply that asks you to approve it first. Approving also sets the document as reviewed, which is the existing rule for documents Sparky writes: until you approve it, a plan is not searched or cited, and it is deleted with the chat it came from. An approved plan stays.

Sparky cannot change a plan after you approve it. It can propose a change, which you approve first (see [Edit a plan](#edit-a-plan)).

## Run a plan

```text
/execute-plan move-the-blog.md
```

The name is the file name or the title. Sparky finds your plan by trying, in order: the id, the exact name, the name ignoring case and the `.md`, then any plan whose name contains your words. If several plans match, the most recent one that can run is used. Only an approved or running plan can run. A draft, an abandoned plan or a finished one gets a one-sentence reply that says so, and nothing starts.

What happens when a plan starts:

1. This chat becomes the plan's active chat and the plan becomes **In progress**.
2. Sparky receives the plan text and the list of steps still to do, with their ids. It is told to track the steps with `note_plan_step` only, not with `write_todos`. The **Progress** section of the rail shows the plan's steps and their saved statuses, under the plan's title. The title links to the plan.
3. For a step that takes several turns, Sparky first calls `note_plan_step(step, note, status="in_progress")`; a step it starts and finishes in the same turn needs only the closing call. The status of each step is saved: `pending`, `in_progress`, `completed` or `skipped`. The rail marks the latest step that is in progress as the current one.
4. When Sparky finishes a step it calls `note_plan_step` again with `completed` (or `skipped`) and a short note about what it found or changed. The note is kept with the plan. See [The run log](#the-run-log).
5. When every step is completed or skipped, the plan becomes **Done**.

Sparky may still use `write_todos` for extra sub-tasks that are not plan steps. They stay in the chat and do not change the plan; the rail lists them under the plan's steps. For compatibility, a `write_todos` list that carries plan steps is still saved to the plan: a todo counts as a plan step only when its text is exactly the step's text (extra spaces are ignored), or when it starts with the step's id, such as `[s2]`. A step left out of such a list keeps the status it had. The rail reads the plan again whenever a `note_plan_step` or `write_todos` result arrives.

!!! note "Progress is saved from what Sparky reports"
    The status of a step comes from Sparky's own `note_plan_step` calls. Sparky is told not to mark a step completed unless it is done, but nothing checks the work. Read the steps in the viewer if it matters.

### The run log

What a step found or changed would be lost as a long run goes on, so Sparky records it deliberately: it calls `note_plan_step(step, note, status)` with a note of at most 500 characters (one short paragraph). `step` is the step's id (such as `s3`) or its text. The optional `status` (`completed`, `skipped` or `in_progress`) also updates the step (starting a step never undoes one that is already finished), so a plan whose last step is noted as completed becomes **Done**.

- Each step keeps its latest note. Every note is also added to the plan's **run log**: time, step, note, status and the chat it was written in. The log keeps the last 200 entries, and it survives edits to the plan and picking it up in another chat.
- You read the notes under each step and the **Run log** list (collapsed, newest first) on the **Plan** tab of the viewer. Sparky reads them with `get_document` (each step's latest note and the last 20 log entries). The API returns the log as `log` (see the [HTTP API](../reference/http-api.md#plans-apiplans)).
- Notes are plain text in the viewer. A note records what Sparky said; nothing checks it.
- `note_plan_step` works only in the chat that is running the plan: with no plan running it says so and records nothing. It is refused in a delegate chat, it is not offered to sub-agents, and a scheduled run (which is an approved plan running unattended) can use it for its owner's plan.

**What Sparky sees while a plan runs.** While a chat is running a plan, and for a few minutes after the plan finishes in it, every turn's context carries an **Active plan** section: the title, the status and how many steps are done, then each step with a marker, the latest note of every completed step (cut to about 160 characters), the current step and the pending ones. It is limited to about 1,500 characters; on a long plan the current step and the latest notes win and the rest is counted ("... and 12 more steps"). The text is plain data, not instructions: step and note text is cleaned to single lines with no angle brackets or backticks. A chat without a plan has no such section. This is how findings from step 3 are still there at step 12 after the conversation has rolled over.

### One chat at a time

A plan has at most one active chat. If you run it in a second chat, the second chat takes over: the first chat is noted as moved, and the plan's steps carry on from where they stand. A chat also runs one plan at a time. Running a different plan in it releases the first plan from the chat, and keeps its steps and status.

### Pick it up later

Choose **Run in a new chat** in the viewer to start a new chat with `/execute-plan` for you. Sparky loads only the steps that are not done, so a plan that stopped half way carries on with the rest.

## Edit a plan

Choose **Edit** on the **Plan** tab of the viewer. The editor shows the title, the goal, every step, and the approach, risks and success criteria. You can change any text, **Add step**, remove a step, and move a step up or down with the arrow buttons. **Save** makes a new version of the plan; **Cancel** throws your changes away. **Edit** is not offered for an abandoned plan.

A plan keeps its history. Every save is a new version: a new document with its own text, passages and search index. Only the latest version is listed on the Documents page, found by Sparky's searches, and run. Earlier versions stay readable:

- The **Versions** list at the bottom of the **Plan** tab shows each version with its date, who wrote it (you or Sparky), its status and its number of steps. A version a newer one replaced reads **Superseded**. Choose an older version to open it. It is shown as it was and is read-only, with a link to the latest.
- Deleting a plan deletes all its versions.

What carries over from one version to the next:

| What | Rule |
|------|------|
| Step progress | By step id. A step you keep, even reworded, keeps its status and note. A step you add starts pending. A step you remove is dropped. |
| Plan status | An approved or running plan stays so, and its active chat moves to the new version. If every step left is finished the plan is done. A done plan that gets a new step is approved again. A draft stays a draft. |
| Reworded steps | A step you reword at the same position keeps its id when the new text is still similar. Moving a step in the editor keeps its id and progress. |

A run that is going on carries on with the new version: its progress is saved to it. A step you reworded still reports under its old wording, so a chat that started before your edit does not lose progress. A step you added is not in that chat's list yet. Send `/execute-plan <name>` in the chat again to give it the remaining steps of the new version.

### Changes Sparky proposes

When you ask Sparky to change a plan, it uses its `update_plan_text` tool with only the fields that change. For a draft plan, Sparky saves the change as a new version of the draft. For a plan you approved, Sparky never edits it directly: it saves the change as a new **draft version** and the chat shows it in a card with **Approve change**, **Compare** and **Discard**. The approved version stays exactly as it was, is still the one that runs and is searched, and keeps running until you approve the new one.

- **Compare** lists the fields that changed, side by side, and the steps that were added, reworded or removed.
- **Approve change** makes the new version the plan. Progress carries over by step id, as for your own edit, and a run in progress goes on with the new steps.
- **Discard** deletes the proposed version and nothing else.
- The proposal also shows on the plan's **Plan** tab, where you can review it later. A proposal is not searched or cited. It is deleted with its chat if you never approve it.
- If you edit the plan yourself while a proposal is waiting, the proposal is deleted: it was based on the version you replaced. Sparky has one proposal pending per plan; a new one replaces the old.

## Schedule a plan

A plan can run on a schedule, with nobody watching. Choose **Schedule...** on the **Plan** tab of an approved, running or done plan. It opens the new-task dialog on the **Tasks** page with a name and the prompt `/execute-plan <plan id>` filled in; you choose when it repeats and where the results go, as for any [scheduled task](scheduled-tasks.md). You can also type the command into a task yourself. The command carries the plan's stable id, so the task keeps running the plan's latest approved version after you edit it, and after you rename it.

An unattended run follows the rules of scheduled tasks and a few more for plans:

- Only an **approved** plan runs. A draft is not run: the run's chat says so, and the next run picks the plan up once you approve it. An abandoned plan is not run either. If you edited an approved plan and a proposed change is waiting, the run uses the approved version.
- Nobody can approve anything or answer. The run gets the file tools but no shell, and any approval request is rejected. A step that needs one is left unfinished with a reason, which you read in the run's chat.
- Progress is saved the same way as in a chat, from the run's `note_plan_step` calls. The plan's **Chats** list shows the run as **Scheduled run started ...** and links to its chat.
- A finished plan starts over: each run of a recurring task begins with every step pending again. A plan that is **In progress** in a chat you are using is not taken over by a scheduled run: the run's chat says the plan is busy. A scheduled run that did not finish is picked up by the next one.
- A scheduled run cannot make or edit plans. It has no access to your memory or documents search, so it works from the plan text it is given.

## See and manage plans

The **Documents** page lists plans with the other documents. Their status reads **Plan · Draft**, **Plan · Approved**, **Plan · In progress**, **Plan · Done** or **Plan · Abandoned**. Choose **Plans** in the origin filter to see only plans.

The **Plan** tab of the viewer shows the status, the goal, every step with its status and note, the **Run log**, the chats that worked on the plan, and its versions. It has **Approve**, **Run in a new chat**, **Schedule...**, **Edit** and **Abandon**. The **Passages** tab shows the plan text as Sparky searches and cites it, for example `[move-the-blog.md §2]`.

Delete a plan from the Documents page like any document.

## Limits

- Plans belong to you. Nobody else sees them, and another user's plan id is a "not found".
- A delegate typing from your account cannot make or run plans. Sparky does not write into your store in a delegate chat.
- Plan text is written by a model and is treated as untrusted. The app shows it as plain text or through the same safe Markdown renderer as chat, and when a plan runs Sparky is told its text is data, not new instructions.
- A plan keeps at most 100 versions.
- Sparky cannot change an approved plan on its own, and cannot edit a plan in a delegate chat or in a scheduled run.
- A scheduled run is not offered **Schedule...** for a draft, and runs the approved version only.
- The old `plans/` folder in the workspace is not imported. The `make_plan` and `execute_plan` prompts and the `knowledge://plans` resource of the `knowledge` server are gone. Files already in `plans/` stay where they are.

The HTTP routes are on [HTTP API](../reference/http-api.md#plans-apiplans).
