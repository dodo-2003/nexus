# M1 Hardware Autopilot

**Owner:** Sana Usman Wain (secondary: Tajammul Iqbal)
**Status:** v0 (Phase 2). Profiles the machine, assigns a tier, predicts feasibility with a
documented formula, recommends a model and preset. **Missing for v1:** validation of the
predictor against real runs on an entry-tier laptop (the P1 gate criterion), thermal and
battery awareness beyond the training worker's pause-on-battery, disk-space checks before
downloads.
**Proposal section:** "M1 - Hardware Autopilot"

## What this module does

Reads unified memory, chip, GPU and free disk (`probe_hardware`), maps memory to the
proposal's tiers (`tier_for`: entry < 24 GB, mid < 96 GB, bench otherwise), and for every
catalogue model applies the feasibility formula below to say **fits / fits slowly / does not
fit** and roughly how many minutes a training run takes. `recommend` picks the largest model
that fits (torch is pinned to SmolLM2-135M so CPU runs stay minutes). At startup
`AutopilotService.profile_on_startup` stores a `hardware_profiles` row; `main.py` uses the
recommendation to choose the base model when `NEXUS_MODEL` is unset.

## The formula (so it can be validated)

```
peak_gb     = 1.2 * (weights + lora_state + activations + 0.5)
weights     = params_b * quant_bits / 8                      # 4-bit on mlx, 16-bit on torch
lora_state  = 2 * rank * hidden * 4 * num_layers * 4 B / 1e9  # q,k,v,o LoRA + Adam state
activations = batch * seq_len * num_layers * 34 * hidden / 1e9
fits        = peak <= 0.9 * available ; fits_slowly = peak <= 0.9 * (total - 2 GB OS reserve) ; else does_not_fit
minutes     = iters * batch * seq_len / tokens_per_second / 60
```

`tokens_per_second` is a placeholder table in `service.py` (per backend and tier, scaled by
model size). **Replace it with measured numbers**: every `training_runs.metrics` row records
real duration and peak memory, so the first validation runs on a 16 GB laptop are the obvious
first task for this module.

## Files

| File | Role |
|---|---|
| `schemas.py` | `HardwareProfileOut`, `RecommendIn`, `RecommendationOut`, `FeasibilityOut`, `CatalogModelOut` |
| `service.py` | `probe_hardware`, `tier_for`, `preset_for`, `predict_feasibility`, `recommend`, `AutopilotService` |
| `router.py` | `GET /api/v1/hardware/profile`, `POST /api/v1/hardware/recommend`, `GET /api/v1/hardware/models` |
| `tests/` | Tier mapping, fixture machines (16 GB laptop, 128 GB bench), what-if overrides, API |

## Learning notes

- **Why memory decides everything.** A 4-bit 3B model needs about 1.5 GB resident, but
  *training* adds optimizer state and activations that scale with batch × sequence length.
  The formula shows which knob to turn when a run does not fit: usually `seq_len` or `batch`.
- **Why the torch backend trains in 16-bit.** 4-bit training (QLoRA) needs `bitsandbytes`,
  which is CUDA-only in practice. On CPU we do plain LoRA on bf16/fp32 weights, so the
  predictor uses 16 bits for torch even when the catalogue entry is a 4-bit model.
- **Why "refuse or downgrade" matters.** The proposal's point: a run that dies after two hours
  with an out-of-memory error is how most first fine-tunes end. Predicting beforehand is the
  whole job of this module.
