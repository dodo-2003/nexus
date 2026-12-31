# Makefile: the one-command entry points for NEXUS. `make help` lists them.
# Serves: all modules. Connects: CI (.github/workflows/ci.yml) and the docs call these
# targets, so a target name is a contract; change it here and there together.
#
# Works on macOS, Linux and WSL2. Native Windows: use `docker compose up` or run the
# underlying commands from docs/DEV-SETUP.md.

SHELL := /bin/bash
.DEFAULT_GOAL := help

BACKEND := backend
FRONTEND := frontend
UV := uv --directory $(BACKEND)
NPM := npm --prefix $(FRONTEND)
# The demo on Hugging Face Spaces (deploy/hf_space.py); Docker Spaces need Hugging Face PRO. Override: make space-status HF_SPACE=me/nexus
HF_SPACE ?= tajammuliqbal/nexus
# Tailscale's CLI: on PATH if installed that way, else inside the Mac app bundle.
TAILSCALE ?= $(shell command -v tailscale 2>/dev/null || echo /Applications/Tailscale.app/Contents/MacOS/Tailscale)
DEMO_PORT ?= 8100
SPACE := uv run --no-project --with "huggingface_hub>=2.3,<3" python deploy/hf_space.py --space $(HF_SPACE)

.PHONY: help setup setup-torch setup-mlx dev api web test test-backend test-web test-docker lint lint-backend \
        lint-web format typecheck check types seed golden-path build docker-build docker-up \
        db-upgrade db-migrate models clean e2e e2e-setup deploy screenshots sandbox-image \
        space-create space-push space-rebuild space-status space-public \
        demo-mac demo-funnel demo-funnel-off demo-status share share-url share-off \
        oracle-check oracle-bootstrap oracle-deploy oracle-funnel oracle-status oracle-logs oracle-key oracle-ssh

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

# --- install -------------------------------------------------------------------------------
setup: ## Install Python (base + dev) and Node dependencies; create data/
	$(UV) sync
	$(NPM) ci --no-audit --no-fund
	mkdir -p data/models data/adapters data/datasets data/logs data/runs
	@echo "✓ setup done. Next: make dev"

setup-torch: ## Add the torch extra (real LoRA training on CPU/CUDA, any OS)
	$(UV) sync --extra torch

setup-mlx: ## Add the mlx extra (Apple Silicon) and download the default models
	$(UV) sync --extra mlx
	$(UV) run python scripts/download_models.py --backend mlx

models: ## Pre-download the default base models for the chosen backend (NEXUS_BACKEND)
	$(UV) run python scripts/download_models.py

# --- run -----------------------------------------------------------------------------------
dev: ## Run API (:8000) and web (:5173) together with reload
	@trap 'kill 0' EXIT INT TERM; \
	$(UV) run uvicorn nexus.main:app --reload --host 127.0.0.1 --port 8000 & \
	$(NPM) run dev & \
	wait

api: ## Run only the API with reload
	$(UV) run uvicorn nexus.main:app --reload --host 127.0.0.1 --port 8000

web: ## Run only the Vite dev server
	$(NPM) run dev

seed: ## Seed the local DB with a sample task, adapter and request log
	$(UV) run python scripts/seed_demo.py

golden-path: ## Run the end-to-end golden path against a live API (BACKEND=mock|torch|mlx)
	$(UV) run python scripts/golden_path.py --backend $(or $(BACKEND),mock)

# --- quality -------------------------------------------------------------------------------
lint-backend: ## ruff check + ruff format --check
	$(UV) run ruff check .
	$(UV) run ruff format --check .

lint-web: ## eslint + prettier --check
	$(NPM) run lint
	$(NPM) run format:check

lint: lint-backend lint-web ## Lint everything

format: ## Auto-format Python and TypeScript
	$(UV) run ruff check --fix .
	$(UV) run ruff format .
	$(NPM) run format

typecheck: ## pyright (basic) + tsc
	$(UV) run pyright
	$(NPM) run typecheck

test-backend: ## pytest (mock backend; torch/mlx tests skip when not installed)
	$(UV) run pytest -q

test-web: ## vitest
	$(NPM) run test

test: test-backend test-web ## Run all tests

# M9's container sandbox. Runs pass `docker run --pull never`, so pull the digest-pinned image
# once (NEXUS_SANDBOX_IMAGE overrides it). The escape tests start real containers, so plain
# `make test` skips them; they need a running Docker daemon.
SANDBOX_IMAGE_CMD := from nexus.config import get_settings; \
	from nexus.modules.m9_sandbox.executor import CONTAINER_IMAGE; \
	print(get_settings().sandbox_image or CONTAINER_IMAGE)
sandbox-image: ## Pull M9's pinned sandbox image (python:3.12-slim by digest) for container runs
	docker pull "$$($(UV) run python -c '$(SANDBOX_IMAGE_CMD)')"

test-docker: ## M9 escape tests in real Docker containers (needs the daemon; pulls the image if missing)
	NEXUS_TEST_DOCKER=1 $(UV) run pytest -q nexus/modules/m9_sandbox/tests/test_container_escape.py

check: lint typecheck test ## Everything CI runs: lint, typecheck, tests

