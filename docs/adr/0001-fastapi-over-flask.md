# ADR 0001: FastAPI over Flask and Django for the API

**Status:** accepted (2026-10-22)

## Context

The backend has to host nine modules, long-running jobs, Server-Sent Events, an
OpenAI-compatible endpoint, and give the React frontend types it can trust. The team's ML work
is Python, so the server is Python.

## Decision

FastAPI with Pydantic v2 and uvicorn.

## Consequences

- Async by default, so SSE streams and the Understudy proxy's streamed forwarding are natural.
- Pydantic schemas double as documentation and generate the OpenAPI document from which
  `openapi-typescript` produces `frontend/src/api/schema.d.ts`; frontend types cannot drift.
- Flask would have needed extensions for async, typing and OpenAPI; Django is heavy for a
  single-user local app and brings an ORM we would fight with Alembic.
- Cost: FastAPI's dependency-injection style is one more idea for newcomers; `router.py` files
  are kept trivial to limit that.
