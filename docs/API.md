# API

Every endpoint with a curl example. Interactive docs: `http://localhost:8000/docs` while
`make dev` runs. Types for the frontend are generated from the same document by `make types`.

*Each phase appends its section here. Last updated: Phase 6.*

## Health

```bash
curl -s localhost:8000/api/v1/health
# {"status":"ok","version":"0.1.0","backend":"mock","model_loaded":"mock-tiny",
#  "backends_available":{"mlx":false,"torch":false,"mock":true},
#  "db_path":"sqlite:///.../data/nexus.db","demo_mode":false}
```

## OpenAI-compatible chat (M5 runtime now, M6 + M7 from Phase 5)

`POST /v1/chat/completions` takes the same body as OpenAI and adds an `x_nexus` block.
`model` is `auto` (let the dispatcher choose), `generalist` (base model, no adapter) or an
adapter name. `hard_local: true` forbids cloud escalation for that one request.

```bash
curl -s localhost:8000/v1/chat/completions -H 'content-type: application/json' -d '{
  "model": "generalist",
  "messages": [{"role": "user", "content": "My invoice was charged twice"}]
}'
# {"id":"chatcmpl-...","object":"chat.completion","created":...,"model":"generalist",
#  "choices":[{"index":0,"message":{"role":"assistant","content":"..."},"finish_reason":"stop"}],
#  "usage":{"prompt_tokens":9,"completion_tokens":17,"total_tokens":26},
#  "x_nexus":{"route":"generalist","task":null,"adapter":null,"task_match_score":null,
#             "confidence":-0.8,"escalated":false,"escalation_refused":false,"redactions":0,
#             "redacted_preview":null,"latency_ms":1.2,"swap_ms":0,"cost_usd":0,
#             "backend":"mock","model":"mock-tiny"}}
```

Streaming (`"stream": true`) sends `data: {...}` chunks shaped like OpenAI's
`chat.completion.chunk`; the last chunk carries `usage` and `x_nexus`, then `data: [DONE]`.

```bash
curl -N localhost:8000/v1/chat/completions -H 'content-type: application/json' \
  -d '{"model":"auto","messages":[{"role":"user","content":"hi"}],"stream":true}'
```

`GET /v1/models` lists `auto`, `generalist` and (from Phase 2) every active adapter.

## Jobs

Long operations return a job id. Follow it by polling or by SSE.

```bash
curl -s localhost:8000/api/v1/jobs                      # most recent first; ?kind=train&limit=20
curl -s localhost:8000/api/v1/jobs/<id>                 # {"id","kind","status","progress","message","result","error",...}
curl -s -X POST localhost:8000/api/v1/jobs/<id>/cancel  # SIGTERM, then SIGKILL after 2 s
curl -s localhost:8000/api/v1/jobs/<id>/log             # plain-text log file
curl -N localhost:8000/api/v1/jobs/<id>/events          # SSE: progress, log, then done|error|cancelled
# event: progress
# data: {"job_id":"...","type":"progress","data":{"progress":0.5,"message":"step 50/100"},"ts":...}
```

`POST /api/v1/jobs/mock` (`{"steps": 5, "step_seconds": 0.05}`) starts a job that only
reports progress; handy for trying the SSE stream. Disabled when `NEXUS_ENV=prod`.

## Conventions

- All module endpoints live under `/api/v1`. Three prefixes exist outside it so external tools
  can point at them unchanged: `/v1/chat/completions` and `/v1/models` (OpenAI-compatible),
  and `/proxy/v1/*` (Understudy capture proxy).
- Errors are JSON problem objects: `{"code": "task_not_found", "message": "...", "detail": {...}}`
  with a stable `code` (see `core/errors.py`).
- On the cloud demo, mutating requests need the header `X-API-Key: <demo key>`.
- Long operations return a job: `{"job_id": "..."}`; follow it on `GET /api/v1/jobs/{id}` or
  stream `GET /api/v1/jobs/{id}/events` (Server-Sent Events).

## M1 Hardware

