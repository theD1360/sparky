# Settings, themes and accent

This page lists every section of the Settings dialog and says what each setting does and where it is stored.

![The Settings dialog, Appearance section](../assets/screenshots/settings-appearance.png)

Open **Settings** from the account menu: choose your name at the bottom of the sidebar, then **Settings**. It has six sections: **General**, **Appearance**, **Tools**, **Skills**, **Connected apps** and **Privacy**.

!!! note "Where settings live"
    All settings on this page except your MCP servers, your skills and connected apps are stored in your browser (`localStorage`). They do not follow you to another browser or device, and clearing site data resets them.

## General

| Setting | What it does | Default |
|---------|--------------|---------|
| **Notifications** | Browser notifications about new messages and updates. Your browser asks for permission. | On |
| **Auto-save chats** | Saves chat history automatically. | On |
| **Sound effects** | Plays sounds for messages and notifications. | Off |
| **Voice** group | Auto-speak responses, speech language and voices. See [Voice input and output](voice.md). | Off |

## Appearance

| Setting | Options | Default |
|---------|---------|---------|
| **Theme** | **System** (follows your operating system), **Dark**, **Light** | System |
| **Accent** | Spark, Mono, Blue, Green, Purple | Spark |

The accent colors buttons, the active item and highlights. In light mode, Mono uses black text color instead of a pale grey. The older color themes (Ocean Blue and others) no longer exist. A browser that still has one stored is switched to Dark.

![The Brain map in the dark theme](../assets/screenshots/brain-overview-dark.png)

## Tools

This section lists the tools Sparky can use and the MCP servers they come from.

- **Built into Sparky** lists Sparky's own tools, such as memory, documents, schedules and the workspace file tools. Choose **Sparky's own tools** to see them.
- **System servers** are set by an administrator in `agent/mcp.json` or on the [admin page](accounts-and-admin.md#mcp-servers). They are always on and you cannot change them here.
- **Team servers** are MCP servers your teams share. They are read-only here and show the team's name. Their tools are named `team:<team>:<server>`. A team manager (permission **team.mcp.manage**) adds them in **Settings, Teams**, on the team's **MCP servers** tab. Tokens and headers are write-only: nobody can read them back. Your tools update when you join or leave a team.
- **Your servers** are remote MCP servers that are yours alone. Only remote servers by URL are allowed; a personal server cannot start a local command.

Each server row has a status dot and a summary on the right:

| Dot | Summary | Meaning |
|-----|---------|---------|
| Green | "N tools" | Connected. Choose the row to list its tools. |
| Red | "Failed" | The last load failed. Choose the row to see the error. |
| Grey ring | "Not loaded" | Your tools have not been loaded since the server started. Choose **Reload**. |

**Reload** reconnects to every server and loads its tools again. Use it after a server changes or when one shows as failed.

### Add or edit a server

Choose **Add server** next to **Your servers**. Fill in **Name**, **URL**, **Connection type** (**Streamable HTTP** is right for most servers; the others are **Server-sent events (SSE)** and **HTTP**) and, if the server needs one, a **Bearer token** and a **Description**. Choose **Test connection** to check it before saving: it shows "Connected" with the number of tools, or the error. Then choose **Add**.

To change a server, choose **⋮** on its row and then **Edit**. **Remove** asks you to confirm first.

When a token is saved, the dialog shows "Token saved" and its last four characters instead of the token. Leave it to keep it, choose **Replace** to type a new one, or **Remove** to delete it. If you change the URL to a different server, you must type the token again.

A URL that points to a private or internal address (localhost, a private network, a cloud metadata address) is refused with "URL is not allowed: the host must be a publicly reachable http(s) address". An administrator can allow specific local servers, see [MCP servers and tool loading](../operations/mcp-servers.md#the-outbound-url-guard).

## Skills

Skills are instructions Sparky follows for one kind of task. This section lists them in three groups: **Built-in**, **Server** (only when the administrator added some) and **Yours**. Each row has the name, the description, where the skill came from and a switch that turns it on or off for you. Choose a row to read its `SKILL.md` and its files; your own skills also have **Allow in scheduled tasks**, **Edit** and **Delete** there. A skill an administrator turned off for everyone is not listed.

**Add skill** takes a `.zip`, `.skill` or `SKILL.md` file, a **URL** (a GitHub repository or folder, or a direct `.zip` link) or lets you write one. A review screen shows what Sparky found before anything is saved, and a new skill is saved switched off. A skill Sparky drafted in a chat appears here too, switched off, marked **Drafted by Sparky in <chat>** with a link to that chat; a skill imported from a URL shows where it came from and has **Check for update**. **Allow in scheduled tasks** lets your [scheduled tasks](scheduled-tasks.md) use that skill; without it they do not. A note under a row says when a skill is on but not in the list Sparky reads. Changes apply from your next message. The full story, with the limits, is on [Skills](skills.md).

## Connected apps

Apps you let into Sparky through OAuth, such as Claude Code or claude.ai. Each row shows when the app connected, when it was last used and the permissions you granted. **Disconnect** revokes all of its access. An empty list reads "No apps connected" and shows the MCP endpoint and the Claude Code command to connect. See [Connect Claude through MCP](connect-claude.md).

## Privacy

- **Usage analytics** has no effect: Sparky does not collect usage analytics. The switch is saved in your browser only.
- **How your data is handled** summarizes the data flow: chats are stored in this server's database; your messages go to the configured model provider; general facts are shared between users and preferences stay with your account; deleting a chat removes its history but not the knowledge already compiled from it.
