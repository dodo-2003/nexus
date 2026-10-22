# ADR 0003: Pluggable ML backends (mlx, torch, mock) behind two Protocols

**Status:** accepted (2026-10-22)

## Context

The proposal's training path is MLX on Apple Silicon. The team has mixed machines (Macs,
Windows, Linux), CI runs on Linux, the cloud demo has no Apple Silicon, and tests must not
download models.

## Decision

`ml/backends/base.py` defines `InferenceBackend` and `TrainingBackend` Protocols. Three
implementations: `mlx` (real QLoRA on a 4-bit base), `torch` (PEFT LoRA on CPU/CUDA),
`mock` (deterministic, no downloads). `select.pick_backend()` chooses by preference and
hardware; M1 calls it at startup.

## Consequences

- Everyone can run the full loop locally; CI is green on Linux; tests take milliseconds.
- The honest difference between QLoRA (mlx) and plain LoRA (torch) is recorded per run as
  `backend` and `precision` and shown on the dashboard.
- All `mlx_lm` calls live in one file so a version bump touches one place (the version is
  pinned in `pyproject.toml`).
- Cost: three code paths to keep in step; the Protocol tests run against all three.
