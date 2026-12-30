# M8 Evaluation Harness and Dashboard

**Owner:** Tajammul Iqbal (secondary: Hussain Gillani)
**Status:** v0 plus the roadmap Week 2 work ("M8 for real", energy meter). Held-out evaluation
of base vs adapter vs optional cloud; classification answers are mapped to the nearest allowed
label (invalid answers count as wrong; a label the answer only repeats from the input, or
negates, does not count); accuracy, macro-F1, invalid rate, latency p50 / p95 / mean, peak
memory per candidate, and energy read from a real meter where the machine allows it
(powermetrics or macmon on a Mac, RAPL on Linux, nvidia-smi on CUDA), otherwise the watts x
wall-seconds estimate marked `energy_estimated: true`; cost per thousand requests priced from
that same energy reading, with its coverage named; per-example results and power samples on
disk; the dashboard aggregates (only rows of one `metrics_version` compared), including the
tasks where the adapter lost. **Energy measurement is done** with these meters; on the mock
backend it is always the labelled estimate. **Missing for v1 (P5/P10):** regression
tracking across adapter versions, catastrophic-forgetting checks on general benchmarks, the
four-domain benchmark suite, and the cost-quality Pareto plot.
**Proposal section:** "M8 - Evaluation Harness and Dashboard"

## What this module does

- `metrics.py`: for classify, `map_label` maps a free-text answer to one allowed label, in this
  order: exact match (case-insensitive on the label as written, then normalised; symbols such
  as `+` and `#` are kept, so `C`, `C++` and `C#` stay distinct); else exactly one label
  contained as a whole word or phrase (two or more = ambiguous = invalid). Mentions that do
  not count: a label inside a longer label's phrase, a negated label (`not billing`), and a
  label inside a copy of the user's input that runs 2 or more words past the label (an echo of
  "I cannot log in to my account" does not answer `account`). When the whole answer
  fuzzy-matches a long label and every contained label is part of it, the long label wins
  (Banking77: "card payments wrong exchange rate" is `card_payment_wrong_exchange_rate`, not
  `exchange_rate`). Else rapidfuzz `ratio` >= 90 with a 5-point margin over the runner-up; else
  invalid. Labels come from `output_schema["labels"]`, or from the evaluated references when
  that is missing (`label_source` says which); references missing from the schema's list are
  added and listed in `labels_added_from_references` (the job log warns), because otherwise
  that class could never score. `accuracy`, `macro_f1` (over the reference labels; an invalid
  answer is a miss for its true label, never a class of its own) and `invalid_rate` use the
  mapped labels; `accuracy_exact` keeps the strict pre-mapping score, `map_methods` counts how
  answers were mapped and `label_mentions_ignored` how many had a mention that did not count. `field_f1` for extract, `rouge_l` for
  rewrite / generate, `exact_match` everywhere; `percentile` (linear interpolation, NumPy's
  default) gives `latency_p95_ms`; `primary_metric(task_type)` picks the number the dashboard
  compares; `METRICS_VERSION` (2) marks rows scored this way (unmarked rows are version 1,
  exact-match accuracy).
