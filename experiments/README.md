# Experiments: `make bench`

One command produces every number (roadmap rule 2). `make bench` takes one config from this
folder and one benchmark pack. It runs import → synthesise → train → evaluate on a fresh NEXUS
app with its own data folder and database, then writes `results/<date>-<name>/`. If a number is
in the thesis or the paper, it came from a `results/` folder made this way.

The runner lives in `backend/nexus/experiments/`. Its tests are `backend/tests/test_experiments.py`.

## Run it

```bash
make bench CONFIG=experiments/tiny-mock.yaml            # smoke test: seconds, free, any machine
make bench CONFIG=experiments/tiny-mock.yaml DRY_RUN=1  # print the plan and the cost quote only
make bench CONFIG=experiments/banking77-mock.yaml       # Week 1 Friday check (needs the pack)
make bench CONFIG=experiments/banking77-qwen05-mlx.yaml # Week 2 P2 run and pilot (see below)
make bench CONFIG=experiments/banking77-teacher-check.yaml # Week 2 M3 check: 3 seeds per label
make bench CONFIG=experiments/banking77-qwen05-mlx-iters500.yaml # pilot variant: 500 iterations
make bench CONFIG=experiments/<paid>.yaml YES=1         # allow steps that spend money
```

Without `make`:

```bash
cd backend && uv run python -m nexus.experiments run /abs/path/experiments/x.yaml \
    [--dry-run] [--yes] [--out DIR] [--data-dir DIR]
```

`make bench` passes the config as an absolute path because `uv` runs from `backend/`. With the
direct command, relative paths are resolved from the current folder.

| Flag | Meaning |
|---|---|
| `--dry-run` / `DRY_RUN=1` | Print the plan, the held-out source and the cost quote, then stop. Nothing is created or started. |
| `--yes` / `YES=1` | Allow paid steps. Without it, a run with any paid step prints the quote and the exact command to re-run, then exits with code 3. |
| `--out DIR` | Write results here instead of `results/<date>-<name>/`. It must be an empty folder or missing. |
| `--data-dir DIR` | Use this data folder instead of `data/bench-<name>-<UTC time>/`. It must be an empty folder or missing. |

Exit codes of the python command: **0** done; **1** a step failed while running (a job failed
or timed out, or an API call was rejected); **2** invalid config or pack, a paid step without
prices, a missing API feature or key, or an output folder that is not empty (nothing was
started); **3** the run has paid steps and needs `--yes`.

Through `make bench`, any failure makes `make` itself exit with **2**. Its last line,
`make: *** [bench] Error N`, shows the runner's real code. Scripts and CI that need to tell
"needs `--yes`" (3) from "a step failed" (1) should call the python command directly.

## What a run does

1. Loads and checks the config and the pack. A missing pack stops the run here, printing the
   `fetch.py` command to run. Pool rows whose input is also in `test.jsonl` are dropped. With
   `pool.max_rows` it then samples that many pool rows. With `training.adapter_zip` it reads
   the zip and checks its backend (and base model) here.
2. Builds `Settings` for a fresh data folder (`data/` is git-ignored) with its own SQLite file,
   runs the real migrations, and creates the app. It reads the app's OpenAPI schema to detect
   features (see "Held-out set").
3. Prints the plan, the held-out rows M8 is expected to score, and the cost quote. It stops
   here on `--dry-run`, or when a paid run has no `--yes`.
4. Checks the backend, the API features and keys the config needs, and that the output
   folders are free. It then creates the results folder, so a clash fails before any job
   starts. If the run fails later, the folder is removed again (only if it is still empty and
   this run created it).
