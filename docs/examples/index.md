# Worked examples

This page walks through eleven tasks step by step: what to do, what to type, and what you should see.

Each example assumes Sparky is running as in the [quick start](../getting-started/quick-start.md), you are signed in, and the `worker` service is up (`docker compose ps`). Learning happens in the background: allow about a minute after your last message. Replies depend on the model, so the examples describe what appears in the interface, not exact wording. A step marked **Model-dependent** may behave differently on your setup.

## 1. Teach Sparky a project decision and find it in the Brain

You will tell Sparky a decision about your own project, watch it appear on the Brain, then forget it.

1. Choose **New chat** and send:

    ```text
    We decided to use Postgres advisory locks for the job queue, because it avoids a second broker.
    ```

2. Send one more message so the chat has some substance, for example `Which parts of the queue need the lock?`.
3. Wait about a minute. The worker compiles the chat once it has been quiet for 60 seconds (`SPARKY_COMPILE_IDLE_SECONDS`), or after three turns.
4. Open **Brain** in the sidebar. Check that the **Knowledge** chip is on, and search for `advisory locks`.
5. Click the match. The details panel opens with the summary. It has no **Sources** list, because the note came from your chat and is private to you. It shows "Seen 1 time" and a **Forget** button.
6. In a new chat ask `What did we decide about the job queue?`. Sparky can use the note. **Model-dependent:** whether the reply mentions it. Behind the scenes the note is labelled as coming from an earlier conversation and not independently verified, so Sparky treats it as a claim to confirm.
7. Back in the Brain choose **Forget**, then confirm. The item fades out of the map.

