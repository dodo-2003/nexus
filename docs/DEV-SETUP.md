# Development setup

One command per OS. If anything here does not work on your machine, open an issue with the
"Docs / CI / tooling" module and the output of the failing command.

## What you need

| Tool | Version | Why |
|---|---|---|
| `uv` | 0.5 or newer | Installs Python 3.12 and every backend dependency from the lockfile |
| Node.js | 20.19 or newer (22 recommended) | Vite, the React UI, ESLint, Prettier |
| `make` | any | The one-command targets |
| `git` | any | |
| Docker (optional) | any recent | `docker compose up` if native setup fights you |

You do **not** need Python installed: `uv` downloads CPython 3.12 (pinned in
`backend/.python-version`). You do not need an Apple Developer account for anything here.

## GitHub Codespaces (nothing to install)

The quickest way in, from any computer with a browser, including Windows.

1. Open <https://codespaces.new/dodo-2003/nexus>, or on the repo page click **Code**, then
   **Codespaces**, then **Create codespace on main**.
2. Wait three to five minutes the first time. `.devcontainer/devcontainer.json` installs
   Python 3.12, Node 22 and `uv`, then runs `make setup` for you.
3. In the terminal, run `make dev`. The web app opens in a new tab on the forwarded port 5173.

**Cost:** free within GitHub's monthly allowance of 120 core-hours per personal account, which
is 60 hours on the default 2-core machine. It counts against the account of whoever creates the
codespace, not the repo owner. Codespaces stop by themselves after 30 idle minutes; delete old
ones from <https://github.com/codespaces> to stay inside the free 15 GB of storage.

**Backends:** the `mock` backend runs by default, with no downloads. For real LoRA training on
CPU, run `make setup-torch` and choose a 4-core machine, which uses the allowance twice as
fast. MLX needs Apple Silicon, so it is not available in a codespace.

## macOS (Apple Silicon or Intel)

```bash
brew install uv node make        # make ships with Xcode CLT; brew is fine too
git clone https://github.com/dodo-2003/nexus.git && cd nexus
make setup
make dev                         # http://localhost:5173 (web), http://localhost:8000/docs (API)
```

Real QLoRA on Apple Silicon (downloads about 400 MB of models):

```bash
make setup-mlx
```

## Linux (Ubuntu / Debian / Fedora / Arch)

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
# Node 22: use your distro package, nvm, or https://github.com/nodesource/distributions
git clone https://github.com/dodo-2003/nexus.git && cd nexus
make setup
make setup-torch                 # CPU-only PyTorch wheels, about 800 MB
make dev
```

## Windows

**Recommended: WSL2** (Ubuntu). Then follow the Linux section inside WSL. Open the URLs from the
Windows browser; WSL forwards localhost.

**Native Windows (PowerShell), known caveats:**

- Install `uv` (`winget install astral-sh.uv`), Node 22 (`winget install OpenJS.NodeJS.LTS`)
  and `make` (`winget install GnuWin32.Make` or `choco install make`), or run the underlying
  commands by hand:

  ```powershell
  cd backend; uv sync; uv sync --extra torch
  cd ..\frontend; npm ci
  # terminal 1
  cd backend; uv run uvicorn nexus.main:app --reload --port 8000
  # terminal 2
  cd frontend; npm run dev
  ```

- The `mlx` extra is a no-op on Windows (its wheels are Apple Silicon only); the app picks
  `torch` if installed, else `mock`.
- `make dev` uses a bash `trap`; on native Windows run the two servers in two terminals as above.
- Paths with spaces in the user name have caused `uv` cache issues; set `UV_CACHE_DIR=C:\uv-cache`.

**Or use Docker:** `docker compose up --build` then open http://localhost:8080. The API runs the
`torch` backend on SmolLM2-135M inside the container; your `./data` folder is the volume.
Verified on 2026-10-22 (Docker Desktop on macOS, linux/arm64 images): build about five
minutes, first boot downloads the model and seeds the demo (`NEXUS_SEED_ON_EMPTY=true` in
`docker-compose.yml`), health and the UI answer through nginx on :8080. The same images run
on Windows with Docker Desktop (WSL2 backend).

## Verify

```bash
make check          # ruff, pyright, pytest, eslint, prettier, tsc, vitest
curl localhost:8000/api/v1/health
```

## Everyday commands

| Command | Does |
|---|---|
| `make dev` | API + web with reload |
| `make check` | Everything CI runs |
| `make format` | Fix formatting (or install the pre-commit hook: `uv --directory backend run pre-commit install`) |
| `make types` | Regenerate frontend types after changing an endpoint |
| `make test-backend` / `make test-web` | One side only |
| `make seed` | Sample data so the dashboard looks alive |
| `make golden-path BACKEND=mock` | The end-to-end smoke test against a running API |
| `make e2e-setup` then `make e2e` | The Playwright smoke test through the real UI (starts API on mock + web itself) |
| `make sandbox-image` then `make test-docker` | Pull M9's pinned sandbox image, then run the real-Docker escape tests (needs a running Docker daemon) |

## Troubleshooting

- **`uv sync` cannot find Python 3.12** → `uv python install 3.12`.
- **Port 8000 or 5173 busy** → `lsof -i :8000` (mac/linux) and stop the other process, or set
  `NEXUS_PORT` and change `frontend/vite.config.ts` `server.port`.
- **`import nexus` fails in a script** → run `uv --directory backend sync --reinstall-package nexus`
  (the editable install was built before the package existed).
- **Model download is slow or blocked** → `make models` once on a good connection; models cache in
  `~/.cache/huggingface`. With no network the `mock` backend still runs the whole loop.
- **Apple Silicon but `backend: torch` in the health check** → you have not run `make setup-mlx`,
  or `NEXUS_BACKEND` is set. `auto` prefers `mlx` when it imports.
