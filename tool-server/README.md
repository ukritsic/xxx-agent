# tool-server

The MCP server with the agent's tools: document search, spreadsheet calculation and filtering, web search and saved reports. It does not call a model or decide which calls need a person's approval. [agent-runtime](../agent-runtime/README.md) does that.

## How it fits in

| Who calls it | With what |
|---|---|
| agent-runtime worker | MCP at `http://tools:9000/mcp`, listed as `files` in `MCP_SERVERS` |
| agent-runtime API | `GET http://tools:9000/reports` (`REPORTS_URL`) |

| It calls | For | Network |
|---|---|---|
| [search-service](../search-service/README.md), `search:8100` | `search_document` | `services` |
| Sandbox, `sandbox:8400` ([given-services](../given-services/README.md)) | `run_python` | `sandbox` |
| Web search, `web-search:8300` ([given-services](../given-services/README.md)) | `web_search`, `web_fetch` | `web` |
| [file-store](../file-store/README.md), `file-store:3900`, with a read-only key | `run_python`, `show_rows` | `file-data` |
| `runtime-db`, database `tools` | Reports and web addresses | `runtime-data` |

The Compose service is `tools`. It listens on port 9000, which is open on your machine only with `make dev`. All its networks are internal, so it has no direct route to the internet.

## Layout

| Path | What it holds |
|---|---|
| `tool_server/main.py` | Builds the MCP server and registers the modules in `TOOLS` |
| `tool_server/access.py` | Verifies the caller, and checks the tool and file permissions |
| `tool_server/results.py` | `success`, `failure`, `cite`, and the `Refused` error |
| `tool_server/config.py` | Settings read from the environment |
| `tool_server/deps.py` | Opens and closes the database pool and the clients |
| `tool_server/tools/` | `documents.py`, `python.py`, `tables.py`, `web.py`, `reports.py` |
| `tool_server/clients/` | `files.py` (temporary local copies), `sandbox.py`, `web.py` |
| `database/create.sql` | Creates the `tools` login and database |
| `migrations/` | The tables in that database |
| `Dockerfile` | Built from the repository root, because the lock file and `shared/` are there |

## Interface

### MCP tools

The server is stateless streamable HTTP with JSON responses, so any replica can serve any call.

| Tool and arguments | What it does | Calls | Approval |
|---|---|---|---|
| `search_document(query, file_ids)` | Finds passages in text documents. Up to 20 files | search-service | No |
| `run_python(file_ids, code)` | Runs pandas code on spreadsheets and returns what it printed. Up to 10 files, one new sandbox per call | file-store, sandbox | No |
| `show_rows(file_id, filters, sheet="")` | Filters a spreadsheet for the source panel. Returns counts to the model, not rows | file-store | No |
| `web_search(query)` | Returns up to 10 results and records their addresses for this run | web search, database | No |
| `web_fetch(url)` | Returns up to 8,000 characters of one page. Only an address that `web_search` returned in this run | database, web search | No |
| `save_report(title, body)` | Saves a report for the user | database | Yes |

Approval and the time limit of each call are not defined here. They are in the `tools` table of the agent's database, set by [`agent-runtime/migrations/007_tools_and_admin.sql`](../agent-runtime/migrations/007_tools_and_admin.sql). The `read_only_hint` on each tool here does not set them: the runtime does not trust a server's description of its own tool.

A result is JSON text for the model, with `citations` in the structured content. An expected failure is an MCP error result with a message the model can act on, and an `error_code`:

| Code | When |
|---|---|
| `NOT_ALLOWED` | The caller cannot be verified or may not use the tool, or `web_fetch` got an address that was not searched |
| `FILE_NOT_FOUND`, `WRONG_TOOL` | The file is not in the token or was deleted, or does not work with this tool |
| `FILES_UNAVAILABLE` | The file store cannot be read |
| `SANDBOX_UNAVAILABLE`, `TIMEOUT`, `PYTHON_FAILED`, `NO_OUTPUT` | From `run_python`. The code has 60 seconds |
| `UNKNOWN_SHEET`, `UNKNOWN_COLUMN`, `NO_ROWS` | From `show_rows` |
| `WEB_UNAVAILABLE` | The web search API failed. There is no retry, because each call is billed |

### HTTP

