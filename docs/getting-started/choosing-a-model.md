# Choosing a model

This page explains how Sparky picks a model, how to use Google Gemini, how to use any other provider through OmniRoute, and what changing the embedding model costs.

## How model names work

`AGENT_MODEL` names the default chat model as `provider:model`.

| Value | Meaning |
|-------|---------|
| `gemini-2.5-flash` | A bare name that starts with `gemini` means Google GenAI. This is the default. Needs `GOOGLE_API_KEY`. |
| `google_genai:gemini-2.5-pro` | The same provider with an explicit prefix. |
| `openai:auto` or `openai:<provider>/<model>` | An OpenAI-compatible endpoint, normally OmniRoute. Needs `OPENAI_API_KEY` and `OPENAI_BASE_URL`. |
| `anthropic:<model>` | Anthropic. Needs `ANTHROPIC_API_KEY`. |
| any other bare name | Uses the provider in `SPARKY_MODEL_PROVIDER`. |

The prefix counts as a provider only if LangChain knows it, so a name such as `llama3:8b` stays whole. Credentials and endpoints that Sparky does not pass itself are read from each provider's own environment variables.

Each chat can use a different model. Choose one with the model picker in the message box. The picker lists models from every provider you configured (Google when `GOOGLE_API_KEY` is set, OmniRoute when `OPENAI_BASE_URL` and `OPENAI_API_KEY` are set). The same list is on the command line:

```bash
docker compose exec server sparky list-models
```

## Use Google Gemini

Set `GOOGLE_API_KEY` in `.env`. Optionally set `AGENT_MODEL` to another Gemini model. Apply the change:

```bash
docker compose up -d server worker
```

!!! note
    Use `up -d`, not `restart`. A plain restart keeps the old environment.

## Use any provider through OmniRoute

OmniRoute is a gateway that exposes one OpenAI-compatible `/v1` endpoint in front of many providers. It runs as the `omniroute` service.

1. Open [http://localhost:20128](http://localhost:20128) and sign in with the value of `OMNIROUTE_INITIAL_PASSWORD`.
2. Connect a provider in the OmniRoute dashboard.
3. Create an API key under Dashboard, Endpoints. Put it in `.env` as `OMNIROUTE_API_KEY`. Compose passes it to Sparky as `OPENAI_API_KEY`.
4. Set `AGENT_MODEL=openai:auto`, or `openai:<provider>/<model>`.
5. Apply the change:

    ```bash
    docker compose up -d server worker
    ```

The server and worker reach OmniRoute at `http://omniroute:20128/v1`. This is `OPENAI_BASE_URL`, and you rarely need to change it. See [Worked example 9](../examples/index.md#9-switch-models-through-omniroute) for a full walk-through.

## Embeddings are separate

Sparky also uses an embedding model to compare meanings. The default is `google_genai:gemini-embedding-001` with 768 dimensions, so it needs `GOOGLE_API_KEY` even if your chat model is not from Google.

!!! warning "Do not change the embedding model or dimension on a running system"
    The size of the `kg_nodes.embedding` column is fixed when migration 009 runs, using `SPARKY_EMBEDDING_DIM`. Changing `SPARKY_EMBEDDING_MODEL` or `SPARKY_EMBEDDING_DIM` later needs a new migration that alters the column and a re-embedding of every stored item. If you change the model but keep the dimension, vectors from two models are silently mixed. The similarity thresholds (`SPARKY_CONTEXT_MIN_SIMILARITY` and others) are tuned for `gemini-embedding-001`.

## Other model settings

| Variable | Default | Purpose |
|----------|---------|---------|
| `SPARKY_SUMMARY_MODEL` | derived from `AGENT_MODEL` | Model that summarizes long chats. A Gemini `pro` model summarizes with the matching `flash` model. Any other model summarizes itself. |
| `SPARKY_COMPILER_MODEL` | `AGENT_MODEL` | Model that extracts knowledge in the background. It must support tool calling. |
| `SPARKY_MODEL_CONTEXT_WINDOW` | the model's own value, else `128000` | Context window in tokens for models that do not report one. |

All variables are listed in the [Configuration reference](../operations/configuration.md).
