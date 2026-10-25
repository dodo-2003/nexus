# syntax=docker/dockerfile:1
# Dockerfile (Hugging Face Space): the public demo of NEXUS, app and API at one URL.
# Note: Docker Spaces need a Hugging Face PRO account (USD 9 a month) since mid-2026.
# Serves: every module, on the `torch` backend with SmolLM2-135M (Spaces have no Apple Silicon).
# Connects: this file and README.md are the only files in the Space repository. The NEXUS code
# stays in the private GitHub repo: the first stage clones it at build time with the Space
# secret GITHUB_TOKEN (read-only, nexus repo only). deploy/hf_space.py uploads this folder and
# triggers rebuilds; docs/DEPLOYMENT.md walks through the whole setup.
#
# Three stages, so neither the token nor Node ends up in the image that runs:
#   1. source  - clone the private repo (the token is mounted for one command, never stored)
#   2. web     - build the React app (frontend/dist)
#   3. runtime - install the API with CPU PyTorch, copy the built app in, run on port 7860

# --- 1. source -----------------------------------------------------------------------------
FROM alpine:3.20 AS source
RUN apk add --no-cache git
ARG NEXUS_REPO=dodo-2003/nexus
ARG NEXUS_REF=main
# The token goes in an HTTP header rather than the URL, so git never prints or saves it.
RUN --mount=type=secret,id=GITHUB_TOKEN,mode=0444,required=true \
    AUTH="$(printf 'x-access-token:%s' "$(cat /run/secrets/GITHUB_TOKEN)" | base64 | tr -d '\n')" \
 && git -c http.extraHeader="Authorization: Basic ${AUTH}" \
      clone --depth 1 --branch "${NEXUS_REF}" "https://github.com/${NEXUS_REPO}.git" /src \
 && rm -rf /src/.git

# --- 2. web --------------------------------------------------------------------------------
FROM node:22-slim AS web
WORKDIR /web
COPY --from=source /src/frontend/ ./
# An empty API URL makes the app call the API on its own origin, which is this same server.
ENV VITE_API_URL="" \
    VITE_DEMO_MODE=true
RUN npm ci --no-audit --no-fund && npm run build

# --- 3. runtime ----------------------------------------------------------------------------
FROM python:3.12-slim AS runtime
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /opt/nexus/backend
# Dependencies first so a code-only change does not reinstall the large torch layer.
COPY --from=source /src/backend/pyproject.toml /src/backend/uv.lock /src/backend/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project --extra torch
COPY --from=source /src/backend/ ./
RUN uv sync --frozen --no-dev --extra torch
COPY --from=web /web/dist /opt/nexus/frontend-dist

# Spaces run the container as user 1000. Its home holds everything the app writes; CPU Basic
# has no persistent disk, so the database and model cache reset on every restart,
# and NEXUS_SEED_ON_EMPTY re-creates the sample data on each boot.
RUN useradd --create-home --uid 1000 user \
 && mkdir -p /home/user/data \
 && chown -R user:user /home/user/data
USER user

# NEXUS_DEMO_API_KEY is not set here: add it as a Space secret, and Spaces passes it in at run
# time. Without it, anyone could start training jobs on the demo.
ENV NEXUS_ENV=prod \
    NEXUS_HOST=0.0.0.0 \
    NEXUS_PORT=7860 \
    NEXUS_LOG_LEVEL=info \
    NEXUS_BACKEND=torch \
    NEXUS_MODEL=smollm2-135m \
    NEXUS_DATA_DIR=/home/user/data \
    NEXUS_DB_URL=sqlite:////home/user/data/nexus.db \
    NEXUS_SEED_ON_EMPTY=true \
    NEXUS_DEMO_MODE=true \
    NEXUS_MAX_TRAIN_STEPS=30 \
    NEXUS_FRONTEND_DIST=/opt/nexus/frontend-dist \
    HF_HOME=/home/user/data/models/hf \
    HF_HUB_DISABLE_TELEMETRY=1

EXPOSE 7860
CMD ["/opt/venv/bin/uvicorn", "nexus.main:app", "--host", "0.0.0.0", "--port", "7860"]
