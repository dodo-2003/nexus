"""The training worker: a subprocess that runs one training run and registers the adapter.

What this file does: ``python -m nexus.modules.m4_training.worker --run-id <id>``. It loads
the run from the database, picks the backend, applies laptop manners (lower priority, pause on
battery), trains, prints ``@@nexus {...}`` progress lines for the job runner, writes
``recipe.json``, registers the adapter in M5, and updates the run row. SIGTERM asks the
training loop to stop at the next step; the runner kills the process two seconds later if it
has not exited.
Proposal: M4 QLoRA Training Engine ("behaviour appropriate to a laptop: pausing when the
machine is on battery ... yielding to foreground work").
Connects: started by ``service.TrainingService.start`` through ``core.jobs.JobRunner``;
uses ``ml.backends.select`` and ``m5_registry.service.RegistryService``.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import signal
import sys
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psutil

from nexus import __version__
from nexus.config import Settings
from nexus.core.jobs import PROGRESS_PREFIX
from nexus.db.engine import make_engine, make_session_factory
from nexus.db.models.tasks import Dataset, Task
from nexus.db.models.training import TrainingRun
from nexus.ml.backends.base import TrainConfig, TrainingCancelled, TrainProgress, TrainResult
from nexus.ml.backends.select import pick_backend
from nexus.ml.catalog import get_model
from nexus.modules.m5_registry.service import RegistryService

BATTERY_POLL_SECONDS = 5.0
METRICS_FLUSH_EVERY = 5  # steps between metrics writes to the run row

_stop_requested = False


def _emit(payload: dict[str, Any]) -> None:
    """Print one progress line for the job runner (flushed immediately)."""
    sys.stdout.write(PROGRESS_PREFIX + json.dumps(payload) + "\n")
    sys.stdout.flush()


def _log(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def _handle_sigterm(_signum: int, _frame: Any) -> None:
    global _stop_requested
    _stop_requested = True
    _log("cancel requested; stopping at the next step")


def be_nice() -> None:
    """Lower our scheduling priority so the user's foreground work stays responsive."""
    try:
        if hasattr(os, "nice"):
            os.nice(10)
        elif platform.system() == "Windows":  # pragma: no cover
            psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)  # type: ignore[attr-defined]
    except (OSError, psutil.Error):
        pass


def on_battery() -> bool:
    """True when the machine runs on battery (laptops only; desktops report no battery)."""
    try:
        battery = psutil.sensors_battery()
    except (AttributeError, OSError):
        return False
    return bool(battery is not None and not battery.power_plugged)


def wait_for_power(train_on_battery: bool) -> None:
    """Pause until the laptop is plugged in, unless the user allowed battery training."""
    if train_on_battery:
        return
    paused = False
    while on_battery() and not _stop_requested:
        if not paused:
            _log(
                "on battery power: pausing until plugged in "
                "(NEXUS_TRAIN_ON_BATTERY=true to override)"
            )
            paused = True
        time.sleep(BATTERY_POLL_SECONDS)
    if paused:
        _log("power restored: resuming")


def run_training(run_id: str) -> int:
    """Execute the run end to end. Returns the process exit code."""
    settings = Settings()
    # The API process owns the schema (it migrated at startup); the worker only needs sessions.
    factory = make_session_factory(make_engine(settings.resolved_db_url))
    with factory() as session:
        run = session.get(TrainingRun, run_id)
        if run is None:
            _log(f"run {run_id} not found")
            return 2
        task = session.get(Task, run.task_id)
        dataset = session.get(Dataset, run.dataset_id)
        if task is None or dataset is None:
            _log("task or dataset missing")
            return 2
        run.status = "running"
        run.started_at = datetime.now(UTC)
        session.commit()
        cfg = dict(run.config)
        backend_name, base_model_id = run.backend, run.base_model
        dataset_path, task_slug = Path(dataset.path), task.slug
        task_type = task.task_type

    be_nice()
    wait_for_power(settings.train_on_battery)
    spec = get_model(base_model_id)
    repo = spec.repo_for(backend_name) or spec.id
    backend = pick_backend(backend_name)
    adapter_dir = settings.data_dir / "runs" / run_id / "adapter"
    config = TrainConfig(
        run_id=run_id,
        base_model=repo,
        data_dir=dataset_path,
        adapter_dir=adapter_dir,
        rank=int(cfg["rank"]),
        alpha=int(cfg["alpha"]),
        dropout=float(cfg.get("dropout", 0.0)),
        learning_rate=float(cfg["learning_rate"]),
        iters=int(cfg["iters"]),
        batch_size=int(cfg["batch_size"]),
        seq_len=int(cfg["seq_len"]),
        eval_every=int(cfg.get("eval_every", 25)),
        seed=int(cfg.get("seed", 42)),
        num_layers=int(cfg.get("num_layers", 8)),
        task_type=task_type,
    )
    _log(
        f"NEXUS {__version__} worker: {backend_name} on {repo}, "
        f"{config.iters} iters, rank {config.rank}"
    )
    _emit({"progress": 0.0, "message": "loading model"})

    train_curve: list[list[float]] = []
    valid_curve: list[list[float]] = []
    peak = {"mb": 0.0}
    last_flush = {"step": 0}

    def on_progress(p: TrainProgress) -> None:
        wait_for_power(settings.train_on_battery)
        if p.train_loss is not None:
            train_curve.append([p.step, p.train_loss])
        if p.valid_loss is not None:
            valid_curve.append([p.step, p.valid_loss])
        if p.peak_memory_mb:
            peak["mb"] = max(peak["mb"], p.peak_memory_mb)
        _emit(
            {
                "progress": p.fraction,
                "message": p.message,
                "step": p.step,
                "total": p.total,
                "train_loss": p.train_loss,
                "valid_loss": p.valid_loss,
                "elapsed_s": round(p.elapsed_s, 1),
                "peak_memory_mb": peak["mb"] or None,
            }
        )
        if p.step - last_flush["step"] >= METRICS_FLUSH_EVERY:
            last_flush["step"] = p.step
            _write_metrics(
                factory, run_id, train_curve, valid_curve, peak["mb"], p.elapsed_s, p.step
            )

    try:
        result = backend.train(config, on_progress, lambda: _stop_requested)
    except TrainingCancelled:
        _finish(factory, run_id, "cancelled", train_curve, valid_curve, peak["mb"], None)
        _log("run cancelled")
        return 0
    except Exception as exc:
        _finish(
            factory,
            run_id,
            "failed",
            train_curve,
            valid_curve,
            peak["mb"],
            None,
            error=f"{type(exc).__name__}: {exc}",
        )
        _log(traceback.format_exc())
        return 1

    adapter_id = _register(
        factory, settings, run_id, task_slug, result, config, spec.id, backend_name, repo
    )
    _finish(
        factory,
        run_id,
        "succeeded",
        train_curve,
        valid_curve,
        result.peak_memory_mb or peak["mb"],
        result,
        adapter_id=adapter_id,
    )
    _emit(
        {
            "progress": 1.0,
            "message": "adapter registered",
            "result": {
                "adapter_id": adapter_id,
                "run_id": run_id,
                "precision": result.precision,
                "steps": result.steps,
                "duration_s": round(result.duration_s, 1),
            },
        }
    )
    return 0


