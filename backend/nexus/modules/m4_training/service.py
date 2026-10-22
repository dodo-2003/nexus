"""M4 training service: build a run from M1's preset, spawn the worker, track and cancel it.

What this file does: validates the task and dataset, builds a ``TrainConfig`` from the M1
preset for the machine's tier plus any overrides (capped by ``NEXUS_MAX_TRAIN_STEPS``), writes
a ``training_runs`` row and a job, and starts ``worker.py`` as a **subprocess** through the job
runner. Cancel goes through the runner (SIGTERM, then SIGKILL) and the run row is updated here.
Proposal: M4 QLoRA Training Engine.
Connects: ``router.py``; ``worker.py`` is the subprocess; ``m5_registry`` registers the result;
``m1_autopilot.service.preset_for`` supplies defaults.
"""

from __future__ import annotations

import contextlib
import os
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from nexus.config import Settings
from nexus.core.errors import ConflictError, InvalidInputError, NotFoundError
from nexus.core.jobs import JobRunner
from nexus.db.engine import SessionFactory
from nexus.db.models.tasks import Dataset, Task
from nexus.db.models.training import TrainingRun
from nexus.ml.backends.select import available_backends
from nexus.ml.catalog import default_model_id, get_model
from nexus.modules.m1_autopilot.service import AutopilotService, preset_for
from nexus.modules.m4_training.schemas import TrainingRunIn

BACKEND_DIR = Path(__file__).resolve().parents[3]


