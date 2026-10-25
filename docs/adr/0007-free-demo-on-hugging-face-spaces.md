# ADR 0007: Demo on a Hugging Face Docker Space, one URL, private code

**Status:** accepted (2026-10-25), then blocked the same day: Hugging Face now requires a PRO
subscription (USD 9 a month) for Docker Spaces on CPU Basic, and a free account gets HTTP 402.
The build files stay ready as a paid always-on option. ADR 0008 (a team Mac with Tailscale
Funnel) is now the free default. Fly.io (ADR 0006) stays documented.

## Context

The team wants a live demo friends can open, at no cost and without a payment card. Fly.io
needs a card and costs roughly USD 5 to 12 a month. The repository is private until the
department approves publishing, so the demo host must not expose the code.

## Decision

Run the demo on a Hugging Face Docker Space (CPU Basic: 2 vCPU, 16 GB RAM). The FastAPI
process also serves the React build (`NEXUS_FRONTEND_DIST`, `nexus/core/frontend.py`), so one
URL hosts everything and CORS disappears. The Space repository contains only a Dockerfile and
its card; the Dockerfile clones the private GitHub repo at build time with a read-only,
single-repository token passed as a BuildKit secret. `deploy/hf_space.py` and `make space-*`
manage the Space; `deploy-demo.yml` rebuilds it after green CI on `main` when an `HF_TOKEN`
secret exists. Friends who want to change code use GitHub Codespaces (`.devcontainer/`), which
draws on each person's own free allowance.

## Consequences

- Eight times the memory of the planned Fly machine. It was chosen because it was free; since
  mid-2026 it needs Hugging Face PRO, which removes that advantage.
- No persistent disk on CPU Basic: the database resets on restart, and the boot-time seed
  makes that acceptable for a demo. Measurements for the thesis come from local runs anyway.
- The Space sleeps after 48 hours without visitors; the first visit after that waits a minute
  or two while it wakes.
- A GitHub token with an expiry date lives in the Space secrets; it must be renewed before it
  expires, or rebuilds fail at the clone step.
- The Space starts private and is made public deliberately (`make space-public`).