def _write_metrics(
    factory: Any,
    run_id: str,
    train: list[list[float]],
    valid: list[list[float]],
    peak_mb: float,
    elapsed_s: float,
    step: int,
) -> None:
    with factory() as session:
        run = session.get(TrainingRun, run_id)
        if run is None:
            return
        run.metrics = {
            **run.metrics,
            "train_loss": train,
            "valid_loss": valid,
            "peak_memory_mb": peak_mb,
            "elapsed_s": round(elapsed_s, 1),
            "steps_completed": step,
        }
        session.commit()


def _finish(
    factory: Any,
    run_id: str,
    status: str,
    train: list[list[float]],
    valid: list[list[float]],
    peak_mb: float | None,
    result: TrainResult | None,
    *,
    error: str | None = None,
    adapter_id: str | None = None,
) -> None:
    with factory() as session:
        run = session.get(TrainingRun, run_id)
        if run is None:
            return
        run.status = status
        run.finished_at = datetime.now(UTC)
        run.error = error
        run.adapter_id = adapter_id
        metrics: dict[str, Any] = {
            **run.metrics,
            "train_loss": train,
            "valid_loss": valid,
            "peak_memory_mb": peak_mb,
        }
        if result is not None:
            run.precision = result.precision
            metrics.update(
                {
                    "duration_s": round(result.duration_s, 1),
                    "steps_completed": result.steps,
                    "final_train_loss": train[-1][1] if train else None,
                    "final_valid_loss": valid[-1][1] if valid else None,
                    **{f"backend_{k}": v for k, v in result.extra.items()},
                }
            )
        run.metrics = metrics
        task = session.get(Task, run.task_id)
        if task is not None and status == "succeeded":
            task.status = "served"
        elif task is not None and task.status == "training":
            task.status = "ready"
        session.commit()


def _register(
    factory: Any,
    settings: Settings,
    run_id: str,
    task_slug: str,
    result: TrainResult,
    config: TrainConfig,
    base_model_id: str,
    backend_name: str,
    repo: str,
) -> str:
    """Write recipe.json and register the adapter in M5 (activated for the task)."""
    recipe = {
        "nexus_version": __version__,
        "run_id": run_id,
        "task": task_slug,
        "base_model": base_model_id,
        "base_repo": repo,
        "backend": backend_name,
        "precision": result.precision,
        "rank": config.rank,
        "alpha": config.alpha,
        "dropout": config.dropout,
        "learning_rate": config.learning_rate,
        "iters": config.iters,
        "batch_size": config.batch_size,
        "seq_len": config.seq_len,
        "num_layers": config.num_layers,
        "seed": config.seed,
        "steps_completed": result.steps,
        "duration_s": round(result.duration_s, 1),
        "peak_memory_mb": result.peak_memory_mb,
        "final_train_loss": result.train_losses[-1][1] if result.train_losses else None,
        "final_valid_loss": result.valid_losses[-1][1] if result.valid_losses else None,
        "created_at": datetime.now(UTC).isoformat(),
        "platform": platform.platform(),
        **{f"backend_{k}": v for k, v in result.extra.items()},
    }
    (result.adapter_dir / "recipe.json").write_text(json.dumps(recipe, indent=2), encoding="utf-8")
    with factory() as session:
        task = session.query(Task).filter(Task.slug == task_slug).one()
        registry = RegistryService(session, settings.data_dir / "adapters", runtime=None)
        adapter = registry.register(
            task=task,
            source_dir=result.adapter_dir,
            base_model=base_model_id,
            backend=backend_name,
            recipe=recipe,
            training_run_id=run_id,
            activate=True,
            move=True,
        )
        session.commit()
        _log(f"registered adapter {adapter.name} v{adapter.version} ({adapter.size_bytes} bytes)")
        return adapter.id


def main(argv: list[str] | None = None) -> int:
    """Entry point: ``--run-id`` is required."""
    parser = argparse.ArgumentParser(description="NEXUS training worker (M4)")
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args(argv)
    signal.signal(signal.SIGTERM, _handle_sigterm)
    signal.signal(signal.SIGINT, _handle_sigterm)
    return run_training(args.run_id)


if __name__ == "__main__":
    raise SystemExit(main())
