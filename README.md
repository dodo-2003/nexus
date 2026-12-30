# NEXUS

**On-device specialisation of small language models with privacy-preserving, confidence-routed
escalation.** Final Year Project, Department of Computer Science, Forman Christian College
University (Lahore). Team: Tajammul Iqbal, Sana Usman Wain, Hussain Gillani. Advisor: Muhammad
Rauf Butt.

NEXUS turns one open-weight small model (0.5B to 3B parameters) into a collection of
task-specialised assistants that run on hardware you already own. It solves the cold-start
problem two ways (**Understudy Mode** learns from the paid API you already use; **Blueprint
Mode** compiles a questionnaire into synthetic data), fine-tunes with **QLoRA**, hot-swaps
small adapters on one resident base model, routes every request three ways with a
**confidence dispatcher** (specialist, local generalist, cloud), redacts sensitive data before
anything is escalated, and reports results **honestly**, including the tasks it loses.

> This repository is the *sandbox*: a runnable scaffold of the whole system with every module
> present, one true end-to-end path, and documentation. It is the proposal's P1 to P3
> ("vertical slice complete") with an honest stub for every later module.

## Quickstart

**No install:** [![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/dodo-2003/nexus)
then run `make dev` in its terminal. [`docs/DEV-SETUP.md`](docs/DEV-SETUP.md) explains the
free monthly allowance.

**On your machine:**

```bash
git clone https://github.com/dodo-2003/nexus.git && cd nexus
make setup          # uv (Python 3.12) + npm deps, creates data/
make dev            # API on http://localhost:8000, web on http://localhost:5173
```

On a Mac with Apple Silicon, add real QLoRA: `make setup-mlx`. On any OS, add CPU training:
`make setup-torch`. With nothing extra installed the `mock` backend runs the whole loop in
seconds (deterministic, no downloads). Windows users who hit trouble: `docker compose up`.

## Where to go next

| I want to… | Read |
|---|---|
| Understand the project in ten minutes | [`docs/PROPOSAL.md`](docs/PROPOSAL.md) |
| See how the pieces fit | [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) |
| Find a module, its owner and its status | [`docs/MODULES.md`](docs/MODULES.md) |
| See who does what each week until the defence | [`docs/ROADMAP.md`](docs/ROADMAP.md) |
| Follow one request through the code | [`docs/CODE-TOUR.md`](docs/CODE-TOUR.md) |
| Set up my machine (Mac / Windows / Linux) | [`docs/DEV-SETUP.md`](docs/DEV-SETUP.md) |
| Call the API | [`docs/API.md`](docs/API.md) |
| Understand a word (LoRA, QLoRA, cascade, …) | [`docs/GLOSSARY.md`](docs/GLOSSARY.md) |
| Deploy the demo | [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) |
| Know what access I have, and when to ask Tajammul | [`docs/TEAM-ACCESS.md`](docs/TEAM-ACCESS.md) |
| Contribute | [`CONTRIBUTING.md`](CONTRIBUTING.md) |

## What it looks like

| Dashboard (M8) | Playground (M6 + M7) |
|---|---|
| ![Dashboard](docs/screenshots/dashboard.png) | ![Playground](docs/screenshots/playground.png) |

| Training run (M4) | Hardware (M1) |
|---|---|
| ![Training run](docs/screenshots/training-run.png) | ![Hardware](docs/screenshots/hardware.png) |

Screenshots come from `make screenshots` on the mock backend (regenerate them any time).

## Status

All nine modules exist with a v0 that does the simplest real thing; the golden path (plan
section 5) passes on `mock`, `torch` and `mlx`. [`docs/MODULES.md`](docs/MODULES.md) has the
per-module status, owner and next step.

**Live demo:** <https://nexus.tail35200a.ts.net>, running around the clock on the team's own server. The address
never changes. It runs the CPU backend on SmolLM2-135M, and changes need the password the team
shares (ask Tajammul).
[`docs/TEAM-ACCESS.md`](docs/TEAM-ACCESS.md) explains what you can and can't do there;
[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) has every hosting option.

**Getting access to the code:** the repository is private. Send Tajammul your GitHub username,
accept the invitation email from GitHub, then open the repo in Codespaces (button above) or
clone it. [`CONTRIBUTING.md`](CONTRIBUTING.md) explains how to propose a change.

Measured on the M3 Max (2026-10-22): `mlx` QLoRA on Qwen2.5-0.5B-4bit, 100 iterations in
17 s, adapter 22 MB, swap cold 9.7 ms / warm 6.8 ms; `torch` fp32 LoRA on SmolLM2-135M,
30 CPU steps in 9 s.

## Licence

Private while the FYP is in progress. The plan is MIT once the department approves publishing.
Base-model licences are recorded in `backend/nexus/ml/catalog.py`.
