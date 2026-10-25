# ADR 0006: Cloudflare Pages for the frontend, Fly.io for the API

**Status:** accepted (2026-10-22); superseded as the default by ADR 0007 (2026-10-25), kept as
the other paid option

## Context

Friends should open a live URL without installing anything. Cloud boxes have no Apple Silicon,
so the demo cannot run MLX. The API needs a persistent SQLite file and a model cache.

## Decision

Frontend: Cloudflare Pages connected to the repo (build `frontend/`, output `dist`). API: Fly.io
`shared-cpu-2x` with 2 GB RAM and a 1 GB volume at `/data`, running the `torch` backend on
SmolLM2-135M, training capped at 30 steps, mutating endpoints behind `X-API-Key`.

## Consequences

- Free frontend hosting with preview URLs per PR; API costs roughly USD 5 to 12 per month.
- The dashboard banner states the backend honestly ("CPU backend on a 135M model"). Real QLoRA
  numbers come from Macs; `cloudflared tunnel` can expose the M3 Max for a live presentation.
- Alternatives documented in `DEPLOYMENT.md`: Hugging Face Docker Spaces (PRO-only since
  mid-2026, see ADR 0007), Oracle Cloud free ARM VM (manual), Render free tier (sleeps).
  Vercel is a drop-in for Pages.
- Cost: who pays the Fly bill is a team decision; the seed script makes the ephemeral free
  option acceptable if needed.
