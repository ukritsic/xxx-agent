# search-service

The only service that can reach Qdrant. It turns text chunks into vectors, stores them, and runs hybrid search over one tenant's files. It does not read uploaded files or split them into chunks, and it does not decide which of a tenant's files a user's chat may search: its callers do.

## How it fits in

| | |
|---|---|
| Called by | The `agent-runtime` worker (stores and deletes a file's chunks) and the `tool-server` tool `search_document` (searches). Both use `SearchClient` in `shared/shared/search.py` |
| Calls | Qdrant, and LiteLLM for embeddings |
| Port | 8100. `make dev` also opens it on this machine |
| Networks | `services` and `search-data`, both closed to the internet. Qdrant is only on `search-data` |

The Compose service is called `search`.

## Layout

| File | What is in it |
|---|---|
| `search_service/main.py` | The app, its endpoints and the token check |
| `search_service/index.py` | The Qdrant collection, writes, deletes, search and the tenant filter |
| `search_service/embeddings.py` | Calls to LiteLLM |
| `search_service/tokenizer.py` | Word splitting for keyword search, Thai and English |
| `search_service/config.py` | Settings from the environment |
| `Dockerfile` | Built from the repository root, because the lock file and `shared/` are there |

The request and response shapes are in [`shared/`](../shared/README.md), in `shared/shared/search.py`.

## Interface

| Endpoint | Token | Who calls it | Success |
|---|---|---|---|
| `POST /search` | yes | Tool server | 200 with passages |
| `PUT /files/{file_id}/chunks` | yes | Worker, when it reads a file | 204 |
| `DELETE /files/{file_id}/chunks` | yes | Worker, when a file is deleted | 204 |
| `GET /healthz` | no | Compose health check | 200 `{"status": "ok"}` |

`file_id` is a UUID. A missing or invalid token gets 401. A body or ID of the wrong shape gets 422.

### Who may call

The three endpoints that need a token take `Authorization: Bearer <token>`. It is a JWT signed with `INTERNAL_TOKEN_SECRET`, with the audience `search` and an expiry. `sign()` in `shared/shared/identity.py` makes one that lasts two minutes. A token made for another service is refused.

The service takes the tenant and user from the token, never from the body. It does not look at the `files` or `tools` in the token. So any holder of a valid token can call all three, within the token's tenant. Checking that the user may search these files with this tool is the tool server's job.

### `POST /search`

```json
{"query": "annual leave", "file_ids": ["<file id>"], "limit": 6}
```

| Field | Rule |
|---|---|
| `query` | 1 to 1000 characters |
| `file_ids` | 1 to 20 UUIDs |
| `limit` | 1 to 30, default 6 |

```json
{"passages": [{"file_id": "<file id>", "location": "page 1", "content": "...", "keyword_match": true}]}
```

Passages come best first, without a score. `keyword_match` says whether the passage and the query share at least one word. It is worked out after ranking and does not change the order.

### `PUT /files/{file_id}/chunks`

```json
{"chunks": [{"location": "lines 40-58", "content": "..."}]}
```

These chunks replace the ones this user stored for the file before. An empty list removes them.

## How search ranks

Each chunk has two vectors in Qdrant:

| Vector | For | How it is made |
|---|---|---|
| `meaning` | Meaning | The embedding model, compared by cosine similarity |
| `words` | Exact words | A sparse vector built here. A repeated word counts less each time, and Qdrant adds IDF, so a rare word counts more |

For a query, Qdrant takes the 30 best chunks by each vector, and merges the two rankings with reciprocal rank fusion (k = 60). The response is the first `limit` of the merged list. There is no minimum score, so weak matches can come back when the files have nothing better.

Words are split the same way for chunks and queries:

- Text is lowercased. Thai is split with PyThaiNLP (`newmm`), other text at anything that is not a letter or digit.
- A final `s` is dropped from non-Thai words longer than three characters, unless they end in `ss`.
- English and Thai stopwords are dropped, unless nothing else is left.

## Tenant filtering

Every search filters on `tenant_id` from the token and on the `file_ids` of the request, in both the meaning and the word ranking. Another tenant's file ID finds nothing.

Files are shared within a tenant, so reads stop at the tenant. Replacing and deleting also filter on `owner_id`, the user in the token. A call by anybody else does not touch the owner's chunks. It still returns 204.

The owner is also part of each chunk's ID. A `PUT` by another user for the same file ID adds chunks beside the owner's and does not overwrite them.

See [Who may do what](../README.md#who-may-do-what).

## Embeddings

The service calls `POST /v1/embeddings` on LiteLLM, with 32 texts at a time when it stores a file. It puts the query or passage prefix in front of each text, if one is set. It fails if the reply does not hold one vector of `EMBEDDING_DIMENSIONS` numbers per text.

It does not retry. An error reaches the caller, where the worker's job queue retries the file and the tool reports to the model.

## Configuration

| Variable | What it does | Default |
|---|---|---|
| `QDRANT_URL` | Where Qdrant is | none, required |
| `QDRANT_API_KEY` | Key for Qdrant | none, required |
| `INTERNAL_TOKEN_SECRET` | Verifies the caller's token. The same in every service | none, required |
| `LITELLM_URL` | Where LiteLLM is, without `/v1` | none, required |
| `LITELLM_KEY` | Key for LiteLLM | none, required |
| `EMBEDDING_MODEL` | A `model_name` from `given-services/llm_gateway/config.yaml` | none, required, not empty |
| `EMBEDDING_DIMENSIONS` | Length of that model's vectors | none, required, above 0 |
| `EMBEDDING_QUERY_PREFIX` | Text put in front of a query, such as `query: ` | empty |
| `EMBEDDING_PASSAGE_PREFIX` | Text put in front of a chunk, such as `passage: ` | empty |

You set the two embedding model variables in `.env`. `compose.yaml` fills in the others it passes. It does not pass the two prefixes, so to use them add them to the `environment` of `search`. See [Models](../README.md#models).

## Data

Everything is in one Qdrant collection per embedding model, named `chunks-<model>`. Characters other than letters, digits, `_` and `-` become `-`, so `embed-v5.0-pro` is stored in `chunks-embed-v5-0-pro`. Each point holds `tenant_id`, `owner_id`, `file_id`, `ordinal`, `location` and `content`, so the chunk text itself is in Qdrant.

There are no migration files. `prepare()` in `search_service/index.py` runs at startup. If the collection is missing, it creates it with both vectors and keyword indexes on `tenant_id`, `owner_id` and `file_id`. The HNSW graphs are built per tenant, with no global graph. Several replicas can start at once. If the collection exists, `prepare()` changes nothing.

### Changing the model or vector size

| Change | What happens |
|---|---|
| `EMBEDDING_MODEL` | A new, empty collection. Run `make reindex` to fill it |
| `EMBEDDING_DIMENSIONS` only | Not handled. The existing collection keeps its old vector size, so storing and searching fail |
| A prefix, or the model behind the same `model_name` in LiteLLM | Not detected. Stored vectors stay as they were |

`make reindex` queues every `ready` text document for the worker to read again. The code never deletes an old collection, and a file deleted after a model change is removed only from the current one.

## Run and test

| Command | What it does |
|---|---|
| `make dev` | Runs everything, with this service on http://localhost:8100 (API description at `/docs`) |
| `make logs s=search` | Follows its log |
| `make test args="tests/test_search_service.py"` | Runs its tests, with a real Qdrant and fake embeddings. Needs uv and Docker |

The embedding client is also tested in `tests/test_models.py`, and the word splitting in `tests/test_ingestion.py`.

## Good to know

- If `EMBEDDING_MODEL` or `EMBEDDING_DIMENSIONS` is not set, the service cannot start, and only its log says why. `make up`, `make dev` and `make backend` check this first.
- `/healthz` checks that Qdrant answers. It does not check LiteLLM or that the embedding model works.
- A replace is safe to repeat, but not atomic. Chunks are written 100 at a time and leftovers removed last, so a search in between can see old and new text together.
- Storing a file embeds all of it in one request, which is why `SearchClient` waits up to 600 seconds.
