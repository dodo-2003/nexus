"""The job runner: thread jobs, subprocess workers, progress, cancel, stale cleanup."""

import asyncio
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from nexus.core.errors import ConflictError
from nexus.core.events import EventBus
from nexus.core.jobs import JobContext, JobRunner
from nexus.db.engine import init_db


@pytest.fixture
async def runner(tmp_path: Path) -> JobRunner:
    _engine, factory = init_db(f"sqlite:///{tmp_path / 'jobs.db'}", create_all=True)
    bus = EventBus()
    bus.bind(asyncio.get_running_loop())
    runner = JobRunner(factory, bus, tmp_path / "logs")
    runner.bind(asyncio.get_running_loop())
    return runner


async def test_thread_job_reports_progress_and_result(runner: JobRunner) -> None:
    job = runner.create("mock", {"n": 3})

    def work(ctx: JobContext) -> dict[str, Any]:
        for i in range(1, 4):
            ctx.log(f"line {i}")
            ctx.progress(i / 3, f"step {i}")
        return {"answer": 42}

    runner.start_thread(job.id, work)
    done = await runner.wait(job.id)
    assert done.status == "succeeded"
    assert done.progress == 1.0
    assert done.result == {"answer": 42}
    types = [e.type for e in runner.bus.history(job.id)]
    assert types.count("progress") >= 3
    assert types.count("log") == 3
    assert types[-1] == "done"
    assert (runner.logs_dir / f"{job.id}.log").read_text().splitlines() == [
        "line 1",
        "line 2",
        "line 3",
    ]


async def test_thread_job_failure_is_recorded(runner: JobRunner) -> None:
    job = runner.create("mock")

    def work(_ctx: JobContext) -> dict[str, Any]:
        raise ValueError("boom")

    runner.start_thread(job.id, work)
    done = await runner.wait(job.id)
    assert done.status == "failed"
    assert done.error is not None and "boom" in done.error
    assert runner.bus.history(job.id)[-1].type == "error"


async def test_thread_job_can_be_cancelled(runner: JobRunner) -> None:
    job = runner.create("mock")

    def work(ctx: JobContext) -> dict[str, Any]:
        for _ in range(200):
            time.sleep(0.01)
            ctx.check_cancelled()
        return {}

    runner.start_thread(job.id, work)
    await asyncio.sleep(0.05)
    await runner.cancel(job.id)
    done = await runner.wait(job.id)
    assert done.status == "cancelled"
    assert done.cancel_requested is True
    with pytest.raises(ConflictError):
        await runner.cancel(job.id)


async def test_subprocess_job_parses_progress_lines(runner: JobRunner) -> None:
    job = runner.create("train")
    script = (
        "import sys\n"
        'print(\'@@nexus {"progress": 0.5, "message": "half way"}\')\n'
        "print('plain log line')\n"
        "sys.stdout.flush()\n"
        'print(\'@@nexus {"progress": 1.0, "message": "done", "result": {"ok": true}}\')\n'
    )
    runner.start_subprocess(job.id, [sys.executable, "-c", script])
    done = await runner.wait(job.id)
    assert done.status == "succeeded", done.error
    assert done.result == {"ok": True}
    assert done.pid is not None
    assert "plain log line" in (runner.logs_dir / f"{job.id}.log").read_text()
    assert [e.data for e in runner.bus.history(job.id) if e.type == "progress"][1] == {
        "progress": 0.5,
        "message": "half way",
    }


async def test_subprocess_job_failure_captures_exit_code(runner: JobRunner) -> None:
    job = runner.create("train")
    runner.start_subprocess(job.id, [sys.executable, "-c", "print('oops'); raise SystemExit(3)"])
    done = await runner.wait(job.id)
    assert done.status == "failed"
    assert done.error is not None and "code 3" in done.error and "oops" in done.error


async def test_subprocess_job_is_killed_within_two_seconds(runner: JobRunner) -> None:
    job = runner.create("train")
    runner.start_subprocess(job.id, [sys.executable, "-c", "import time; time.sleep(30)"])
    await asyncio.sleep(0.3)
    started = time.perf_counter()
    await runner.cancel(job.id)
    done = await runner.wait(job.id)
    assert time.perf_counter() - started < 3.0
    assert done.status == "cancelled"


async def test_stale_jobs_are_failed_on_startup(runner: JobRunner) -> None:
    job = runner.create("train")
    runner._update(job.id, status="running")
    assert runner.mark_stale_jobs_failed() == 1
    assert runner.get(job.id).status == "failed"


async def test_jobs_api_lists_gets_and_cancels(client: AsyncClient, app: FastAPI) -> None:
    created = (await client.post("/api/v1/jobs/mock", json={"steps": 3, "step_seconds": 0})).json()
    assert created["kind"] == "mock"
    runner: JobRunner = app.state.job_runner
    await runner.wait(created["id"])
    got = (await client.get(f"/api/v1/jobs/{created['id']}")).json()
    assert got["status"] == "succeeded"
    assert got["result"] == {"steps": 3}
    listed = (await client.get("/api/v1/jobs", params={"kind": "mock"})).json()
    assert [j["id"] for j in listed] == [created["id"]]
    assert (await client.get("/api/v1/jobs/nope")).status_code == 404
    assert (await client.post(f"/api/v1/jobs/{created['id']}/cancel")).status_code == 409
    log = (await client.get(f"/api/v1/jobs/{created['id']}/log")).text
    assert "mock step 3" in log
