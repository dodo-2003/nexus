# Contributing to NEXUS

This is a three-person Final Year Project with friends invited to read and tinker. The rules
below keep the repo readable by someone who opens it for the first time.

## Getting access

The repository is private. Send Tajammul your GitHub username and accept the invitation email.
Teammates get **Write** access; friends who only want to read get **Read**, and friends who will
contribute code get **Write**. The fastest way to start is Codespaces: on the repo page click
**Code**, then **Codespaces**, then **Create codespace on main**, and run `make dev`. It is free
within your own monthly GitHub allowance ([`docs/DEV-SETUP.md`](docs/DEV-SETUP.md)).

## Branching and pull requests

- Never push straight to `main`; always open a pull request, wait for CI, and get one review
  from a CODEOWNER. On GitHub's free plan for private repos the branch cannot be locked
  technically, so this is a team agreement.
- Branch names: `m4/resume-from-checkpoint`, `web/training-loss-chart`, `docs/glossary`.
- One PR per change. Fill in the PR template (What / Why / How tested / Screenshots).
- Commit messages follow Conventional Commits: `feat(m3): label balance check`,
  `fix(web): keep SSE open on reconnect`, `docs: glossary for QLoRA`, `chore(ci): cache HF`.

## Before you push

```bash
make check        # ruff, pyright, pytest, eslint, prettier, tsc, vitest
make types        # if you changed or added an endpoint
```

Install the pre-commit hooks once so formatting never reaches review:

```bash
uv --directory backend run pre-commit install
```

## Code conventions (plan section 8)

- **Every file starts with a header**: what it does, which proposal module it serves, how it
  connects. Python: a module docstring. TypeScript: a block comment.
- **Every public function and class has a docstring** (Google style; ruff enforces it).
- Comments explain *why*, not *what*.
- Python modules: `schemas.py` (Pydantic `<Thing>In` / `<Thing>Out`), `service.py` (plain
  class, dependencies in `__init__`), `router.py` (HTTP only, no logic), `tests/`.
- Errors are `NexusError` subclasses with a stable `code`.
- TypeScript: strict, no `any` without a comment, data access only through `src/api/hooks/`,
  every chart through `src/components/charts/`.

## How to add things

- **An endpoint:** schema in `schemas.py` → logic in `service.py` → route in `router.py` →
  test → `make types` → hook in `frontend/src/api/hooks/`.
- **A page:** folder under `frontend/src/pages/`, entry in `routes.tsx`, link in `App.tsx`.
- **A training backend or routing signal:** implement the Protocol in `ml/backends/base.py`
  (or add a signal in `m6_dispatcher/signals.py`), register it in `select.py` / the signal
  registry, and the tests and UI pick it up by name.
- **A decision someone might ask "why" about:** add `docs/adr/NNNN-title.md`.

## Where things are

`docs/MODULES.md` maps M1..M9 to a package, an owner, a status and the next step.
`docs/CODE-TOUR.md` walks the golden path file by file.
