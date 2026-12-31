# Code tour: the golden path, file by file

The golden path (plan section 5) is the one end-to-end slice that must always work: profile the
machine, create a task, synthesise data, train an adapter, register it, serve a request through
the dispatcher with redaction, evaluate, and govern. This page follows it through the code with
links. `backend/scripts/golden_path.py` automates the same steps against a live API.

*Phase 0: the shell exists; the steps below are filled in as each phase lands. Links to files
that do not exist yet are marked (Phase N).*

## 0. The shell

- [`backend/nexus/main.py`](../backend/nexus/main.py): `create_app()` builds the FastAPI app and
  runs the startup sequence in `lifespan`.
- [`backend/nexus/config.py`](../backend/nexus/config.py): every `NEXUS_*` setting, documented.
- [`backend/nexus/api/router.py`](../backend/nexus/api/router.py): where every router is mounted;
  the health endpoint lives here.
- [`frontend/src/main.tsx`](../frontend/src/main.tsx) → [`routes.tsx`](../frontend/src/routes.tsx)
  → [`App.tsx`](../frontend/src/App.tsx): React root, one entry per page, the sidebar shell.
- [`frontend/src/api/client.ts`](../frontend/src/api/client.ts): the typed client; the types in
  `schema.d.ts` are generated from the backend by `make types`.

### Under the shell (Phase 1)

- [`backend/nexus/db/base.py`](../backend/nexus/db/base.py) and
  [`db/models/`](../backend/nexus/db/models/): every table, one file per group;
  [`db/engine.py`](../backend/nexus/db/engine.py) runs the Alembic migrations at startup.
- [`backend/nexus/core/jobs.py`](../backend/nexus/core/jobs.py): the job runner (threads for
  short jobs, a subprocess for training); [`core/events.py`](../backend/nexus/core/events.py)
  fans progress out to [`api/events.py`](../backend/nexus/api/events.py), the SSE endpoint.
- [`backend/nexus/core/errors.py`](../backend/nexus/core/errors.py): every error has a stable
  `code`; [`core/security.py`](../backend/nexus/core/security.py): the demo API-key gate.
- [`backend/nexus/ml/backends/base.py`](../backend/nexus/ml/backends/base.py): the two
  Protocols; [`mock_backend.py`](../backend/nexus/ml/backends/mock_backend.py): the test double
  (read its docstring for the deliberate "loses sometimes" rule);
  [`select.py`](../backend/nexus/ml/backends/select.py): picks mlx / torch / mock.
- [`backend/nexus/ml/catalog.py`](../backend/nexus/ml/catalog.py): the base-model catalogue
  with licences and memory estimates.
- [`backend/nexus/modules/m5_registry/runtime.py`](../backend/nexus/modules/m5_registry/runtime.py):
  the resident base model and adapter swaps (with timing).
- [`backend/nexus/api/openai_compat.py`](../backend/nexus/api/openai_compat.py): the
  OpenAI-shaped endpoint; in Phase 1 it passes straight to the runtime's generalist.

## 1. Start (M1 + M5)

`make dev` runs `uvicorn nexus.main:app`. In
[`main.py`](../backend/nexus/main.py)'s `lifespan`:

1. [`db/engine.py`](../backend/nexus/db/engine.py) `init_db` applies the migrations.
2. [`core/events.py`](../backend/nexus/core/events.py) and
   [`core/jobs.py`](../backend/nexus/core/jobs.py) are created and bound to the event loop.
3. [`m1_autopilot/service.py`](../backend/nexus/modules/m1_autopilot/service.py)
   `profile_on_startup` probes the machine (`probe_hardware`), assigns the tier (`tier_for`),
   runs the feasibility formula for every catalogue model (`predict_feasibility`) and stores a
   `hardware_profiles` row with the recommendation (`recommend`).
4. [`ml/backends/select.py`](../backend/nexus/ml/backends/select.py) `resolve_backend_name`
   turns `NEXUS_BACKEND=auto` into `mlx` / `torch` / `mock`;
   [`ml/catalog.py`](../backend/nexus/ml/catalog.py) `default_model_id(backend, tier)` names
   the base model.
5. [`m5_registry/runtime.py`](../backend/nexus/modules/m5_registry/runtime.py) `Runtime`
   loads it once (`load_base`), ready to swap adapters (`use_adapter`, timed, with an LRU).

