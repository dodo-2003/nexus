"""Request and response shapes for M4 QLoRA Training Engine.

What this file does: Pydantic models for starting a run (task, dataset, base model, preset or
custom overrides) and reading runs with their metrics.
Proposal: M4 QLoRA Training Engine (deliverable: "a training service producing versioned
adapters and recipes").
Connects: ``router.py``; the Training pages.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

Preset = Literal["small", "medium", "custom"]


class TrainingRunIn(BaseModel):
    """Start a training run."""

    task_id: str
    dataset_id: str
    base_model: str | None = Field(default=None, description="Catalogue id; default: M1's pick.")
    backend: str | None = Field(
        default=None, description="mlx | torch | mock; default: the runtime's."
    )
    preset: Preset = Field(
        default="small", description="small = tier preset; medium = 2x iters and rank 16."
    )
    rank: int | None = Field(default=None, ge=1, le=256)
    alpha: int | None = Field(default=None, ge=1, le=512)
    learning_rate: float | None = Field(default=None, gt=0, le=1)
    iters: int | None = Field(default=None, ge=1, le=100000)
    batch_size: int | None = Field(default=None, ge=1, le=64)
    seq_len: int | None = Field(default=None, ge=32, le=32768)
    num_layers: int | None = Field(default=None, ge=1, le=128)
    seed: int = 42


class TrainingRunOut(BaseModel):
    """A run with its config, status and metrics."""

    id: str
    task_id: str
    dataset_id: str
    backend: str
    base_model: str
    precision: str
    config: dict[str, Any]
    status: str
    started_at: datetime | None
    finished_at: datetime | None
    metrics: dict[str, Any]
    log_path: str | None
    adapter_id: str | None
    job_id: str | None
    error: str | None
    created_at: datetime
