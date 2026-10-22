# M8 Evaluation Harness and Dashboard

**Owner:** Tajammul Iqbal (secondary: Hussain Gillani)
**Status:** v0 (Phase 6). Held-out evaluation of base vs adapter vs optional cloud with
task-appropriate metrics, latency and cost per thousand requests; per-example results; the
dashboard aggregates including the tasks where the adapter lost. **Missing for v1 (P5/P10):**
regression tracking across adapter versions, catastrophic-forgetting checks on general
benchmarks, energy measurement (now estimated from watts x seconds), the four-domain
benchmark suite, and the cost-quality Pareto plot.
**Proposal section:** "M8 - Evaluation Harness and Dashboard"

## What this module does

- `metrics.py`: `accuracy` and `macro_f1` for classify, `field_f1` for extract, `rouge_l` for
  rewrite / generate, `exact_match` everywhere; `primary_metric(task_type)` picks the number
  the dashboard compares.
- `cost.py`: `CostModel` from settings: cloud = tokens x prices, local = watts x seconds x
  tariff; `per_1k` scales to a thousand requests.
- `service.py`: `POST /api/v1/evaluations` starts a job that answers every **held-out**
  example per candidate (`base` = no adapter, `adapter`, `cloud` = through M7 redaction),
  scores, writes `data/evaluations/<id>.jsonl`, stores one `evaluations` row per candidate and
  the adapter's `eval_summary` with `delta = adapter - base` (negative when it lost).
- `dashboard.py`: local share, cloud spend and spend avoided, cost per 1k, quality per task,
  `honest_losses`, route share per day, routing precision (from M6), privacy stats (from M7).
  Seed rows are labelled (`backend = "seed"`) and counted separately.

## Files

| File | Role |
|---|---|
| `metrics.py` | The metrics |
| `cost.py` | `CostModel` |
| `service.py` | `EvaluationService`: start / run / list / get / examples |
| `dashboard.py` | `summary`, `quality_by_task`, `route_share_over_time` |
| `schemas.py` | `EvaluateIn`, `EvaluationOut`, `ExampleResultOut`, `DashboardSummaryOut` |
| `router.py` | `POST/GET /api/v1/evaluations[/{id}[/examples]]`, `GET /api/v1/dashboard/summary` |
| `tests/` | Metrics, a mock evaluation where the adapter wins overall but loses an example, the dashboard summary |

## Learning notes

- **Why only held-out examples.** They were reserved before synthesis (M2/M3) and never
  trained on; scoring anything else measures memorisation.
- **Why macro-F1 next to accuracy.** With eight categories of unequal size, accuracy can look
  fine while a rare category is always wrong; macro-F1 weights every category equally.
- **Why losses are reported.** The mock adapter deliberately misses some inputs so this path is
  exercised in tests; on real models it will happen on its own. A dashboard that hides it is
  a marketing instrument, not a measurement one.
