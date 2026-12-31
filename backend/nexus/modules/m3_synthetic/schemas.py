"""Request and response shapes for M3 Synthetic Data Engine.

What this file does: Pydantic models for starting a generation job and reading datasets with
their health reports.
Proposal: M3 Synthetic Data Engine (deliverable: "a generation and curation pipeline that
produces a dataset-health report alongside the dataset itself").
Connects: ``router.py``; the Datasets page.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

Teacher = Literal["local", "cloud", "endpoint"]


class GenerateIn(BaseModel):
    """Start a synthesis job for a task."""

    task_id: str
    target_size: int = Field(default=60, ge=5, le=5000, description="Synthetic examples wanted.")
    teacher: Teacher = Field(
        default="local",
        description=(
            "local = the resident backend (free); endpoint = an external OpenAI-compatible "
            "teacher (NEXUS_TEACHER_*); cloud = disclosed one-time cost (Phase 5)."
        ),
    )
    valid_fraction: float = Field(default=0.15, ge=0.0, le=0.5)
    seed: int = Field(default=42)
    name: str | None = Field(default=None, description="Dataset name; defaults to task + time.")


class DatasetOut(BaseModel):
    """A frozen dataset with its health report."""

    id: str
    task_id: str
    name: str
    teacher: str
    n_train: int
    n_valid: int
    n_held_out: int
    health_report: dict[str, Any]
    path: str
    job_id: str | None
    created_at: datetime


class DatasetRecordOut(BaseModel):
    """One JSONL record, flattened for preview."""

    input: str
    output: str
