"""Request and response shapes for M6 Confidence Dispatcher.

What this file does: Pydantic models for the route preview, dispatch settings, the request
log and the routing precision/recall report. The chat shapes live in ``api.openai_compat``.
Proposal: M6 Confidence Dispatcher and Cascade (deliverable: "a dispatcher, a comparative
evaluation of routing signals, and a cost-quality Pareto analysis").
Connects: ``router.py``; the Playground and Dashboard.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Route = Literal["specialist", "generalist", "cloud"]


class DispatchPreviewIn(BaseModel):
    """Ask where a request would go, without generating."""

    text: str = Field(min_length=1, max_length=20000)
    model: str = Field(default="auto", description="auto | generalist | <adapter name>")
    hard_local: bool | None = None


class DispatchPreviewOut(BaseModel):
    """The first half of the decision (the confidence gate needs a generation)."""

    planned_route: Literal["specialist", "generalist"]
    task_id: str | None
    task_slug: str | None
    adapter_id: str | None
    adapter_name: str | None
    task_match_score: float
    task_match_threshold: float
    probabilities: dict[str, float]
    escalation_possible: bool = Field(description="False under hard-local or an exhausted budget.")
    escalation_blocker: str | None = Field(description="hard_local | budget | None")
    budget_used_today: int
    budget_per_day: int
    sensitivity_score: int
    sensitivity_threshold: int
    redactions: int


class DispatchSettingsOut(BaseModel):
    """The dispatcher's knobs (a view over the settings store)."""

    hard_local: bool
    escalation_budget_per_day: int
    task_match_threshold: float
    confidence_threshold: float
    confidence_signal: str
    sensitivity_threshold: int
    cloud_provider: str
    cloud_model: str
    budget_used_today: int
    classifier_tasks: int
    classifier_examples: int


class DispatchSettingsPatch(BaseModel):
    """Any subset of the knobs."""

    model_config = {"extra": "forbid"}

    hard_local: bool | None = None
    escalation_budget_per_day: int | None = Field(default=None, ge=0)
    task_match_threshold: float | None = Field(default=None, ge=0, le=1)
    confidence_threshold: float | None = Field(default=None, le=0)
    confidence_signal: str | None = None
    sensitivity_threshold: int | None = Field(default=None, ge=0)
    cloud_provider: Literal["mock", "openai_compatible"] | None = None
    cloud_model: str | None = None


class RequestLogOut(BaseModel):
    """One row of the dispatch log."""

    id: str
    created_at: datetime
    input_preview: str
    route: Route
    task_id: str | None
    adapter_id: str | None
    task_match_score: float | None
    confidence: float | None
    escalated: bool
    escalation_refused: bool
    refusal_reason: str | None
    redaction_count: int
    leak_count: int
    latency_ms: float
    tokens_in: int
    tokens_out: int
    cost_usd: float
    backend: str
    model: str


class RequestsPageOut(BaseModel):
    """A page of the dispatch log."""

    items: list[RequestLogOut]
    total: int
    page: int
    size: int


class PrecisionOut(BaseModel):
    """Routing precision / recall of the task classifier on held-out examples."""

    n_examples: int
    n_tasks: int
    accuracy: float
    macro_precision: float
    macro_recall: float
    per_task: dict[str, dict[str, float]] = Field(description="slug -> precision, recall, n")
    none_precision: float = Field(description="How often 'no task' predictions were right.")
    none_recall: float
