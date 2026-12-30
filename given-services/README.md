# given-services

The services the company already has, as they run on one machine: the LLM gateway, web search and the sandbox. The last two are small stand-ins, not for production: they serve made-up pages and do not keep sandboxes apart.

| Service | Real one | Here |
|---|---|---|
| `llm_gateway` | LLM gateway: chat and embedding models from several providers, with token usage | Not a stand-in: the official LiteLLM image, set up in `llm_gateway/config.yaml` |
| `web_search` | Search, and the text of one page. Untrusted, slow, sometimes fails | A stand-in: a few made-up pages, one with a hidden instruction |
| `sandbox` | Isolated containers with 1 GiB and a 10-minute lifetime | A stand-in: one locked-down container. Each sandbox is a folder in it, so sandboxes are **not** isolated from each other |

PostgreSQL, the fourth given service, is `runtime-db` in `../compose.yaml`.

## How it fits in

| Compose service | Port | Called by | Networks |
|---|---|---|---|
| `litellm` | 4000 | `worker`, `search` | `services`, `internet` |
| `web-search` | 8300 | `tools` | `web` (no internet) |
| `sandbox` | 8400 | `tools` | `sandbox` (no internet) |

Only `litellm` calls out, to the model providers. It is the only service that holds their keys.

`make up` publishes none of these ports. `make dev` and `make given` do, on this machine only (see [Other ways to run](../README.md#other-ways-to-run)).

## Layout

| Path | What it is |
|---|---|
| `llm_gateway/config.yaml` | LiteLLM's models and settings |
| `llm_gateway/.env.example` | Names of the provider keys. Copy to `.env` |
| `web_search/main.py` | Web search stand-in |
| `web_search/pages.json` | Every page the "web" has |
| `sandbox/main.py` | Sandbox stand-in |
| `Dockerfile` | Targets `web-search` and `sandbox`. Build from the repository root |
| `pyproject.toml` | Dependencies of the two stand-ins. The `sandbox` extra adds pandas and openpyxl |

## Interface

This is what the rest of the system relies on, so it is what a real replacement must meet.

The addresses are `LITELLM_URL`, `WEB_SEARCH_URL` and `SANDBOX_URL` in `../compose.yaml`. The tool server sends **no credentials** to web search or the sandbox, and the stand-ins check none. A real service that needs them takes a code change in `../tool-server/tool_server/clients/`, not only a new address.

### LLM gateway

OpenAI's format, with `Authorization: Bearer <key>`. Our services use `LITELLM_MASTER_KEY` as the key, and give the URL without `/v1`.

| Endpoint | Sent | Needed back |
|---|---|---|
| `POST /v1/chat/completions` (`worker`) | `model`, `messages`, `tools`, `max_tokens`, `reasoning_effort`, `stream: true`, `stream_options: {"include_usage": true}` | A stream with text, tool calls, a `finish_reason`, and token usage |
| `POST /v1/embeddings` (`search`) | `model`, `input` (up to 32 texts), `encoding_format: "float"` | `data[]` with `index` and `embedding`, each `EMBEDDING_DIMENSIONS` long |

- `model` is a `model_name` from `config.yaml`: `MODEL_NAME` or `EMBEDDING_MODEL` in the main `.env`.
- Claude also needs LiteLLM's `thinking_blocks` field, streamed out and accepted back in assistant messages.
- A chat call is tried again after a connection error, 408, 409, 429, a 5xx or a broken stream. Another error status rejects it.

### Web search

| Endpoint | Request | Response |
|---|---|---|
| `POST /search` | `{"query": str}`, 1 to 500 characters | `{"results": [{"title", "url", "snippet"}]}` |
| `POST /fetch` | `{"url": str}` | `{"title", "url", "text"}`. 404 if there is no such page |

The tool server waits 10 seconds and does not retry. Any error status becomes `WEB_UNAVAILABLE` for the model. It keeps the first 10 results and 8,000 characters of a page, and fetches only addresses that a search in the same run returned.

The stand-in returns the pages that contain a word of the query with four or more characters. A failure it was told to make is a 502.

### Sandbox

| Endpoint | Request | Response |
|---|---|---|
| `POST /sandboxes` | none | 201 `{"id", "lifetime_s": 600}`. 503 when 50 are open |
| `PUT /sandboxes/{id}/files/{name}` | The raw bytes, streamed | 204. 413 over 60 MiB |
| `GET /sandboxes/{id}/files/{name}` | | The file. 404 for a missing file or a symlink |
| `POST /sandboxes/{id}/execute` | `{"code": str, "timeout_s": number}`. At most 50,000 characters. Timeout over 0, up to 300, default 60 | `{"exit_code", "timed_out", "stdout", "stderr"}` |
| `DELETE /sandboxes/{id}` | | 204, also for an unknown ID |

An unknown or expired ID is a 404 for files and `execute`. A file name with a path in it is refused.

`run_python` opens a new sandbox for each call: create, upload, execute with a 60-second timeout, delete. It does not use the download. A replacement must:

- run the code as Python with pandas and openpyxl, in the folder that holds the uploaded files;
- return a non-zero `exit_code` with the reason in `stderr` when the code fails;
- keep no state that the next sandbox can see.

`stdout` is cut to its first 20,000 bytes, and `stderr` to its last.

## Sandbox isolation and limits

What the stand-in does:

| Limit | Value | Covers |
|---|---|---|
| Network | No internet | The container |
| Filesystem | Read-only root, `/tmp` is 1 GiB of memory | All sandboxes together |
| Privileges | Not root, all capabilities dropped, `no-new-privileges` | The container |
| Memory | 2 GiB | The container |
| Memory | 1 GiB of address space, on Linux only | Each process |
| CPUs and processes | 2 CPUs, 200 processes | The container |
| File size | 60 MiB | Each file |
| Time | 60 seconds by default, 300 at most | Each `execute` |
| Lifetime | 10 minutes | Each sandbox |

The code gets only `PATH`, `HOME` and `OPENBLAS_NUM_THREADS` as environment, and the container is given no secrets.

What it does **not** do. The code runs as the same user as the sandbox service, in the same container, so it can:

- read, change or delete the files of other open sandboxes, also those of another tenant;
- stop or disturb the service, or use up the shared memory, disk and processes;
- call the sandbox API itself, and open connections to the tool server, which shares the `sandbox` network;
- leave a process running after `execute` ends, if it starts a new session.

So do not use it with real customers' data. The real service gives each sandbox its own container. See [Not in this version](../README.md#not-in-this-version).

## Configuration

| Variable | Read by | What it does | Default |
|---|---|---|---|
| `LITELLM_MASTER_KEY` | `litellm` | The key callers must send. Must start with `sk-` | none |
| `ANTHROPIC_API_KEY`, `DEEPSEEK_API_KEY`, `COHERE_API_KEY`, `OPENAI_API_KEY` | `litellm` | Provider keys, in `llm_gateway/.env`. Only the models you use need one | empty |
| `GEMINI_API_KEY` | `litellm` | For the commented-out Gemini model in `config.yaml` | empty |
| `DATABASE_URL`, `DISABLE_ADMIN_UI` | `litellm` | Set in the compose files. The admin UI is on only with `compose.dev.yaml` | UI off |
| `WEB_FAILURE_RATE` | `web-search` | Share of calls that fail, from 0 to 1 | 0 |
| `WEB_DELAY_S` | `web-search` | Seconds each search or fetch waits. Compose does not pass it on from `.env` | 1.0 |

The sandbox reads no settings. Its limits are constants in `sandbox/main.py` and settings of the `sandbox` service in `../compose.yaml`.

Choosing and adding models is in [Models](../README.md#models).

## Data

Nothing is kept. Sandboxes live in `/tmp` and in the service's memory, so a restart loses them. An expired sandbox is removed when it is next used, or when another is created. With `compose.dev.yaml`, LiteLLM's admin UI has its own database, `litellm-db`.

## Run and test

```bash
make setup    # creates llm_gateway/.env, then add your provider keys
make given    # LiteLLM, web search, sandbox and PostgreSQL, ports open
```

After changing `config.yaml` or `llm_gateway/.env`:

```bash
docker compose up -d --force-recreate litellm
```

`../tests/test_given_services.py` checks the two stand-ins, and that LiteLLM offers the default chat model. The other tests use `../tests/fake_models.py` instead of LiteLLM.

```bash
make test args="tests/test_given_services.py"
```
