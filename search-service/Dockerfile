# Build from the repository root: the lock file and shared/ live there.
FROM ghcr.io/astral-sh/uv:0.13.1-python3.13-trixie-slim

WORKDIR /srv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PATH="/srv/.venv/bin:$PATH"

COPY pyproject.toml uv.lock ./
COPY agent-runtime/pyproject.toml agent-runtime/
COPY given-services/pyproject.toml given-services/
COPY search-service/pyproject.toml search-service/
COPY tool-server/pyproject.toml tool-server/
COPY shared shared
RUN uv sync --locked --no-dev --package search-service

COPY search-service search-service
RUN useradd --create-home service
USER service
WORKDIR /srv/search-service

CMD ["uvicorn", "--factory", "search_service.main:create_app", "--host", "0.0.0.0", "--port", "8100"]
