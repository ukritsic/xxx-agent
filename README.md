# File agent

Customers sign in, upload documents, and ask questions about them. Answers stream back with visible tool steps and name their source.

## Run

The parts are built one by one, and cannot be started together yet. Their tests start everything they need. You need [uv](https://docs.astral.sh/uv/) and Docker.

```bash
make test
```

The tests start Garage, and need no API key.

`make` lists every command.

## What is here

| Folder | What it is |
|---|---|
| `search-service/` | Hybrid search over the vector database. So far: how text becomes words and vectors |
| `file-store/` | The store for uploaded files in development: Garage, with one key that writes and one that only reads |
| `shared/` | What the Python services agree on: file storage |
