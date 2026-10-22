# M4 QLoRA Training Engine

**Owner:** Sana Usman Wain (secondary: Tajammul Iqbal)
**Status:** v0 (Phase 4). Subprocess worker, three backends (`mlx` QLoRA on a 4-bit base,
`torch` LoRA on CPU/CUDA, `mock`), live progress, loss curves, peak memory, cancel, recipe,
automatic registration in M5, laptop manners (lower priority, pause on battery).
**Missing for v1:** checkpointing and resumption, thermal awareness, learning-rate schedules,
gradient checkpointing for long sequences, DoRA / rank search, and the data-efficiency curve.
**Proposal section:** "M4 - QLoRA Training Engine"

## What this module does

`POST /api/v1/training/runs` → `TrainingService.start` builds the config from M1's preset for
the machine's tier (`preset_for`), applies overrides and the `NEXUS_MAX_TRAIN_STEPS` cap, writes
a `training_runs` row, and starts **`worker.py` as a subprocess** through the job runner. The
worker prints `@@nexus {...}` lines (progress, step, losses, peak memory) which the runner turns
into SSE events and flushes to `training_runs.metrics` every few steps. On success it writes
`recipe.json` and calls `RegistryService.register`, which moves the adapter to
`data/adapters/<task-slug>/v<n>/` and activates it. Cancel sends SIGTERM; the backend's loop
checks `should_stop()` every step; SIGKILL follows after two seconds.

## Backends and what "precision" means

| Backend | What trains | Label | Where |
|---|---|---|---|
| `mlx` | LoRA on a pre-quantised 4-bit base (`mlx-community/...-4bit`): **QLoRA** | `4bit-qlora` | Apple Silicon |
| `torch` | LoRA on bf16 (CUDA) or fp32 (CPU) weights: plain LoRA | `bf16-lora` / `fp32-lora` | any OS |
| `mock` | A keyword table; fake decreasing loss | `mock` | tests, CI |

The label is stored on every run and adapter and shown in the UI, so a CPU run is never
mistaken for the QLoRA path the thesis is about.

## Files

| File | Role |
|---|---|
| `schemas.py` | `TrainingRunIn` (task, dataset, base model, preset or overrides), `TrainingRunOut` |
| `service.py` | `TrainingService`: build config, start subprocess, list / get / cancel / log, reconcile on boot |
| `worker.py` | The subprocess entrypoint: laptop manners, train, recipe, register, update the run |
| `router.py` | `POST/GET /api/v1/training/runs`, `GET .../{id}`, `POST .../{id}/cancel`, `GET .../{id}/log` |
| `../../ml/backends/{mlx,torch,mock}_backend.py` | The `train()` implementations |
| `tests/` | Mock run end to end through the API, cancel within two seconds, config building; `torch` and `mlx` marked tests on the real backends |

## Learning notes

- **What a LoRA rank is.** Each adapted weight matrix W gets a delta B·A where A is r×d and B is
  d×r. With r = 8 on a 0.5B model that is a few million trainable parameters instead of 500M.
- **Why a subprocess.** Training allocates a lot of memory and can take minutes. A separate
  process keeps the API responsive, makes cancel a reliable `kill`, and frees memory fully.
- **Why pause on battery.** The proposal promises a training engine with "behaviour appropriate
  to a laptop". Draining someone's battery during a lecture would be the opposite.
- **Reading the recipe.** `recipe.json` next to every adapter lists the base model, data, every
  hyper-parameter, the backend, the precision label and the final losses: everything needed to
  reproduce the run on another machine.