5. Drives the real HTTP API in-process: httpx over the app's ASGI transport, inside the app's
   lifespan, as `backend/conftest.py` does. Jobs and the training worker subprocess behave as
   they do under uvicorn. Each job is polled like `scripts/golden_path.py`, with a timeout.
   - `GET /api/v1/health` and `GET /api/v1/hardware/profile`. The base model must have loaded.
   - `POST /api/v1/tasks/blueprint` with `task.json` and the first pool rows (see "Pack format").
   - `POST /api/v1/tasks/{id}/examples` with the rest of `pool.jsonl`. When the API keeps a
     per-row split, every row is sent with `split: train`. Otherwise M2 reserves its own 20 %
     held-out from the batch.
   - The held-out set (see below). When `test.jsonl` is imported, the runner lists the task's
     held-out rows (`GET /api/v1/tasks/{id}/examples?split=held_out`) and keeps the ids of the
     official test rows for M8: all of them, or a seeded stratified sample of
     `evaluation.max_examples`.
   - `PATCH /api/v1/settings` for the cloud candidate's client and prices (only when `cloud`
     is a candidate) and for the `energy` tariff and wattage (when the config sets them). Then
     `GET /api/v1/settings`: the effective settings M8 will read, recorded in
     `resolved_config.json`.
   - `POST /api/v1/datasets/generate` (M3), then `GET /api/v1/datasets/{id}`.
   - `POST /api/v1/training/runs` (M4), then the run and its adapter. Sana's headless training
     CLI (`python -m nexus.modules.m4_training.cli`, Week 1) can replace this step later.
   - Or, with `training.adapter_zip`, `POST /api/v1/adapters/import` (M5) instead of both M3
     and M4: an adapter trained elsewhere (Kaggle, Sana's CLI) is registered on this run's
     task. Its base model must be the run's base model.
   - `POST /api/v1/evaluations` (M8) with every candidate, plus `example_ids` (the selected
     official test rows) when there are any, then each evaluation row. The runner reads M8's
     per-example files to measure `heldout_source` (see "Held-out set").
6. Writes `results/`. The data folder is kept and printed; it is safe to delete. A failed run
   keeps the data folder too, for inspection.

## Config reference

Unknown keys are errors, so a typo never falls back silently to a default. Each section maps
onto the API it feeds, and only fields that API accepts are sent.

| Field | Default | Meaning |
|---|---|---|
| `name` | required | Lower-case slug (`a-z`, `0-9`, `-`). Names the results and data folders. |
| `description` | `""` | One line for people. |
| `pack` | required | Pack folder, relative to the repo root (or absolute). |
| `backend` | required | `mock`, `torch` or `mlx`. It must be installed (`make setup-torch` / `make setup-mlx`). |
| `model` | M1's pick | A catalogue id with weights for `backend` (`backend/nexus/ml/catalog.py`). Serves as the resident base model and the training base. |
| `seed` | `42` | Sent to M3 (`GenerateIn.seed`) and M4 (`TrainingRunIn.seed`). Also seeds the `pool.max_rows` sample. It does **not** seed the held-out selection (`evaluation.heldout_seed` does), so runs that differ only in `seed` score the same test rows. |
| `pool.max_rows` | whole pool | Import a sample of this many pool rows (at least 5): the logged-data size N of research plan E1. Classify pools are sampled per label in proportion, with at least one row per label when N allows; other pools uniformly. Rows keep their file order, and the same seed gives the same sample. The sample is drawn after the rows that repeat a test input are dropped. When the official test split is imported, all N rows train except the few of the 20 Blueprint examples M2 reserves; otherwise M2 holds out about 20 % of them. The label list stays the whole pool's, and the pack hashes still name the full files. |
| `pool.per_label` | unset | Classify only, instead of `max_rows`: import a seeded sample of this many pool rows of every label (a label with fewer keeps all of its rows, and a note says how many were short). For checks phrased per class, such as M3's "3 seeds per label" (`banking77-teacher-check.yaml`): a proportional `max_rows` sample of an imbalanced pool gives some labels fewer. |
| `synthesis.teacher` | `local` | `local`: the resident model of this run (the mock uses templates). `endpoint`: an OpenAI-compatible teacher (M3's endpoint teacher). On a checkout whose M3 has no endpoint teacher, the run stops before anything starts and says so. |
| `synthesis.target_size` | `60` | Synthetic examples wanted (5–5000). M3 asks for 25 % more and curates. |
| `synthesis.valid_fraction` | `0.15` | Validation share of the dataset (0–0.5). |
| `synthesis.base_url`, `synthesis.model` | — | `endpoint` only: the teacher's URL and model, passed to the bench app as the `teacher_base_url` / `teacher_model` settings. Off this machine the key comes from `NEXUS_TEACHER_API_KEY`, and the run stops before anything starts without it (any placeholder works for a keyless `mlx_lm.server` over Tailscale or a LAN). A loopback URL needs no key. |
| `training.preset` | `small` | `small`, `medium` or `custom` (M1's tier preset). |
| `training.iters`, `rank`, `alpha`, `learning_rate`, `batch_size`, `seq_len`, `num_layers` | preset | Overrides, with the same limits as M4's `TrainingRunIn`. |
| `training.adapter_zip` | — | An M5 export zip (for example trained on Kaggle) to import instead of synthesising and training. The path is relative to the repo root, or absolute. Its backend must be the run's `backend`, and its base model the run's `model` (or the resident model). Overrides such as `iters` are refused with it. The runner cannot check the adapter's training data, so the run warns that it must have left out `test.jsonl`. |
| `evaluation.candidates` | `[base, adapter]` | Any of `base`, `adapter`, `cloud`, without repeats. |
| `evaluation.max_examples` | `200` | How many held-out rows M8 scores (1–5000). When the official test rows are passed to M8, a split larger than this is sub-sampled: a seeded sample stratified by label (uniform for other task types), in `test.jsonl` order. Without that, M8 takes the **first** held-out rows by creation time, which is not a sample (see "Held-out set"). |
| `evaluation.heldout_seed` | `0` | Seeds that sub-sample (`random.Random("nexus-heldout:<heldout_seed>")`), recorded as `heldout.selection.seed`. It is separate from `seed` so the test items stay fixed while the training seed changes: the seeds of one cell are then paired on the same rows (pre-registration section 7). The default `0` is a placeholder until the pre-registration fixes the value (its open item 14); a pre-registered config sets it explicitly. |
| `cloud.client` | `mock` | `mock` answers on this machine (free). `openai_compatible` calls `cloud.base_url` with model `cloud.model`. Off this machine the key comes from `NEXUS_CLOUD_API_KEY`. A loopback `base_url` (such as `mlx_lm.server` on the bench, research plan 4.2) is free and needs no key. |
| `prices.input_usd_per_1m`, `prices.output_usd_per_1m` | — | Published token prices. Required whenever a step is paid. They also price the cloud candidate in M8, and give a loopback cloud's `spend.as_if_paid`. |
| `prices.source` | — | Where and when the price was read, e.g. the pricing page and the date. |
| `energy.electricity_usd_per_kwh` | settings default (0.25) | The tariff M8 multiplies energy by. Without it, the run warns that local electricity uses the scaffold's placeholder tariff. |
| `energy.local_power_watts` | settings default (30) | The draw for the watts × seconds estimate, used when no meter ran. |
| `energy.tariff_source` | — | Where the tariff comes from: the bill, its PKR/kWh and the PKR/USD rate used. It is written next to every electricity figure. |
| `timeouts.synthesis_s`, `training_s`, `evaluation_s` | 3600, 21600, 3600 | Seconds to wait for each job. A job that runs past its timeout is cancelled and the run fails. |

## Pack format

A pack is a folder with three files. `benchmarks/README.md` documents the same contract for the
packs under `benchmarks/`, and the two must agree. It is a roadmap section 3 contract: a change
needs a pull request that the receiver (the owner of this runner, which loads the pack)
approves, and both READMEs change in that pull request.

- **`task.json`** is the body of M2's `POST /api/v1/tasks/blueprint` without `examples`, plus
  optional provenance keys.
  - **Blueprint keys:** `name` (2–120 characters), `objective` (10+ characters),
    `task_type` (`classify`, `extract`, `rewrite` or `generate`), and optionally
    `input_shape`, `output_shape`, `labels` (classify), `fields` (extract), `tone`,
    `format_rules` and `edge_cases`. The Blueprint is used rather than `POST /api/v1/tasks`
    because it compiles the spec: the specialist's system prompt and the teacher's generation
    prompt that M3 and M8 read. A plain task would leave the spec empty.
  - **Provenance keys:** `source`, `license`, `revision`, `metric`, `citation`, `homepage`.
    They say where the data comes from. The runner never sends them to M2; it records them in
    `resolved_config.json` under `pack.provenance`, and prints `source`, `revision` and
    `license` in the run's header.
  - Any other key is an error.
  - **Classify labels:** the Blueprint freezes the system prompt (what M8 tells base, adapter
    and cloud, and what M3 writes into the training data) from `labels`. Without `labels`, M2
    would take them from the at most 20 worked examples. On BANKING77 the models would then
    be told that only 20 of the 77 classes exist. So, when `labels` is missing, the runner
    sends every label found in `pool.jsonl` (sorted) and records a note. When `labels` is
    given but misses a label the pool uses, the pack is refused.
- **`pool.jsonl`** is the train split. Each line is `{"input": "...", "output": "..."}`; other
  keys are allowed and ignored. Rows whose input is also a `test.jsonl` input (ignoring case
  and spacing, M2's `normalise`) are dropped when the pack is loaded, before any
  `pool.max_rows` sample. M2 skips an input it already has and the pool is imported first, so
  otherwise the pool copy would be trained on and the test row never imported or scored. The
  count is `pool_dropped_test_overlap` in `resolved_config.json`. The Blueprint needs 5–20
  worked examples, so the runner sends up to 20 pool rows with it: round-robin over labels
  for classify tasks, the first 20 otherwise. M2 reserves 20 % of those as held-out, by a
  stable hash (the Blueprint route takes no split). The rest of the pool follows: with
  `split: train` when the API keeps a per-row split, otherwise through M2's 20 % reserve.
- **`test.jsonl`** is the source's full official test split, in the same line format and in
  source order. It is never trained on (see the next section). Sub-sampling it is the
  runner's job, not the pack's.

The loader warns when pool rows repeat a test input (they are dropped), when a test input
repeats an earlier test input (M2's dedup keeps only the first, so the rest are never
imported or scored), when a test label never appears in the pool, and when a test label is
not in the task's label list. These warnings are printed, and also written to `metrics.json`
(`warnings`, prefixed `pack:`) and to `resolved_config.json` (`pack.warnings`, with
`pack.notes`).

`experiments/fixtures/tiny-support/` is a 64-row pack the team wrote for smoke tests. It is not
a benchmark: never report its numbers.

## Held-out set: `heldout_source`

M8 evaluates on the task's `held_out` rows. Without `example_ids` it reads them in creation
order and stops after `evaluation.max_examples`. The pool is imported before `test.jsonl`, so
the rows M2 reserved from the pool come first. With `example_ids` it scores exactly those
held-out rows (and refuses any id that is not a live held-out row of the task). The runner
decides which rows are imported as held-out:

- **Explicit split** (`heldout.test_imported: true`): used when the app's OpenAPI schema shows
  a `split` property allowing `held_out` on the array items of
  `POST /api/v1/tasks/{id}/examples` (M2's `ExampleImportIn.split`, PR #1). The official test
  split is then the held-out set:
  - the rest of the pool is imported with `split: train`, so all N pool rows train except
    the few of the 20 Blueprint examples M2 still reserves (`heldout.imported` records them
    as `m2_reserved_from_blueprint`);
  - `test.jsonl` is imported with `split: held_out`. Afterwards the runner checks the
    counts: if any test row landed in train or valid, the run stops (exit 1). If M2 imported
    fewer rows than `test.jsonl` has (a test input that repeats an earlier one), the run
    warns and records `heldout.imported.official_test_dropped`;
  - M8 is sent the ids of the official test rows as `example_ids`, so the rows M2 reserved
    cannot crowd them out. When there are at most `evaluation.max_examples` of them, all are
    sent. When there are more, the runner picks a seeded sample of `max_examples`,
    stratified by label for classify tasks (each label keeps its share and at least one row)
    and uniform otherwise, with `random.Random("nexus-heldout:<heldout_seed>")`
    (`evaluation.heldout_seed`, not the experiment `seed`), in `test.jsonl` order. This is
    the pre-registered "at most 1,000 items per task, stratified, fixed seed" (roadmap
    section 6): changing `seed` alone scores the same rows. A public test split can be sorted by label: BANKING77's is 77 runs
    of 40 rows, so its first 1,000 rows would cover only 25 intents. The dry-run header and
    the cost quote use the same selection.
  - `heldout.example_ids` records how many official rows there were and how many were sent.
    `heldout.selection` records `method` (`all`, `stratified` or `uniform`), `seed` (the
    held-out seed; `null` when all rows are scored), `from_rows`, `rows` and a description.
- **No explicit split** (`heldout.test_imported: false`): M2 would re-split `test.jsonl` and
  put about 80 % of it into training. The runner therefore **does not import `test.jsonl` at
  all**. M8 scores the rows M2 reserved from `pool.jsonl` (`heldout.selection.method` is
  `first_by_creation`), and the run prints a warning that names the missing API feature (the
  per-row split on example import, PR #1).

What was imported does not say what was scored. So the runner **measures** `heldout_source`
after M8 finishes: it reads the inputs in M8's per-example files and counts how many are
official test inputs (inputs only `test.jsonl` has).

| `heldout_source` | Meaning |
|---|---|
| `official_test` | Every scored row came from `test.jsonl`. |
| `m2_reserved` | No scored row came from `test.jsonl`. This is always the case without an explicit split. With one it happens only when M2's dedup drops every test row, or M8 cannot take `example_ids`; the run warns. |
| `mixed` | Both kinds were scored (an explicit split, but an M8 without `example_ids`). The numbers are not on the official test split alone, and the run warns. |
| `none` / `unknown` | Nothing was scored, or M8 wrote no readable per-example file. |

`metrics.json` records the counts behind the label. `heldout.imported` holds what was
imported (`official_test`, `official_test_dropped`, `m2_reserved_from_pool`,
`m2_reserved_from_blueprint`). `heldout.evaluated` holds what was scored (`official_test`,
`m2_reserved`, `total`), per candidate in `heldout.evaluated_by_candidate`.
`heldout.selection` states how the scored rows were picked. The header of every run (and the
dry-run) prints the expected composition before anything starts.

## Results layout

`results/<YYYY-MM-DD>-<name>/` uses the UTC date. If that folder exists, the runner adds `-2`,
`-3` and so on. The folder is created before the pipeline starts, but files are written only
when the run succeeds.

| File | What it holds |
|---|---|
| `config.yaml` | An exact copy of the config file, as read when the run started. |
| `resolved_config.json` | The validated config with defaults filled in, the pack's provenance (`pack.provenance`), row counts (`pool_rows` imported, `pool_rows_in_file`, `pool_dropped_test_overlap`), SHA-256 hashes (of the bytes read at the start), warnings and notes, the detected features, the settings with secrets masked, the `PATCH /settings` body, `settings_store` (what `GET /api/v1/settings` returned after it: the tariff, the estimate's wattage and the token prices M8 used, secrets masked), `adapter_zip` (path, SHA-256, name, base model, recipe) when one was imported, and every request body sent (`blueprint`, `generate`, `training`, `adapter_import`, `evaluation`; `example_ids` is recorded as a count, because the ids only name rows of the run's own database). |
| `metrics.json` | Task id and counts, M2 import results, `heldout_source` and the held-out composition (imported and scored), the dataset health report, the training config and metrics (loss curves, duration, peak memory; an imported adapter's recipe), M8's summary per candidate, `delta`, per-step timings (`timings_s`), actual spend with `as_if_paid` and `electricity_tariff`, the list of estimated fields, and every warning. |
| `per_example/<candidate>.jsonl` | M8's per-example file for each candidate, copied as is. |
| `energy/<candidate>.json` | M8's energy reading for each local candidate (meter, scope, coverage, gross and net energy, the power samples and the idle-baseline samples), copied from the bench data folder with paths scrubbed, and listed in `metrics.json` under `evaluation.energy_files`. The cloud candidate has none. |
| `environment.json` | Backend, model, health, M1's hardware profile, Python and platform, and the versions of `mlx`, `mlx-lm`, `torch`, `transformers`, `peft` and others (`null` when not installed). |
| `git.json` | Commit, branch, dirty flag (tracked changes), changed files, diff stat, and the untracked-file count. It is captured before `results/` is written. |
| `cost_estimate.json` | The plan and quote exactly as printed before the run. |

Absolute paths are rewritten as `<repo>/...` and `~/...`. Results are committed and shared, and
a full path would show a username.

## Honesty rules

- **Estimates say so.** Token counts in the quote are characters / 4. Local electricity
  (`spend.local_electricity.<candidate>`) follows M8's `cost_basis`: energy read by a real
  meter (`measured_energy_gross:<coverage>`, `"estimated": false`; it counts only what that
  meter sees) or the `local_power_watts` × wall-time estimate (`"estimated": true`, also on
  the mock backend). `metrics.json` lists every estimated field under `estimated`, worked
  out per candidate from that basis, and `cost_estimate.json` has `"estimated": true`.
- **Spend is real or `null`.** `spend.items` records what was actually paid, step by step. A
  local teacher, the mock cloud and a cloud stand-in on loopback are `0.0`. The mock cloud's
  M8 cost figure is labelled as simulated. A loopback cloud's price at the config's prices
  goes to `spend.as_if_paid` (research plan 4.8), never into `items` or `total_usd`; without
  prices it is `null`. A real cloud candidate is priced from provider-reported tokens × the
  config's prices. An endpoint teacher is priced from the tokens M3 records in the health
  report (`teacher_usage.tokens_in` / `tokens_out`, as the server reported them) × the
  config's prices: spend for a teacher off this machine, `spend.as_if_paid.synthesise` for
  one on loopback. Without token counts (M3 writes 0 when the server does not say) a paid
  teacher's spend is `null` (`total_complete: false`), never a guess.
- **Every cost names its tariff.** `spend.electricity_tariff` holds the tariff and wattage M8
  read and `tariff_source`. Each `spend.local_electricity` basis repeats them. A run without
  `energy.electricity_usd_per_kwh` says the tariff is the settings default and warns.
- **The held-out source is measured, not assumed** (see above). It comes from the rows M8
  scored. Test rows never reach training, and no pool row that repeats a test input is
  trained on. When the official test split is larger than `max_examples`, the scored rows are
  a stratified sample seeded by `evaluation.heldout_seed`, recorded in `heldout.selection`.
- **Mock numbers are not results.** The mock backend fakes the model by design (it is the only
  file allowed to). Use `mock` configs to test the plumbing, never for the thesis or the paper.
- **Every result names its code and data.** `git.json` holds the commit (a dirty checkout says
  `"dirty": true`), and `resolved_config.json` holds the pack's file hashes. The config copy
  and the hashes come from the bytes read at the start, so editing either file during a long
  run does not change the record.

## Cost dry-run

Before anything runs, the runner lists every step and marks it **paid** when money can leave
the machine:

- synthesis with `teacher: endpoint` whose `base_url` is not loopback (`localhost`,
  `127.0.0.0/8`, `::1`);
- the `cloud` evaluation candidate with `client: openai_compatible` whose `base_url` is not
  loopback. The mock cloud, and a cloud stand-in on this machine, are free.

A teacher or cloud on the M3 Max reached over the LAN or the tailnet is not loopback, so it
counts as paid. This errs on the safe side: give it prices of 0 to get a zero quote, and pass
`YES=1`.

With `training.adapter_zip`, synthesis and training do not run: the plan shows one free
`adapter` step instead.

Tokens are estimated as characters / 4 from the prompts that would really be sent:

- **Synthesis:** M2's Blueprint compiler builds the generation prompt. Each call sends that
  prompt plus 8 few-shot seeds. There are about `ceil(target_size × 1.25 / BATCH_PER_CALL)`
  calls (M3's batch size and call-cap factor are imported from M3). Output is the expected
  length of `BATCH_PER_CALL` examples per call. The upper bound is `max_tokens` times M3's
  call cap, `max(2, ceil(wanted / BATCH_PER_CALL) × MAX_CALLS_FACTOR)` with
  `wanted = int(target_size × 1.25)`. For an endpoint teacher it is multiplied again by
  `1 + TEACHER_RETRIES` (4): M3 retries a failed call up to 3 times, and a provider may bill a
  request that timed out.
- **Cloud evaluation:** the compiled system prompt plus each held-out input M8 will send (the
  selected official test rows when M8 is given them). Output is M8's `max_tokens` (64) per
  answer, an upper bound.

Paid steps are priced from `prices`, and a paid step without prices is refused with exit 2
("add prices to get a quote"). A paid run without `--yes` prints the quote and the exact
command to re-run (`make bench CONFIG=... YES=1`), then exits with code 3. Free runs just go
ahead.

The constants marked "mirrors" in `backend/nexus/experiments/cost.py` must follow M3 and M8 if
those change: M3's 25 % headroom, its 8 few-shot seeds, its `max_tokens` per call, its call
cap formula and its `TEACHER_RETRIES`, and M8's `max_tokens` per answer. A test checks the
retry count against M3's once M3 exports it.

## Secrets

API keys are read from the environment or `.env` (`NEXUS_CLOUD_API_KEY` for the cloud
candidate, `NEXUS_TEACHER_API_KEY` for an endpoint teacher off this machine). Configs never
hold them, and every `*_key` setting is masked in `resolved_config.json`. The cloud key is
stored in the run's own database under `data/bench-*/`, which is git-ignored; delete that
folder when you are done.

## P2 run: `banking77-qwen05-mlx.yaml`

The Week 2 Friday check and the research plan's pilot: Qwen2.5-0.5B base vs specialist on
BANKING77, N = 500 pool rows, on the bench Mac (`backend: mlx`). `mlx_lm.server` on
`127.0.0.1:8080` is both the M3 teacher and the cloud stand-in, so the run is free (the
teacher's and the cloud's prices at API rates go to `spend.as_if_paid`). It needs the
BANKING77 pack (`benchmarks/banking77/fetch.py`), M3's endpoint teacher and M2's per-row
split. On a checkout that lacks one of them, the run stops before anything starts (or, for
the split, warns and scores M2's reserved pool rows) with a message that names it. All 500
pool rows train (bar the Blueprint examples M2 reserves), and the official test split is the
held-out set: a stratified sample of 1,000 of its 3,080 rows. Put the pinned teacher into its
model fields, and the bench's tariff into `energy`, before a paper run.

## Known limits

- Training goes through the API (`POST /api/v1/training/runs`). It moves to Sana's headless
  CLI once that lands. Adapters trained elsewhere already work through
  `training.adapter_zip`.
- M2's Blueprint route takes no split, so it still reserves 20 % of the up to 20 worked
  examples as held-out (about 4 rows). With an explicit split the runner passes M8 only the
  official test rows (`example_ids`), so those reserved rows are neither trained on nor
  scored. Without an explicit split `heldout_source` is `m2_reserved`. The paper needs
  `official_test`.
- `energy_meter` is not part of `GET /api/v1/settings`, so `settings_store` does not show it.
  The meter each candidate really used is in its `energy_source` and `energy/<candidate>.json`.
- Energy comes from M8's meter (see `backend/nexus/modules/m8_evaluation/README.md`). On the
  bench Mac `auto` needs a NOPASSWD sudoers rule for `/usr/bin/powermetrics`; without one it
  falls back to the watts × seconds estimate and says why in `energy_note`. The mock backend
  always uses the estimate.
