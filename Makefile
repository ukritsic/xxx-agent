# Run `make` to see every command.

COMPOSE := docker compose
DEV     := $(COMPOSE) -f compose.yaml -f compose.dev.yaml
START   := up --build --detach --wait
# In compose.dev.yaml, dev-<service> opens the port of <service>, and starts it too.
GIVEN   := litellm dev-web-search dev-sandbox dev-runtime-db
STORES  := dev-runtime-db dev-qdrant dev-file-store

.DEFAULT_GOAL := help
.PHONY: help setup up dev backend given stores ps logs restart down clean \
        test lint format db reindex token check-env

help: ## Show this list
	@awk -F ':.*## ' '/^##@/ {printf "\n%s\n", substr($$0, 5)} \
		/^[a-z-]+:.*## / {printf "  make %-9s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

##@ Start (builds what changed, waits until healthy, then shows the ports)

setup: ## Create the .env files from the examples. Never overwrites one
	@for file in .env given-services/llm_gateway/.env; do \
		if [ -e $$file ]; then echo "$$file exists, not changed"; \
		else cp $$file.example $$file && echo "$$file created: now fill it in"; fi; \
	done

# Without these the search service cannot start, and the reason is only in its log.
check-env:
	@for name in EMBEDDING_MODEL EMBEDDING_DIMENSIONS; do \
		$(COMPOSE) config --environment | grep -q "^$$name=." \
			|| { echo "Set $$name in .env first. See Models in README.md."; exit 1; }; \
	done

# --remove-orphans also closes the ports that dev mode opened.
up: check-env ## Everything, as customers get it: only the web app, API and sign-in ports open
	$(COMPOSE) $(START) --remove-orphans
	@$(MAKE) --no-print-directory ps

dev: check-env ## Everything, with every service's port open on this machine
	$(DEV) $(START)
	@$(MAKE) --no-print-directory ps

backend: check-env ## Everything except the web app, for calling the API directly
	$(COMPOSE) $(START) --remove-orphans api worker identity
	@$(MAKE) --no-print-directory ps

given: ## Only the given services (LiteLLM, web search, sandbox, PostgreSQL), ports open
	$(DEV) $(START) $(GIVEN)
	@$(MAKE) --no-print-directory ps

stores: ## Only PostgreSQL, Qdrant and the file store, ports open
	$(DEV) $(START) $(STORES)
	@$(MAKE) --no-print-directory ps

##@ While it runs (s=<service> picks one, for example: make logs s=worker)

ps: ## Show what is running and its ports
	@$(DEV) ps --all --format 'table {{.Service}}\t{{.Status}}\t{{.Ports}}'

logs: ## Follow the logs
	$(DEV) logs --follow --tail 100 $(s)

restart: ## Restart without rebuilding. For new code or settings, start again instead
	$(DEV) restart $(s)

down: ## Stop everything. Files, chats and the search index are kept
	$(DEV) down --remove-orphans

clean: ## Stop everything and DELETE all files, chats and the search index
	@printf 'This deletes every uploaded file, chat and index. Type yes to continue: '; \
		read answer; [ "$$answer" = yes ] || { echo 'Nothing was deleted.'; exit 1; }
	$(DEV) down --remove-orphans --volumes

##@ Check the code

test: ## Run the tests. They start their own stores. args="-k search" picks some
	uv run pytest $(args)

lint: ## Check style and formatting
	uv run ruff check .
	uv run ruff format --check .

format: ## Fix style and formatting
	uv run ruff check --fix .
	uv run ruff format .

##@ Tools (the stack must be running)

db: ## Open psql on the runtime database
	$(DEV) exec runtime-db psql -U runtime

reindex: ## Index every document again, after changing the embedding model
	$(DEV) exec worker python -m agent_runtime.reindex

user ?= admin_t1
token: ## Print an access token for the API. user=admin_t2 picks the other user
	@port=$$($(DEV) port identity 8080) && \
	password=$$(sed -n 's/^DEMO_USER_PASSWORD=//p' .env) && \
	curl -sS "http://$$port/realms/file-agent/protocol/openid-connect/token" \
		-d grant_type=password -d client_id=dev-cli -d username=$(user) \
		--data-urlencode "password=$$password" \
		| python3 -c 'import json, sys; r = json.load(sys.stdin); print(r.get("access_token") or sys.exit(str(r)))'