`GET /api/v1/health` ([`api/router.py`](../backend/nexus/api/router.py)) reports all of this;
the sidebar's [`BackendBadge`](../frontend/src/components/shared/BackendBadge.tsx) polls it. The
[Hardware page](../frontend/src/pages/hardware/HardwarePage.tsx) shows the profile and lets you
ask "will model X fit?" ([`FitChecker.tsx`](../frontend/src/pages/hardware/FitChecker.tsx) →
`POST /api/v1/hardware/recommend`). The [Adapters page](../frontend/src/pages/adapters/AdaptersPage.tsx)
shows the registry and the [runtime panel](../frontend/src/pages/adapters/RuntimePanel.tsx) with
swap latency.
## 2. Create a task (M2 Blueprint)

The [task wizard](../frontend/src/pages/tasks/TaskWizardPage.tsx) collects the questionnaire
and calls `POST /api/v1/tasks/blueprint`
([`m2_acquisition/router.py`](../backend/nexus/modules/m2_acquisition/router.py)).
[`BlueprintCompiler.compile`](../backend/nexus/modules/m2_acquisition/service.py) turns it into
`Task.spec` (a system prompt for the specialist and a generation prompt for the teacher);
`TaskService.create` stores the task and calls `add_examples`, where `held_out_count` and
`choose_held_out` reserve two of the eight examples **before anything else happens**. The
[task detail page](../frontend/src/pages/tasks/TaskDetailPage.tsx) shows the split badges.

## 3. Synthesise (M3)

The [Datasets page](../frontend/src/pages/datasets/DatasetsPage.tsx) posts to
`POST /api/v1/datasets/generate` ([`m3_synthetic/router.py`](../backend/nexus/modules/m3_synthetic/router.py)),
which creates a job and starts [`SyntheticService.run`](../backend/nexus/modules/m3_synthetic/service.py)
in a worker thread. It reads the seeds with `split != "held_out"`, asks the teacher
(the mock's [`synthesize_examples`](../backend/nexus/ml/backends/mock_backend.py), or a real
backend through the generation prompt), runs [`curate`](../backend/nexus/modules/m3_synthetic/curation.py)
(PII scrub via [`m7_privacy/detectors.py`](../backend/nexus/modules/m7_privacy/detectors.py),
format, duplicates including near copies of held-out inputs, lengths, label cap), stores
synthetic rows, splits by hash, writes `train.jsonl` / `valid.jsonl`, and records the health
report on the `datasets` row. Progress reaches the page through
[`useJobEvents`](../frontend/src/api/hooks/useJobs.ts) and [`JobProgress`](../frontend/src/components/shared/JobProgress.tsx).
## 4. Train (M4)

The [Training page](../frontend/src/pages/training/TrainingPage.tsx) posts to
`POST /api/v1/training/runs` ([`m4_training/router.py`](../backend/nexus/modules/m4_training/router.py)).
[`TrainingService.start`](../backend/nexus/modules/m4_training/service.py) builds the config
from M1's preset (`preset_for`) and the request, caps it with `NEXUS_MAX_TRAIN_STEPS`, writes a
`training_runs` row and a job, and calls `JobRunner.start_subprocess` with
`python -m nexus.modules.m4_training.worker --run-id ...`.

[`worker.py`](../backend/nexus/modules/m4_training/worker.py) lowers its priority, pauses on
battery, picks the backend with [`select.pick_backend`](../backend/nexus/ml/backends/select.py)
and calls `backend.train(config, on_progress, should_stop)`:

- [`mlx_backend.py`](../backend/nexus/ml/backends/mlx_backend.py): `linear_to_lora_layers` on
  the 4-bit base, then `mlx_lm.tuner.trainer.train` with a callback (QLoRA, `4bit-qlora`).
- [`torch_backend.py`](../backend/nexus/ml/backends/torch_backend.py): PEFT `LoraConfig` on
  q/k/v/o, a short AdamW loop with prompt-masked labels (`fp32-lora` on CPU).
- [`mock_backend.py`](../backend/nexus/ml/backends/mock_backend.py): a keyword table and a
  fake decreasing loss.

Every step the worker prints an `@@nexus {...}` line; the runner turns it into an SSE event
and the [run page](../frontend/src/pages/training/TrainingRunPage.tsx) draws it with
[`LossChart`](../frontend/src/components/charts/LossChart.tsx). Cancel is
`POST .../cancel` → SIGTERM → `should_stop()` → `TrainingCancelled`.

## 5. Register (M5)

When `train` returns, the worker writes `recipe.json` and calls
[`RegistryService.register`](../backend/nexus/modules/m5_registry/service.py), which moves the
adapter to `data/adapters/<task-slug>/v<n>/`, records size, base model, backend and precision,
and activates it. The [Adapters page](../frontend/src/pages/adapters/AdaptersPage.tsx) shows it;
"Benchmark swap" calls `POST /api/v1/adapters/{id}/benchmark-swap`, which the
[runtime](../backend/nexus/modules/m5_registry/runtime.py) answers by evicting, loading cold and
re-swapping warm, timing each (`use_adapter`).
## 6. Serve (M6 + M7)

