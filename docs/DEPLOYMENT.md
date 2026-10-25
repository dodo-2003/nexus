# Deployment

The demo is set up for a **Hugging Face Docker Space** (ADR 0007): one URL serves both the web
app and the API, and the code stays in the private GitHub repo. **Since mid-2026 Hugging Face
requires a PRO subscription (USD 9 a month) for Docker Spaces**; on a free account,
`make space-create` fails with HTTP 402. Fly.io plus Cloudflare Pages (ADR 0006) remains
documented below as the other paid option. Steps that need an account are marked **(login)**.

```mermaid
flowchart LR
    Browser -->|HTTPS, X-API-Key for changes| Space["Hugging Face Space\nDocker: React build + FastAPI + torch CPU\nport 7860"]
    Space -.->|clones main at build time,\nread-only GITHUB_TOKEN| GitHub["GitHub dodo-2003/nexus\n(private)"]
    GitHub -->|CI green on main| Deploy[deploy-demo.yml]
    Deploy -->|factory rebuild| Space
```

## Demo on Hugging Face Spaces (needs Hugging Face PRO)

**What you get.** One address, `https://tajammuliqbal-nexus.hf.space`, that serves the React app
and the API together (`NEXUS_FRONTEND_DIST`, see `backend/nexus/core/frontend.py`). The CPU Basic
machine has 2 vCPU and 16 GB RAM. It goes to sleep after 48 hours without visitors and
wakes on the next visit, which takes a minute or two. CPU Basic has no persistent disk,
so the database and model cache reset on every restart and `NEXUS_SEED_ON_EMPTY=true`
re-creates the sample data.

**Why the code stays private.** The Space repository holds only two files,
[`deploy/hf-space/Dockerfile`](../deploy/hf-space/Dockerfile) and
[`deploy/hf-space/README.md`](../deploy/hf-space/README.md). While building, the Dockerfile
clones this private repo using the Space secret `GITHUB_TOKEN`, a token that can only read this
one repository. The token is mounted for that single command and never stored in the image.

**Pieces in the repo:**

| File | What it does |
|---|---|
| `deploy/hf-space/Dockerfile` | Three stages: clone the private repo, build the React app, install the API with CPU PyTorch and serve both on port 7860 |
| `deploy/hf-space/README.md` | The Space's card: title, Docker SDK, port, the honest description visitors see |
| `deploy/hf_space.py` | `create`, `push`, `rebuild`, `status`, `visibility`; the `make space-*` targets call it |
| `backend/nexus/core/frontend.py` | Lets the API serve the built app, with API paths always matching first |
| `.github/workflows/deploy-demo.yml` | Rebuilds the Space after CI passes on `main`, when the `HF_TOKEN` secret exists |

### One-time setup

1. **Log in to Hugging Face (login)** with an account on the PRO plan. A browser page asks you
   to confirm a code.

   ```bash
   uvx --from huggingface_hub hf auth login
   ```

2. **Create the Space.** It starts private, so nothing is public until you decide.

   ```bash
   make space-create
   ```

3. **Create a GitHub token that can only read this repo (login).**
   1. Open <https://github.com/settings/personal-access-tokens/new> as the repo owner.
   2. Token name `nexus-hf-space`. Resource owner: the repo owner.
   3. Expiration: Custom, a date after the final defence. GitHub allows at most one year.
   4. Repository access: "Only select repositories", then pick `nexus` only.
   5. Repository permissions: **Contents: Read-only**. Metadata: Read-only is added
      automatically. Everything else stays "No access".
   6. Generate it and copy the value, which starts with `github_pat_`. It is shown only once.

4. **Add two secrets to the Space (login).** Open the Space, then **Settings**, then
   **Variables and secrets**, then **New secret**:

   | Name | Value |
   |---|---|
   | `GITHUB_TOKEN` | the token from step 3 |
   | `NEXUS_DEMO_API_KEY` | any long random string, e.g. the output of `openssl rand -hex 16`. Share it with the team; it unlocks changes on the demo |

5. **Upload the build files.** Hugging Face starts building straight away. The first build
   takes 10 to 15 minutes because of the PyTorch wheels.

   ```bash
   make space-push
   make space-status        # repeat until Stage says RUNNING
   ```

6. **Check it, then make it public** so friends can open it without a Hugging Face account.
   Open the app URL that `make space-status` prints, wait for the seed job to finish, try the
   Playground, then:

   ```bash
   make space-public
   ```

### Keeping it up to date

The Space does not notice pushes to GitHub on its own. After merging to `main`, run
`make space-rebuild`: the Space rebuilds without cache and clones the newest `main`.

To make that automatic, create a Hugging Face token with write access at
<https://huggingface.co/settings/tokens> and store it in GitHub. From then on `deploy-demo.yml`
rebuilds the Space after every green CI run on `main`.

```bash
gh secret set HF_TOKEN --repo dodo-2003/nexus      # paste the Hugging Face token when asked
```

Changed `deploy/hf-space/` itself? Run `make space-push` instead.

### When something goes wrong

- **Build fails in the `source` stage:** the `GITHUB_TOKEN` secret is missing, expired, or
  does not include the `nexus` repo. Create a new token, replace the secret, `make space-rebuild`.
- **"API key required" when saving something:** enter the demo key on the Settings page.
- **The page says the Space is sleeping or starting:** wait a minute; CPU Basic Spaces sleep
  after 48 hours without visitors.
- **`make space-create` fails with 402 Payment Required:** the account is not on PRO.
- **Anything else:** the Space page has a **Logs** button with the build and run output.
- **Another account or Space name:** `make space-create HF_SPACE=owner/name`, and set the
  GitHub repository variable `HF_SPACE` so the workflow follows.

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

## Paid alternative: API on Fly.io

Prepared: [`backend/Dockerfile`](../backend/Dockerfile), [`backend/fly.toml`](../backend/fly.toml),
[`.github/workflows/deploy-fly.yml`](../.github/workflows/deploy-fly.yml). Fly asks for a
payment card before it runs anything.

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

After that, run the `deploy-fly` workflow by hand from the Actions tab to redeploy. It never
runs on its own, because the Hugging Face Space is the default.

Cost: `shared-cpu-2x` with 2 GB and a 1 GB volume is roughly USD 5 to 12 per month. Scale to
zero is off on purpose (the model must stay loaded).

## Paid alternative, part 2: frontend on Cloudflare Pages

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
