"""Request and response shapes for M7 Privacy Firewall.

What this file does: Pydantic models for the redaction debug endpoint and the privacy stats.
Proposal: M7 Privacy Firewall (deliverable: "a redaction and rehydration service, evaluated
on leakage rate and on the quality impact that redaction imposes").
Connects: ``router.py``; the Playground's redaction diff and the Dashboard.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class SpanOut(BaseModel):
    """One detected entity (positions refer to the original text)."""

    kind: str
    start: int
    end: int
    placeholder: str


class RedactIn(BaseModel):
    """Text to redact (debug endpoint: shows the placeholders)."""

    text: str = Field(min_length=1, max_length=50000)


class RedactOut(BaseModel):
    """What the cloud would see, and what stays on the machine."""

    redacted: str
    placeholders: dict[str, str] = Field(description="placeholder -> original (never leaves)")
    spans: list[SpanOut]
    sensitivity_score: int
    sensitivity_threshold: int
    escalation_allowed: bool = Field(description="False when the score is above the threshold.")
    counts_by_kind: dict[str, int]


class PrivacyStatsOut(BaseModel):
    """Aggregates over the request log."""

    requests_total: int
    escalated: int
    escalation_refused: int
    redactions_total: int = Field(description="Placeholders substituted across all requests.")
    requests_with_redactions: int
    leaks_total: int = Field(description="Entities found in outbound payloads after redaction.")
    leakage_rate: float = Field(description="Escalated requests with a leak / escalated requests.")
    refusal_reasons: dict[str, int]
