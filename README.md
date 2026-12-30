# XXX-Agent

Customers sign in, upload documents and spreadsheets, and ask questions about them. Answers stream back with visible tool steps and name their source. The cited page, lines or sheet opens next to the answer, with the closest sentences highlighted.

```
             sign in
client-app ───────────> identity (OpenID, Keycloak)
    │ access token
    ▼
agent-runtime api ──> runtime-db <── agent-runtime worker
                                       │       │      │
            ┌──────── MCP ─────────────┘       │      └── chat ─────┐
            ▼                                  │ index a file      ▼
       tool-server ────── search ─────> search-service ───────> LiteLLM *
        │   │   │                              │     embeddings
        │   │   └──> web search *              ▼
        │   └──────> sandbox *              Qdrant
        ▼
  runtime-db (tools)               * given service, with a local stand-in
```

| Folder | What it is |
|---|---|
| `agent-runtime/` | The API, and the worker that runs the agent loop and reads uploaded files |
| `tool-server/` | MCP server with the agent's tools |
| `search-service/` | The only service that can reach Qdrant. `POST /search` runs hybrid search |
| `given-services/` | Services the company already has: LiteLLM as the LLM gateway, and local stand-ins for web search and the sandbox |
| `client-app/` | Web app for customers |
| `file-store/` | The store for uploaded files in development: Garage, with one key that writes and one that only reads |
| `identity/` | OpenID provider setup: the demo users, and the login page in the web app's look |
| `shared/` | What the Python services agree on: signed identity, search client, file storage, database setup |

Each service has its own Dockerfile. Each one that stores data has its own store and sets it up when it starts. The agent and the tool server share one PostgreSQL server, `runtime-db`, but the tool server has its own database and login there, and cannot open the agent's. Setup: `migrations/` for PostgreSQL, `prepare()` in `search_service/index.py` for Qdrant, and `file-store/start.sh` for the uploaded files. Services never import each other's code.

## Run

You need Docker.

```bash
make setup
```

This creates `.env` and `given-services/llm_gateway/.env` from their examples.