The [Playground](../frontend/src/pages/playground/PlaygroundPage.tsx) posts to
`POST /v1/chat/completions` ([`api/openai_compat.py`](../backend/nexus/api/openai_compat.py)),
which hands the request to
[`DispatcherService.complete`](../backend/nexus/modules/m6_dispatcher/service.py):

1. [`TaskClassifier.predict`](../backend/nexus/modules/m6_dispatcher/classifier.py) says
   "support-ticket-classifier, 0.9" (or "none"); above `task_match_threshold` and with an
   active adapter, the route is **specialist** and the task's system prompt is prepended.
2. The [runtime](../backend/nexus/modules/m5_registry/runtime.py) generates with that
   adapter (swapping it in, timed) or with the base model (**generalist**).
3. The [confidence signal](../backend/nexus/modules/m6_dispatcher/signals.py) (v0: mean token
   log-prob) is compared with `confidence_threshold`.
4. If unsure and allowed (not hard-local, budget left), M7's
   [`redact`](../backend/nexus/modules/m7_privacy/service.py) turns the conversation into
   placeholders, `escalation_allowed` applies the sensitivity threshold, `leaks_in` counts
   what a detector still finds, the [cloud client](../backend/nexus/modules/m6_dispatcher/cloud.py)
   answers, and `rehydrate` restores the originals: route **cloud**.
5. A `requests` row is written; the reply's `x_nexus` block carries every number, which the
   [`RouteChip`](../frontend/src/components/shared/RouteChip.tsx),
   [`ConfidenceMeter`](../frontend/src/components/shared/ConfidenceMeter.tsx) and
   [`RedactionDiff`](../frontend/src/components/shared/RedactionDiff.tsx) render.
## 7. Evaluate (M8)

"Evaluate" on the [Adapters page](../frontend/src/pages/adapters/AdaptersPage.tsx) posts to
`POST /api/v1/evaluations` ([`m8_evaluation/router.py`](../backend/nexus/modules/m8_evaluation/router.py)).
[`EvaluationService.run`](../backend/nexus/modules/m8_evaluation/service.py) reads the task's
**held-out** examples, answers each with the base model and with the adapter (and optionally
the cloud through M7), scores them with [`metrics.py`](../backend/nexus/modules/m8_evaluation/metrics.py)
(accuracy and macro-F1 for classification), prices them with [`cost.py`](../backend/nexus/modules/m8_evaluation/cost.py),
writes a per-example JSONL and one `evaluations` row per candidate, and stores the adapter's
`eval_summary` with the delta, negative when the adapter lost. [`dashboard.py`](../backend/nexus/modules/m8_evaluation/dashboard.py)
aggregates everything for the [Dashboard](../frontend/src/pages/dashboard/DashboardPage.tsx)
and its three charts in [`components/charts/`](../frontend/src/components/charts/).

## 8. Govern (M9)

On the [Sandbox & Policy page](../frontend/src/pages/sandbox/SandboxPage.tsx) "Activate" on
Lab Mode calls `POST /api/v1/policies/{id}/activate`
([`m9_sandbox/router.py`](../backend/nexus/modules/m9_sandbox/router.py)); "Run" posts to
`POST /api/v1/sandbox/execute`, where [`SandboxService.execute`](../backend/nexus/modules/m9_sandbox/service.py)
checks the active policy, runs the code through [`executor.py`](../backend/nexus/modules/m9_sandbox/executor.py)
(`execute_in_container`: a locked-down Docker container, when `NEXUS_SANDBOX_ISOLATION` and the
host allow it; otherwise `execute`: a child Python with sockets disabled, a stripped
environment, a timeout and output caps), and appends an audit row, recording which `isolation`
ran it, whose hash covers the previous row's hash. "Verify chain" calls
`GET /api/v1/audit/verify` (`AuditService.verify`), which recomputes every hash from the first
row; the M9 test edits a row in SQL and checks the first bad sequence number is reported.

## Along the way: Understudy Mode (M2)

Any app pointed at `http://localhost:8000/proxy/v1` goes through
[`api/proxy.py`](../backend/nexus/api/proxy.py) to the provider; with capture on,
[`UnderstudyService.record`](../backend/nexus/modules/m2_acquisition/understudy.py) stores the
pair, and the [Understudy page](../frontend/src/pages/understudy/UnderstudyPage.tsx) lets you
inspect, redact, delete or promote it into a task (step 2 again, with `source=captured`).
