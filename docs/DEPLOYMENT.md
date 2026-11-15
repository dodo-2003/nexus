# Deployment

**Current setup:** the demo runs around the clock on the team's own server and is published
with **Tailscale Funnel** at <https://nexus.tail35200a.ts.net>. No card, no monthly bill. The next section has the
details.

The options below stay documented. A team Mac can share its Docker app through a free
Cloudflare link (`make share`), which we used before the server existed. The same server
scripts work on an **Oracle Cloud Always Free ARM server** (ADR 0009), but Oracle needs a card
at sign-up and the sign-up took about PKR 31,700 from ours, so we do not use it. A team Mac can
also serve the demo for free with the real MLX backend while it is switched on (ADR 0008),
which suits presentations. Paid always-on options: a **Hugging Face
Docker Space** (PRO, USD 9 a month, ADR 0007) and **Fly.io plus Cloudflare Pages** (about USD 5
to 12 a month, ADR 0006). Steps that need an account are marked **(login)**.

```mermaid
flowchart LR
    Browser -->|"HTTPS, X-API-Key for changes"| Edge["Tailscale Funnel\nhttps://nexus.&lt;tailnet&gt;.ts.net"]
    Edge -->|encrypted tunnel, no open ports| VM["Ubuntu server\nDocker: FastAPI + React build + torch CPU\n127.0.0.1:8100, data in /opt/nexus/data"]
    Mac["Team Mac\nmake oracle-deploy"] -->|"rsync over SSH, then docker compose"| VM
```

## Our own server (current)

**What it is.** An Ubuntu 24.04 LXC container (8 cores, 16 GB RAM) on the team's own Dell
server, set up with the `make oracle-*` targets from the Oracle section below. The targets keep
the `oracle` name, but they work on any Ubuntu server you can reach over SSH. The app is at
<https://nexus.tail35200a.ts.net>; the address is fixed and no port is open on the network, because Tailscale Funnel
dials out.

**Who can manage it.** The server's address sits in `deploy/server/oracle-host.txt`
(git-ignored) and the login key in `~/.ssh/nexus_oracle`, both on Tajammul's Mac only.

```bash
make oracle-check       # read-only: does the server meet the requirements? Safe to paste
make oracle-bootstrap   # once: Docker, Tailscale, folders, and a test that Docker works
make oracle-deploy      # copy the code over, rebuild, restart, wait until healthy
make oracle-funnel      # once: publish it (prints a Tailscale login link the first time)
make oracle-key         # print the password friends need to change things
```

After a pull request is merged, `git pull && make oracle-deploy` puts it on the server.

**What we learned setting it up.**
- **Run `make oracle-check` first.** It reports the CPU, RAM, disk, container settings and every
  site the build downloads from, and prints no addresses or secrets.
- **An LXC container is not a VM.** It cannot add swap, so the bootstrap skips that step.
  Docker worked without changes on ours; if its test fails, the container needs `nesting` and
  `keyctl` turned on in Proxmox.
- **No `/dev/net/tun` in the container.** `make oracle-funnel` then switches Tailscale to
  userspace networking, which needs no device and is enough for Funnel.
- **The server's network damages some downloads** (apt "Hash Sum mismatch", Docker "tls: bad
  record MAC"). The bootstrap retries the package list and falls back to https, and the deploy
  retries the build up to five times, keeping the layers that already finished.

## Share the Docker app from a Mac with a Cloudflare link (before the server)

**What you get.** An address such as `https://some-random-words.trycloudflare.com` that works
from anywhere, for the same app you open at <http://localhost:8080>: dashboard, training, chat
and settings. It uses Cloudflare Quick Tunnel, which needs no account and costs nothing. It runs
the `torch` backend on SmolLM2-135M, because Docker on a Mac cannot use the Apple GPU.

**What keeps it safe.**
- Anyone with the link can look around and use the Playground chat. Changing anything (tasks,
  datasets, training, settings) needs the password. Visitors enter it on the **Settings** page,
  and the browser remembers it. This includes you on `localhost:8080`.