**If nothing appears:** the extractor decides what is durable, so a very short or casual message may be skipped. Check the worker is running and that the chat does not show **Not learning**. See [Troubleshooting](../operations/troubleshooting.md#the-brain-is-empty).

## 2. Tell Sparky a preference and watch the evidence gate

You will see that something you state outright is active at once, while something Sparky only infers waits for repeated evidence.

1. In a new chat send an explicit statement:

    ```text
    I prefer short answers with no bullet points.
    ```

2. Wait a minute and open the Brain. In **About you**, search for `short answers`. The item is a solid dot and its panel has no **Pending** chip: a statement quoted from your own words is active at once.
3. Now ask Sparky to remember something outright:

    ```text
    Remember that I use metric units.
    ```

    Open the tool card in the reply: the `remember` result reads "Remembered: ...". This one is active immediately and shows in **About you**.

4. Optional, and **model-dependent**: to see the inferred path, mention the same working habit in passing in three separate chats on different days, without ever stating it as a preference, for example by always describing your project as "the Rust service". After the first compile the item appears hollow with a **Pending** chip. After the third chat that contains it, the chip disappears and the item is active.

**Why:** an inferred item needs `SPARKY_PERSONA_MIN_EVIDENCE` (3) separate sightings before the model is shown it. See [Teaching and forgetting](../user-guide/teaching-and-forgetting.md#how-sparky-decides-something-is-true-about-you). Step 4 depends on the extractor noticing the habit each time, so it may not show the result described.

## 3. Stop Sparky learning from one chat

1. Open a chat. Choose its title in the header and select **Don't learn from this chat**. A **Not learning** label appears next to the context indicator.
2. Send something distinctive that you would recognize:

    ```text
    My cat is named Zucchini and she hates Tuesdays.
    ```

3. Wait two minutes and open the Brain. Search for `Zucchini`. There is no match.
4. In the same chat send `Remember that my cat is named Zucchini.` The `remember` tool card reads "Remembered: ...". Search the Brain again: now the item is there, because `remember` is an explicit request and still works.
5. Choose **Forget** on it to clean up. Open the chat menu again and select the item to turn learning back on.

**What it proves:** the worker skips the whole chat, including messages sent while the switch was on, but the explicit `remember` tool is not blocked. See [Teaching and forgetting](../user-guide/teaching-and-forgetting.md#stop-sparky-learning-from-a-chat).

## 4. Research with citations

Before you start, you need web tools: `agent/mcp.json` created from `agent/mcp.example.json`, as in the [quick start](../getting-started/quick-start.md). You also need `GOOGLE_API_KEY` or another working model.

1. In a new chat turn on the **Research** button, or type the command:

    ```text
    /research How do HNSW indexes work in pgvector?
    ```

2. Watch the tool card. **Model-dependent:** you should see a plan, then one or more `task` calls to the `researcher`, each followed by `web_search` and `fetch` calls. This can take several minutes.
3. The reply ends with three sections: **Summary**, **Findings** (each with a source URL) and **Open questions**.
4. Wait a minute and open the Brain, **Knowledge**. New items about HNSW appear. Click one: the **Sources** list shows the pages they came from.
5. Because that knowledge is shared, another account on the same server can find these items too.

**Privacy:** do not put anything private in the question. See [Research mode](../user-guide/research.md#what-research-adds-to-sparkys-memory).

## 5. Approve and reject a shell command

1. Ask:

    ```text
    Use the shell to tell me which Python version this server runs.
    ```

2. An approval card appears, titled "Sparky wants to run a command", with the full command (for example `python --version`) and **Approve** and **Deny** buttons.
3. Choose **Approve**. The card shows "Approved", the command runs, and Sparky answers with the version.
4. Ask a second one:

    ```text
    Use the shell to list the files in /app.
    ```

5. This time choose **Deny**. The card shows "Denied". Sparky does not run the command. **Model-dependent:** it usually continues by explaining that it could not.
6. To see expiry, repeat step 4 and leave the card alone. After 10 minutes it changes to "Expired".

**Also try:** reload the page while a card is waiting. It comes back. Open the same chat in a second tab: the card appears there too, and answering in one closes both. See [Approvals](../user-guide/approvals.md).

## 6. Schedule a recurring task

1. Open **Tasks** in the sidebar and choose **Morning briefing** from the examples (or **New task**).
2. In the dialog check **Repeats** (Weekdays), **Time** (08:00) and **Time zone**. The **Next runs** list shows three upcoming times.
3. Choose **Create task**. The task row shows when it runs next.
4. Open the row menu and choose **Run now**. A toast reads "Morning briefing finished" when the run ends, with **Open chat**.
5. Choose **History** on the row. The run shows its status (Succeeded) and an **Open chat** button. The chat is named "Morning briefing" with the date.
6. To see the safety rules, create a task whose prompt asks Sparky to run a shell command. The run does not get the shell and any approval is rejected.

**Limits to know:** at least 15 minutes between runs, 25 tasks per user, and five failures in a row pause the task. See [Scheduled tasks](../user-guide/scheduled-tasks.md).

## 7. Connect Claude as a remote MCP client

Before you start, install [Claude Code](https://claude.com/claude-code) on the machine that runs Sparky.

1. With Sparky on `localhost:8000` and the UI on `localhost:3000`, run:

    ```bash
    claude mcp add --transport http sparky http://localhost:8000/mcp
    ```

2. In Claude Code run `/mcp`, choose **sparky**, and select **Authenticate**.
3. The browser opens the Sparky consent page: "Claude Code wants to connect", with the host it returns to, a note that it is unverified, and a list of permissions. Leave the defaults and choose **Allow**.
4. In Claude Code ask: `Use the sparky whoami tool.` You get your username, roles and the granted permissions.
5. Ask: `Use sparky to send "What is in my project notes?" in a new chat.` Sparky runs a turn. If you have the Sparky UI open, the message appears in a chat with a "via" label that names the client (for example "via Claude Code"), followed by the reply.
6. Open **Settings**, **Connected apps**. The app is listed with its permissions and "Last used". Choose **Disconnect** to revoke it.

**Notes:** a shell command or git change in that turn is rejected automatically, because nobody can approve it. For claude.ai you need a public HTTPS address, see [Connect Claude](../user-guide/connect-claude.md).

## 8. Add an MCP server and hit the URL guard

1. Open **Settings**, **Tools**. Under **Add remote MCP server** enter the name `local-test`, the URL `http://localhost:9000/mcp`, and choose **Add server**.
2. The server refuses with "URL is not allowed: the host must be a publicly reachable http(s) address". Private and loopback addresses are blocked on purpose, see [the outbound URL guard](../operations/hardening.md#mcp-outbound-url-guard).
Steps 3 to 6 need a real MCP server that Sparky can reach. This example assumes another Compose service named `my-mcp` that serves MCP at `http://my-mcp:8080/mcp`. If you have no such server, stop after step 2.

3. An administrator allows a local server by exact host and port. In `.env` add:

    ```text
    SPARKY_MCP_ALLOWED_HOSTS=my-mcp:8080
    ```

4. Apply it:

    ```bash
    docker compose up -d server worker
    ```

5. Add the server again with the URL `http://my-mcp:8080/mcp`. Sparky now accepts the URL. Inside the container `localhost` is the container itself, so use the service name.
6. Ask Sparky "Which tools do you have right now?" **Model-dependent:** the new server's tools are listed once your tools have reloaded. If they are not, open **Settings**, **Tools** and save the server again, or reload from the admin page.

Addresses in `169.254.0.0/16` and cloud metadata names can never be allowed.

## 9. Switch models through OmniRoute

Before you start, you need an account and an API key at a model provider that OmniRoute supports.

1. Open [http://localhost:20128](http://localhost:20128) and sign in with the value of `OMNIROUTE_INITIAL_PASSWORD`.
2. Connect your provider in the OmniRoute dashboard.
3. Under Dashboard, Endpoints, create an API key. Put it in `.env`:

    ```text
    OMNIROUTE_API_KEY=<the key>
    AGENT_MODEL=openai:auto
    ```

4. Apply it. Use `up -d`; `restart` would keep the old environment.

    ```bash
    docker compose up -d server worker
    ```

5. Check the models the server sees:

    ```bash
    docker compose exec server sparky list-models
    ```

    The list shows entries that start with `openai:`.
6. In Sparky open the model picker in the message box. Search for the model, select it and send a message.

Embeddings still use Google, so keep `GOOGLE_API_KEY` set. See [Choosing a model](../getting-started/choosing-a-model.md).

## 10. Stop a long turn and reconnect another tab

1. Send a long request:

    ```text
    Write a detailed 2000-word guide to database indexing.
    ```

2. While Sparky works, open the same chat in a second browser tab. The second tab shows the chat as working and then the streamed frames, and the final reply arrives once.
3. In either tab press **Stop**. The turn ends and a message reads "The run was cancelled: ..." with the reason (you pressed stop).
4. Send "Continue." **Model-dependent:** Sparky normally knows the earlier turn was cancelled and carries on.

**What it proves:** a turn belongs to the chat, not to the browser tab. Closing the tab does not cancel it. See [WebSocket protocol](../reference/websocket.md#turn-lifecycle).

## 11. Ask what Sparky knows about a person or project

You will teach Sparky a few facts about a person and a project, see the person appear as a thing on the Brain, and ask what Sparky knows.

1. In a new chat send:

    ```text
    Priya Raman leads the Atlas migration. She prefers small pull requests, and she reviews every schema change herself.
    ```

2. In the same chat send `Remember that the Atlas migration is due on 15 March.` The `remember` card reads "Remembered: ...". Because the fact is about a project, not about you, it is saved as a private note about Atlas, not as an "About you" fact.
3. Wait about a minute. Open **Brain** and search for `Priya`. **Model-dependent:** the extractor decides what to keep, so the exact notes vary. A **diamond** called "Priya Raman" appears, with the type chip **Entity: person**. A second diamond, "Atlas migration", may appear too.
4. Click the diamond. The panel shows **Everything known about Priya Raman**, with her notes grouped by type and ordered by connection strength. Click a note to jump to it. Move the **Minimum connection strength** slider up to hide the weaker ones.
5. In a new chat ask `What do you know about Priya?` Sparky finds Priya by name (no model call is needed for that), and the notes about her are added to the turn. **Model-dependent:** whether the reply uses them. Notes about another person pass the same evidence gate as other persona items, so one saved with `remember` is used at once, while one the extractor only inferred needs several sightings first.
6. Say the same thing in other words in a later chat: `Priya likes pull requests to stay small.` After the next compile the Brain still holds one note about it, not two: the compiler asked the model whether the new note restates the old one, and merged them.
7. In the Brain choose **Forget** on the diamond. The confirmation says the notes themselves stay. The diamond and its links disappear. Forget the notes too if you want them gone.

**Name matching:** "Priya" alone joins "Priya Raman" only while she is the only Priya you have mentioned. See [Things your notes are about](../user-guide/brain.md#things-your-notes-are-about) and [the knowledge graph](../concepts/knowledge-graph.md#entities-the-things-notes-are-about).
