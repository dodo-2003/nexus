# Modules: where each proposal module lives, who owns it, and its status

Status values: **stub** (package and README only), **v0** (simplest honest implementation,
golden path works), **v1** (the proposal's full version). "Next step" is the proposal milestone
that upgrades it. Owners are from the proposal's work-division table.

| Module | Package | Owner (secondary) | Status | Next step |
|---|---|---|---|---|
| M1 Hardware Autopilot | `backend/nexus/modules/m1_autopilot/` | Sana (Tajammul) | v0 | Profile, tiers, documented feasibility formula, recommend, what-if. Next (P1 gate): validate the predictor on a 16 GB laptop |
| M2 Data Acquisition | `backend/nexus/modules/m2_acquisition/` | Hussain (Sana) | v0 (Blueprint) | Tasks CRUD, JSON/JSONL/CSV import, held-out reservation (20 %, min 2, hash-stable), questionnaire compiler. Phase 6: Understudy proxy |
| M3 Synthetic Data Engine | `backend/nexus/modules/m3_synthetic/` | Hussain (Sana) | v0 | Local teacher loop (mock template teacher), curation (PII, format, near-dup incl. held-out, length, label cap), health report, JSONL. Next: cloud teacher (Phase 5), example quality scoring |
| M4 Training Engine | `backend/nexus/modules/m4_training/` | Sana (Tajammul) | v0 | Subprocess worker, mlx QLoRA / torch LoRA / mock, live loss and memory, cancel, recipe, auto-register, laptop manners. Next: checkpoint and resume, LR schedules, thermal awareness |
| M5 Registry and Runtime | `backend/nexus/modules/m5_registry/` | Sana (Tajammul) | v0 | Registry CRUD + versions, activate, export/import zip, runtime with LRU and measured swaps, swap benchmark. Next: real-backend swaps (Phase 4), memory residency per adapter |
| M6 Confidence Dispatcher | `backend/nexus/modules/m6_dispatcher/` | Tajammul (Hussain) | v0 | TF-IDF + logistic-regression task classifier with a background class, log-prob confidence gate (signal registry), three-way route, manual override, budget, hard-local, mock and OpenAI-compatible cloud clients, request log, preview, precision/recall. Next (P7): compare signals, Pareto analysis |
| M7 Privacy Firewall | `backend/nexus/modules/m7_privacy/` | Tajammul (Hussain) | v0 | Detectors, consistent placeholder map, redact / rehydrate, sensitivity refusal, leak counting on every outbound payload, stats. Next (P8): NER (Presidio/spaCy), leakage evaluation on a labelled corpus |
| M8 Evaluation and Dashboard | `backend/nexus/modules/m8_evaluation/` | Tajammul (Hussain) | stub | Phase 6: metrics, eval job, cost model, summary |
| M9 Sandbox, Policy, Audit | `backend/nexus/modules/m9_sandbox/` | Hussain (Tajammul) | stub | Phase 6: subprocess executor, policy modes, hash chain |
| Core (jobs, events, errors, security) | `backend/nexus/core/` | Tajammul | v0 | Job rows + thread/subprocess runner + SSE + API-key gate + settings store. Next: job persistence across restarts (P11) |
| ML backends and catalogue | `backend/nexus/ml/` | Sana (Tajammul) | v0 | mock, torch (transformers + PEFT) and mlx (mlx-lm) backends: generation with log-probs, adapter swap with a warm cache, training. Next: token streaming on torch, MPS, DoRA |
| Database | `backend/nexus/db/` | Tajammul | v0 | All 13 tables + initial Alembic migration; a test proves models and migrations match |
| Web UI shell | `frontend/src/` | Sana / Tajammul (Hussain) | v0 | Hardware, Adapters, Settings, Tasks, Datasets, Training, Playground (route chip, confidence meter, redaction diff, dispatch log) pages live |

## Where each promised number is produced

| Number the proposal promises | Produced by | Stored in |
|---|---|---|
| Adapter swap latency | `m5_registry/runtime.py`, `POST /api/v1/adapters/{id}/benchmark-swap` | `GET /api/v1/runtime` (`last_swap_ms`, `swap_p50_ms`) |
| Peak training memory, duration | `m4_training/worker.py` (RSS on torch, `mx.get_peak_memory` on mlx) | `training_runs.metrics`, `recipe.json` |
| Routing precision / recall | `m6_dispatcher/service.py` `precision_report` (held-out examples + background) | `GET /api/v1/dispatch/precision`, dashboard summary |
| Local share of traffic | `requests.route` aggregate | `GET /api/v1/requests`, dashboard summary |
| Cost per 1k requests (local vs cloud) | `m8_evaluation/cost.py` | `evaluations.metrics`, dashboard |
| Leakage rate | `m7_privacy.service.leaks_in` on every outbound payload, stored as `requests.leak_count` | `GET /api/v1/privacy/stats` |
| Base vs adapter quality (incl. losses) | `m8_evaluation` eval job | `evaluations` rows, Adapters page |

## Build phases (from the plan) and what each delivered

| Phase | Scope | Done |
|---|---|---|
| 0 | Repo bootstrap: layout, tooling, CI, docs skeleton, placeholder pages | yes |
| 1 | Backend core: config, DB + migration, jobs + SSE, errors, mock backend, catalogue, chat pass-through | yes |
| 2 | M1 autopilot, M5 registry/runtime, settings; Hardware / Adapters / Settings pages | yes |
| 3 | Tasks, M2 Blueprint, M3 synthetic, datasets; Tasks / Datasets pages | yes |
| 4 | M4 training on mock, torch, mlx; Training page | yes |
| 5 | M6 dispatcher, M7 privacy, request log; Playground | yes |
| 6 | M8 evaluation + dashboard, M2 Understudy proxy, M9 sandbox, e2e test, seed script | |
| 7 | Deploy (Fly + Cloudflare), docs finished, hand-over | |