```bash
curl -s localhost:8000/api/v1/hardware/profile
# {"chip":"Apple M3 Max","total_memory_gb":128.0,"tier":"bench","backend_selected":"mock",
#  "backend_ideal":"mlx","backends_available":{...},"recommended_config":{"model_id":"qwen2.5-3b-4bit",...}}

# Will a model fit? What-if overrides are optional (total_memory_gb, batch_size, seq_len, rank, num_layers, iters).
curl -s -X POST localhost:8000/api/v1/hardware/recommend -H 'content-type: application/json' \
  -d '{"model_id":"qwen2.5-7b-4bit","backend":"mlx","total_memory_gb":8}'
# {"backend":"mlx","tier":"entry","model_id":"qwen2.5-1.5b-4bit",
#  "feasibility":{"model_id":"qwen2.5-7b-4bit","fits":"does_not_fit","predicted_peak_gb":6.1,
#                 "breakdown_gb":{"weights":3.5,"lora_state":0.1,"activations":1.0,"overhead":0.5},...},
#  "candidates":[...],"formula":"peak_gb = 1.2 * (weights + lora_state + activations + 0.5); ..."}

curl -s localhost:8000/api/v1/hardware/models      # the catalogue with licences and fit verdicts
```

## M5 Adapters and runtime

```bash
curl -s localhost:8000/api/v1/adapters                      # ?task_id=... to filter
curl -s localhost:8000/api/v1/adapters/<id>
curl -s -X POST localhost:8000/api/v1/adapters/<id>/activate
curl -s -X POST "localhost:8000/api/v1/adapters/<id>/benchmark-swap?rounds=5"
# {"adapter_id":"...","rounds":5,"cold_ms":0.41,"warm_ms_p50":0.02,"warm_ms_max":0.05,"unload_ms_p50":0.01}
curl -s -o adapter.zip localhost:8000/api/v1/adapters/<id>/export   # weights + recipe.json + nexus_adapter.json
curl -s -X POST localhost:8000/api/v1/adapters/import -F file=@adapter.zip   # -F task_id=... optional
curl -s -X DELETE localhost:8000/api/v1/adapters/<id>

curl -s localhost:8000/api/v1/runtime
# {"backend":"mock","model_id":"mock-tiny","model_loaded":true,"load_time_ms":0.1,
#  "loaded_adapter_id":null,"last_swap_ms":null,"swap_p50_ms":null,"swap_count":0,
#  "memory_mb":0.0,"warm_adapters":[],"cache_size":4}
curl -s -X POST localhost:8000/api/v1/runtime/load -H 'content-type: application/json' -d '{"model_id":"qwen2.5-0.5b-4bit"}'
```

## Settings

```bash
curl -s localhost:8000/api/v1/settings            # secrets come back as "********"
curl -s -X PATCH localhost:8000/api/v1/settings -H 'content-type: application/json' \
  -d '{"hard_local": true, "escalation_budget_per_day": 20, "cloud_api_key": "sk-..."}'
```

Keys: `backend_preference`, `model_preference`, `cloud_provider` (mock | openai_compatible),
`cloud_base_url`, `cloud_model`, `cloud_api_key`, `escalation_budget_per_day`, `hard_local`,
`task_match_threshold`, `confidence_threshold`, `sensitivity_threshold`,
`understudy_capture_enabled`, `understudy_upstream_base_url`, `understudy_upstream_api_key`,
`token_prices_usd_per_1k` (`{input, output}`), `local_power_watts`, `electricity_usd_per_kwh`.

## Tasks and Blueprint Mode (M2)

