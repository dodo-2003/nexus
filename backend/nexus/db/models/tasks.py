"""The ``tasks``, ``task_examples`` and ``datasets`` tables.

What this file does: a *task* is a thing the user wants a specialist for; *examples* are its
input/output pairs from any source; a *dataset* is a frozen, curated snapshot used by one
training run.
Proposal: M2 Dual-mode Data Acquisition (tasks, Blueprint spec) and M3 Synthetic Data Engine
(datasets, health report).
Connects: ``m2_acquisition.service`` creates tasks and examples; ``m3_synthetic.service`` reads
examples (never the held-out split) and writes datasets; ``m4_training`` reads datasets.

Rule enforced here: ``TaskExample.split`` is one of train / valid / held_out, and the held-out
rows are assigned when the task is created, before any synthesis can read them.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Boolean, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from nexus.db.base import Base, IdTimestampMixin

TASK_TYPES = ("classify", "extract", "rewrite", "generate")
INTAKE_MODES = ("blueprint", "understudy")
EXAMPLE_SOURCES = ("user", "captured", "synthetic")
SPLITS = ("train", "valid", "held_out")
TASK_STATUSES = ("draft", "ready", "training", "served")


class Task(IdTimestampMixin, Base):
    """A task the user wants a specialist for (support-ticket classifier, invoice extractor)."""

    __tablename__ = "tasks"

    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    task_type: Mapped[str] = mapped_column(String(16))  # classify / extract / rewrite / generate
    # For classify: {"labels": [...]}; for extract: {"fields": [...]}; free-form otherwise.
    input_schema: Mapped[dict[str, Any]] = mapped_column(default=dict)
    output_schema: Mapped[dict[str, Any]] = mapped_column(default=dict)
    intake_mode: Mapped[str] = mapped_column(String(16), default="blueprint")
    # The compiled Blueprint questionnaire (objective, tone, edge cases, generation prompt).
    spec: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(16), default="draft")

    examples: Mapped[list[TaskExample]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )


class TaskExample(IdTimestampMixin, Base):
    """One input/output pair. ``source`` says where it came from; ``split`` what it is for."""

    __tablename__ = "task_examples"

    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    input: Mapped[str] = mapped_column(Text)
    output: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16), default="user")  # user/captured/synthetic
    split: Mapped[str] = mapped_column(String(16), default="train")  # train/valid/held_out
    quality_score: Mapped[float | None] = mapped_column(Float)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)

    task: Mapped[Task] = relationship(back_populates="examples")


class Dataset(IdTimestampMixin, Base):
    """A frozen JSONL snapshot on disk plus the health report M3 produced with it."""

    __tablename__ = "datasets"

    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    teacher: Mapped[str] = mapped_column(String(32), default="local")  # local / cloud / none
    n_train: Mapped[int] = mapped_column(Integer, default=0)
    n_valid: Mapped[int] = mapped_column(Integer, default=0)
    n_held_out: Mapped[int] = mapped_column(Integer, default=0)
    # duplicates removed, PII scrubbed, length stats, label balance, warnings (JSON).
    health_report: Mapped[dict[str, Any]] = mapped_column(default=dict)
    path: Mapped[str] = mapped_column(String(512))  # data/datasets/<id>/ with train/valid jsonl
    job_id: Mapped[str | None] = mapped_column(String(36))
