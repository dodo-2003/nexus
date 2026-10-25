# ADR 0007: Free demo on Hugging Face Spaces, one URL, private code

**Status:** accepted (2026-10-25). Supersedes ADR 0006 as the default; Fly.io stays documented.

## Context

The team wants a live demo friends can open, at no cost and without a payment card. Fly.io
needs a card and costs roughly USD 5 to 12 a month. The repository is private until the
department approves publishing, so the demo host must not expose the code.

## Decision

Run the demo on a free Hugging Face Docker Space (CPU Basic: 2 vCPU, 16 GB RAM). The FastAPI
process also serves the React build (`NEXUS_FRONTEND_DIST`, `nexus/core/frontend.py`), so one
URL hosts everything and CORS disappears. The Space repository contains only a Dockerfile and
its card; the Dockerfile clones the private GitHub repo at build time with a read-only,
single-repository token passed as a BuildKit secret. `deploy/hf_space.py` and `make space-*`
manage the Space; `deploy-demo.yml` rebuilds it after green CI on `main` when an `HF_TOKEN`
secret exists. Friends who want to change code use GitHub Codespaces (`.devcontainer/`), which
draws on each person's own free allowance.

## Consequences

- Zero hosting cost, no card anywhere; eight times the memory of the planned Fly machine.
- No persistent disk on the free tier: the database resets on restart, and the boot-time seed
  makes that acceptable for a demo. Measurements for the thesis come from local runs anyway.
- The Space sleeps after 48 hours without visitors; the first visit after that waits a minute
  or two while it wakes.
- A GitHub token with an expiry date lives in the Space secrets; it must be renewed before it
  expires, or rebuilds fail at the clone step.
- The Space starts private and is made public deliberately (`make space-public`).
