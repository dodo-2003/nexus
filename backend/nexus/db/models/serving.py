"""The ``captured_traffic``, ``requests`` and ``evaluations`` tables.

What this file does: *captured_traffic* is what the Understudy proxy recorded; *requests* is
the dispatch log, one row per ``/v1/chat/completions`` call; *evaluations* holds M8 results.
Proposal: M2 Understudy Mode, M6 Confidence Dispatcher (request log), M8 Evaluation Harness.
Connects: ``api.proxy`` writes captures; ``m6_dispatcher.service`` writes requests;
``m8_evaluation.service`` writes evaluations and aggregates all three for the dashboard.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Boolean, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from nexus.db.base import Base, IdTimestampMixin

ROUTES = ("specialist", "generalist", "cloud")
CANDIDATES = ("base", "adapter", "cloud")


class CapturedTraffic(IdTimestampMixin, Base):
    """One request/response pair recorded by the Understudy proxy while capture was on."""

    __tablename__ = "captured_traffic"

    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"))
    provider: Mapped[str] = mapped_column(String(64))  # host of the upstream, e.g. api.openai.com
    model: Mapped[str] = mapped_column(String(160))
    request: Mapped[dict[str, Any]] = mapped_column(default=dict)
    response: Mapped[dict[str, Any]] = mapped_column(default=dict)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    is_redacted: Mapped[bool] = mapped_column(Boolean, default=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)


class RequestLog(IdTimestampMixin, Base):
    """The dispatch log: every chat call, which way it went, and what it cost."""

    __tablename__ = "requests"

    input_preview: Mapped[str] = mapped_column(String(200))  # first 200 chars, for the table
    route: Mapped[str] = mapped_column(String(16))  # specialist / generalist / cloud
    task_id: Mapped[str | None] = mapped_column(String(36))
    adapter_id: Mapped[str | None] = mapped_column(String(36))
    task_match_score: Mapped[float | None] = mapped_column(Float)
    confidence: Mapped[float | None] = mapped_column(Float)  # mean token log-prob (v0 signal)
    escalated: Mapped[bool] = mapped_column(Boolean, default=False)
    escalation_refused: Mapped[bool] = mapped_column(Boolean, default=False)  # M7 said no
    refusal_reason: Mapped[str | None] = mapped_column(String(64))  # hard_local/budget/...
    redaction_count: Mapped[int] = mapped_column(Integer, default=0)
    leak_count: Mapped[int] = mapped_column(Integer, default=0)  # entities left in outbound text
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    backend: Mapped[str] = mapped_column(String(16))
    model: Mapped[str] = mapped_column(String(160), default="")


class Evaluation(IdTimestampMixin, Base):
    """One M8 result: a candidate (base / adapter / cloud) scored on a task's held-out set."""

    __tablename__ = "evaluations"

    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    adapter_id: Mapped[str | None] = mapped_column(String(36), index=True)
    dataset_id: Mapped[str | None] = mapped_column(String(36))
    candidate: Mapped[str] = mapped_column(String(16))  # base / adapter / cloud
    # accuracy, macro_f1, rouge_l, field_f1, latency_p50_ms, cost_per_1k_usd, n (JSON).
    metrics: Mapped[dict[str, Any]] = mapped_column(default=dict)
    per_example_path: Mapped[str | None] = mapped_column(String(512))
    job_id: Mapped[str | None] = mapped_column(String(36))
    notes: Mapped[str | None] = mapped_column(Text)
