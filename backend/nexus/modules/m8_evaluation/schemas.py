"""Request and response shapes for M8 Evaluation Harness and Dashboard.

What this file does: Pydantic models for starting an evaluation (optionally on an explicit
list of held-out example ids), reading results, and the dashboard summary (cards + chart
series).
Proposal: M8 Evaluation Harness and Dashboard ("designed to report negative results").
Connects: ``router.py``; the Dashboard and Adapters pages.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

Candidate = Literal["base", "adapter", "cloud"]


class EvaluateIn(BaseModel):
    """Score candidates on a task's held-out examples."""

    task_id: str
    adapter_id: str | None = Field(
        default=None, description="Defaults to the task's active adapter."
    )
    candidates: list[Candidate] = Field(default=["base", "adapter"])
    max_examples: int = Field(default=200, ge=1, le=5000)
    example_ids: list[str] | None = Field(
        default=None,
        min_length=1,
        max_length=5000,
        description=(
            "Score only these held-out examples, e.g. the rows imported from a public test "
            "split (ids from GET /api/v1/tasks/{task_id}/examples?split=held_out). Every id "
            "must be a live held-out row of the task, and there may be at most max_examples "
            "of them. Unset: the first max_examples held-out rows by creation time."
        ),
    )

    @model_validator(mode="after")
    def _example_ids_fit(self) -> EvaluateIn:
        if self.example_ids is None:
            return self
        if len(set(self.example_ids)) != len(self.example_ids):
            raise ValueError("example_ids must not repeat")
        if len(self.example_ids) > self.max_examples:
            raise ValueError(
                f"example_ids lists {len(self.example_ids)} rows but max_examples is "
                f"{self.max_examples}: raise max_examples or send fewer ids (rows are never "
                "dropped silently)"
            )
        return self


class EvaluationOut(BaseModel):
    """One candidate's result."""

    id: str
    task_id: str
    adapter_id: str | None
    dataset_id: str | None
    candidate: Candidate
    metrics: dict[str, Any]
    per_example_path: str | None
    job_id: str | None
    notes: str | None
    created_at: datetime


class ExampleResultOut(BaseModel):
    """One held-out example as each candidate answered it."""

    input: str
    expected: str
    prediction: str = Field(description="The raw model answer, unchanged.")
    correct: bool
    latency_ms: float
    scores: dict[str, Any]
    mapped_label: str | None = Field(
        default=None, description="Classify only: the allowed label the answer mapped to."
    )
    invalid: bool | None = Field(
        default=None, description="Classify only: no single label matched (scored as wrong)."
    )
    map_method: str | None = Field(
        default=None, description="Classify only: exact / contained / fuzzy / invalid."
    )


class QualityPoint(BaseModel):
    """Base vs adapter (vs cloud) on one task, for the quality chart."""

    task: str
    task_id: str
    metric: str
    base: float | None
    adapter: float | None
    cloud: float | None
    delta: float | None = Field(description="adapter - base; negative means the adapter lost.")
    n: int


class RouteDay(BaseModel):
    """Requests per route on one day."""

    day: str
    specialist: int
    generalist: int
    cloud: int


class DashboardSummaryOut(BaseModel):
    """Everything the Dashboard page shows."""

    backend: str
    model: str | None
    demo_mode: bool
    startup_warnings: list[str]
    requests_total: int
    requests_local: int
    local_share: float
    requests_by_route: dict[str, int]
    seeded_requests: int = Field(description="Demo rows inserted by the seed script (labelled).")
    cloud_spend_usd: float
    cloud_spend_avoided_usd: float = Field(
        description="Local requests x average cloud cost per request."
    )
    cost_per_1k_local_usd: float
    cost_per_1k_cloud_usd: float
    active_adapters: int
    latest_eval: QualityPoint | None
    quality_by_task: list[QualityPoint]
    honest_losses: list[QualityPoint] = Field(
        description="Tasks where the adapter scored below base."
    )
    route_share_over_time: list[RouteDay]
    dispatch_precision: dict[str, Any]
    privacy: dict[str, Any]