In `.env`, change the passwords and secrets, and set the embedding model. Put your provider keys in `given-services/llm_gateway/.env` (see [Models](#models)). Then:

```bash
make up
```

Without `make`, use `docker compose up --build`.

The first start takes a few minutes, because the LiteLLM image is about 3.7 GB.

Open http://localhost:3000 and sign in with `DEMO_USER_PASSWORD` from `.env`:

| User | Tenant (data) | Role (tools) |
|---|---|---|
| `admin_t1` | t1 | `admin`: every tool, and manages use cases |
| `admin_t2` | t2 | `admin`: every tool, and manages use cases |

### Other ways to run

`make` lists every command. Each of these builds what changed and shows the open ports:

| Command | What runs | Ports open on this machine |
|---|---|---|
| `make up` | Everything, as customers get it | Web app 3000, API 8000, Keycloak 8180 |
| `make dev` | Everything | Those, and tool server 9000, search 8100, LiteLLM 4000, web search 8300, sandbox 8400, PostgreSQL 5432, Qdrant 6333, file store 3900 |
| `make backend` | Everything except the web app | API 8000, Keycloak 8180 |
| `make given` | Only the given services | LiteLLM 4000, web search 8300, sandbox 8400, PostgreSQL 5432 |
| `make stores` | Only PostgreSQL, Qdrant and the file store | PostgreSQL 5432, Qdrant 6333, file store 3900 |

`make down` stops everything and keeps files, chats and the search index. Users and settings added in Keycloak's admin console are lost, because Keycloak has no volume (see [Add a tenant or user](#add-a-tenant-or-user)). `make clean` also deletes the data, after asking.

The extra ports come from `compose.dev.yaml`. A small forwarder (`dev-<service>`) opens each one, so the services stay on their closed networks and the sandbox still has no internet.

### Add a tenant or user

1. **Sign-in:** create the user in Keycloak's admin console with an email, and switch "Email verified" on. To keep them after the container is recreated, add them to `users` in `identity/realm.json`, with an `id` that never changes, because files and chats belong to it.
2. **Access:** add their email, in lowercase, to the `members` table. A tenant exists as soon as one member has it.

```bash
docker compose exec runtime-db psql -U runtime -c "INSERT INTO members (email, tenant_id, role) VALUES ('new@t1.example', 't1', 'reader')"
```

There are three roles: `admin`, `analyst` (the tools in `role_tools`, at first all six) and `reader` (only document search).

Changes to `members` and `role_tools` work at the next request. Changes to `identity/realm.json` need a reload, which signs everyone out:

```bash
docker compose up -d --force-recreate identity
```

The built-in agent, `demo-agent`, answers questions about documents and calculates from spreadsheets, only from files uploaded by the user or their colleagues in the same tenant. Without a file, it says what it is for and asks for one.

The Tools menu under the question box chooses the tools for the next question. The web tools start switched off. The API takes the same choice as `tools` in `POST /ask`. It can only take away tools that the role has, never add one.

There are files to try in `samples/`. Ask "What are the total sales for Bangkok?", then "Please save that" to see an approval. With the web tools switched on, try "Search the web for laptop price". They return made-up pages.

The API is described at http://localhost:8000/docs. Keycloak's admin console is at http://localhost:8180 (user `admin`). With `make dev` or `make given`, LiteLLM's admin UI is at http://localhost:4000/ui (user `admin`, password `LITELLM_MASTER_KEY`). If a port is taken, change it in `.env`.

## Who may do what

OpenID is used for authentication only. The access token proves who somebody is, by `sub` and verified email. It gives no permissions. Those are in PostgreSQL (`runtime-db`):

| | Data | Tools |
|---|---|---|
| Table | `members`: email → `tenant_id` | `members`: email → `role`, then `role_tools`: role → tools, such as `files:run_python`. The role `admin` has every tool in `tools` |
| Decides | Which files can be reached. Chats and reports also need the user's ID | Which tools the agent may use for this user |
| Checked by | API, tool server and search service, in every query | API when approving, runtime before each call, and the tool server again |

Files are shared within a tenant: everyone in it can list, read and ask about them, but only an admin or the person who uploaded a file can delete it. Chats and reports stay private to each user.

Only an admin can change an email in Keycloak. Otherwise a user could switch to an address of another tenant.

The model never sees or supplies any of these. The runtime signs them into a two-minute token for each internal call. A run keeps the tool permissions the user had when they asked, but approving a tool checks their permissions again.

## Call the API without the web app

`dev-cli` is a client for local use only.

```bash
export TOKEN=$(make -s token user=admin_t1)
```

```bash
curl -s localhost:8000/files -H "Authorization: Bearer $TOKEN" -F file=@samples/sales.xlsx
```

```bash
curl -N localhost:8000/ask -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"question": "What are the total sales for Bangkok?", "file_ids": ["<file id>"]}'
```

The token lasts five minutes.

## How each file is used

| File | What happens at upload | How questions are answered |
|---|---|---|
| PDF, TXT, MD | Split into chunks with their page or line numbers. Each chunk goes to Qdrant with a vector for its meaning and one for its words | `search_document`: Qdrant ranks by both and merges the two rankings |
| XLSX, CSV | Only the layout is saved: sheets, column names, header row and total rows. No cell value is stored in a database | `run_python`: the file is copied into a new sandbox, where the model's pandas code reads the real cells. `show_rows`: the source panel shows only the rows that match the question |

The source panel reads the cited part again from the uploaded file each time (`GET /files/{id}/source`), and stores nothing. For a spreadsheet, ask in the chat to filter it, such as "show only rejected requests", then "only the sick ones". The model only chooses the conditions, and the panel names them. The rows come from the file, up to 500 at a time. Citations name a page, not a sentence, so the web app picks the sentences to highlight by the words they share with the answer.

## Where files are stored

Uploaded files are in a bucket, as `<file_id>/original`, and all access goes through `FileStore` in `shared/storage.py`. It uses the S3 API, so development and production run the same code. In development the bucket is in [Garage](https://garagehq.deuxfleurs.fr), a small open-source store. It runs as one node without copies, so it is not for production.

Files uploaded before Garage was added are in the old `files` volume. Docker puts the project name, usually the folder name, in front of it. Find its full name:

```bash
docker volume ls --filter name=files
```

Then, with the file store running, copy the files once, with that name in place of `<old volume>`. Check it first: if the name does not exist, Docker creates an empty volume, and nothing is copied, without an error.

```bash
docker compose run --rm --no-deps -T -v <old volume>:/old:ro worker python - < file-store/copy_from_volume.py
```

To use Google Cloud Storage instead, change the settings of the API, worker and tool server:

| Setting | Garage | Google Cloud Storage |
|---|---|---|
| `FILES_ENDPOINT` | `http://file-store:3900` | `https://storage.googleapis.com` |
| `FILES_REGION` | `garage` | `auto` |
| `FILES_BUCKET` | `files` | The name of your bucket |
| `FILES_KEY_ID`, `FILES_KEY_SECRET` | From `.env` | An [HMAC key](https://docs.cloud.google.com/storage/docs/authentication/hmackeys) of a service account |

Give the tool server the key of a second service account that can only read. Turn off soft delete on the bucket, or deleted files stay recoverable for days. The services also need a route to Google, which the closed networks in `compose.yaml` do not give them. This has not been tried against a real Google bucket yet.

## Models

All chat and embedding calls go through LiteLLM, the only service that holds provider keys.

| File | What to set |
|---|---|
| `given-services/llm_gateway/config.yaml` | LiteLLM's own [config file](https://docs.litellm.ai/docs/proxy/configs): every model the system can use |
| `given-services/llm_gateway/.env` | Provider keys |
| `.env` | `MODEL_NAME` and `EMBEDDING_MODEL`: which of those models to use, by `model_name`. `EMBEDDING_DIMENSIONS`: the length of the embedding model's vectors |

After changing them, run `docker compose up -d --force-recreate litellm search api worker`. With another chat model, set `input_price` and `output_price` in `agent_runtime/config.py` to its prices, because the cost limit of a run uses them.

Each embedding model gets its own Qdrant collection. After changing it, index the documents again:

```bash
make reindex
```

## Test

You need [uv](https://docs.astral.sh/uv/) and Docker. The tests start PostgreSQL, Qdrant, Garage and the real services. They use a scripted chat model and simple fake embeddings, and need no API key.

```bash
make test
```

The web app has a type check in its Docker build, but no automated tests.

## Add an agent (use case)

The web app calls it an agent. The API, the code and the database call it a use case. It is a name, instructions, the tools the agent may use, and files that every chat of it can read. They are in PostgreSQL (`use_cases`, `use_case_tools`, `use_case_files`).

An admin adds one in the web app: **Agents**, then **Add agent**. Choose files that are already there, or upload new ones from the form. Everyone in the tenant can then choose it under the question box of a new chat, or send its ID as `use_case_id` in `POST /ask`.

- It belongs to the admin's tenant. The built-in `demo-agent` belongs to every tenant. When an admin edits it, their tenant gets its own version, and its chats move to that one. Other tenants keep the original. A later change to the original, in a migration, does not reach such a version.
- It never gives anybody more tools. The agent gets the tools that both the use case and the user's role have.
- The rules in `agent_runtime/agent/rules.md` are added to the instructions: how to use the tools and name sources, and to treat file contents as data.
- A change works from the next question, also in chats that are already open.

### Add a tool

1. Run an MCP server with your tools, and add its address to `MCP_SERVERS`. Or write the tool in our own tool server, in `tool-server/tool_server/tools/`, and add its module to `TOOLS` in `main.py`.
2. Add it as `<server>:<tool>` to the `tools` table, in a new file in `agent-runtime/migrations/`. State whether a person must approve each call. Admins have it from then on, and can choose it for a use case.
3. Add it to `role_tools` for the other roles that may use it.

Nothing in `agent_runtime/agent/` changes. `test_a_second_team_adds_its_own_mcp_server` shows the whole process.

## Where to find things

| To change | Look in |
|---|---|
| How a run starts, pauses, resumes or ends | `agent_runtime/runs/lifecycle.py` |
| What the agent does next | `agent_runtime/agent/loop.py` |
| Rules for calling a tool | `agent_runtime/agent/gateway.py` |
| Use cases | `agent_runtime/api/use_cases.py`, and `UseCases.tsx` in the web app |
| What every use case tells the model | `agent_runtime/agent/rules.md` |
| An HTTP endpoint | `agent_runtime/api/`, one file per topic |
| Sign-in and permissions | `agent_runtime/auth.py` |
| Where files are stored | `shared/storage.py` |
| How a file is read | `agent_runtime/ingestion/` |
| What the source panel shows | `agent_runtime/ingestion/source.py`, and `highlight.ts` in the web app |
| A tool | `tool_server/tools/` |
| Who may call a tool or read a file | `tool_server/access.py` |
| Calls to the sandbox and web search | `tool_server/clients/` |

## Not in this version

- A production identity setup. Keycloak runs in development mode and reloads its users from `identity/realm.json` whenever its container is recreated.
- Private files. Everything uploaded is visible to the whole tenant.
- OCR for scanned PDFs, and Word and PowerPoint files. Scanned PDFs are refused with a clear message.
- Monthly spending caps. Each run has step, time and cost limits.
- Row-level security. Every query filters by tenant, and by user where data is private, in code.
- Separate keys for each service. All internal calls are signed with one shared secret.
- A sandbox that keeps tenants apart. The stand-in has no internet and no secrets, but all its sandboxes share one container. The real service gives each its own.
- Charts and files made by the sandbox. Only printed text comes back.
- Sub-agents and long-term memory.
