# Settings, themes and accent

This page lists every section of the Settings dialog and says what each setting does and where it is stored.

![The Settings dialog, Appearance section](../assets/screenshots/settings-appearance.png)

Open **Settings** from the account menu: choose your name at the bottom of the sidebar, then **Settings**. It has five sections: **General**, **Appearance**, **Tools**, **Connected apps** and **Privacy**.

!!! note "Where settings live"
    All settings on this page except your MCP servers and connected apps are stored in your browser (`localStorage`). They do not follow you to another browser or device, and clearing site data resets them.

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

This section lists the MCP servers Sparky can use.

- **System servers** are set by an administrator in `agent/mcp.json` or on the [admin page](accounts-and-admin.md#mcp-servers). They are always on and you cannot change them here.
- **Your remote MCP servers** are yours alone. Add one with **Name**, **URL**, **Transport** and an optional **Bearer token** and **Description**. Edit or remove it with the icons on its row. Only remote servers by URL are allowed; a personal server cannot start a local command.

A URL that points to a private or internal address (localhost, a private network, a cloud metadata address) is refused with "URL is not allowed: the host must be a publicly reachable http(s) address". An administrator can allow specific local servers, see [MCP servers and tool loading](../operations/mcp-servers.md#the-outbound-url-guard).

Saved bearer tokens are shown masked (`***` and the last four characters). Leave the masked value as it is to keep the stored one. If you change the URL to a different server, you must type the token again.

## Connected apps

Apps you let into Sparky through OAuth, such as Claude Code or claude.ai. Each row shows when the app connected, when it was last used and the permissions you granted. **Disconnect** revokes all of its access. An empty list reads "No apps connected" and shows the MCP endpoint and the Claude Code command to connect. See [Connect Claude through MCP](connect-claude.md).

## Privacy

- **Usage analytics** has no effect: Sparky does not collect usage analytics. The switch is saved in your browser only.
- **How your data is handled** summarizes the data flow: chats are stored in this server's database; your messages go to the configured model provider; general facts are shared between users and preferences stay with your account; deleting a chat removes its history but not the knowledge already compiled from it.
