# Data model

Every table, every column, and why it exists. SQLite via SQLAlchemy 2.0 (typed `Mapped[]`
models in `backend/nexus/db/models/`), migrated by Alembic (`backend/nexus/db/migrations/`).

Every table has `id` (UUID string), `created_at` and `updated_at` (UTC).

*Phase 0: this page lists the planned tables (plan section 4.3). Phase 1 writes them in full
with column types and the rule each one enforces.*

| Table | Purpose | Key columns |
|---|---|---|
| `hardware_profiles` | M1 snapshot per startup | `platform`, `chip`, `total_memory_gb`, `gpu`, `backend_selected`, `recommended_config` (JSON) |
| `tasks` | A thing the user wants a specialist for | `name`, `slug`, `description`, `task_type`, `input_schema`, `output_schema`, `intake_mode`, `spec`, `status` |
| `task_examples` | Every example, whatever its origin | `task_id`, `input`, `output`, `source`, `split`, `quality_score`, `is_deleted` |
| `datasets` | A frozen snapshot used for a training run | `task_id`, `name`, `n_train`, `n_valid`, `n_held_out`, `health_report`, `path` |
| `training_runs` | One M4 job | `task_id`, `dataset_id`, `backend`, `base_model`, `precision`, `config`, `status`, `metrics`, `log_path`, `adapter_id`, `job_id` |
| `adapters` | A registered specialist | `task_id`, `name`, `version`, `base_model`, `backend`, `path`, `size_bytes`, `recipe`, `eval_summary`, `is_active` |
| `captured_traffic` | Understudy recordings | `task_id`, `provider`, `model`, `request`, `response`, `tokens_in`, `tokens_out`, `cost_usd`, `is_redacted`, `is_deleted` |
| `requests` | Dispatch log, one row per chat call | `input_preview`, `route`, `adapter_id`, `task_match_score`, `confidence`, `escalated`, `redaction_count`, `latency_ms`, `tokens_in`, `tokens_out`, `cost_usd`, `backend` |
| `evaluations` | One M8 job result | `adapter_id`, `dataset_id`, `candidate`, `metrics`, `per_example_path` |
| `policies` | M9 institutional policy | `name`, `mode`, `rules`, `is_active` |
| `audit_log` | M9 hash-chained log | `actor`, `action`, `payload`, `prev_hash`, `hash` |
| `jobs` | Every long-running job | `kind`, `status`, `progress`, `message`, `payload`, `result`, `error`, `pid` |
| `settings` | Key-value app settings | `key`, `value` (JSON) |

**Rule the schema enforces:** held-out examples are split off *before* synthesis.
`task_examples.split = held_out` is set when a task is created from user examples, and M3 never
reads rows with that split.
