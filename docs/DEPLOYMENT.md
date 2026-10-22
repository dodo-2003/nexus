# Deployment

Frontend on **Cloudflare Pages**, API on **Fly.io** (ADR 0006). Everything below is prepared in
the repo; the two things that need an account are marked **(login)**.

```mermaid
flowchart LR
    Browser -->|HTTPS| Pages["Cloudflare Pages\nfrontend/dist"]
    Browser -->|HTTPS, X-API-Key for changes| Fly["Fly.io nexus-api\nDocker: python:3.12-slim + uv + torch CPU"]
    Fly --- Vol[("1 GB volume /data\nnexus.db + model cache")]
    GitHub -->|push to main, CI green| Deploy[deploy-api.yml]
    Deploy -->|flyctl deploy| Fly
    GitHub -->|push to main| Pages
```

## What the demo runs

- Backend `torch` on `HuggingFaceTB/SmolLM2-135M-Instruct` (no Apple Silicon in the cloud).
  The dashboard banner says so: "Demo instance: torch backend on smollm2-135m. Real QLoRA runs
  happen on Apple Silicon."
- `NEXUS_SEED_ON_EMPTY=true`: the first boot creates the sample task, synthesises a dataset,
  trains a 30-step adapter on the box, evaluates it and inserts 200 labelled demo request rows.
  Give it two or three minutes after the first deploy.
- `NEXUS_MAX_TRAIN_STEPS=30`: nobody can tie up the machine.
- `NEXUS_DEMO_API_KEY`: mutating endpoints need `X-API-Key`; chat, dispatch preview and the
  redaction debug endpoint stay open so friends can use the Playground. The Settings page stores
  the key in `localStorage`.

## API on Fly.io

Prepared: [`backend/Dockerfile`](../backend/Dockerfile), [`backend/fly.toml`](../backend/fly.toml),
[`.github/workflows/deploy-api.yml`](../.github/workflows/deploy-api.yml).

```bash
brew install flyctl                      # done on the M3 Max
flyctl auth login                        # (login) opens the browser
cd backend
flyctl apps create nexus-api             # pick another name if taken, and change fly.toml `app`
flyctl volumes create nexus_data --region ams --size 1 --yes
flyctl secrets set NEXUS_DEMO_API_KEY="$(openssl rand -hex 16)"       # tell the team the value
# optional: real cloud escalation on the demo
# flyctl secrets set NEXUS_CLOUD_PROVIDER=openai_compatible NEXUS_CLOUD_API_KEY=sk-... NEXUS_CLOUD_MODEL=gpt-4o-mini
flyctl deploy --remote-only --ha=false   # first deploy: 5 to 10 minutes (torch wheels)
flyctl status && curl -s https://nexus-api.fly.dev/api/v1/health
flyctl logs                              # watch the seed job on first boot
```

Automatic deploys: create a deploy token and store it as the GitHub secret `FLY_API_TOKEN`:

```bash
flyctl tokens create deploy -x 999999h                       # prints the token
gh secret set FLY_API_TOKEN --repo dodo-2003/nexus           # paste it
```

After that every push to `main` with green CI runs `deploy-api.yml`.

Cost: `shared-cpu-2x` with 2 GB and a 1 GB volume is roughly USD 5 to 12 per month. Scale to
zero is off on purpose (the model must stay loaded).

## Frontend on Cloudflare Pages

Either connect the repo in the dashboard **(login)** or deploy from the CLI.

Dashboard: Workers & Pages → Create → Pages → Connect to Git → `dodo-2003/nexus`:

| Setting | Value |
|---|---|
| Project name | `nexus` (the URL becomes `https://nexus.pages.dev`; pick another if taken) |
| Production branch | `main` |
| Root directory | `frontend` |
| Build command | `npm ci && npm run build` |
| Build output directory | `dist` |
| Environment variable `VITE_API_URL` | `https://nexus-api.fly.dev` |
| Environment variable `VITE_DEMO_MODE` | `true` |
| Environment variable `NODE_VERSION` | `22` |

CLI alternative:

```bash
cd frontend
VITE_API_URL=https://nexus-api.fly.dev VITE_DEMO_MODE=true npm run build
npx wrangler login                                    # (login)
npx wrangler pages project create nexus --production-branch main
npx wrangler pages deploy dist --project-name nexus
```

Then add the Pages origin to the API's CORS list (edit `NEXUS_CORS_ORIGINS` in `fly.toml` and
redeploy, or `flyctl secrets set NEXUS_CORS_ORIGINS='["https://nexus.pages.dev"]'`).

Preview deployments: every PR gets `https://<hash>.nexus.pages.dev` for free.

## Local containers (same image as Fly)

```bash
docker compose up --build        # API on :8000 (torch), web on http://localhost:8080 via nginx
```

Verified on the M3 Max on 2026-10-22: both images build, the health check passes through
nginx, and `./data` holds the SQLite file and the model cache.

## Free fallback: Hugging Face Spaces (Docker)

Same Dockerfile; create a Space of type Docker, push the `backend/` folder, set the same
`NEXUS_*` variables. Storage is ephemeral on the free tier: the SQLite file resets on
restart, which the seed script makes acceptable (`NEXUS_SEED_ON_EMPTY=true`). Set
`NEXUS_PORT=7860` (Spaces' port).

## Real-Mac demo for a presentation

```bash
make api                                                  # mlx backend on the M3 Max
cloudflared tunnel --url http://localhost:8000            # prints a temporary public URL
VITE_API_URL=https://<that-url> npm --prefix frontend run dev
```

Documented, not automated; the tunnel URL changes every time.

## GitHub repository settings

- **Branch protection on `main`.** GitHub returns `403: Upgrade to GitHub Pro or make this
  repository public` for a private personal repo. Once the repo is public (after the defence
  and the department's OK) or moved to an organisation on a paid plan, run:

  ```bash
  gh api -X PUT repos/dodo-2003/nexus/branches/main/protection --input - <<'EOF2'
  {
    "required_status_checks": { "strict": true, "contexts": ["ci-ubuntu"] },
    "enforce_admins": false,
    "required_pull_request_reviews": {
      "dismiss_stale_reviews": true,
      "require_code_owner_reviews": true,
      "required_approving_review_count": 1
    },
    "restrictions": null,
    "allow_force_pushes": false,
    "allow_deletions": false,
    "required_conversation_resolution": true
  }
  EOF2
  ```

  Until then the rule is social: PRs only, CI green, one review (see `CONTRIBUTING.md`).
- **Labels** `module:m1` … `module:m9`, `area:*`, `good first issue`, `bug`, `enhancement`,
  `ci:macos` exist (created on 2026-10-22).
- **CI workflow file.** Pushing `.github/workflows/*` needs the `workflow` scope on the `gh`
  token: `gh auth refresh -h github.com -s workflow`, then commit and push the two workflow
  files (they are on disk, kept out of git until then).
- **macOS minutes.** Private repos bill macOS runners at 10x. `ci-macos` therefore runs only on
  pushes to `main` and on PRs labelled `ci:macos`; `ci-ubuntu` is the required check.
- **Collaborators.** `gh api -X PUT repos/dodo-2003/nexus/collaborators/<github-user> -f permission=push`
  for Sana and Hussain (`permission=pull` for friends who should only read), then replace the
  placeholders in `.github/CODEOWNERS`.