e2e-setup: ## Install Playwright and the Chromium browser for the e2e smoke test
	cd e2e && npm ci --no-audit --no-fund && npx playwright install chromium

e2e: ## Run the Playwright golden-path smoke test (starts API on mock + web itself)
	cd e2e && npx playwright test

screenshots: ## Capture docs/screenshots/*.png from a seeded mock run (for the README)
	cd e2e && NEXUS_E2E_SCREENSHOTS=1 npx playwright test

# --- codegen -------------------------------------------------------------------------------
types: ## Regenerate frontend/src/api/schema.d.ts from the backend's OpenAPI document
	$(UV) run python scripts/export_openapi.py ../$(FRONTEND)/openapi.json
	$(NPM) run types

# --- database ------------------------------------------------------------------------------
db-upgrade: ## Apply Alembic migrations to the local database
	$(UV) run alembic upgrade head

db-migrate: ## Autogenerate a migration: make db-migrate MSG="add foo table"
	$(UV) run alembic revision --autogenerate -m "$(MSG)"

# --- build & ship --------------------------------------------------------------------------
build: ## Production build of the web UI (frontend/dist)
	$(NPM) run build

oracle-check: ## Read-only check that the server meets the requirements (safe to paste)
	./deploy/server/oracle.sh check

oracle-bootstrap: ## Always-on free demo, once: install Docker + Tailscale on the Oracle server
	./deploy/server/oracle.sh bootstrap

oracle-deploy: ## Copy the code to the Oracle server, rebuild and restart the demo there
	./deploy/server/oracle.sh deploy

oracle-funnel: ## Publish the Oracle demo at https://nexus.<tailnet>.ts.net (approve the link it prints)
	./deploy/server/oracle.sh funnel

oracle-status: ## Show the Oracle demo's container, health and public address
	./deploy/server/oracle.sh status

oracle-logs: ## Follow the Oracle demo's logs (Ctrl+C to stop)
	./deploy/server/oracle.sh logs

oracle-key: ## Print the Oracle demo's key (share only with friends who may change things)
	./deploy/server/oracle.sh key

oracle-ssh: ## Open a shell on the Oracle server
	./deploy/server/oracle.sh ssh

demo-mac: ## Free public demo from this Mac on MLX (127.0.0.1:8100); then run make demo-funnel
	NEXUS_DEMO_PORT=$(DEMO_PORT) ./deploy/mac-demo.sh

demo-funnel: ## Put the Mac demo on the internet with Tailscale Funnel and print its public URL
	$(TAILSCALE) funnel --bg $(DEMO_PORT)
	$(TAILSCALE) funnel status

demo-funnel-off: ## Take the Mac demo off the internet (the local server keeps running)
	$(TAILSCALE) funnel reset

demo-status: ## Show whether the Mac demo is public, and at which address
	$(TAILSCALE) funnel status

space-create: ## Create the demo Space on Hugging Face, private at first (needs a PRO login)
	$(SPACE) create

space-push: ## Upload deploy/hf-space/ (Dockerfile + Space card) to the Space; it rebuilds
	$(SPACE) push

space-rebuild: ## Rebuild the Space from scratch so it picks up the latest main from GitHub
	$(SPACE) rebuild

space-status: ## Show the Space's stage (BUILDING, RUNNING, ...), visibility and URL
	$(SPACE) status

space-public: ## Make the demo Space public so anyone with the link can open it
	$(SPACE) visibility public

deploy: ## Paid alternative: deploy the API to Fly.io (needs flyctl auth login and a card)
	cd $(BACKEND) && flyctl deploy --remote-only --ha=false

docker-build: ## Build both images with docker compose
	docker compose build

docker-up: ## Run API + web in containers (http://localhost:8080)
	docker compose up

# The first `make share` writes .env.share (git-ignored): a random password that changes
# need, and the M9 sandbox switched off, because its code would run on this machine.
share: ## Free public link to the Docker app for friends (Cloudflare, no account); prints link + password
	@test -f .env.share || printf '%s\n' \
		"# Written by make share (git-ignored). Friends need this password to change things." \
		"NEXUS_DEMO_API_KEY=$$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')" \
		"NEXUS_SANDBOX_EXECUTION=false" > .env.share
	docker compose --profile share up -d
	@$(MAKE) --no-print-directory share-url

share-url: ## Print the current public link and the friends' password
	@url=""; for i in $$(seq 1 30); do \
		url=$$(docker compose --profile share logs share 2>/dev/null | grep -Eo 'https://[a-z0-9-]+\.trycloudflare\.com' | tail -1); \
		[ -n "$$url" ] && break; sleep 1; done; \
	echo "Link:     $${url:-not ready yet, run make share-url again in a minute}"; \
	echo "Password: $$(sed -n 's/^NEXUS_DEMO_API_KEY=//p' .env.share 2>/dev/null)"

share-off: ## Take the public link down (the app keeps running at http://localhost:8080)
	docker compose --profile share rm -sf share

clean: ## Remove caches and builds (keeps data/)
	rm -rf $(BACKEND)/.pytest_cache $(BACKEND)/.ruff_cache $(FRONTEND)/dist $(FRONTEND)/coverage
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
