# Data model

Every table, every column, and why it exists. SQLite via SQLAlchemy 2.0 (typed `Mapped[]`
models in `backend/nexus/db/models/`), migrated by Alembic (`backend/nexus/db/migrations/`).
The test `tests/test_migrations.py` proves the migrations build exactly what the models say.

Every table has `id` (UUID4 string, 36 chars), `created_at` and `updated_at` (UTC; stored
naive in SQLite and returned timezone-aware by the `UTCDateTime` type in `db/base.py`).
JSON columns are SQLite `JSON` (text), typed `dict[str, Any]` or `list[Any]` in the models.

```mermaid
erDiagram
    tasks ||--o{ task_examples : has
    tasks ||--o{ datasets : "frozen into"
    tasks ||--o{ training_runs : trains
    tasks ||--o{ adapters : "specialised by"
    datasets ||--o{ training_runs : feeds
    training_runs ||--o| adapters : produces
    adapters ||--o{ evaluations : scored
    tasks ||--o{ evaluations : scored
    jobs ||--o| training_runs : runs
    tasks o|--o{ captured_traffic : "promoted to"
```

## `hardware_profiles` (M1)

One row per API startup: what the machine looks like and what M1 decided.

| Column | Type | Why |
|---|---|---|
| `platform`, `os_version`, `chip`, `cpu_cores` | text / int | Identify the machine a run happened on |
| `total_memory_gb`, `available_memory_gb` | float | Unified memory decides the tier and the model |
| `gpu`, `gpu_memory_gb` | text / float, nullable | `apple-unified` on Macs, `NVIDIA ...` when `nvidia-smi` exists |
| `free_disk_gb` | float | Models and adapters need room |
| `tier` | text | entry / mid / bench (proposal Table 2) |
| `backend_selected`, `backends_available` | text / JSON | What `select.pick_backend` chose and could have chosen |
| `recommended_config` | JSON | base model, quant, rank, seq_len, batch, predicted peak memory |

## `tasks`, `task_examples`, `datasets` (M2, M3)

| Table | Column | Type | Why |
|---|---|---|---|
| `tasks` | `name`, `slug` (unique) | text | Human name and URL-safe id |
| | `description` | text | From the questionnaire |
| | `task_type` | text | classify / extract / rewrite / generate: decides metrics and prompts |
| | `input_schema`, `output_schema` | JSON | `{"labels": [...]}` for classify, `{"fields": [...]}` for extract |
| | `intake_mode` | text | blueprint / understudy |
| | `spec` | JSON | The compiled Blueprint questionnaire (objective, tone, edge cases, prompt) |
| | `status` | text | draft / ready / training / served |
| `task_examples` | `task_id` | FK → tasks | |
| | `input`, `output` | text | The pair |
| | `source` | text | user / captured / synthetic: provenance is never lost |
| | `split` | text | train / valid / **held_out**: see the rule below |
| | `quality_score` | float, nullable | Curation score (M3) |
| | `is_deleted` | bool | Soft delete so provenance survives |
| `datasets` | `task_id` | FK → tasks | |
| | `name`, `teacher` | text | Teacher = local / cloud / none (disclosed one-time cost) |
| | `n_train`, `n_valid`, `n_held_out` | int | Counts at freeze time |
| | `health_report` | JSON | duplicates removed, PII scrubbed, length stats, label balance, warnings |
| | `path` | text | `data/datasets/<id>/` with `train.jsonl`, `valid.jsonl` |
| | `job_id` | text, nullable | The M3 job that produced it |

**Rule the schema enforces:** held-out examples are split off *before* synthesis.
`task_examples.split = held_out` is assigned when user examples are imported (20 %, minimum
2, of the rows sent without a split), or kept as sent when a row is imported with
`"split": "held_out"` (an official test split). M3 queries exclude that split. Tests assert
held-out inputs never reach M3's seeds, `train.jsonl` or `valid.jsonl`.

## `training_runs`, `adapters` (M4, M5)