class TrainingService:
    """Starts, lists, reads and cancels training runs."""

    def __init__(
        self,
        session_factory: SessionFactory,
        settings: Settings,
        runtime_backend: str,
        runtime_model_id: str | None = None,
    ) -> None:
        """Bind to the session factory, settings, and the runtime's backend and model.

        Args:
            session_factory: Opens sessions.
            settings: App settings (``max_train_steps``, data dir, DB URL for the worker).
            runtime_backend: The backend the API serves with (default for new runs).
            runtime_model_id: The resident base model (default base for new runs on that
                backend: train on what you serve; M1's tier pick is the fallback).
        """
        self._sessions = session_factory
        self._settings = settings
        self._runtime_backend = runtime_backend
        self._runtime_model_id = runtime_model_id

    def list(self, task_id: str | None = None) -> list[TrainingRun]:
        """Runs, newest first."""
        with self._sessions() as session:
            stmt = select(TrainingRun).order_by(TrainingRun.created_at.desc())
            if task_id:
                stmt = stmt.where(TrainingRun.task_id == task_id)
            return list(session.scalars(stmt))

    def get(self, run_id: str) -> TrainingRun:
        """One run."""
        with self._sessions() as session:
            run = session.get(TrainingRun, run_id)
            if run is None:
                raise NotFoundError(f"training run {run_id} not found", detail={"run_id": run_id})
            return run

    def build_config(
        self, body: TrainingRunIn, task: Task, backend: str, tier: str
    ) -> dict[str, Any]:
        """Preset for the tier and backend, overridden by the request, capped by settings.

        Returns:
            The ``config`` dict stored on the run (rank, alpha, lr, iters, batch, seq_len, ...).
        """
        preset = preset_for(backend, tier)
        if body.preset == "medium":
            preset = replace(preset, rank=16, alpha=32, iters=preset.iters * 2)
        overrides = {
            k: v
            for k, v in body.model_dump().items()
            if k
            in {"rank", "alpha", "learning_rate", "iters", "batch_size", "seq_len", "num_layers"}
            and v is not None
        }
        preset = replace(preset, **overrides)
        iters = preset.iters
        capped = False
        if self._settings.max_train_steps and iters > self._settings.max_train_steps:
            iters, capped = self._settings.max_train_steps, True
        return {
            "rank": preset.rank,
            "alpha": preset.alpha,
            "dropout": 0.0,
            "learning_rate": preset.learning_rate,
            "iters": iters,
            "batch_size": preset.batch_size,
            "seq_len": preset.seq_len,
            "num_layers": preset.num_layers,
            "eval_every": max(1, iters // 4),
            "seed": body.seed,
            "task_type": task.task_type,
            "preset": body.preset,
            "iters_capped": capped,
        }

    def start(self, runner: JobRunner, body: TrainingRunIn) -> TrainingRun:
        """Create the run and start the worker subprocess.

        Raises:
            NotFoundError: Unknown task or dataset.
            InvalidInputError: Backend not installed, model not runnable on it, empty dataset.
        """
        backend = body.backend or self._runtime_backend
        available = available_backends()
        if backend not in available or not available[backend]:
            raise InvalidInputError(
                f"backend {backend!r} is not installed on this machine",
                detail={"available": available},
            )
        with self._sessions() as session:
            task = session.get(Task, body.task_id)
            if task is None:
                raise NotFoundError(f"task {body.task_id} not found")
            dataset = session.get(Dataset, body.dataset_id)
            if dataset is None or dataset.task_id != task.id:
                raise NotFoundError(f"dataset {body.dataset_id} not found for this task")
            if dataset.n_train == 0:
                raise InvalidInputError("the dataset has no training records")
            profile = AutopilotService(session).latest_profile()
            tier = profile.tier if profile else "entry"
            same_backend = backend == self._runtime_backend
            model_id = (
                body.base_model
                or (self._runtime_model_id if same_backend and self._runtime_model_id else None)
                or default_model_id(backend, tier)
            )
            spec = get_model(model_id)
            if spec.repo_for(backend) is None:
                raise InvalidInputError(
                    f"model {model_id!r} has no weights for backend {backend!r}"
                )
            config = self.build_config(body, task, backend, tier)
            precision = {"mlx": "4bit-qlora", "torch": "fp32-lora", "mock": "mock"}[backend]
            job = runner.create(
                "train", {"task_id": task.id, "dataset_id": dataset.id, "backend": backend}
            )
            run = TrainingRun(
                task_id=task.id,
                dataset_id=dataset.id,
                backend=backend,
                base_model=spec.id,
                precision=precision,
                config=config,
                status="queued",
                job_id=job.id,
                log_path=job.log_path,
            )
            session.add(run)
            session.commit()
            session.refresh(run)
            task.status = "training"
            session.commit()
            run_id = run.id

        env = dict(os.environ)
        env.setdefault("PYTHONUNBUFFERED", "1")
        env["NEXUS_DB_URL"] = self._settings.resolved_db_url
        env["NEXUS_DATA_DIR"] = str(self._settings.data_dir)
        runner.start_subprocess(
            job.id,
            [sys.executable, "-m", "nexus.modules.m4_training.worker", "--run-id", run_id],
            cwd=BACKEND_DIR,
            env=env,
        )
        return self.get(run_id)

    async def cancel(self, runner: JobRunner, run_id: str) -> TrainingRun:
        """Stop the worker and mark the run cancelled."""
        run = self.get(run_id)
        if run.status in ("succeeded", "failed", "cancelled"):
            raise ConflictError(f"run {run_id} is already {run.status}")
        if run.job_id:
            with contextlib.suppress(ConflictError):  # the job may already be terminal
                await runner.cancel(run.job_id)
        with self._sessions() as session:
            row = session.get(TrainingRun, run_id)
            if row is not None and row.status not in ("succeeded", "failed"):
                row.status = "cancelled"
                row.finished_at = datetime.now(UTC)
                session.commit()
        return self.get(run_id)

    def reconcile(self) -> int:
        """On startup, fail runs whose worker died with the previous API process."""
        with self._sessions() as session:
            stale = list(
                session.scalars(
                    select(TrainingRun).where(TrainingRun.status.in_(("queued", "running")))
                )
            )
            for run in stale:
                run.status = "failed"
                run.error = "API restarted while the run was in progress"
                run.finished_at = datetime.now(UTC)
            session.commit()
            return len(stale)

    def log_text(self, run_id: str) -> str:
        """The worker's log file."""
        run = self.get(run_id)
        path = Path(run.log_path) if run.log_path else None
        return path.read_text(encoding="utf-8") if path and path.exists() else ""
