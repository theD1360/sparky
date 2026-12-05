# Text client

This page describes the terminal chat client, `sparky client start`, and what to expect from it.

!!! warning "It connects, but it cannot chat with the current server"
    The client connects with the deprecated, unauthenticated `user_id` handshake. The server accepts it and answers `ready`, then loads tools. The client never sends `start_chat`, so a message gets the error "No active chat. Start a chat first." (checked by sending the client's handshake and a message to a running server). The terminal user interface itself was not run. The web UI is the supported interface.

## Start it

```bash
sparky client start [--host 127.0.0.1] [--port 8000] [--personality TEXT] [--session-id TEXT]
```

The server must be running. The client keeps a random user id in a file `user_id.txt` in the working directory and connects to `ws://<host>:<port>/ws/chat` with it.

## What it shows

It is a [Textual](https://textual.textualize.io/) application with two panels: a chat log (your messages, replies, status) and a tool log (tool calls, results and thoughts as they happen). It reconnects with a growing delay when the connection drops. Its own log goes to `client.log` in the log directory.

Code: `agent/src/client/textual_client.py`. It speaks the [WebSocket protocol](websocket.md).

## Security

Because it uses the legacy connect path, the server must accept connections that name a bare `user_id`. Do not rely on this path on a network you do not trust, see [Production and hardening](../operations/hardening.md#the-legacy-websocket-connect-path).
