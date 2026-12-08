# Scheduled tasks

This page explains how to make Sparky run a prompt later or on a repeat, using the Tasks page or by asking in chat, how runs are recorded, and what limits and safety rules apply.

![The Tasks page with one scheduled task: its schedule, next run and last status](../assets/screenshots/tasks-overview.png)

A scheduled task is a prompt, a schedule and a place for the result. At each due time the worker runs the prompt as you, with nobody watching, and leaves the answer in a chat. For the API and internals see [Scheduled tasks API](../reference/scheduled-tasks-api.md).

## Create a task on the Tasks page

1. Choose **Tasks** in the sidebar. If you have no tasks, the page reads "No scheduled tasks yet" and offers three examples: Morning briefing (every weekday at 8:00), Weekly review (Mondays at 9:00) and Monthly memory tidy-up (the 1st of each month at 7:30). Pick one to fill in the form, or choose **New task**.
2. Fill in the **New task** dialog:

    | Field | Meaning |
    |-------|---------|
    | **Name** | A label, up to 120 characters. |
    | **What should Sparky do?** | The prompt, up to 8000 characters. Write it so it makes sense with nobody to ask. |
    | **Repeats** | Hourly, Daily, Weekdays, Weekly, Monthly, Once, or Custom cron. Each shows the inputs it needs: time, day of the week, day of the month (1 to 28), minutes past the hour, a date and time, or a 5-field cron expression. |
    | **Time zone** | The zone the schedule uses. It starts as your browser's zone. |
    | **Model** | **Default model**, or one model for this task. |
    | **Where results go** | **A new chat for each run** (default), or **Keep adding to the same chat**. |

3. The dialog shows **Next runs**, the next three times the schedule will fire, as computed by the server. Check them, then choose **Create task**.

A task starts enabled. Use the switch on its row to pause or enable it, and the row's menu for **Run now**, **Edit**, **History** and **Delete**.

## Ask in chat

You can also ask Sparky, for example "Every weekday at 9 summarize the unread headlines". Sparky uses its scheduling tools to create the task. It only creates a *live* schedule when your own words in that message express scheduling intent (words such as remind, schedule, every, daily, weekly, at 9am). Otherwise it creates the task **paused** and tells you to enable it on the Tasks page. It will not edit the prompt or timing of an existing task, or run one, unless you asked for it in your message. Deleting, pausing and renaming are always allowed.

## Run a plan on a schedule

A task can run one of your [plans](plans.md#schedule-a-plan). On the **Plan** tab of an approved plan choose **Schedule...**: the new-task dialog opens with the prompt `/execute_plan <plan id>`, and a note under the prompt says it runs an approved plan with nobody to approve anything. You can write the same prompt in any task. Each run:

- takes only an **approved** plan (a draft or abandoned plan is not run, and the run's chat says why), using its latest approved version;
- starts a finished plan over, so a recurring task runs all its steps each time, and does not take over a plan you are running in a chat;
- saves progress to the plan like a chat does, and is listed on the plan as **Scheduled run started ...**.

All the unattended rules below apply: no shell, approvals rejected, no persona, no new schedules.

## Runs and results

Every run is a normal chat in your list. A new-chat-per-run task names each chat "task name, date". You can open the chat from the run, then continue it like any chat.

Choose **History** on a task to see its runs. Each shows when it started, its status and, when it has one, an **Open chat** button. The status is one of:

| Status | Meaning |
|--------|---------|
| Queued | Waiting for a worker. |
| Running | Executing. |
| Succeeded | Finished. |
| Failed | An error ended it. |
| Timed out | It ran longer than 15 minutes (`SPARKY_SCHED_RUN_TIMEOUT`). |
| Skipped | It was more than 24 hours late, or the previous run was still active. |

The sidebar shows a dot next to **Tasks**: green for new runs you have not seen, red when a run failed. A toast appears when a run finishes, for example "Morning briefing finished", with **Open chat**.

A run that fails because of a network, provider or database problem is tried once more after 5 minutes. Only the final result counts. After **5 failures in a row** the task is paused automatically. Resuming it resets the count.

## When a task is due while the server is off

Only one catch-up run happens, however many times were missed. If the missed time is more than 24 hours old (`SPARKY_SCHED_MISSED_GRACE`), the run is recorded as skipped instead.

## Limits

- 25 tasks per user.
- At least 15 minutes between runs (`SPARKY_SCHED_MIN_INTERVAL_SECONDS`, `900`). So Hourly is fine and a cron that fires every five minutes is refused.
- A **Once** time must be in the future.
- Daylight saving: a time that does not exist (the spring gap) runs after the gap, and a time that happens twice (the autumn repeat) runs once, the first time.
- One run per user runs at a time.

## Safety

Unattended runs are more restricted than a chat. They run as you, never as a service user. They get the file tools but no shell, and any approval request is rejected automatically, so they cannot run commands, commit, or change sensitive files. They do not read or learn your persona. They cannot create other schedules. A run stops after 60 model calls (`SPARKY_SCHED_MAX_MODEL_CALLS`). A run uses [skills](skills.md#scheduled-tasks) too, but only the built-in and server skills that are on and your own skills you marked **Allow in scheduled tasks**. See [Approvals](approvals.md#when-nobody-can-approve) and [Scheduled tasks API](../reference/scheduled-tasks-api.md#safety).

A worker must be running. Without the `worker` service, tasks stay queued.

See [Worked example 6](../examples/index.md#6-schedule-a-recurring-task).