```bash
# Blueprint Mode in one call: questionnaire -> spec -> task with examples (2 of 8 held out)
curl -s -X POST localhost:8000/api/v1/tasks/blueprint -H 'content-type: application/json' -d '{
  "name": "support-ticket-classifier",
  "objective": "Classify a customer support message into exactly one of eight categories.",
  "task_type": "classify",
  "examples": [{"input": "My invoice shows a double charge", "output": "billing"}, ...]
}'
# {"task": {"id": "...", "slug": "support-ticket-classifier", "counts": {"train": 6, "valid": 0, "held_out": 2}, "spec": {...}},
#  "spec": {"system_prompt": "...", "generation_prompt": "..."}, "import_result": {"added": 8, "held_out_reserved": 2, ...}}

curl -s localhost:8000/api/v1/tasks                                # list with counts
curl -s localhost:8000/api/v1/tasks/support-ticket-classifier      # by id or slug
curl -s -X POST localhost:8000/api/v1/tasks -H 'content-type: application/json' \
  -d '{"name": "Invoice extractor", "task_type": "extract", "output_schema": {"fields": ["total"]}}'
curl -s -X PATCH localhost:8000/api/v1/tasks/<id> -H 'content-type: application/json' -d '{"status": "ready"}'
curl -s -X DELETE localhost:8000/api/v1/tasks/<id>

# Examples: JSON body or a file upload (.json array, .jsonl, .csv with input,output)
curl -s -X POST localhost:8000/api/v1/tasks/<id>/examples -H 'content-type: application/json' \
  -d '[{"input": "the app crashes", "output": "bug"}]'
# A row may pin its split: "held_out" (an official test split, never re-split) or "train"
# (never held out). Rows without one get the 20 % held-out rule; "valid" is refused (422).
# The split goes on each row (JSON) or in the `split` form field (upload), never in the query
# string: `?split=` on either import route is refused (422), and so is a misspelt row key
# such as "Split". A `split` column inside an uploaded file is not read.
curl -s -X POST localhost:8000/api/v1/tasks/<id>/examples -H 'content-type: application/json' \
  -d '[{"input": "my refund has not arrived", "output": "billing", "split": "held_out"},
       {"input": "the export button does nothing", "output": "bug", "split": "train"},
       {"input": "the app freezes on login", "output": "bug"}]'
# {"added": 3, "held_out_reserved": 1, "skipped_duplicates": 0, "counts": {...}}   (sums over the split groups)
curl -s -X POST localhost:8000/api/v1/tasks/<id>/examples/upload -F file=@tickets.csv
curl -s -X POST localhost:8000/api/v1/tasks/<id>/examples/upload -F file=@test.jsonl -F split=held_out
curl -s "localhost:8000/api/v1/tasks/<id>/examples?split=held_out"
curl -s -X DELETE localhost:8000/api/v1/tasks/<id>/examples/<example_id>
```

## Datasets (M3)

```bash
curl -s -X POST localhost:8000/api/v1/datasets/generate -H 'content-type: application/json' \
  -d '{"task_id": "<id>", "target_size": 60, "teacher": "local"}'
# 202 {"id": "<job id>", "kind": "synthesize", "status": "queued", ...}   -> follow /api/v1/jobs/<job id>/events
# job result: {"dataset_id": "...", "kept": 48, "generated": 75}

curl -s localhost:8000/api/v1/datasets                 # ?task_id=...
curl -s localhost:8000/api/v1/datasets/<id>            # with health_report
curl -s "localhost:8000/api/v1/datasets/<id>/records?split=train&limit=5"
```

## Training (M4)

```bash
# Start a run: preset "small" is M1's tier preset; "medium" doubles iterations and uses rank 16.
curl -s -X POST localhost:8000/api/v1/training/runs -H 'content-type: application/json' \
  -d '{"task_id": "<id>", "dataset_id": "<id>", "preset": "small", "iters": 30}'
# 202 {"id": "<run id>", "status": "queued", "backend": "mlx", "precision": "4bit-qlora",
#      "base_model": "qwen2.5-0.5b-4bit", "config": {"rank": 8, "alpha": 16, "iters": 30, ...}, "job_id": "<job id>"}

curl -N localhost:8000/api/v1/jobs/<job id>/events        # progress events carry step, train_loss, valid_loss, peak_memory_mb
curl -s localhost:8000/api/v1/training/runs                # ?task_id=...
curl -s localhost:8000/api/v1/training/runs/<run id>       # metrics: train_loss [[step, loss], ...], valid_loss, peak_memory_mb, duration_s
curl -s localhost:8000/api/v1/training/runs/<run id>/log   # the worker's log
curl -s -X POST localhost:8000/api/v1/training/runs/<run id>/cancel   # SIGTERM, SIGKILL after 2 s
```

When a run succeeds its adapter is registered and activated automatically (see M5), with
`recipe.json` next to the weights.

## Dispatch (M6) and privacy (M7)

From Phase 5 `POST /v1/chat/completions` goes through the dispatcher. `x_nexus` now reports
`route`, `task`, `adapter`, `task_match_score`, `confidence`, `escalated`,
`escalation_refused`, `refusal_reason`, `redactions`, `redacted_preview`, `swap_ms`,
`cost_usd`. `hard_local: true` in the body forbids escalation for that request.

