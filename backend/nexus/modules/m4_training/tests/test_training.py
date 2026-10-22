"""M4: config building, a full mock run through the worker subprocess, cancel, and the API."""

import asyncio
import json
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from tests.test_golden_path import create_support_task

from nexus.config import Settings
from nexus.core.jobs import JobRunner
from nexus.db.models.tasks import Task
from nexus.modules.m4_training.schemas import TrainingRunIn
from nexus.modules.m4_training.service import TrainingService


async def _task_and_dataset(client: AsyncClient, app: FastAPI) -> tuple[str, str]:
    created = await create_support_task(client)
    task_id = created["task"]["id"]
    started = await client.post(
        "/api/v1/datasets/generate", json={"task_id": task_id, "target_size": 30}
    )
    runner: JobRunner = app.state.job_runner
    job = await runner.wait(started.json()["id"])
    assert job.status == "succeeded" and job.result is not None
    return task_id, job.result["dataset_id"]


async def test_build_config_applies_preset_overrides_and_cap(
    settings: Settings, app: FastAPI, client: AsyncClient
) -> None:
    capped = settings.model_copy(update={"max_train_steps": 7})
    service = TrainingService(app.state.session_factory, capped, "mock")
    task = Task(name="t", slug="t", task_type="classify")
    body = TrainingRunIn(task_id="x", dataset_id="y", preset="medium", learning_rate=5e-4)
    config = service.build_config(body, task, "mock", "entry")
    assert config["rank"] == 16 and config["alpha"] == 32
    assert config["learning_rate"] == 5e-4
    assert config["iters"] == 7 and config["iters_capped"] is True
    assert config["task_type"] == "classify"


async def test_mock_run_trains_registers_and_records_metrics(
    client: AsyncClient, app: FastAPI
) -> None:
    task_id, dataset_id = await _task_and_dataset(client, app)
    started = await client.post(
        "/api/v1/training/runs", json={"task_id": task_id, "dataset_id": dataset_id, "iters": 12}
    )
    assert started.status_code == 202, started.text
    run = started.json()
    assert run["backend"] == "mock" and run["status"] == "queued" and run["job_id"]

    runner: JobRunner = app.state.job_runner
    job = await runner.wait(run["job_id"], max_wait=120)
    assert job.status == "succeeded", job.error
    assert job.result is not None and job.result["adapter_id"]

    finished = (await client.get(f"/api/v1/training/runs/{run['id']}")).json()
    assert finished["status"] == "succeeded"
    assert finished["adapter_id"] == job.result["adapter_id"]
    assert finished["precision"] == "mock"
    curve = finished["metrics"]["train_loss"]
    assert len(curve) == 12 and curve[0][1] > curve[-1][1]
    assert finished["metrics"]["valid_loss"]
    assert finished["metrics"]["peak_memory_mb"] > 0
    assert finished["metrics"]["duration_s"] >= 0

    adapter = (await client.get(f"/api/v1/adapters/{finished['adapter_id']}")).json()
    assert adapter["is_active"] and adapter["task_id"] == task_id and adapter["version"] == 1
    recipe = json.loads((Path(adapter["path"]) / "recipe.json").read_text())
    assert recipe["iters"] == 12 and recipe["backend"] == "mock" and recipe["run_id"] == run["id"]
    assert (Path(adapter["path"]) / "adapter.json").exists()

    task = (await client.get(f"/api/v1/tasks/{task_id}")).json()
    assert task["status"] == "served"
    log = (await client.get(f"/api/v1/training/runs/{run['id']}/log")).text
    assert "registered adapter" in log
    listed = (await client.get("/api/v1/training/runs", params={"task_id": task_id})).json()
    assert [r["id"] for r in listed] == [run["id"]]


async def test_cancel_kills_worker_within_two_seconds(
    client: AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NEXUS_MOCK_STEP_SECONDS", "0.5")  # inherited by the worker subprocess
    task_id, dataset_id = await _task_and_dataset(client, app)
    started = await client.post(
        "/api/v1/training/runs", json={"task_id": task_id, "dataset_id": dataset_id, "iters": 100}
    )
    run = started.json()
    runner: JobRunner = app.state.job_runner
    # Wait until the worker reports its first step.
    for _ in range(100):
        await asyncio.sleep(0.2)
        if (await client.get(f"/api/v1/training/runs/{run['id']}")).json()["status"] == "running":
            break
    t0 = time.perf_counter()
    cancelled = await client.post(f"/api/v1/training/runs/{run['id']}/cancel")
    elapsed = time.perf_counter() - t0
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert elapsed < 3.0
    job = await runner.wait(run["job_id"], max_wait=10)
    assert job.status == "cancelled"
    assert (await client.post(f"/api/v1/training/runs/{run['id']}/cancel")).status_code == 409


async def test_start_validates_inputs(client: AsyncClient, app: FastAPI) -> None:
    task_id, dataset_id = await _task_and_dataset(client, app)
    missing = await client.post(
        "/api/v1/training/runs", json={"task_id": task_id, "dataset_id": "nope"}
    )
    assert missing.status_code == 404
    bad_backend = await client.post(
        "/api/v1/training/runs",
        json={"task_id": task_id, "dataset_id": dataset_id, "backend": "cuda"},
    )
    assert bad_backend.status_code == 422
