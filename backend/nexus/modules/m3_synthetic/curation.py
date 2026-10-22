"""Curation of generated examples: de-duplication, PII scrub, format checks, balance.

What this file does: pure functions over ``(input, output)`` pairs that M3's service applies
after generation. Each step records what it removed so the health report can show it.
Following AlpaGasus, the pipeline filters for quality rather than maximising volume.
Proposal: M3 Synthetic Data Engine ("near-duplicate removal, PII scrubbing, format
validation and length balancing").
Connects: ``service.py`` calls ``curate``; reuses ``m7_privacy.detectors.scrub``.
"""

from __future__ import annotations

import json
import statistics
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz

from nexus.modules.m7_privacy.detectors import scrub

NEAR_DUPLICATE_RATIO = 90  # token-sort ratio at or above this counts as a near duplicate
LENGTH_OUTLIER_FACTOR = 3.0  # inputs longer than 3x the median (or shorter than 3 chars) go
LABEL_CAP_FACTOR = 1.5  # no label may exceed 1.5x its fair share of the target size


@dataclass(slots=True)
class Candidate:
    """A generated example on its way through curation."""

    input: str
    output: str
    source: str = "synthetic"


@dataclass(slots=True)
class CurationReport:
    """Counts of what happened, feeding ``datasets.health_report``."""

    generated: int = 0
    kept: int = 0
    exact_duplicates: int = 0
    near_duplicates: int = 0
    held_out_near_duplicates: int = 0
    format_invalid: int = 0
    length_outliers: int = 0
    label_cap: int = 0
    pii_entities_scrubbed: int = 0
    pii_examples_affected: int = 0
    label_counts: dict[str, int] = field(default_factory=dict)
    label_balance_ratio: float | None = None
    length: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Plain dict for JSON storage."""
        return {
            "generated": self.generated,
            "kept": self.kept,
            "removed": {
                "exact_duplicates": self.exact_duplicates,
                "near_duplicates": self.near_duplicates,
                "held_out_near_duplicates": self.held_out_near_duplicates,
                "format_invalid": self.format_invalid,
                "length_outliers": self.length_outliers,
                "label_cap": self.label_cap,
            },
            "pii": {
                "entities_scrubbed": self.pii_entities_scrubbed,
                "examples_affected": self.pii_examples_affected,
            },
            "label_counts": self.label_counts,
            "label_balance_ratio": self.label_balance_ratio,
            "length": self.length,
            "warnings": self.warnings,
        }


def normalise(text: str) -> str:
    """Lower-case and collapse whitespace."""
    return " ".join(text.lower().split())


def is_near_duplicate(text: str, others: list[str]) -> bool:
    """True when ``text`` is a near copy of any string in ``others``.

    Uses the token-*sort* ratio: word order does not matter, but added words do. The plan
    mentions the token-*set* ratio; that one scores any superset as a 100 % match, so a
    teacher that adds detail to a seed ("...since yesterday, on my phone") would be flagged as
    copying it. Reorderings and one-word edits still score above the threshold.
    """
    norm = normalise(text)
    return any(fuzz.token_sort_ratio(norm, o) >= NEAR_DUPLICATE_RATIO for o in others)


def validate_format(output: str, task_type: str, output_schema: dict[str, Any]) -> str | None:
    """Return the normalised output if it matches the task's contract, else ``None``.

    classify: output must be one of the labels (case-insensitive). extract: output must be a
    JSON object containing every required field. Other task types accept non-empty text.
    """
    text = output.strip()
    if not text:
        return None
    if task_type == "classify":
        labels = output_schema.get("labels", [])
        by_lower = {str(label).lower(): str(label) for label in labels}
        return by_lower.get(text.lower()) if labels else text
    if task_type == "extract":
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return None
        if not isinstance(parsed, dict):
            return None
        fields = output_schema.get("fields", [])
        if any(f not in parsed for f in fields):
            return None
        return json.dumps(parsed, ensure_ascii=False, sort_keys=True)
    return text


def curate(
    candidates: list[Candidate],
    *,
    task_type: str,
    output_schema: dict[str, Any],
    existing_inputs: list[str],
    held_out_inputs: list[str],
    target_size: int,
) -> tuple[list[Candidate], CurationReport]:
    """Run every curation step in order and report what each removed.

    Args:
        candidates: Freshly generated examples.
        task_type: classify / extract / rewrite / generate.
        output_schema: Labels or fields for format validation.
        existing_inputs: Inputs already in the task (train/valid) to de-duplicate against.
        held_out_inputs: Held-out inputs; near copies of these are contamination and are dropped.
        target_size: Used for the per-label cap.

    Returns:
        ``(kept candidates, report)``.
    """
    report = CurationReport(generated=len(candidates))
    kept: list[Candidate] = []
    seen_exact = {normalise(x) for x in existing_inputs}
    accepted_norm: list[str] = [normalise(x) for x in existing_inputs]
    held_norm = [normalise(x) for x in held_out_inputs]

    # 1. PII scrub first: an email in a near-duplicate still counts as scrubbed.
    for c in candidates:
        cleaned_in, n_in = scrub(c.input)
        cleaned_out, n_out = scrub(c.output) if task_type != "classify" else (c.output, 0)
        if n_in or n_out:
            report.pii_entities_scrubbed += n_in + n_out
            report.pii_examples_affected += 1
        c.input, c.output = cleaned_in, cleaned_out

    # 2. Format, then exact and near duplicates (including against held-out).
    for c in candidates:
        valid = validate_format(c.output, task_type, output_schema)
        if valid is None:
            report.format_invalid += 1
            continue
        c.output = valid
        norm = normalise(c.input)
        if norm in seen_exact:
            report.exact_duplicates += 1
            continue
        if is_near_duplicate(c.input, held_norm):
            report.held_out_near_duplicates += 1
            continue
        if is_near_duplicate(c.input, accepted_norm):
            report.near_duplicates += 1
            continue
        seen_exact.add(norm)
        accepted_norm.append(norm)
        kept.append(c)

    # 3. Length outliers (very short or far longer than the rest).
    if kept:
        median = statistics.median(len(c.input) for c in kept)
        trimmed = []
        for c in kept:
            if len(c.input) < 3 or len(c.input) > LENGTH_OUTLIER_FACTOR * max(median, 20):
                report.length_outliers += 1
            else:
                trimmed.append(c)
        kept = trimmed

    # 4. Label balance for classification: cap each label at 1.5x its fair share.
    if task_type == "classify" and kept:
        labels = output_schema.get("labels") or sorted({c.output for c in kept})
        cap = max(2, int(LABEL_CAP_FACTOR * target_size / max(1, len(labels))))
        counts: Counter[str] = Counter()
        balanced = []
        for c in kept:
            if counts[c.output] >= cap:
                report.label_cap += 1
                continue
            counts[c.output] += 1
            balanced.append(c)
        kept = balanced
        report.label_counts = dict(sorted(counts.items()))
        if counts:
            lo, hi = min(counts.values()), max(counts.values())
            report.label_balance_ratio = round(hi / lo, 2) if lo else None
            missing = [label for label in labels if label not in counts]
            if missing:
                report.warnings.append(f"no examples for labels: {', '.join(missing)}")
            if lo and hi / lo > 3:
                report.warnings.append(f"label imbalance: {hi} vs {lo} examples")

    # 5. Length statistics for the report.
    if kept:
        ins = [len(c.input) for c in kept]
        outs = [len(c.output) for c in kept]
        report.length = {
            "input_chars": {"min": min(ins), "median": statistics.median(ins), "max": max(ins)},
            "output_chars": {"min": min(outs), "median": statistics.median(outs), "max": max(outs)},
        }
    report.kept = len(kept)
    if report.kept < target_size * 0.5:
        report.warnings.append(
            f"only {report.kept} of {target_size} requested examples survived curation"
        )
    return kept, report