```bash
curl -s -X POST localhost:8000/api/v1/dispatch/preview -H 'content-type: application/json' \
  -d '{"text": "My invoice was charged twice", "model": "auto"}'
# {"planned_route":"specialist","task_slug":"support-ticket-classifier","adapter_name":"support-ticket-classifier",
#  "task_match_score":0.91,"task_match_threshold":0.35,"probabilities":{...},"escalation_possible":true,
#  "escalation_blocker":null,"budget_used_today":0,"budget_per_day":50,"sensitivity_score":0,"sensitivity_threshold":6,"redactions":0}

curl -s localhost:8000/api/v1/dispatch/settings
curl -s -X PATCH localhost:8000/api/v1/dispatch/settings -H 'content-type: application/json' \
  -d '{"hard_local": false, "escalation_budget_per_day": 20, "confidence_threshold": -1.0, "confidence_signal": "mean_logprob"}'
curl -s localhost:8000/api/v1/dispatch/signals          # ["mean_logprob","min_logprob","first_token_logprob"]
curl -s -X POST localhost:8000/api/v1/dispatch/retrain   # refit the task classifier now
curl -s localhost:8000/api/v1/dispatch/precision         # routing precision / recall on held-out + background
curl -s "localhost:8000/api/v1/requests?page=1&size=20&route=cloud"   # the dispatch log

curl -s -X POST localhost:8000/api/v1/privacy/redact -H 'content-type: application/json' \
  -d '{"text": "Mail me at x@y.org, card 4111 1111 1111 1111"}'
# {"redacted":"Mail me at <EMAIL_1>, card <CARD_1>","placeholders":{"<EMAIL_1>":"x@y.org","<CARD_1>":"4111 1111 1111 1111"},
#  "spans":[...],"sensitivity_score":7,"sensitivity_threshold":6,"escalation_allowed":false,"counts_by_kind":{"EMAIL":1,"CARD":1}}
curl -s localhost:8000/api/v1/privacy/stats
# {"requests_total":3,"escalated":1,"escalation_refused":0,"redactions_total":2,"requests_with_redactions":1,
#  "leaks_total":0,"leakage_rate":0.0,"refusal_reasons":{}}
```

## Evaluation and dashboard (M8)

```bash
curl -s -X POST localhost:8000/api/v1/evaluations -H 'content-type: application/json' \
  -d '{"task_id": "<id>", "candidates": ["base", "adapter"]}'          # 202 job; result: {"evaluation_ids", "metric", "summary", "delta"}
curl -s "localhost:8000/api/v1/evaluations?task_id=<id>"               # one row per candidate with metrics
curl -s localhost:8000/api/v1/evaluations/<id>/examples                # every held-out example: expected, prediction, correct, latency
curl -s localhost:8000/api/v1/dashboard/summary                        # cards, route share per day, cost per 1k, quality per task, honest_losses, precision, privacy
```

## Understudy Mode (M2)

```bash
# Point your app at the proxy instead of the provider; your key is forwarded, not stored.
OPENAI_BASE_URL=http://localhost:8000/proxy/v1 OPENAI_API_KEY=sk-... your-app
curl -s localhost:8000/api/v1/understudy/settings
curl -s -X PATCH localhost:8000/api/v1/understudy/settings -H 'content-type: application/json' -d '{"capture_enabled": true}'
curl -s localhost:8000/api/v1/understudy/captures
curl -s -X POST localhost:8000/api/v1/understudy/captures/<id>/redact
curl -s -X DELETE localhost:8000/api/v1/understudy/captures/<id>
curl -s -X POST localhost:8000/api/v1/understudy/captures/promote -H 'content-type: application/json' \
  -d '{"capture_ids": ["<id>", "<id>"], "new_task_name": "Captured replies", "new_task_type": "generate"}'
```

## Sandbox, policies, audit (M9)

```bash
curl -s localhost:8000/api/v1/policies                                  # Study Mode (active) and Lab Mode by default
curl -s -X POST localhost:8000/api/v1/policies/<lab id>/activate
curl -s -X POST localhost:8000/api/v1/sandbox/execute -H 'content-type: application/json' -d '{"code": "print(2+2)"}'
# {"language":"python","exit_code":0,"stdout":"4\n","stderr":"","duration_ms":45.2,"timed_out":false,"truncated":false,"policy":"Lab Mode","audit_seq":2}
curl -s localhost:8000/api/v1/audit                                     # newest first, with prev_hash and hash
curl -s localhost:8000/api/v1/audit/verify                              # {"ok":true,"length":2,"first_bad_seq":null,"head_hash":"..."}
```
