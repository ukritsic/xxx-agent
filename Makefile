# Run `make` to see every command.

.DEFAULT_GOAL := help
.PHONY: help test lint format

help: ## Show this list
	@awk -F ':.*## ' '/^##@/ {printf "\n%s\n", substr($$0, 5)} \
		/^[a-z-]+:.*## / {printf "  make %-9s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

##@ Check the code

test: ## Run the tests. They start their own stores. args="-k search" picks some
	uv run pytest $(args)

lint: ## Check style and formatting
	uv run ruff check .
	uv run ruff format --check .

format: ## Fix style and formatting
	uv run ruff check --fix .
	uv run ruff format .
