"""Request and response shapes for M5 Adapter Registry and Runtime.

What this file does: Pydantic models for adapters, the runtime status panel, swap benchmarks
and import/export.
Proposal: M5 Adapter Registry and Multi-Adapter Runtime (deliverable: "a serving runtime with
measured adapter-swap latency and memory residency").
Connects: ``router.py`` returns these; the Adapters page renders them.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class AdapterOut(BaseModel):
    """A registered specialist."""

    id: str
    task_id: str
    name: str
    version: int
    base_model: str
    backend: str
    path: str
    size_bytes: int
    recipe: dict[str, Any]
    eval_summary: dict[str, Any]
    is_active: bool
    training_run_id: str | None
    created_at: datetime


class RuntimeOut(BaseModel):
    """What the runtime panel shows: resident base, attached adapter, swap latency, cache."""

    backend: str
    model_id: str | None
    model_loaded: bool
    load_time_ms: float | None
    loaded_adapter_id: str | None
    last_swap_ms: float | None
    swap_p50_ms: float | None
    swap_count: int
    memory_mb: float
    warm_adapters: list[str]
    cache_size: int


class LoadModelIn(BaseModel):
    """Switch the resident base model (downloads if needed)."""

    model_id: str


class SwapBenchmarkOut(BaseModel):
    """Result of swapping an adapter in and out ``rounds`` times."""

    adapter_id: str
    rounds: int
    cold_ms: float = Field(description="First load after eviction (reads from disk).")
    warm_ms_p50: float = Field(description="Median re-swap with weights cached.")
    warm_ms_max: float
    unload_ms_p50: float


class ImportOut(BaseModel):
    """What an import produced."""

    adapter: AdapterOut
    created_task: bool = Field(description="True when a draft task was created to hold it.")
