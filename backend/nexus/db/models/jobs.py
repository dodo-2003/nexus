"""The ``jobs`` and ``settings`` tables.

What this file does: *jobs* tracks every long-running operation (synthesise, train, evaluate)
with progress, result and the worker pid; *settings* is a key-value store for user-changeable
configuration (backend preference, cloud key, escalation budget, ...).
Proposal: supports M3, M4, M8 (jobs) and every module (settings); plan ADR 0004.
Connects: ``core.jobs.JobRunner`` owns the jobs table; ``core.settings_store`` owns settings.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from nexus.db.base import Base, IdTimestampMixin, UTCDateTime

JOB_KINDS = ("synthesize", "train", "evaluate", "seed", "mock")
JOB_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")


class Job(IdTimestampMixin, Base):
    """A long-running job. ``progress`` is 0..1; terminal statuses never change again."""

    __tablename__ = "jobs"

    kind: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    message: Mapped[str] = mapped_column(String(500), default="")
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)  # what the job was asked
    result: Mapped[dict[str, Any] | None] = mapped_column(default=None)  # what it produced
    error: Mapped[str | None] = mapped_column(Text)
    pid: Mapped[int | None] = mapped_column(Integer)  # subprocess workers only
    log_path: Mapped[str | None] = mapped_column(String(512))
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)


class Setting(IdTimestampMixin, Base):
    """One user-changeable setting. Secrets are stored but never returned by the API."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    value: Mapped[dict[str, Any]] = mapped_column(default=dict)  # always {"value": ...}
