# ADR 0009: Always-on free demo on Oracle Cloud Always Free

**Status:** accepted (2026-10-30). Supersedes ADR 0008 as the default public demo; the Mac demo
stays for presentations.

## Context

The team wants the demo free and reachable all day, not only while a laptop is awake. Of the
hosts checked in October 2026, only Oracle Cloud's Always Free tier is free, always on and big
enough for the PyTorch backend: an Ampere ARM server with up to 2 OCPUs and 12 GB of memory
(Oracle halved the limit in mid-2026), plus a persistent boot disk. Sign-up asks for a card for
identity checks; nothing is charged inside the free limits.

## Decision

Run one container on an Always Free `VM.Standard.A1.Flex` instance with Ubuntu 24.04.
`deploy/server/Dockerfile` builds the React app and the API with CPU PyTorch into one image
that serves both. `deploy/server/compose.yml` runs it with `restart: unless-stopped`, a
health check and `/opt/nexus/data` as the persistent data folder, bound to `127.0.0.1:8100`.
Tailscale Funnel on the server publishes it at `https://nexus.<tailnet>.ts.net`, so no app port
is opened to the internet and no domain is needed. A team Mac drives everything over SSH with
`deploy/server/oracle.sh` (`make oracle-*`): `bootstrap` installs Docker and Tailscale once,
`deploy` copies the code with `rsync` and rebuilds on the server.

## Consequences

- Free and always on, with a database that survives restarts, unlike the Hugging Face and
  Render free tiers.
- The server never holds GitHub credentials, because the code arrives from a team Mac. The
  cost is that deploys are manual (`make oracle-deploy`) until CI is given an SSH key.
- CPU only: the demo runs SmolLM2-135M on the `torch` backend; real MLX numbers still come from
  the Mac (ADR 0008).
- Oracle may reclaim Always Free instances that stay almost idle for a week, and creating A1
  instances can fail with "Out of host capacity" in busy regions. Both are documented in
  `DEPLOYMENT.md` with what to do.
- Same safety settings as the other demos: demo key for changes, code execution off, mock cloud
  escalation.
