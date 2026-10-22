"""The ``training_runs`` and ``adapters`` tables.

What this file does: a *training run* is one M4 job (backend, base model, config, metrics,
log); an *adapter* is its registered output, a versioned specialist with a reproducible recipe.
Proposal: M4 QLoRA Training Engine and M5 Adapter Registry.
Connects: ``m4_training.worker`` writes runs and metrics; ``m5_registry.service`` creates and
activates adapters; ``m8_evaluation`` fills ``eval_summary``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from nexus.db.base import Base, IdTimestampMixin, UTCDateTime

RUN_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")


class TrainingRun(IdTimestampMixin, Base):
    """One fine-tuning job: what was trained, on what, with which settings, and how it went."""

    __tablename__ = "training_runs"

    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id", ondelete="SET NULL"))
    backend: Mapped[str] = mapped_column(String(16))  # mlx / torch / mock
    base_model: Mapped[str] = mapped_column(String(160))  # catalogue id
    # "4bit-qlora" (mlx), "bf16-lora" / "fp32-lora" (torch), "mock". Shown on the dashboard so
    # nobody mistakes a CPU LoRA run for the QLoRA path the thesis is about.
    precision: Mapped[str] = mapped_column(String(32))
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)  # rank, alpha, lr, iters, ...
    status: Mapped[str] = mapped_column(String(16), default="queued")
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # train/valid loss curve, peak memory MB, duration s, steps completed (JSON).
    metrics: Mapped[dict[str, Any]] = mapped_column(default=dict)
    log_path: Mapped[str | None] = mapped_column(String(512))
    adapter_id: Mapped[str | None] = mapped_column(String(36))
    job_id: Mapped[str | None] = mapped_column(String(36), index=True)
    error: Mapped[str | None] = mapped_column(Text)


class Adapter(IdTimestampMixin, Base):
    """A registered specialist: a LoRA adapter directory plus the recipe that produced it."""

    __tablename__ = "adapters"

    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    version: Mapped[int] = mapped_column(Integer, default=1)
    base_model: Mapped[str] = mapped_column(String(160))
    backend: Mapped[str] = mapped_column(String(16))
    path: Mapped[str] = mapped_column(String(512))  # data/adapters/<task-slug>/v<n>/
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    # Everything needed to reproduce the run: base model, dataset id, config, backend, versions.
    recipe: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # Latest M8 summary: accuracy / f1 / rouge vs base, latency, cost (JSON).
    eval_summary: Mapped[dict[str, Any]] = mapped_column(default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    training_run_id: Mapped[str | None] = mapped_column(String(36))
