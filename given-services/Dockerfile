# Build from the repository root. One target per service.
FROM ghcr.io/astral-sh/uv:0.13.1-python3.13-trixie-slim AS base
WORKDIR /srv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PATH="/srv/.venv/bin:$PATH"
COPY pyproject.toml uv.lock ./
COPY agent-runtime/pyproject.toml agent-runtime/
COPY given-services/pyproject.toml given-services/
COPY search-service/pyproject.toml search-service/
COPY tool-server/pyproject.toml tool-server/
COPY shared shared
RUN useradd --create-home service

FROM base AS web-search
RUN uv sync --locked --no-dev --package given-services
WORKDIR /srv/given-services
COPY given-services .
USER service
CMD ["uvicorn", "--factory", "web_search.main:create_app", "--host", "0.0.0.0", "--port", "8300"]

FROM base AS sandbox
RUN uv sync --locked --no-dev --package given-services --extra sandbox
WORKDIR /srv/given-services
COPY given-services .
USER service
CMD ["uvicorn", "--factory", "sandbox.main:create_app", "--host", "0.0.0.0", "--port", "8400"]