| Endpoint | What it does |
|---|---|
| `POST /mcp` | MCP |
| `GET /reports` | The caller's own reports, newest first, up to 100: `id`, `title`, `body`, `created_at`. It is not a tool |

## Identity and permissions

Every request carries `Authorization: Bearer <token>`. agent-runtime signs it with `shared/shared/identity.py`, using HS256 and `INTERNAL_TOKEN_SECRET`. The token has the audience `files` and lasts 120 seconds. It holds the tenant, user, run, tool call, the files of the chat and the allowed tools. The model never sees it.

| Check | Where | If it fails |
|---|---|---|
| Signature, expiry and audience | `Access.verify_token`, before any MCP request | HTTP 401 |
| `files:<tool>` is in the token's tools | `Access.caller`, first thing in each tool | `NOT_ALLOWED` |
| The file is in the token, and lists this tool in its `capabilities` | `allowed_file` | `FILE_NOT_FOUND`, `WRONG_TOOL` |

`GET /reports` verifies the token and filters by its tenant and user. It needs no tool permission.

`SERVER_NAME` in `access.py` is `files`. It is the token audience and the prefix of each permission, so it must match the key in `MCP_SERVERS`. See [Who may do what](../README.md#who-may-do-what).

## Configuration

| Variable | What it is | Default |
|---|---|---|
| `DATABASE_URL` | The `tools` database | None |
| `INTERNAL_TOKEN_SECRET` | Verifies the signed identity. The same in every service, at least 32 characters | None |
| `SEARCH_URL` | search-service | None |
| `SANDBOX_URL` | Sandbox | None |
| `WEB_SEARCH_URL` | Web search API | None |
| `FILES_ENDPOINT` | S3 API of the file store | None |
| `FILES_REGION` | Region of the file store | `auto` (Compose sets `garage`) |
| `FILES_BUCKET` | Bucket with the uploaded files | None |
| `FILES_KEY_ID`, `FILES_KEY_SECRET` | A key that only reads | None |

In Compose, the two key variables are filled from `FILES_READER_KEY_ID` and `FILES_READER_KEY_SECRET` in `.env`, and the password in `DATABASE_URL` from `TOOLS_DB_PASSWORD`.

## Data

The tool server has its own database and login, both named `tools`, inside the `runtime-db` PostgreSQL server.

| Table | What it holds |
|---|---|
| `reports` | Reports written by `save_report`. One per `(run_id, tool_call_id)`, so a repeated call does not write a second one |
| `web_urls` | Addresses that `web_search` returned in each run |
| `schema_migrations` | Which migrations have run |

It is set up in two steps:

1. `database/create.sql` creates the login and the database, and stops other logins from connecting by default. Compose mounts it into `runtime-db`, where PostgreSQL runs it only on an empty volume.
2. `migrations/*.sql` create the tables. The server applies new ones in name order when it starts. They only go forward, so add a new file and do not edit an applied one.

## Run and test

```bash
make dev
```

```bash
make logs s=tools
```

```bash
make test args="tests/test_tool_server.py"
```

The tests are described under [Test](../README.md#test).

## Add a tool

Write it in a module in `tool_server/tools/` with a `register(server, access, deps)` function, and add the module to `TOOLS` in `main.py`. The runtime does not offer it until it is in the `tools` table. Follow [Add a tool](../README.md#add-a-tool) for all the steps.

In the tool itself:

- Call `access.caller("<name>")` first, and `allowed_file` for each file ID the model gives.
- Get connections with `deps()` inside the call. They are not open when tools are registered.
- Return `success(...)`, or `failure(Refused(code, message))` for a failure the model can correct.
- A tool that works on files must also be in those files' `capabilities`, which `agent-runtime/agent_runtime/ingestion/pipeline.py` sets when a file is read.
- Tool names must be unique across all MCP servers.

## Good to know

- Listing tools needs only a valid token. Permissions are checked when a tool is called.
- Web pages are untrusted. Both web tools add a warning to the result, and `web_fetch` refuses any address the search did not return, so a page cannot make the model send data out.
- The runtime cuts a result's text at 12,000 characters.
- In the sandbox, a file is named by the first 8 characters of its ID and its extension, not by the user's file name.
- DNS rebinding protection is off on purpose. Every MCP request needs a signed token.
- This service does not import code from other services, only from `shared/`. A test checks it.
