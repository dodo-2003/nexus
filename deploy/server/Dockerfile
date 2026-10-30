# syntax=docker/dockerfile:1
# Dockerfile (server): the whole NEXUS demo in one image, app and API on one port.
# Serves: the always-on public demo on a Linux server (Oracle Cloud Always Free ARM, ADR 0009),
# on the `torch` backend with SmolLM2-135M, because Linux servers have no Apple Silicon.
# Connects: deploy/server/compose.yml builds this with the repository root as the build
# context; deploy/server/oracle.sh copies the code to the server and runs compose there.
# It mirrors deploy/hf-space/Dockerfile, minus the git-clone stage that Hugging Face needs.
#
#   1. web     - build the React app (frontend/dist)
#   2. runtime - install the API with CPU PyTorch, copy the built app in, serve both on 8000

# --- 1. web --------------------------------------------------------------------------------
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# An empty API URL makes the app call the API on its own origin, which is this same server.
ENV VITE_API_URL="" \
    VITE_DEMO_MODE=true
RUN npm run build

# --- 2. runtime ----------------------------------------------------------------------------
FROM python:3.12-slim AS runtime
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /opt/nexus/backend
# Dependencies first so a code-only change does not reinstall the large torch layer.
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project --extra torch
COPY backend/ ./
RUN uv sync --frozen --no-dev --extra torch
COPY --from=web /web/dist /opt/nexus/frontend-dist

# Run as an unprivileged user. /data is a persistent folder on the server (see compose.yml),
# so the database, model cache and adapters survive restarts and redeploys.
RUN useradd --create-home --uid 1000 nexus \
 && mkdir -p /data \
 && chown nexus:nexus /data
USER nexus

# Public-safe defaults. NEXUS_DEMO_API_KEY comes from /opt/nexus/.env on the server.
ENV NEXUS_ENV=prod \
    NEXUS_HOST=0.0.0.0 \
    NEXUS_PORT=8000 \
    NEXUS_LOG_LEVEL=info \
    NEXUS_BACKEND=torch \
    NEXUS_MODEL=smollm2-135m \
    NEXUS_DATA_DIR=/data \
    NEXUS_DB_URL=sqlite:////data/nexus.db \
    NEXUS_FRONTEND_DIST=/opt/nexus/frontend-dist \
    NEXUS_DEMO_MODE=true \
    NEXUS_SANDBOX_EXECUTION=false \
    NEXUS_SEED_ON_EMPTY=true \
    NEXUS_MAX_TRAIN_STEPS=30 \
    NEXUS_CLOUD_PROVIDER=mock \
    HF_HOME=/data/models/hf \
    HF_HUB_DISABLE_TELEMETRY=1

EXPOSE 8000
CMD ["/opt/venv/bin/uvicorn", "nexus.main:app", "--host", "0.0.0.0", "--port", "8000"]
