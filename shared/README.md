# shared

What the Python services agree on: signed identity, search client, file storage, database setup and reading tables. It is a library, not a service: it has no container, port or database of its own.

## How it fits in

| Service | Imports |
|---|---|
| [`agent-runtime`](../agent-runtime/README.md) (API and worker) | all five modules |
| [`tool-server`](../tool-server/README.md) | all five modules |
| [`search-service`](../search-service/README.md) | `identity`, `search` |
| [`given-services`](../given-services/README.md) | none |

`file-store/copy_from_volume.py` also imports `storage`.

Services never import each other's code (see the [root README](../README.md)). Code that two services must agree on goes here, such as the request shapes of the search service, or the row filter that the tool server checks and the runtime applies again. Code that only one service uses belongs in that service.

### How it is installed

The package is named `file-agent-shared` and is imported as `shared`. It is a member of the uv workspace in the root `pyproject.toml`, with one `uv.lock` for all services. `agent-runtime`, `tool-server` and `search-service` list it as a dependency with `{ workspace = true }`.

Their Dockerfiles build from the repository root, copy `shared/` and run `uv sync --locked --package <service>`. `given-services/Dockerfile` copies the folder too, because it is a workspace member, but `given-services` does not depend on it.

## Layout

| File | What it has |
|---|---|
| `shared/identity.py` | Who a service is acting for: the token, signing and checking |
| `shared/search.py` | Client for the search service, and the shapes both sides exchange |
| `shared/storage.py` | Uploaded files in an S3-compatible bucket |
| `shared/db.py` | Applies migrations and opens a PostgreSQL pool |
| `shared/tables.py` | Reads spreadsheets as rows, and filters them |
| `pyproject.toml` | Package name and dependencies |

## Interface

In the tables, "runtime" is `agent-runtime`, "tools" is `tool-server` and "search" is `search-service`.

### `identity`

| Name | What it is | Imported by |
|---|---|---|
| `Identity` | `tenant_id`, `user_id`, `files`, `tools`, `run_id`, `tool_call_id` | runtime, tools, search |
| `AllowedFile` | A file in the chat: `id`, `name`, `capabilities`, `sheets` | runtime, tools |
| `Sheet` | `sheet` name (none for CSV) and `header_row` | tools |
| `sign(identity, audience, secret)` | Makes a token | runtime, `shared.search` |
| `verify(token, audience, secret)` | Returns the `Identity`, or `None` for any invalid token | tools, search |
| `bearer(header)` | The token from an `Authorization` header, or `""` | tools |

The token:

- is a JWT signed with HS256, using `INTERNAL_TOKEN_SECRET`, the same in every service
- carries `aud` (the receiving service), `exp`, and `who` (the whole `Identity`). `tools` are written as `server:tool`
- lasts 120 seconds (`LIFETIME_S`)
- is signed, not encrypted, so whoever holds it can read it

| Signed by | For | Audience | Verified by |
|---|---|---|---|
| runtime, `agent/gateway.py` | MCP calls | The server's name in `MCP_SERVERS` (`files`) | tool server, `access.py` |
| runtime, `api/reports.py` | `GET /reports` | `files` | tool server, `tools/reports.py` |
| runtime and tool server, through `SearchClient` | Calls to search | `search` | search service, `main.py` |

