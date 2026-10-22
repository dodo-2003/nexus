# ADR 0004: In-process job runner with subprocess workers, no Redis or Celery

**Status:** accepted (2026-10-22)

## Context

Synthesis, training and evaluation take seconds to minutes and must report progress. Training is
memory-hungry and must be cancellable. `make dev` must stay one command.

## Decision

A `jobs` table plus an `asyncio` `JobRunner` in the API process. Synthesis and evaluation run in
threads; training runs in a subprocess (`python -m nexus.modules.m4_training.worker`) that
writes progress to its job row. An in-process event bus turns progress into Server-Sent Events.

## Consequences

- No second service to install or explain; works identically on a laptop, in Docker and on Fly.
- Killing a training run is killing a process, so cancellation is reliable and frees memory.
- Rejected: Celery or RQ with Redis (another service, another concept for newcomers).
- Cost: jobs do not survive an API restart (they are marked failed on boot), and only one API
  process can run per database. Acceptable for a single-user local app.
