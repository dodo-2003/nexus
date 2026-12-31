# M6 Confidence Dispatcher and Cascade

**Owner:** Tajammul Iqbal (secondary: Hussain Gillani)
**Status:** v0 (Phase 5). Task classifier (TF-IDF + logistic regression with a background
class), three-way routing with a log-probability confidence gate, manual override, escalation
budget, hard-local mode, cloud client (mock and OpenAI-compatible), request log, preview,
routing precision/recall. **Missing for v1 (P7):** the comparison of signals (entropy, a
learned gate on agreement labels, embedding novelty, a verifier pass), the cost-quality
Pareto analysis, and streaming before the gate decides.
**Proposal section:** "M6 - Confidence Dispatcher and Cascade"

## The decision, step by step (`service.py`)

1. **Which model.** `model: "generalist"` or an adapter name is a manual override that pins the
   route (no escalation; the confidence is still reported). `auto` asks
   the [classifier](classifier.py): a specialist is chosen when its probability is at least
   `task_match_threshold` (default 0.35) *and* the task has an active adapter for this backend.
2. **Local answer.** The runtime generates with that adapter (the task's system prompt is
   prepended) or with the plain base model.
3. **Confidence.** The signal named by `confidence_signal` ([signals.py](signals.py); v0
   `mean_logprob`) is compared with `confidence_threshold` (default -1.0 nats).
4. **Escalate or not.** Only when unsure, and only if: not hard-local (setting, or per-request
   `hard_local`), the daily `escalation_budget_per_day` is not used up, and M7's sensitivity
   score is under its threshold. Then the **redacted** conversation goes to the cloud client,
   the leak count on the outbound text is recorded, and the answer is rehydrated. Otherwise the
   local answer is served with `escalation_refused` and a `refusal_reason`
   (`hard_local` / `budget` / `sensitivity` / `upstream: ...`).
5. **Log.** One `requests` row: route, task, adapter, scores, flags, redactions, leaks,
   latency, tokens, cost.

The `x_nexus` block on every response shows all of this; the Playground renders it.

## Files

| File | Role |
|---|---|
| `classifier.py` | `TaskClassifier` (char n-gram TF-IDF + logistic regression, background class) |
| `signals.py` | `mean_logprob`, `min_logprob`, `first_token_logprob` registry |
| `cloud.py` | `CloudClient` protocol, `MockCloudClient` (records payloads), `OpenAICompatibleClient` (needs `cloud_api_key`, except for a server on this machine such as `mlx_lm.server`: `is_loopback_url`) |
| `service.py` | `DispatcherService`: `complete`, `stream`, `models`, `preview`, `precision_report` |
| `schemas.py` | preview, dispatch settings, request log page, precision report |
| `router.py` | `POST /api/v1/dispatch/preview`, `GET/PATCH /api/v1/dispatch/settings`, `GET /api/v1/dispatch/signals`, `POST /api/v1/dispatch/retrain`, `GET /api/v1/dispatch/precision`, `GET /api/v1/requests` |
| `tests/` | Classifier, the three routes on mock, "raw email never reaches the cloud client", hard-local, budget, sensitivity, precision |

## Learning notes

- **Why a background class.** With only task classes, a request about anything else would
  still get a winner. The 20 built-in general sentences give "none" a real decision boundary.
- **Why mean log-prob is called naive.** Jitkrittum et al. show confidence-threshold deferral
  fails when the model is confidently wrong. It is the baseline P7 has to beat, not the answer.
- **Why the budget counts requests, not dollars.** A count is understandable and enforceable
  before the call; dollars are recorded after it (`cost_usd`) and shown on the dashboard.
