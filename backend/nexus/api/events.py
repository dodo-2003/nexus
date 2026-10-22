"""Job endpoints: list, get, cancel, log, and the Server-Sent Events stream of progress.

What this file does: exposes ``core.jobs.JobRunner`` over HTTP. ``GET /api/v1/jobs/{id}/events``
replays the job's history and then streams live events until the job ends, with a heartbeat
comment every 15 s so proxies keep the connection open.
Proposal: M3, M4, M8 jobs (progress in the UI); ADR 0004.
Connects: mounted by ``api.router``; the frontend hook ``useJobEvents`` opens the SSE stream.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from nexus.core.errors import NotFoundError
from nexus.core.events import Event, sse_comment
from nexus.core.jobs import JobContext, JobRunner
from nexus.db.models.jobs import Job

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])

HEARTBEAT_SECONDS = 15.0


class JobOut(BaseModel):
    """A job row as the API returns it."""

    id: str
    kind: str
    status: str
    progress: float
    message: str
    payload: dict[str, Any]
    result: dict[str, Any] | None
    error: str | None
    pid: int | None
    cancel_requested: bool
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

    @classmethod
    def from_row(cls, job: Job) -> JobOut:
        """Build from the ORM row."""
        return cls(
            id=job.id,
            kind=job.kind,
            status=job.status,
            progress=job.progress,
            message=job.message,
            payload=job.payload,
            result=job.result,
            error=job.error,
            pid=job.pid,
            cancel_requested=job.cancel_requested,
            created_at=job.created_at,
            started_at=job.started_at,
            finished_at=job.finished_at,
        )


class MockJobIn(BaseModel):
    """Parameters for the test-only mock job."""

    steps: int = Field(default=5, ge=1, le=1000)
    step_seconds: float = Field(default=0.05, ge=0.0, le=5.0)


def get_runner(request: Request) -> JobRunner:
    """Return the process-wide job runner from ``app.state``."""
    return request.app.state.job_runner


@router.get("", response_model=list[JobOut])
def list_jobs(
    request: Request,
    kind: str | None = Query(default=None, description="synthesize | train | evaluate | mock"),
    limit: int = Query(default=50, ge=1, le=500),
) -> list[JobOut]:
    """Most recent jobs first, optionally filtered by kind."""
    return [JobOut.from_row(j) for j in get_runner(request).list(kind=kind, limit=limit)]


@router.get("/{job_id}", response_model=JobOut)
def get_job(job_id: str, request: Request) -> JobOut:
    """One job."""
    return JobOut.from_row(get_runner(request).get(job_id))


@router.post("/{job_id}/cancel", response_model=JobOut)
async def cancel_job(job_id: str, request: Request) -> JobOut:
    """Ask a job to stop (kills a subprocess worker within two seconds)."""
    return JobOut.from_row(await get_runner(request).cancel(job_id))


@router.get("/{job_id}/log", response_class=PlainTextResponse)
def get_job_log(job_id: str, request: Request) -> str:
    """The job's log file as plain text (empty if it has not written anything)."""
    job = get_runner(request).get(job_id)
    path = Path(job.log_path) if job.log_path else None
    if path is None or not path.exists():
        return ""
    return path.read_text(encoding="utf-8")


@router.post("/mock", response_model=JobOut, include_in_schema=True)
def start_mock_job(body: MockJobIn, request: Request) -> JobOut:
    """Start a job that only reports progress (for the UI and tests). Disabled in prod."""
    settings = request.app.state.settings
    if settings.env == "prod":
        raise NotFoundError("mock jobs are disabled in production")
    runner = get_runner(request)
    job = runner.create("mock", body.model_dump())

    def work(ctx: JobContext) -> dict[str, Any]:
        import time

        for step in range(1, body.steps + 1):
            time.sleep(body.step_seconds)
            ctx.log(f"mock step {step}")
            ctx.progress(step / body.steps, f"step {step}/{body.steps}")
        return {"steps": body.steps}

    runner.start_thread(job.id, work)
    return JobOut.from_row(runner.get(job.id))


@router.get("/{job_id}/events")
async def job_events(job_id: str, request: Request) -> StreamingResponse:
    """Stream the job's events as SSE.

    Events are ``progress`` and ``log``, then one of ``done`` / ``error`` / ``cancelled``.
    """
    runner = get_runner(request)
    job = runner.get(job_id)  # 404 if unknown
    bus = runner.bus

    async def stream() -> AsyncIterator[str]:
        # A job that finished before anyone subscribed (or before an API restart) has no
        # terminal event in memory: synthesise one from the row so the client can stop.
        if job.status in ("succeeded", "failed", "cancelled") and not bus.is_finished(job_id):
            for event in bus.history(job_id):
                yield event.to_sse()
            event_type = {"succeeded": "done", "failed": "error", "cancelled": "cancelled"}
            payload: dict[str, Any] = {"status": job.status}
            if job.result is not None:
                payload["result"] = job.result
            if job.error:
                payload["error"] = job.error
            yield Event(job_id=job_id, type=event_type[job.status], data=payload).to_sse()  # type: ignore[arg-type]
            return
        subscription: AsyncGenerator[Event, None] = bus.subscribe(job_id)  # type: ignore[assignment]
        try:
            while True:
                try:
                    event = await asyncio.wait_for(anext(subscription), HEARTBEAT_SECONDS)
                except TimeoutError:
                    yield sse_comment()
                    continue
                except StopAsyncIteration:
                    return
                yield event.to_sse()
        finally:
            await subscription.aclose()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
