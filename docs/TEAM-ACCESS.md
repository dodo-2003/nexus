# Team access: what you can do, what you can't, and when you need Tajammul

For Sana, Hussain and friends working on NEXUS. Each person has two separate kinds of access:

1. **The shared app.** The NEXUS demo runs around the clock on the team's own server, and you
   open it in a browser at <https://nexus.tail35200a.ts.net>.
2. **The code.** The private GitHub repo [`dodo-2003/nexus`](https://github.com/dodo-2003/nexus).
   You change it on your own computer and push.

They are not connected. Pushing code does not change the shared app, and clicking around in the
shared app does not change the code.

```mermaid
flowchart LR
    You["Your laptop\nyour own copy, full access"] -->|git push, pull request| Repo["GitHub\ndodo-2003/nexus"]
    Repo -->|"Tajammul: git pull + make oracle-deploy"| Server["The team's server\nDocker: the shared app"]
    Friends["Anyone with the link"] -->|"https://nexus.tail35200a.ts.net\npassword for changes"| Server
```

## 1. The shared app

### How to get in

1. **Open <https://nexus.tail35200a.ts.net>** in any browser. The address never changes, and there is nothing to sign
   up for or install.
2. **Ask Tajammul for the password** if you need to change things. Go to **Settings**, find the
   **Demo API key** box, paste the password into **X-API-Key** and click **Store**. The button
   gives no confirmation, but the password is saved, and your browser remembers it.

The server stays on, so the link works whether or not anyone's laptop is running. If it doesn't
load, tell Tajammul.

### What you can do

| Without the password | With the password |
|---|---|
| See every page: Dashboard, Hardware, Tasks, Datasets, Training, Adapters, Understudy, Sandbox | Everything on the left, plus: |
| Chat in the Playground, preview routing and redaction, run the hardware fit check | Create and edit tasks, import datasets, generate synthetic data |
| Watch training runs and job progress | Start and cancel training runs, activate or delete adapters |
| | Run evaluations, change settings, use the Understudy capture proxy |

### What you can't do on the shared app

- **Run code in the sandbox (M9 Lab Mode).** It is switched off on the shared app because that
  code would run directly on the server. It works on your own copy.
- **See or touch the server itself**: files, logs, the database file, Docker.
- **Read stored secrets.** Settings that end in `_key` (cloud API keys) can be written but are
  always shown masked as `********`.
- **Restart, update or reset the app**, or change the link or the password.
- **Use the fast Apple GPU (MLX) backend.** The server is a Linux machine without a GPU, so the
  app runs the CPU `torch` backend on SmolLM2-135M, and training is capped at 30 steps so one
  run doesn't tie up the machine.

### Be careful, it's shared

Everyone using the link sees the same database. If you delete a task or an adapter, it's gone for
everyone. Settings you change, such as switching the cloud provider from `mock` to a real
one with your API key, apply to everyone. Experiment on your own copy, and use the shared app
for demos and for showing each other results.

## 2. The code

### How to get in

1. **Send Tajammul your GitHub username.** Only Tajammul can invite people.
2. **Accept the invitation** from the email GitHub sends, or at
   <https://github.com/dodo-2003/nexus/invitations> while signed in. Invites expire after
   7 days, so ask for a new one if yours did.
3. **Get the code running on your machine.** Pick one:

   **Docker** (easiest, any OS with Docker Desktop):

   ```bash
   git clone https://github.com/dodo-2003/nexus.git && cd nexus
   docker compose up -d --build
   ```

   Open <http://localhost:8080>. The first build takes about five minutes.

   **Dev setup** (live reload while you code). Install `uv`, Node 22 and `make` first, as
   described in [`DEV-SETUP.md`](DEV-SETUP.md):

   ```bash
   git clone https://github.com/dodo-2003/nexus.git && cd nexus
   make setup
   make dev
   ```

   Open <http://localhost:5173>. On an Apple Silicon Mac, `make setup-mlx` adds real training on
   the GPU.

   **Codespaces** (nothing to install): on the repo page click **Code**, then **Codespaces**,
   then **Create codespace on main**, then run `make dev`. It uses your own free GitHub
   allowance.

Your own copy is yours. No password, Lab Mode on, your own database in `data/`. Nothing you do
there reaches the shared app or anyone else.

### What you can do on GitHub (Write access)

- Clone, create branches, push, and open pull requests.
- Review and merge pull requests, and open and close issues.
- Use Codespaces on the repo (billed to your own account's free allowance).

### What you can't do on GitHub

- Invite or remove people, or change anyone's access.
- Change repository settings, make the repo public, or delete it.
- Add secrets, deploy keys or webhooks, or set up branch protection.

**Technically you *can* push straight to `main`.** GitHub's free plan can't lock a branch on a
private repo. The team rule is to never do it: always work on a branch and open a pull request.

### How to make a change

The full rules are in [`../CONTRIBUTING.md`](../CONTRIBUTING.md). The short version:

```bash
git checkout main && git pull
git checkout -b m4/resume-from-checkpoint     # module or area / what you're doing
# ...edit...
make check                                    # lint, types and tests must be green
git commit -am "feat(m4): resume training from a checkpoint"
git push -u origin m4/resume-from-checkpoint
```

Then open a pull request on GitHub, fill in the template, and ask Tajammul to review it (every
folder's code owner is `@dodo-2003` for now). **Automatic checks (CI) don't run on GitHub yet**,
so `make check` on your machine is the only test before review. Run it every time.

After your pull request is merged, it's in the code, but **not on the shared app** until Tajammul
updates it. See the next section.

## 3. When you need Tajammul

| You want to… | Why only Tajammul can | What to send |
|---|---|---|
| Get access, or give a friend access | Only the repo owner can invite | Their GitHub username |
| Change things on the shared app | Only Tajammul can read the password from the server | Ask for the password, privately |
| See your merged code on the shared app | Only Tajammul's Mac holds the server login, and the update is `git pull && make oracle-deploy` from there | "Merged #PR, please update the shared app" |
| Fix "the link doesn't load" | Only Tajammul can check or restart the server | A message saying what you saw, and when |
| Get Lab Mode (sandbox code) on the shared app | It runs code on the server, so it's off unless Tajammul trusts everyone | Who needs it, and for how long |
| Reset the shared data or read its logs | Only the server has the database and the logs | What went wrong, and roughly when |
| Get a review | Tajammul is the code owner for every folder for now | The pull request link |
| Change repo settings (branch protection, CI, making it public) | Owner-only settings | What you need and why |

## Quick answers

- **"The link doesn't work."** Check you typed <https://nexus.tail35200a.ts.net> exactly. If it still fails, the
  server is down. Tell Tajammul.
- **"It says I'm not allowed to change this."** Paste the password into **X-API-Key** on the
  Settings page and click **Store**. If it still fails, the password may have changed. Ask again.
- **"The Save changes button is grey."** It lights up only after you change one of the settings
  on that page. Storing the password doesn't need it.
- **"My pushed code isn't on the shared app."** Expected. Ask Tajammul to update it.
- **"I broke my own copy."** Stop it, delete everything inside your `data/` folder except
  `.gitkeep`, then start it again. Docker reseeds the demo data, and `make seed` does the same
  for the dev setup. This never affects the shared app.
- **"Can I share the link with someone else?"** Yes for looking around. Share the password only
  with people Tajammul has agreed to.