The model never sees or supplies an identity. Why there are two kinds of permission is in [Who may do what](../README.md#who-may-do-what).

### `search`

| Name | What it is | Imported by |
|---|---|---|
| `SearchClient(base_url, secret)` | `replace_file`, `delete_file`, `search`, `close`. Signs a new token for each request | runtime, tools |
| `Chunk` | `location` and `content` of a piece of a file | runtime, search |
| `Passage` | A search hit: `file_id`, `location`, `content`, `keyword_match` | search |
| `ChunkList`, `SearchRequest`, `SearchResponse` | Request and reply bodies | search |
| `AUDIENCE` | `"search"` | search |

`SearchRequest` takes a query of 1 to 1000 characters, 1 to 20 `file_ids`, and a `limit` of 1 to 30 (default 6). HTTP errors are raised to the caller. The timeout is 600 seconds, because indexing embeds a whole file in one request.

### `storage`

| Name | What it is | Imported by |
|---|---|---|
| `FileStoreSettings` | Where the files are. The settings of runtime and tools extend it | runtime, tools |
| `FileStore(settings)` | `save`, `open_local` (a temporary copy on disk), `delete` | runtime, tools |
| `FileStoreError` | The store cannot be reached or refused. The reason is in the log | runtime, tools |
| `sandbox_name(file_id, name)` | The file's name inside the sandbox: 8 characters of the ID and the extension | runtime, tools |

Files are stored as `<file_id>/original`, never under the user's file name. `open_local` raises `FileNotFoundError` for a deleted file. `delete` is safe to repeat.

### `db`

| Name | What it is | Imported by |
|---|---|---|
| `open_database(url, migrations)` | Runs `migrate`, then returns an `asyncpg` pool of 1 to 10 connections that reads and writes `jsonb` as Python values | runtime, tools |
| `migrate(url, migrations)` | Applies the new `*.sql` files of a folder | used only by `open_database` |

### `tables`

| Name | What it is | Imported by |
|---|---|---|
| `RowFilter` | One condition: `column`, `op`, `values` | runtime, tools |
| `find_rows(path, is_csv, sheet, header_row, filters, limit)` | Checks every row and returns a `Found`: header, first matching rows, counts, some values of each filtered column | runtime, tools |
| `UnknownColumn` | A filter names a column the table does not have | runtime, tools |
| `open_rows`, `same_width`, `shown`, `dialect`, `pandas_names`, `is_summary`, `blank`, `number`, `SHOWN_COLUMNS` | Helpers for reading a sheet or CSV | runtime (`ingestion/spreadsheet.py`) |
| `decode`, `NotText` | Bytes to text (UTF-8, UTF-16 or cp874), and the error for a file that is not text | runtime (`ingestion/text.py`) |

## Configuration

Only `FileStoreSettings` reads the environment here. The other modules get their values as arguments.

| Variable | What it is | Default |
|---|---|---|
| `FILES_ENDPOINT` | Address of the S3 API | none |
| `FILES_REGION` | Region | `auto` |
| `FILES_BUCKET` | Bucket name | none |
| `FILES_KEY_ID`, `FILES_KEY_SECRET` | Access key. The tool server's can only read | none |

`compose.yaml` sets them for `api`, `worker` and `tools`. To use another store, see [Where files are stored](../README.md#where-files-are-stored).

`INTERNAL_TOKEN_SECRET` is read by each service's own settings and passed to `sign`, `verify` or `SearchClient`. `.env.example` asks for at least 32 characters.

## Data

This folder stores nothing itself and has no migrations. Each service with a database passes its own folder (`agent-runtime/migrations/`, `tool-server/migrations/`) to `open_database` when it starts.

- Files run in name order. Applied names are kept in `schema_migrations`, so editing an applied file does nothing. Add a new one.
- Forward only. There is no way back.
- All pending files run in one transaction. If one fails, none is applied.
- An advisory lock lets several replicas start at the same time.

## Run and test

```bash
make test
```

```bash
make test args="tests/test_storage.py"
```

```bash
make lint
```

Tests that use this code include `tests/test_storage.py`, `tests/test_tool_server.py` (tokens), `tests/test_search_service.py` and `tests/test_ingestion.py` (row filters). See [Test](../README.md#test).

After a change here, rebuild the images. The code is copied into them, not mounted, so `make restart` is not enough.

```bash
make up
```

This rebuilds what changed: `agent-runtime` (used by `api` and `worker`), `tool-server` and `search-service`. The `web-search` and `sandbox` images also copy the folder, so they are built again too. `make dev` does the same with every port open.

If you change the dependencies in `pyproject.toml`, update the root `uv.lock` as well. The image builds use `--locked` and fail if it is out of date.

## Good to know

- A change to `Identity` or to the search shapes changes what services send each other. Rebuild all of them together.
- All services share one signing secret, so any of them can sign for any audience. The audience only stops a token made for one service from working on another. See [Not in this version](../README.md#not-in-this-version).
- File store calls in `FileStore` run in a thread, so they do not block the event loop.
- `find_rows` leaves out empty rows and "Total" rows (also in Thai), so sums do not count them twice.
