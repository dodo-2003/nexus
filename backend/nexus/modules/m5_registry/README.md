# M5 Adapter Registry and Multi-Adapter Runtime

**Owner:** Sana Usman Wain (secondary: Tajammul Iqbal)
**Status:** v0 (Phase 2). Registry CRUD, versioning, activate, export/import zip, a runtime
with one resident base model, measured adapter swaps and an LRU of warm adapters, and a swap
benchmark endpoint. **Missing for v1:** adapter weights kept resident on the real backends
(Phase 4 wires `mlx` and `torch` swaps), memory residency reporting per adapter, signed
recipes, and the shared recipe registry (stretch objective).
**Proposal section:** "M5 - Adapter Registry and Multi-Adapter Runtime"

## What this module does

- **Registry** (`service.py`): `register` moves a training output into
  `data/adapters/<task-slug>/v<n>/`, writes `recipe.json`, and records size, base model and
  backend. `activate` marks one adapter per task as the specialist M6 routes to and warms it in
  the runtime. `export_zip` / `import_zip` move an adapter between machines; an import with no
  matching task creates a draft task from the metadata.
- **Runtime** (`runtime.py`): loads the base model once, swaps adapters per request under a
  lock, records every swap's latency (`last_swap_ms`, p50), and keeps the last `cache_size`
  adapters warm (LRU; the oldest is evicted via `backend.evict_adapter`).
- **Benchmark** (`benchmark_swap`): evict, load cold, then re-swap N times; reports cold ms,
  warm p50 and max. This is the proposal's "measured adapter-swap latency".

## Files

| File | Role |
|---|---|
| `schemas.py` | `AdapterOut`, `RuntimeOut`, `SwapBenchmarkOut`, `ImportOut`, `LoadModelIn` |
| `service.py` | `RegistryService`: list / get / register / activate / delete / export / import / benchmark |
| `runtime.py` | `Runtime`: resident base, `use_adapter`, LRU, `generate` / `stream`, `status` |
| `router.py` | `GET/POST /api/v1/adapters...`, `GET /api/v1/runtime`, `POST /api/v1/runtime/load` |
| `tests/` | Register → activate → export → import round-trip, LRU eviction, benchmark, API |

## Learning notes

- **Why one base, many adapters.** A 4-bit 0.5B base is ~400 MB; a rank-8 adapter is a few MB.
  Loading the base once and swapping adapters is what lets a laptop hold a fleet of specialists.
- **What a swap really is (MLX).** `load_adapters` wraps the base's linear layers with LoRA
  layers whose small matrices come from disk; `remove_lora_layers` unwraps them. Only the
  small matrices move; the base weights never change.
- **Why adapters are tied to a backend and base model.** The LoRA matrices are deltas on a
  specific weight layout. An adapter trained on `qwen2.5-0.5b-4bit` with `mlx` cannot be
  applied to SmolLM2 or to a 16-bit torch base.
