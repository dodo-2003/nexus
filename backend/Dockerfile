# Dockerfile (backend): the NEXUS API image used by docker-compose locally and by Fly.io.
# Serves: all modules, on the `torch` backend (Linux boxes have no Apple Silicon).
# Connects: fly.toml and docker-compose.yml build this; `uv sync --extra torch` pulls the
# CPU-only PyTorch wheels (see pyproject.toml [tool.uv.sources]).
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    NEXUS_HOST=0.0.0.0 \
    NEXUS_PORT=8000 \
    NEXUS_BACKEND=torch \
    NEXUS_DATA_DIR=/data \
    NEXUS_DB_URL=sqlite:////data/nexus.db \
    HF_HOME=/data/models/hf

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /uvx /bin/

WORKDIR /app
# Install dependencies first so code changes do not invalidate the (large) torch layer.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project --extra torch

COPY . .
RUN uv sync --frozen --no-dev --extra torch

EXPOSE 8000
VOLUME ["/data"]
CMD ["uv", "run", "--no-sync", "uvicorn", "nexus.main:app", "--host", "0.0.0.0", "--port", "8000"]