- The first `make share` writes the password and `NEXUS_SANDBOX_EXECUTION=false` to `.env.share`
  (git-ignored). The v0 sandbox is a subprocess on the Mac, so the public app never runs
  visitors' code. Delete the `NEXUS_SANDBOX_EXECUTION` line and run `make share` again to turn
  it back on for people you trust.
- No port is opened on the router: the `share` container dials out to Cloudflare.

```bash
make share         # start the link (and the app); prints the link and the password
```

```bash
make share-url     # print the current link and password again
```

```bash
make share-off     # take the link down; the app keeps running on localhost:8080
```

**Limits.**
- The link changes whenever the `share` container restarts (a Mac or Docker restart, or
  `make share` after a change). Run `make share-url` and send friends the new one. A fixed
  address needs a Cloudflare account and a domain of your own.
- It works only while the Mac is on, awake, online and running Docker Desktop. After a restart,
  Docker brings the app and the link back by itself.
- Speed depends on the Mac's internet connection.
- Friends' pushes to GitHub do not reach the running copy by themselves. On the Mac:
  `git pull && docker compose up -d --build`.

## Always-on free demo on Oracle Cloud (not used: needs a card)

**What you get.** A server that never sleeps, at a fixed address such as
`https://nexus.<tailnet>.ts.net`. Visitors need no account and no Tailscale. The database, the
model cache and trained adapters live in `/opt/nexus/data` on the server, so they survive
restarts and redeploys. It runs the `torch` backend on SmolLM2-135M, because Linux servers have
no Apple Silicon.

**What keeps it safe.**
- No port is opened to the internet for the app: it listens on `127.0.0.1:8100` and Tailscale
  Funnel is the only way in. SSH (port 22) is the only open port, and it accepts keys only.
- The code is copied from a team Mac with `rsync`, so the server never holds GitHub credentials.
  Secrets, the local database and `node_modules` are excluded (`deploy/server/rsync-exclude.txt`).
- Changes need the demo key, created randomly on the first deploy in `/opt/nexus/.env`.
  Code execution is off, and cloud escalation uses the mock provider.

**Pieces in the repo:**

| File | What it does |
|---|---|
| `deploy/server/Dockerfile` | Builds the React app and the API with CPU PyTorch into one image that serves both |
| `deploy/server/compose.yml` | Runs that image with a restart policy, the data folder and a health check |
| `deploy/server/check.sh` | Read-only check of a server before setup: hardware, container settings, internet |
| `deploy/server/bootstrap.sh` | Runs once on a fresh Ubuntu server: Docker, Tailscale, swap, folders, a Docker test |
| `deploy/server/oracle.sh` | Runs on your Mac: `check`, `bootstrap`, `deploy`, `funnel`, `status`, `logs`, `key`, `ssh` |
| `deploy/server/rsync-exclude.txt` | What never gets copied to the server |

### One-time setup

1. **Create the Oracle account (login)** at <https://cloud.oracle.com>. Pick the home region
   carefully, because it cannot be changed later. From Pakistan, India South (Hyderabad) is
   close and less crowded than Mumbai.
2. **Create the server (login).** Compute, then Instances, then Create instance:
   - Image: **Canonical Ubuntu 24.04**.
   - Shape: **Ampere, VM.Standard.A1.Flex**, at most **2 OCPUs and 12 GB memory** so it stays
     inside the Always Free limits.
   - Networking: keep the defaults, with a public IPv4 address.
   - SSH keys: choose **Paste public keys** and paste `~/.ssh/nexus_oracle.pub` from the team
     Mac (`pbcopy < ~/.ssh/nexus_oracle.pub` copies it). If you see "Out of host capacity",
     try another availability domain or retry a few hours later.
3. **Tell the scripts where the server is**, using the public IP from the instance page:

   ```bash
   echo ubuntu@<public-ip> > deploy/server/oracle-host.txt
   ```

4. **Install Docker and Tailscale on it, then deploy.** The first build takes about 10 minutes.

   ```bash
   make oracle-bootstrap
   make oracle-deploy
   ```

