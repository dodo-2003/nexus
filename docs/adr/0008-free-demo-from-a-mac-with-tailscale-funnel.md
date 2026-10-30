# ADR 0008: Free public demo from a team Mac with Tailscale Funnel

**Status:** accepted (2026-10-25). Supersedes ADR 0007 as the default. Since 2026-10-30 the
always-on default is ADR 0009 (Oracle Cloud); this Mac setup stays for presentations.

## Context

The team wants a public demo that costs nothing and needs no payment card. Every hosted option
checked in October 2026 fails one of those: Hugging Face Docker Spaces need PRO (USD 9 a month),
Fly.io needs a card, Render's free tier has 512 MB (too little for PyTorch) and may ask for a
card, Google Cloud Run and Oracle Cloud need a card. The team does own an M3 Max with 128 GB.

## Decision

Serve the demo from that Mac. `make demo-mac` (`deploy/mac-demo.sh`) builds the React app and
starts the API on `127.0.0.1:8100` with the API also serving the app (`NEXUS_FRONTEND_DIST`), the
MLX backend on Qwen2.5-0.5B-4bit, its own data folder, a generated demo key, code execution off
(`NEXUS_SANDBOX_EXECUTION=false`), mock cloud escalation, and `caffeinate` to stop sleep.
`make demo-funnel` publishes it with Tailscale Funnel, free on the personal plan, at a fixed
`https://<machine>.<tailnet>.ts.net` address that visitors open without Tailscale.

## Consequences

- Zero cost and no card, and the demo runs the real MLX backend, which is the version the
  thesis is about. No free cloud host can run MLX.
- Online only while the Mac runs it. Friends who want to work on the code use Codespaces,
  which does not depend on the Mac.
- A public server on a personal laptop: the API binds to localhost only, changes need the key,
  code execution is off, and escalation cannot spend money. The v0 sandbox must stay off in
  this mode until P9 replaces it with real isolation.
- Funnel bandwidth is capped by Tailscale; fine for demos and the viva, not for heavy traffic.
