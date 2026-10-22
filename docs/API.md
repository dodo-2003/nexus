# API

Every endpoint with a curl example. Interactive docs: `http://localhost:8000/docs` while
`make dev` runs. Types for the frontend are generated from the same document by `make types`.

*Phase 0: only the health endpoint exists. Each phase appends its section here.*

## Health

```bash
curl -s localhost:8000/api/v1/health
# {"status":"ok","version":"0.1.0","backend":"none","model_loaded":null,"db_path":"sqlite:///.../data/nexus.db","demo_mode":false}
```

## Conventions

- All module endpoints live under `/api/v1`. Three prefixes exist outside it so external tools
  can point at them unchanged: `/v1/chat/completions` and `/v1/models` (OpenAI-compatible),
  and `/proxy/v1/*` (Understudy capture proxy).
- Errors are JSON problem objects: `{"code": "task_not_found", "message": "...", "detail": {...}}`
  with a stable `code` (see `core/errors.py`).
- On the cloud demo, mutating requests need the header `X-API-Key: <demo key>`.
- Long operations return a job: `{"job_id": "..."}`; follow it on `GET /api/v1/jobs/{id}` or
  stream `GET /api/v1/jobs/{id}/events` (Server-Sent Events).
