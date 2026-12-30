# File agent

Customers sign in, upload documents, and ask questions about them. Answers stream back with visible tool steps and name their source.

## Run

The parts are built one by one, and cannot be started together yet. Their tests start everything they need. You need [uv](https://docs.astral.sh/uv/) and Docker.

```bash
make test
```

The tests start PostgreSQL, Qdrant, Garage and the real services. They use a scripted chat model and simple fake embeddings, and need no API key. The web app has a type check in its Docker build, but no automated tests.

`make` lists every command.

## What is here

| Folder | What it is |
|---|---|
| `agent-runtime/` | The API, and the worker that runs the agent loop and reads uploaded files |
| `tool-server/` | MCP server with the agent's tools |
| `search-service/` | The only service that can reach Qdrant. `POST /search` runs hybrid search |
| `given-services/` | Services the company already has: LiteLLM as the LLM gateway |
| `client-app/` | Web app for customers |
| `file-store/` | The store for uploaded files in development: Garage, with one key that writes and one that only reads |
| `identity/` | OpenID provider setup: the demo users, and the login page in the web app's look |
| `shared/` | What the Python services agree on: signed identity, search client, file storage, database setup |
