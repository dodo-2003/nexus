"""HTTP routes for M7: ``/api/v1/privacy/redact`` (debug) and ``/api/v1/privacy/stats``.

What this file does: translates HTTP to the redaction functions and ``PrivacyService``.
Proposal: M7 Privacy Firewall. Connects: mounted by ``nexus.api.router``; the Playground's
redaction diff calls ``redact``; the Dashboard shows ``stats``.
"""

from __future__ import annotations

from fastapi import APIRouter

from nexus.core.settings_store import SettingsStore
from nexus.db.engine import SessionDep
from nexus.modules.m7_privacy.schemas import PrivacyStatsOut, RedactIn, RedactOut, SpanOut
from nexus.modules.m7_privacy.service import PrivacyService, escalation_allowed, redact

router = APIRouter(prefix="/api/v1/privacy", tags=["m7-privacy"])


@router.post("/redact", response_model=RedactOut)
def redact_text(body: RedactIn, session: SessionDep) -> RedactOut:
    """Show what the cloud would see for ``text`` and whether escalation would be allowed."""
    threshold = int(SettingsStore(session).get("sensitivity_threshold"))
    redaction = redact([body.text])
    allowed, _reason = escalation_allowed(redaction, threshold)
    spans = redaction.spans[0]
    # Map each span back to its placeholder for the diff view.
    placeholder_by_value = {v: k for k, v in redaction.placeholders.items()}
    return RedactOut(
        redacted=redaction.texts[0],
        placeholders=redaction.placeholders,
        spans=[
            SpanOut(
                kind=s.kind,
                start=s.start,
                end=s.end,
                placeholder=placeholder_by_value.get(s.text, f"<{s.kind}>"),
            )
            for s in spans
        ],
        sensitivity_score=redaction.score,
        sensitivity_threshold=threshold,
        escalation_allowed=allowed,
        counts_by_kind=redaction.counts_by_kind,
    )


@router.get("/stats", response_model=PrivacyStatsOut)
def privacy_stats(session: SessionDep) -> PrivacyStatsOut:
    """Redaction and leakage numbers over the request log."""
    return PrivacyStatsOut(**PrivacyService(session).stats())