5. **Publish it (login).** This prints a Tailscale link: open it, sign in (free with Google,
   GitHub, Microsoft or Apple) and approve the server. If Funnel or HTTPS is not enabled for
   your tailnet yet, a second link appears for that. The last line shows the public address.

   ```bash
   make oracle-funnel
   ```

6. **Share the address**, and share `make oracle-key`'s output only with friends who should be
   able to change things.

### Updating the demo

After merging to `main`, from a team Mac with the latest code:

```bash
git pull && make oracle-deploy
```

`make oracle-status` shows the container, its health and the public address;
`make oracle-logs` follows the logs; `make oracle-ssh` opens a shell on the server.

### When something goes wrong

- **`Permission denied (publickey)`:** the server was created with a different key. Add the
  contents of `~/.ssh/nexus_oracle.pub` to `~/.ssh/authorized_keys` on the server through the
  Oracle console's Cloud Shell, or recreate the instance with the right key.
- **"Out of host capacity" when creating the server:** a known Always Free limit in busy
  regions. Retry later or switch availability domain; the region itself cannot change.
- **Not healthy after deploy:** `make oracle-logs`. The first boot downloads the model and seeds
  the demo, which takes a few minutes.
- **The address stops answering:** `make oracle-status`. If Funnel shows nothing, run
  `make oracle-funnel` again.
- **Idle reclamation:** Oracle may reclaim Always Free instances that sit almost completely idle
  for a week. Regular visitors keep it busy; if it happens, recreate it and repeat steps 2 to 5.

## Free demo from a Mac with Tailscale Funnel (for presentations)

**What you get.** A fixed public address such as `https://<mac-name>.<tailnet>.ts.net`. Visitors
do not need Tailscale or an account. It runs the real MLX backend, so the training and routing
numbers are the real ones. It answers only while `make demo-mac` is running and the Mac is awake
and online.

**What keeps it safe.**
- The server listens on `127.0.0.1` only, so Tailscale Funnel is the only way in.
- Changes need the demo key, created on the first run in `data/public-demo/demo-key.txt`.
  Browsing, the Playground chat and the routing and redaction previews stay open.
- Code execution is switched off (`NEXUS_SANDBOX_EXECUTION=false`). The v0 sandbox is a
  subprocess on the laptop, so a public server must never run visitors' code.
- Cloud escalation uses the mock provider, so nobody can spend real API credits.
- The demo keeps its own data in `data/public-demo/`, apart from your development data.

### One-time setup

1. **Install Tailscale (login).** Use the Mac App Store version or the standalone download from
   <https://tailscale.com/download/mac>. Both can share ports with Funnel.
2. **Open it and sign in.** The free personal plan works with Google, GitHub, Microsoft or Apple.
3. **Optional, nicer address:** in the Tailscale admin console, open **Machines** and rename this
   Mac, for example to `nexus-mac`. The Oracle server already uses the name `nexus`.
4. **Cache the MLX model once:** `make setup-mlx`. The demo then starts offline in seconds.

### Each time you want the demo online

```bash
make demo-mac          # terminal 1: builds the app, starts the API on 127.0.0.1:8100, keeps the Mac awake
```

```bash
make demo-funnel       # terminal 2: publishes it and prints the public address
```

The first `make demo-funnel` may print a link asking you to enable Funnel and HTTPS for your
tailnet. Open it, approve, and run the command again. Share the address with anyone; share the
demo key only with friends who should be able to change things.

To stop: press Ctrl+C in terminal 1, then run `make demo-funnel-off`. `make demo-status` shows
whether the demo is public and at which address.

### Limits

- Offline whenever the Mac sleeps, shuts down or loses internet. Keep it plugged in:
  `caffeinate` only prevents sleep on mains power, and closing the lid still sleeps the Mac
  unless an external display is connected.
- Tailscale caps Funnel bandwidth. That is fine for a demo, not for heavy traffic.
- Turning on HTTPS publishes the machine name in public certificate logs, so do not give the
  Mac a sensitive name.
- A one-off link without Tailscale also works: run `cloudflared tunnel --url
  http://127.0.0.1:8100` after `make demo-mac`. That address changes every time.

## Paid option: Hugging Face Spaces (needs PRO, USD 9 a month)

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
