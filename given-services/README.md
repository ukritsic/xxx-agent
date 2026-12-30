# Given services

The test says these services already exist. These are small local stand-ins with the same behaviour, so the system runs on one machine. In production, only their addresses change.

| Service | Real one | Stand-in |
|---|---|---|
| `llm_gateway` | LLM gateway: chat and embedding models from several providers, with token usage | Not a stand-in: the official LiteLLM image, set up in `llm_gateway/config.yaml` |
| `web_search` | Search, and the text of one page. Untrusted, slow, sometimes fails | A few made-up pages, one with a hidden instruction. `WEB_FAILURE_RATE` makes calls fail |
| `sandbox` | Isolated containers with 1 GiB and a 10-minute lifetime | One locked-down container. Each sandbox is a folder and a process inside it, so sandboxes are **not** isolated from each other |

PostgreSQL, the fourth given service, is `runtime-db` in `compose.yaml`.
