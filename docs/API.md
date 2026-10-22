# API

Every endpoint with a curl example. Interactive docs: `http://localhost:8000/docs` while
`make dev` runs. Types for the frontend are generated from the same document by `make types`.

*Each phase appends its section here. Last updated: Phase 1.*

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
