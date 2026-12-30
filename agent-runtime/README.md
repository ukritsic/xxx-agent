# agent-runtime

The public API of XXX-Agent, and the worker that answers questions and reads uploaded files. It is one codebase and one image, run as two processes. It does not run tools, search vectors or hold provider keys itself: that is the job of the [tool server](../tool-server/README.md), the [search service](../search-service/README.md) and [LiteLLM](../given-services/README.md).

## How it fits in

| Process | Compose service | Command | Port | Networks |
|---|---|---|---|---|
| API | `api` | `uvicorn --factory agent_runtime.main:create_app` (the image's default) | 8000, open on this machine | `edge`, `services`, `runtime-data`, `file-data` |
| Worker | `worker` | `python -m agent_runtime.worker` | none | `services`, `runtime-data`, `file-data` |

The [web app](../client-app/README.md) calls the API through its own `/api/` proxy. Other clients can call port 8000 directly, see [Call the API without the web app](../README.md#call-the-api-without-the-web-app).

| Calls | From | For |
|---|---|---|
| `runtime-db` (PostgreSQL) | both | All state, the job queue and the run events |
| [File store](../file-store/README.md) | both | Uploaded files |
| [Identity](../identity/README.md) | API | The keys that check access tokens |
| Tool server `/reports` | API | The user's saved reports |
| Tool server `/mcp` | worker | Tool definitions and tool calls |
| Search service | worker | Indexing and erasing a document's chunks |
| LiteLLM | worker | The chat model |

The API and the worker never call each other. They meet only in the database.

### From a question to a streamed answer

1. `POST /ask` saves the question, a `queued` run, its first event and a `run` job in one transaction (`runs/lifecycle.py`).
2. The response is a server-sent event stream. The API reads new rows of `run_events` every 0.1 s and sends them on.
3. A worker claims the job. At the start of the run it asks the tool servers for the tool definitions, then saves the system prompt, the tools and the messages in `runs.context`.
4. The loop (`agent/loop.py`) does one thing per pass: stop, run one tool call, pause for approval, or call the model. Each result is saved in `steps` before the next pass, so a run that was interrupted continues from there.
5. `lifecycle.finish` saves the answer, the run status and the `done` event together. The stream ends.

The run belongs to the worker, so closing the connection does not stop it. `GET /runs/{run_id}/events` with `Last-Event-ID` replays what was missed and then follows the run.

| Event | Data |
|---|---|
| `run_started` | `run_id`, `conversation_id` |
| `token` | `step`, `text` |
| `step_reset` | `step`: drop the text already shown for this step, the model is being called again |
| `tool_started` | `tool`, `input` |
| `tool_finished` | `tool`, `ok`, `error_code`, `sources`, `duration_ms` |
| `approval_required` | `approval_id`, `tool`, `input`, `expires_at` |
| `done` | `status`, `stop_reason`, `answer`, `citations`, `usage` |

A run is `queued`, `running`, `waiting_for_user`, or ended: `completed`, `stopped_by_limit`, `failed`, `cancelled` or `expired`.

### Tool approval

`needs_approval` in the `tools` table decides which calls wait for the user. A tool server's own description is never trusted for this.

1. Arguments are checked against the tool's schema first, so nobody is asked to approve a broken call.
2. Calls that need no approval run first. When only calls that need one are left, the worker saves them in `approvals`, sends `approval_required`, sets the run to `waiting_for_user` and finishes its job. No worker is held while the user thinks, and the event stream ends.
3. The user answers with `POST /runs/{run_id}/approvals/{approval_id}`. Approving checks the user's tool permission again.
4. After the last answer the run is queued again. The client follows it with `GET /runs/{run_id}/events`.

A rejected call is never run: the model is told the user said no. If nobody answers in `APPROVAL_TTL_S`, the worker ends the run as `expired`.

### Uploaded files

1. `POST /files` checks the extension, the first bytes (PDF and XLSX) and the size, stores the file, and queues an `ingest` job.
2. The worker reads it (`ingestion/pipeline.py`) and moves it from `queued` to `processing` to `ready` or `failed`.

| File | What the worker does | Tools it enables |
|---|---|---|
| PDF, TXT, MD | Splits it into chunks of about 900 characters and sends them to the search service | `search_document` |
| XLSX, CSV | Saves only the layout: sheets, columns, header row, total rows | `run_python`, `show_rows` |

A file that cannot be used, such as a scanned PDF, becomes `failed` with a message for the user and is not retried. `GET /files/{file_id}/source` runs in the API and reads the cited page, lines or rows from the original again (`ingestion/source.py`). Deleting a file hides it at once, and a `purge` job then erases its chunks and stored file. See also [How each file is used](../README.md#how-each-file-is-used).

### Worker shutdown and retries

The worker runs `WORKER_CONCURRENCY` consumers, plus one task that expires approvals every 5 s. A consumer holds a job through a lease of `LEASE_S` seconds, renewed every third of that.

| What happens | Result |
|---|---|
| `SIGTERM` or `SIGINT` | Running work is cancelled and each job is put back at once. It does not count as an attempt |
| The process is killed | The lease runs out and another worker, or the restarted one, takes the job over |
| A job raises an error | It is queued again after 2, 4, 8 seconds and so on |
| More than `JOB_MAX_ATTEMPTS` attempts | The job is marked `failed`, and so is its run or uploaded file. A `purge` job just stops |
| A stalled worker comes back | Every write goes through `Lease.tx`, which raises `LeaseLost` |

### Use cases

A use case (an "agent" in the web app) is a row in `use_cases`, with its tools in `use_case_tools` and its files in `use_case_files`. The built-in `demo-agent` has no tenant and comes from the migrations. Admins add and change others with `/use-cases`.

- A new chat takes `use_case_id` and keeps it. If the tenant has its own version of a built-in one, that is used.
- The system prompt is the use case's instructions followed by `agent/rules.md`.
- A run gets the tools that both the use case and the user have, less any left out of `tools` in `POST /ask`.
- A chat can read the files added to it and the files of its use case.

See [Add an agent](../README.md#add-an-agent-use-case) and [Add a tool](../README.md#add-a-tool).

## Layout

Paths are under `agent_runtime/`, except `migrations/`.

| Module | Process | What it does |
|---|---|---|
| `main.py` | API | Builds the FastAPI app |
| `worker.py` | worker | Claims jobs, renews leases, expires approvals, shuts down |
| `config.py` | both | `Settings`, read from the environment |
| `services.py` | both | Opens the database (with migrations) and builds the shared clients |
| `jobs.py` | both | The job queue: the API enqueues, the worker claims |
| `auth.py` | API | Checks the token, then reads tenant, role and tools from the database |
| `reindex.py` | command | Queues every ready document for indexing again |
| `runs/lifecycle.py` | both | Every change of a run's state |
| `runs/events.py` | both | Saves run events, and replays them as a stream |
| `api/deps.py` | API | The signed-in user and the admin check |
| `api/ask.py`, `api/sse.py` | API | `POST /ask` and the streaming response |
| `api/runs.py` | API | Events, trace, approvals, cancel |
| `api/conversations.py` | API | Chats and their messages |
| `api/files.py` | API | Upload, list, source, delete |
| `api/use_cases.py` | API | Use cases |
| `api/account.py`, `api/reports.py` | API | `/me` and `/reports` |
| `api/errors.py` | API | Turns lifecycle and file store errors into HTTP answers |
| `agent/loop.py` | worker | The agent loop and its limits |
| `agent/context.py` | worker | Builds the model input from history, files and the question |
| `agent/gateway.py` | worker | The only way to a tool: allowlist, argument check, timeout, result size, signed identity |
| `agent/tools.py` | worker | Reads the policy of each tool from the `tools` table |
| `agent/token_buffer.py` | worker | Saves streamed text in small batches, and notices a cancel |
| `agent/rules.md` | worker | Rules added to every use case |
| `models/base.py` | both | The model interface and message blocks |
| `models/litellm.py` | worker | Calls LiteLLM in the OpenAI chat format |
| `ingestion/pipeline.py` | worker | Ingests and purges a file |
| `ingestion/text.py`, `ingestion/spreadsheet.py` | both | The worker reads uploads with them, the API reads cited places |
| `ingestion/source.py` | API | The cited place, for the source panel |
| `ingestion/errors.py` | both | `IngestError` |
| `migrations/` | both | The database schema and seed rows |

## Interface

All endpoints are on the API. Every one except `/healthz` (and FastAPI's `/docs`) needs `Authorization: Bearer <OpenID access token>` of a user in the `members` table. Request and response shapes are at http://localhost:8000/docs.

| Endpoint | What it does |
|---|---|
| `GET /healthz` | Checks the database |
| `GET /me` | The caller's tenant, role and tools |
| `POST /ask` | Asks a question and streams the run |
| `GET /runs/{run_id}` | Status, every model and tool step with cost and time, and approvals |
| `GET /runs/{run_id}/events` | Replays events after `Last-Event-ID`, then follows the run |
| `POST /runs/{run_id}/approvals/{approval_id}` | Approves or rejects a call: `{"approved": true}` |
| `POST /runs/{run_id}/cancel` | Stops a run |
| `GET /conversations` | The caller's latest 100 chats |
| `GET /conversations/{conversation_id}/messages` | The messages of a chat, with citations |
| `PATCH /conversations/{conversation_id}` | Renames a chat |
| `DELETE /conversations/{conversation_id}` | Erases a chat and its runs. Files and reports stay |
| `POST /files` | Uploads a file (multipart field `file`) |
| `GET /files` | Every file of the tenant |
| `GET /files/{file_id}` | One file and its status |
| `GET /files/{file_id}/source` | A cited place, from `location` and `filters` |
| `DELETE /files/{file_id}` | Deletes a file. Its uploader or an admin only |
| `GET /reports` | The caller's saved reports, fetched from the tool server |
| `GET /use-cases` | The use cases of the tenant |
| `POST /use-cases` | Adds one. Admin only |
| `PUT /use-cases/{use_case_id}` | Replaces one. Admin only |

## Configuration

Both processes get the same environment (`x-runtime` in `compose.yaml`) and read the same `Settings`. "none" means the process does not start without it.

| Variable | What it is | Default | Set in compose |
|---|---|---|---|
| `DATABASE_URL` | The `runtime` database | none | yes |
| `INTERNAL_TOKEN_SECRET` | Signs the identity sent to other services, at least 32 characters | none | yes |
| `OIDC_ISSUER` | Expected token issuer, the address browsers use | none | yes |
| `OIDC_JWKS_URL` | Where the signing keys are read | none | yes |
| `OIDC_AUDIENCE` | Expected token audience | `agent-runtime` | no |
| `SEARCH_URL` | Search service | none | yes |
| `REPORTS_URL` | The tool server's reports endpoint | none | yes |
| `MCP_SERVERS` | JSON of tool server name to MCP URL | none | yes |
| `LITELLM_URL` | LiteLLM, without `/v1` | none | yes |
| `LITELLM_KEY` | Key for LiteLLM | none | yes |
| `FILES_ENDPOINT`, `FILES_BUCKET` | The file store and bucket | none | yes |
| `FILES_REGION` | Region of the store | `auto` | yes |
| `FILES_KEY_ID`, `FILES_KEY_SECRET` | A key that can read and write | none | yes |
| `MODEL_NAME` | A model name in LiteLLM | `deepseek-flash` | yes |
| `MODEL_EFFORT` | `low`, `medium`, `high`, `xhigh` or `max` | `medium` | no |
| `MODEL_MAX_TOKENS` | Output limit of one model call | `16000` | no |
| `INPUT_PRICE`, `OUTPUT_PRICE` | USD per million tokens, for the cost limit | `0.30`, `1.20` | no |
| `MAX_UPLOAD_MB` | Upload limit | `50` | no |
| `MAX_PAGES` | PDF page limit | `200` | no |
| `RUN_STEP_LIMIT` | Model and tool steps in one run | `30` | no |
| `RUN_TIME_LIMIT_S` | Working time of one run, not counting waiting for approval | `900` | no |
| `RUN_COST_LIMIT_USD` | Cost limit of one run | `0.50` | no |
| `APPROVAL_TTL_S` | How long an approval waits | `86400` | no |
| `WORKER_CONCURRENCY` | Jobs one worker runs at a time | `4` | no |
| `LEASE_S` | Job lease, in seconds | `15` | no |
| `JOB_MAX_ATTEMPTS` | Attempts before a job fails | `5` | no |

A variable marked "no" must be added to `compose.yaml` to take effect in the containers. Putting it in `.env` alone is not enough.

## Data

Everything is in the `runtime` database of `runtime-db`.

| Tables | Holds |
|---|---|
| `files` | Name, kind, status, capabilities and layout of each upload. The file itself is in the file store |
| `conversations`, `conversation_files`, `messages` | Chats |
| `runs`, `steps`, `run_events`, `approvals` | Runs, their checkpoints and trace, their stream and approvals |
| `jobs` | The queue: `run`, `ingest` and `purge` |
| `members`, `role_tools`, `tools` | Who may do what, see [Who may do what](../README.md#who-may-do-what) |
| `use_cases`, `use_case_tools`, `use_case_files` | Use cases |

Both processes apply `migrations/*.sql` when they start, in name order (`shared/shared/db.py`). Migrations only go forward, applied names are kept in `schema_migrations`, and a lock lets several processes start at once. To change the schema, add a new numbered file.

## Run and test

Run from the repository root.

| Command | What it does |
|---|---|
| `make backend` | Everything except the web app |
| `make up` | Everything. Builds what changed |
| `make logs s=api`, `make logs s=worker` | Follows one process |
| `make db` | `psql` on the runtime database |
| `make token` | Prints an access token for the API |
| `make reindex` | Indexes every document again, after changing the embedding model |
| `make test` | All tests, see [Test](../README.md#test) |

The tests for this folder are mainly `tests/test_agent.py`, `test_authorization.py`, `test_use_cases.py`, `test_ingestion.py`, `test_models.py` and `test_migrations.py`. For example: `make test args="tests/test_agent.py"`.

## Good to know

- Locks are taken on the run first, then the job. The API and the worker keep that order.
- Append a run event only while holding the run's row lock. It keeps `seq` without gaps.
- A chat has one active run at a time. A second question gets 409.
- A run keeps the instructions, tools and messages it started with. Files are checked again before every tool call, so a deleted file stops being readable at once.
- File names, sheet names and columns come from users. They go into the user message as data, never into the system prompt.
- The model sees at most 20 earlier messages, and at most 40,000 characters of them. A tool result is cut at 12,000 characters.
- A citation is kept only if a tool returned it and the answer names it. Rows chosen with `show_rows` are always kept.
- If LiteLLM is unavailable, the model call is retried after 1, 2, 4 and 8 seconds, then the run fails.
- Messages and paused runs are stored in the runtime's own block format. Only `models/litellm.py` translates it.
- The web app's proxy closes a silent response after 60 s. The stream sends a keep-alive line after 15 s without events.