| Table | Column | Type | Why |
|---|---|---|---|
| `training_runs` | `task_id`, `dataset_id` | FK | What was trained on what |
| | `backend` | text | mlx / torch / mock |
| | `base_model` | text | Catalogue id |
| | `precision` | text | `4bit-qlora`, `bf16-lora`, `fp32-lora`, `mock`: shown on the dashboard so a CPU LoRA run is never mistaken for QLoRA |
| | `config` | JSON | rank, alpha, lr, iters, batch, seq_len, num_layers |
| | `status` | text | queued / running / succeeded / failed / cancelled |
| | `started_at`, `finished_at` | datetime | Duration |
| | `metrics` | JSON | train/valid loss curves, peak memory MB, duration s |
| | `log_path` | text | The worker's log file |
| | `adapter_id`, `job_id` | text | Links to the output and the job |
| | `error` | text, nullable | Why it failed |
| `adapters` | `task_id` | FK | |
| | `name`, `version` | text / int | `support-ticket-classifier` v3 |
| | `base_model`, `backend` | text | An adapter only works on the base and backend it was trained for |
| | `path`, `size_bytes` | text / int | `data/adapters/<slug>/v<n>/` |
| | `recipe` | JSON | Everything needed to reproduce the run (the proposal's "reproducible recipe") |
| | `eval_summary` | JSON | Latest M8 numbers vs base |
| | `is_active` | bool | The adapter M6 routes to for this task |
| | `training_run_id` | text | Provenance |

## `captured_traffic`, `requests`, `evaluations` (M2, M6, M8)

| Table | Column | Type | Why |
|---|---|---|---|
| `captured_traffic` | `task_id` | FK, nullable | Set when promoted to a task |
| | `provider`, `model` | text | Upstream host and model |
| | `request`, `response` | JSON | The recorded pair (redactable, deletable) |
| | `tokens_in`, `tokens_out`, `cost_usd` | int / float | What the user paid the provider |
| | `is_redacted`, `is_deleted` | bool | User controls (non-negotiable per the proposal) |
| `requests` | `input_preview` | text(200) | For the log table; never the full prompt |
| | `route` | text | specialist / generalist / cloud |
| | `task_id`, `adapter_id` | text | Which specialist, if any |
| | `task_match_score`, `confidence` | float | The two numbers the three-way decision used |
| | `escalated`, `escalation_refused`, `refusal_reason` | bool / bool / text | Went to the cloud / kept local, and why (`hard_local`, `budget`, `sensitivity`, `upstream: ...`) |
| | `redaction_count`, `leak_count` | int | Placeholders substituted; entities a detector still found in the outbound text (leakage) |
| | `latency_ms`, `tokens_in`, `tokens_out`, `cost_usd` | float / int | Dashboard inputs |
| | `backend`, `model` | text | Where the answer came from (`seed` marks demo rows inserted by the seed script) |
| `evaluations` | `task_id`, `adapter_id`, `dataset_id` | FK / text | What was scored |
| | `candidate` | text | base / adapter / cloud |
| | `metrics` | JSON | accuracy, macro_f1, rouge_l, field_f1, latency_p50_ms, cost_per_1k_usd, n |
| | `per_example_path` | text | JSONL with every prediction, for the "show me where it lost" view |
| | `job_id`, `notes` | text | Provenance |

## `policies`, `audit_log` (M9)

| Table | Column | Type | Why |
|---|---|---|---|
| `policies` | `name`, `mode` | text | Study / Lab |
| | `rules` | JSON | allow_code_execution, allowed_languages, max_timeout_s, network |
| | `is_active` | bool | One active policy at a time |
| `audit_log` | `seq` | int, unique | Chain order |
| | `actor`, `action`, `payload` | text / JSON | Who did what |
| | `prev_hash`, `hash` | text(64) | SHA-256 chain: `hash = sha256(seq, actor, action, payload, created_at, prev_hash)` |

## `jobs`, `settings`

| Table | Column | Type | Why |
|---|---|---|---|
| `jobs` | `kind` | text | synthesize / train / evaluate / seed / mock |
| | `status`, `progress`, `message` | text / float / text | What the UI shows |
| | `payload`, `result`, `error` | JSON / JSON / text | Input, output, failure |
| | `pid`, `log_path` | int / text | Subprocess workers; log file |
| | `started_at`, `finished_at`, `cancel_requested` | datetime / bool | |
| `settings` | `key` (unique), `value` | text / JSON | `value` is always `{"value": ...}`; keys ending in `_key` are secrets and are masked by the API |
