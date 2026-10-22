"""M7 Privacy Firewall: redact sensitive entities into placeholders, rehydrate answers, refuse.

What this file does: ``redact`` replaces every detected entity with a consistent placeholder
(``<EMAIL_1>``, ``<PHONE_1>``: the same value gets the same placeholder throughout a request),
``rehydrate`` puts the originals back into the cloud's answer, and ``escalation_allowed``
applies the sensitivity threshold: above it the request stays local and the user is told why.
``stats`` reports leakage over the request log.
Proposal: M7 Privacy Firewall ("transmits only the redacted form, and rehydrates the
original entities locally in the returned response. Where a request's sensitivity cannot be
reduced below the configured threshold, escalation is refused").
Connects: ``m6_dispatcher.service`` calls these before any cloud call; ``router.py`` exposes
the debug endpoint and stats; ``m3_synthetic`` reuses ``detectors.scrub``.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus.db.models.serving import RequestLog
from nexus.modules.m7_privacy.detectors import Span, detect_all, sensitivity_score

PLACEHOLDER_RE = re.compile(r"<([A-Z_]+)_(\d+)>")


@dataclass(slots=True)
class Redaction:
    """The result of redacting one or more texts with one shared placeholder map."""

    texts: list[str]
    placeholders: dict[str, str] = field(default_factory=dict)  # placeholder -> original
    spans: list[list[Span]] = field(default_factory=list)  # per text
    counts_by_kind: dict[str, int] = field(default_factory=dict)

    @property
    def count(self) -> int:
        """Placeholders substituted (occurrences, not distinct values)."""
        return sum(len(s) for s in self.spans)

    @property
    def score(self) -> int:
        """Sensitivity score: the sum of entity weights over all occurrences."""
        return sum(sensitivity_score(s) for s in self.spans)


class PlaceholderMap:
    """Assigns ``<KIND_n>`` placeholders, reusing one for repeated values."""

    def __init__(self) -> None:
        """Start empty."""
        self.by_value: dict[tuple[str, str], str] = {}
        self.by_placeholder: dict[str, str] = {}
        self._counters: Counter[str] = Counter()

    def placeholder_for(self, kind: str, value: str) -> str:
        """Return the placeholder for ``value`` of ``kind``, allocating one if new."""
        key = (kind, value)
        if key not in self.by_value:
            self._counters[kind] += 1
            placeholder = f"<{kind}_{self._counters[kind]}>"
            self.by_value[key] = placeholder
            self.by_placeholder[placeholder] = value
        return self.by_value[key]


def redact(texts: list[str], placeholder_map: PlaceholderMap | None = None) -> Redaction:
    """Redact several texts (e.g. every message of a request) with one shared map.

    Args:
        texts: Texts to redact, in order.
        placeholder_map: Reuse a map to keep placeholders consistent across calls.

    Returns:
        A ``Redaction`` with the redacted texts, the map, and per-text spans.
    """
    pmap = placeholder_map or PlaceholderMap()
    out_texts: list[str] = []
    all_spans: list[list[Span]] = []
    counts: Counter[str] = Counter()
    for text in texts:
        spans = detect_all(text)
        pieces: list[str] = []
        last = 0
        for span in spans:
            pieces.append(text[last : span.start])
            pieces.append(pmap.placeholder_for(span.kind, span.text))
            last = span.end
            counts[span.kind] += 1
        pieces.append(text[last:])
        out_texts.append("".join(pieces))
        all_spans.append(spans)
    return Redaction(
        texts=out_texts,
        placeholders=dict(pmap.by_placeholder),
        spans=all_spans,
        counts_by_kind=dict(counts),
    )


def rehydrate(text: str, placeholders: dict[str, str]) -> str:
    """Put the original values back where the cloud answer repeats a placeholder.

    Tolerates placeholders the model mangled slightly (``EMAIL_1`` without the brackets).

    Args:
        text: The cloud's answer.
        placeholders: placeholder -> original.

    Returns:
        The rehydrated text.
    """
    if not placeholders:
        return text
    for placeholder, original in placeholders.items():
        text = text.replace(placeholder, original)
        bare = placeholder.strip("<>")
        text = re.sub(rf"(?<![A-Z_]){re.escape(bare)}(?![A-Z0-9_])", original, text)
    return text


def leaks_in(texts: list[str]) -> int:
    """Count entities a detector still finds in texts that are about to leave the machine.

    Used right before a cloud call; the count is stored on the request so the leakage rate
    is measured, not assumed.
    """
    return sum(len(detect_all(t)) for t in texts)


def escalation_allowed(redaction: Redaction, threshold: int) -> tuple[bool, str | None]:
    """Apply the sensitivity threshold.

    Returns:
        ``(allowed, reason)`` where reason is ``"sensitivity"`` when refused.
    """
    if redaction.score > threshold:
        return False, "sensitivity"
    return True, None


class PrivacyService:
    """Stats over the request log (the redaction functions above are pure)."""

    def __init__(self, session: Session) -> None:
        """Bind to a session."""
        self._session = session

    def stats(self) -> dict[str, Any]:
        """Aggregate redaction and leakage numbers from ``requests``."""
        s = self._session
        total = s.scalar(select(func.count()).select_from(RequestLog)) or 0
        escalated = s.scalar(select(func.count()).where(RequestLog.escalated.is_(True))) or 0
        refused = s.scalar(select(func.count()).where(RequestLog.escalation_refused.is_(True))) or 0
        redactions = s.scalar(select(func.coalesce(func.sum(RequestLog.redaction_count), 0))) or 0
        with_redactions = s.scalar(select(func.count()).where(RequestLog.redaction_count > 0)) or 0
        leaks = s.scalar(select(func.coalesce(func.sum(RequestLog.leak_count), 0))) or 0
        leaked_requests = (
            s.scalar(
                select(func.count()).where(
                    RequestLog.escalated.is_(True), RequestLog.leak_count > 0
                )
            )
            or 0
        )
        reasons = s.execute(
            select(RequestLog.refusal_reason, func.count())
            .where(RequestLog.refusal_reason.is_not(None))
            .group_by(RequestLog.refusal_reason)
        ).all()
        return {
            "requests_total": int(total),
            "escalated": int(escalated),
            "escalation_refused": int(refused),
            "redactions_total": int(redactions),
            "requests_with_redactions": int(with_redactions),
            "leaks_total": int(leaks),
            "leakage_rate": (leaked_requests / escalated) if escalated else 0.0,
            "refusal_reasons": {str(k): int(v) for k, v in reasons},
        }
