# First conversation and first account

This page covers creating your account, what the first account can do, and your first chat.

## Create your account

![The Log in page with the Create an account link](../assets/screenshots/login.png)

1. Open [http://localhost:3000](http://localhost:3000). You are sent to the **Log in** page.
2. Choose **Create an account**.
3. Enter a username, an email address, a password of at least 8 characters (the form checks the length), and the password again. Choose **Create account**.
4. Log in with your username or email and the password.

Registration is open: anyone who can reach the server can create an account. Sparky does not send a verification email, and an unverified account can log in. If the server is reachable by people you do not trust, see [Production and hardening](../operations/hardening.md).

!!! important "The first account is the administrator"
    The first account ever created on a server gets the `admin` role. Every later account gets the `user` role. Create your own account first, before you share the address. For what admins can do, see [Accounts, roles and the admin page](../user-guide/accounts-and-admin.md).

## Send a message

![The empty chat screen with the model picker open](../assets/screenshots/chat-empty-model-picker.png)

1. The new-chat screen shows the heading "What are we working on?", a message box with the text "Ask Sparky anything", and four suggestions:
    - Research a topic with sources
    - Review a file in the workspace
    - Schedule a task
    - Search what Sparky knows
2. Type a message and press **Enter** (**Shift+Enter** adds a new line).
3. While Sparky works you see its steps: thoughts, tool calls and their results. The send button turns into a **Stop** button.
4. The reply appears when the turn ends.

Try this first:

```text
What can you do, and which tools do you have right now?
```

You should get a plain-language list. If the list is short and has no search or fetch tool, you skipped step 4 of the [quick start](quick-start.md) (copying `agent/mcp.example.json`).

## What happens in the background

About a minute after you stop typing, or after every third message, the worker reads your chat and learns from it. You can watch the result on the [Brain map](../user-guide/brain.md). To stop Sparky learning from a chat, see [Teaching and forgetting](../user-guide/teaching-and-forgetting.md).

## Next

- [Chatting with Sparky](../user-guide/chat.md) covers slash commands, attachments, the model picker and the other controls.
- [Worked examples](../examples/index.md) walk through common tasks step by step.