- `energy.py`: `EnergyMeter` (`start()`, `stop() -> EnergyReading`) with `MacmonMeter`
  (`macmon pipe`, no root; only if on PATH; the first sample fixes one power field, which the
  idle baseline hands on to the run, so a reading never mixes whole-machine and SoC watts),
  `PowermetricsMeter` (`sudo -n -k powermetrics --samplers cpu_power,gpu_power,ane_power`,
  only with a NOPASSWD sudoers rule, for all commands or for powermetrics alone; `-n` never
  prompts and `-k` ignores cached sudo credentials, so a `sudo` typed in the same terminal
  does not start a root process), `RaplMeter` (`/sys/class/powercap` package domains,
  wraparound-safe), `NvidiaSmiMeter` (`power.draw` summed over GPUs) and `EstimateMeter`
  (`local_power_watts` x wall time). Samples that arrive after the run (while a process exits)
  are dropped. `select_meter` picks one per evaluation and the service reuses it for every
  local candidate. Auto order: macmon -> powermetrics -> rapl -> nvidia -> estimate (the
  roadmap's), with nvidia first when the backend runs on CUDA, straight to the estimate on the
  mock backend, and **macmon left out on macOS 27 or later**: the research plan (E5) reports
  its power readings as broken there and measures with powermetrics, so `auto` never uses it
  silently on the bench Mac (`NEXUS_ENERGY_METER=macmon` still forces it). This deliberately
  departs from the roadmap's macmon-first order. The choice comes from `NEXUS_ENERGY_METER`
  (shell or `.env`, read like every other `NEXUS_*` variable) or the setting `energy_meter`
  (`auto|macmon|powermetrics|rapl|nvidia|estimate`); with the app in `env=test`
  `NEXUS_ENERGY_METER` is ignored, so a developer's shell cannot make the test suite run sudo.
  `GuardedMeter` measures a 2 s idle baseline first (gross and net energy; a baseline of a
  different scope is dropped) and falls back to the estimate, with the reason in
  `energy_note`, if the real meter fails at start or stop. Every reading has a `coverage`:
  `whole_machine` (macmon `sys_power`), `soc` (powermetrics, macmon `all_power`),
  `cpu_package` (RAPL, powermetrics on Intel), `gpu_board` (nvidia-smi) or `estimate`.
- `memory.py`: `PeakMemory`: `mx.get_peak_memory` on mlx (reset at start),
  `torch.cuda.max_memory_allocated` on CUDA, else the largest psutil RSS sampled after each
  generation; `peak_memory_source` says which.
- `cost.py`: `CostModel` from settings: cloud = tokens x prices; an evaluation's local cost =
  the energy reading's Wh x tariff (`energy_usd`), so `cost_per_1k_usd` and `energy_wh` always
  agree; `cost_basis` is `measured_energy_gross:<coverage>` when a real meter ran, else
  `estimated_watts_x_seconds` (watts x the run's wall time); the dashboard prices logged
  requests with `local_usd` (watts x latency); `per_1k` scales to a thousand requests.
- `service.py`: `POST /api/v1/evaluations` starts a job that answers every **held-out**
  example per candidate (`base` = no adapter, `adapter`, `cloud` = through M7 redaction):
  the first `max_examples` by creation time, or exactly the rows in `example_ids` (at most
  `max_examples`, no repeats; an id that is not a live held-out row of the task is refused
  with 422). `make bench` passes the official test rows this way, so the rows M2 reserved
  from the pool cannot crowd them out.
  Local candidates are warmed up first (model loaded, adapter swapped) so one-off costs stay
  out of the figures, then each gets its own memory tracker and a run of the shared energy
  meter. `swaps_during_run` counts generations that had to re-attach the candidate's adapter
  because another request (a chat via M6) swapped it meanwhile; those rows carry
  `adapter_reattached` and their latency includes the swap (a lower bound: the check is not
  atomic with the generation). It scores,
  writes `data/evaluations/<id>.jsonl` (raw prediction plus `mapped_label`, `invalid`,
  `map_method`) and `<id>.energy.json` (the reading and its samples), stores one
  `evaluations` row per candidate and the adapter's `eval_summary` with `delta = adapter -
  base` (negative when it lost). The cloud candidate's energy and memory fields are `null`.
- `dashboard.py`: local share, cloud spend and spend avoided, cost per 1k, quality per task
  (base, adapter and cloud taken only from rows of the `metrics_version` of the task's newest
  base or adapter row, so an exact-match row is never paired with a mapped one),
  `honest_losses`, route share per day, routing precision (from M6), privacy stats (from M7).
  Seed rows are labelled (`backend = "seed"`) and counted separately.

### Metrics an evaluation row now carries

`n`, `metrics_version`, `example_selection` (`example_ids` or `first_by_creation`);
`accuracy`, `macro_f1`, `invalid_rate`, `accuracy_exact`,
`map_methods`, `label_mentions_ignored`, `label_source`, `n_labels`,
`labels_added_from_references` (classify); `field_f1` / `rouge_l` (other types);
`distinct_predictions`; `latency_p50_ms`, `latency_p95_ms`, `latency_mean_ms`;
`swaps_during_run`; `peak_memory_mb`, `peak_memory_source`; `cost_per_1k_usd`, `cost_basis`;
`tokens_in`, `tokens_out`; `energy_wh`, `energy_wh_net`, `avg_watts`, `energy_duration_s`,
`energy_baseline_watts`, `energy_source`, `energy_estimated`, `energy_scope`,
`energy_coverage`, `energy_note`, `energy_samples_path`.

## Files

| File | Role |
|---|---|
| `metrics.py` | Label mapping and the metrics, `percentile` |
| `energy.py` | Energy meters, `GuardedMeter`, `select_meter` |
| `memory.py` | `PeakMemory` |
| `cost.py` | `CostModel` |
| `service.py` | `EvaluationService`: start / run / list / get / examples |
| `dashboard.py` | `summary`, `quality_by_task`, `route_share_over_time` |
| `schemas.py` | `EvaluateIn`, `EvaluationOut`, `ExampleResultOut`, `DashboardSummaryOut` |
| `router.py` | `POST/GET /api/v1/evaluations[/{id}[/examples]]`, `GET /api/v1/dashboard/summary` |
| `tests/` | Label mapping (echoes of the input, negation, Banking77 long labels, `C`/`C++`/`C#`) and aggregates, every meter's parsing and math (fixtures in `tests/fixtures/`, no real sudo or nvidia-smi), meter selection, fallback and the test-mode guard, peak memory, mock evaluations (estimated and scripted measured energy, the meter stopped on a crash and on cancel, labels missing from the schema, scoring only the given `example_ids` and refusing ids that are not held-out rows), the dashboard summary and its version separation |

## Learning notes

- **Why only held-out examples.** They were reserved before synthesis (M2/M3) and never
  trained on; scoring anything else measures memorisation.
- **Why macro-F1 next to accuracy.** With eight categories of unequal size, accuracy can look
  fine while a rare category is always wrong; macro-F1 weights every category equally.
- **Why losses are reported.** The mock adapter deliberately misses some inputs so this path is
  exercised in tests; on real models it will happen on its own. A dashboard that hides it is
  a marketing instrument, not a measurement one.
- **Why answers are mapped to labels.** A small model rarely answers with the bare label
  ("The category is billing."). Exact match would score that as wrong and understate every
  model; mapping is strict on purpose (ambiguous or far-off answers are invalid, and invalid
  is wrong), and `accuracy_exact` keeps the strict number visible. Repeating the input is not
  classifying it: base models often quote the ticket, and a ticket that mentions "my account"
  would otherwise be credited as `account` (the mock generalist's echo scored 1 of 2 that way
  in an earlier version, and the dashboard then listed a false loss for the adapter).
- **Why gross and net energy.** macmon, powermetrics and RAPL measure a whole component, so
  they include the display, the browser and everything else that is running. The idle
  baseline taken just before each run gives the net figure; it is not clamped, so a negative
  value says the measurement was dominated by background noise. Close other apps for paper
  runs. Cost uses the gross figure of whatever the meter covers: with a whole-machine meter it
  never understates what the machine drew, but RAPL sees only the CPU package and nvidia-smi
  only the GPU board, so their cost leaves out the rest of the machine and can come out below
  the 30 W estimate. `cost_basis` (`measured_energy_gross:cpu_package`, `...:gpu_board`)
  says which.
- **Setting the meter.** `export NEXUS_ENERGY_METER=powermetrics` or put the same line in
  `.env`; it is not in `.env.example` yet (that file is outside M8). On the bench Mac
  powermetrics needs a NOPASSWD rule, e.g. `<user> ALL=(root) NOPASSWD: /usr/bin/powermetrics`
  in `/etc/sudoers.d/powermetrics` (edit with `visudo`); without one, auto falls back to the
  estimate and says so. The `energy_meter` setting exists in the settings store but not yet in
  the Settings API.
- **Why the meter never fails a run.** Power access depends on the machine (root, PATH,
  drivers). An evaluation that crashed because `powermetrics` needed a password would lose the
  quality numbers too; instead the estimate is used and `energy_note` says why.
