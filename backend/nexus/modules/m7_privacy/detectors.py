"""Sensitive-entity detectors: regexes (plus Luhn for cards) that find what must not leave.

What this file does: each detector finds spans of one entity type in a text and returns them
with a placeholder prefix (``EMAIL``, ``PHONE``, ...) and a sensitivity weight. ``detect_all``
merges overlapping spans, longest first. The name detector is a deliberately weak heuristic
(two capitalised words) and is labelled as such; Presidio or spaCy NER is the P8 upgrade.
Proposal: M7 Privacy Firewall ("detects personally identifying information, credentials and
secrets"); reused by M3 for the PII scrub of synthetic data.
Connects: ``m7_privacy.service`` builds placeholder maps from these spans;
``m3_synthetic.curation`` calls ``scrub`` to replace entities in generated examples.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

# Sensitivity weights: how much each entity type adds to a request's sensitivity score.
# M7 refuses escalation above ``sensitivity_threshold`` (default 6) from settings.
WEIGHTS = {
    "EMAIL": 2,
    "PHONE": 2,
    "URL": 1,
    "IBAN": 4,
    "CARD": 5,
    "API_KEY": 5,
    "NAME": 1,
}


@dataclass(frozen=True, slots=True)
class Span:
    """One detected entity."""

    start: int
    end: int
    kind: str  # placeholder prefix, e.g. EMAIL
    text: str

    @property
    def weight(self) -> int:
        """Sensitivity contribution of this span."""
        return WEIGHTS.get(self.kind, 1)


EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
# International and local phone numbers with 8 to 15 digits, allowing separators.
PHONE_RE = re.compile(r"(?<![\w/])(?:\+?\d[\d\s().-]{6,}\d)(?![\w/])")
URL_RE = re.compile(r"\bhttps?://[^\s<>\"']+|\bwww\.[^\s<>\"']+", re.IGNORECASE)
IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}(?:\s?[A-Z0-9]{1,4})?\b")
CARD_RE = re.compile(r"\b(?:\d[ -]?){13,19}\b")
# Long opaque tokens with a known prefix, or long hex/base64-ish strings.
API_KEY_RE = re.compile(
    r"\b(?:sk|pk|rk|ghp|gho|xox[abp]|AKIA|AIza)[A-Za-z0-9_\-]{12,}\b|\b[A-Fa-f0-9]{32,}\b"
)
# WEAK HEURISTIC: two or more consecutive capitalised words not at the start of a sentence
# (so "Please Refund" at a sentence start is skipped). Expect false positives and misses.
NAME_RE = re.compile(r"(?<![.!?]\s)(?<!^)\b([A-Z][a-z]+(?:\s[A-Z][a-z]+)+)\b")
NAME_STOPLIST = frozenset(
    {
        "Apple Silicon",
        "United States",
        "New York",
        "Hugging Face",
        "Open Source",
        "Study Mode",
        "Lab Mode",
    }
)


def luhn_ok(number: str) -> bool:
    """Luhn checksum, which real card numbers satisfy and random digit runs mostly do not.

    Args:
        number: Digits, possibly with spaces or dashes.

    Returns:
        True when the checksum holds.
    """
    digits = [int(c) for c in number if c.isdigit()]
    if len(digits) < 13:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _regex_detector(kind: str, pattern: re.Pattern[str]) -> Callable[[str], list[Span]]:
    def detect(text: str) -> list[Span]:
        return [Span(m.start(), m.end(), kind, m.group(0)) for m in pattern.finditer(text)]

    return detect


def detect_cards(text: str) -> list[Span]:
    """Card-like digit runs that pass Luhn."""
    return [
        Span(m.start(), m.end(), "CARD", m.group(0))
        for m in CARD_RE.finditer(text)
        if luhn_ok(m.group(0))
    ]


def detect_phones(text: str) -> list[Span]:
    """Phone numbers with 8 to 15 digits (skips things that are really card numbers)."""
    spans = []
    for m in PHONE_RE.finditer(text):
        digits = sum(c.isdigit() for c in m.group(0))
        if 8 <= digits <= 15 and not luhn_ok(m.group(0)):
            spans.append(Span(m.start(), m.end(), "PHONE", m.group(0)))
    return spans


def detect_names(text: str) -> list[Span]:
    """Capitalised word pairs, minus a small stop-list. Weak by design; see the module docstring."""
    return [
        Span(m.start(1), m.end(1), "NAME", m.group(1))
        for m in NAME_RE.finditer(text)
        if m.group(1) not in NAME_STOPLIST
    ]


DETECTORS: tuple[Callable[[str], list[Span]], ...] = (
    _regex_detector("EMAIL", EMAIL_RE),
    _regex_detector("URL", URL_RE),
    _regex_detector("API_KEY", API_KEY_RE),
    _regex_detector("IBAN", IBAN_RE),
    detect_cards,
    detect_phones,
    detect_names,
)


def detect_all(text: str, kinds: Iterable[str] | None = None) -> list[Span]:
    """Run every detector and return non-overlapping spans in text order.

    When spans overlap (an email inside a URL, a card inside a phone match), the longer span
    wins; ties go to the detector listed first (emails, URLs, keys before names).

    Args:
        text: The text to scan.
        kinds: Restrict to these placeholder kinds (default: all).

    Returns:
        Sorted, non-overlapping ``Span`` objects.
    """
    wanted = set(kinds) if kinds else None
    candidates: list[tuple[int, int, Span]] = []
    for order, detector in enumerate(DETECTORS):
        for span in detector(text):
            if wanted is None or span.kind in wanted:
                candidates.append((-(span.end - span.start), order, span))
    candidates.sort(key=lambda t: (t[0], t[1], t[2].start))
    chosen: list[Span] = []
    for _, _, span in candidates:
        if all(span.end <= c.start or span.start >= c.end for c in chosen):
            chosen.append(span)
    return sorted(chosen, key=lambda s: s.start)


def scrub(text: str, kinds: Iterable[str] | None = None) -> tuple[str, int]:
    """Replace every detected entity with ``<KIND>`` (no numbering; for dataset cleaning).

    Args:
        text: Text to clean.
        kinds: Restrict to these kinds.

    Returns:
        ``(cleaned text, number of replacements)``.
    """
    spans = detect_all(text, kinds)
    if not spans:
        return text, 0
    out: list[str] = []
    last = 0
    for span in spans:
        out.append(text[last : span.start])
        out.append(f"<{span.kind}>")
        last = span.end
    out.append(text[last:])
    return "".join(out), len(spans)


def sensitivity_score(spans: Iterable[Span]) -> int:
    """Sum of the weights of the spans (what M7 compares with the threshold)."""
    return sum(s.weight for s in spans)
