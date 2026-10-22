"""Task-appropriate metrics: exact match, accuracy, macro-F1, field-level F1, ROUGE-L.

What this file does: pure functions over predictions and references, chosen by task type:
classify -> accuracy and macro-F1; extract -> field-level F1 over the JSON fields; rewrite
and generate -> ROUGE-L (longest common subsequence F1) plus exact match.
Proposal: M8 Evaluation Harness ("auto-generates task-appropriate evaluation from the
held-out set").
Connects: ``service.py`` scores every held-out example with ``score_example`` and summarises
with ``aggregate``; the mock backend's deliberate misses exercise the losing case.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any

_WS = re.compile(r"\s+")


def normalise(text: str) -> str:
    """Lower-case, collapse whitespace, drop trailing punctuation (for label comparison)."""
    return _WS.sub(" ", text.strip().lower()).rstrip(".!?:;,")


def exact_match(pred: str, ref: str) -> bool:
    """True when the normalised texts are identical."""
    return normalise(pred) == normalise(ref)


def accuracy(preds: list[str], refs: list[str]) -> float:
    """Share of exact matches."""
    if not refs:
        return 0.0
    return sum(exact_match(p, r) for p, r in zip(preds, refs, strict=True)) / len(refs)


def macro_f1(preds: list[str], refs: list[str]) -> float:
    """Mean F1 over the reference labels (rare labels count as much as common ones)."""
    if not refs:
        return 0.0
    p_norm = [normalise(p) for p in preds]
    r_norm = [normalise(r) for r in refs]
    labels = sorted(set(r_norm))
    f1s = []
    for label in labels:
        tp = sum(1 for p, r in zip(p_norm, r_norm, strict=True) if p == label and r == label)
        fp = sum(1 for p, r in zip(p_norm, r_norm, strict=True) if p == label and r != label)
        fn = sum(1 for p, r in zip(p_norm, r_norm, strict=True) if p != label and r == label)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1s.append(2 * precision * recall / (precision + recall) if precision + recall else 0.0)
    return sum(f1s) / len(f1s)


def _lcs(a: list[str], b: list[str]) -> int:
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b, start=1):
            cur.append(prev[j - 1] + 1 if x == y else max(prev[j], cur[j - 1]))
        prev = cur
    return prev[-1]


def rouge_l(pred: str, ref: str) -> float:
    """ROUGE-L F1: longest common subsequence over word tokens."""
    p = normalise(pred).split()
    r = normalise(ref).split()
    lcs = _lcs(p, r)
    if lcs == 0:
        return 0.0
    precision, recall = lcs / len(p), lcs / len(r)
    return 2 * precision * recall / (precision + recall)


def _parse_fields(text: str) -> dict[str, str] | None:
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    return {str(k): normalise(str(v)) for k, v in data.items()}


def field_f1(pred: str, ref: str) -> float:
    """Field-level F1 for extraction: a field counts when its value matches the reference."""
    ref_fields = _parse_fields(ref)
    pred_fields = _parse_fields(pred)
    if not ref_fields:
        return 0.0
    if not pred_fields:
        return 0.0
    tp = sum(1 for k, v in ref_fields.items() if pred_fields.get(k) == v)
    precision = tp / len(pred_fields)
    recall = tp / len(ref_fields)
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def score_example(task_type: str, pred: str, ref: str) -> dict[str, Any]:
    """Per-example scores for the task type (always includes ``correct``)."""
    if task_type == "classify":
        return {"correct": exact_match(pred, ref)}
    if task_type == "extract":
        return {"correct": exact_match(pred, ref), "field_f1": round(field_f1(pred, ref), 4)}
    return {"correct": exact_match(pred, ref), "rouge_l": round(rouge_l(pred, ref), 4)}


def primary_metric(task_type: str) -> str:
    """Which number the dashboard compares for this task type."""
    return {
        "classify": "accuracy",
        "extract": "field_f1",
        "rewrite": "rouge_l",
        "generate": "rouge_l",
    }.get(task_type, "accuracy")


def aggregate(
    task_type: str, preds: list[str], refs: list[str], per_example: list[dict[str, Any]]
) -> dict[str, float]:
    """Summarise per-example scores into the metrics the ``evaluations`` row stores."""
    n = len(refs)
    out: dict[str, float] = {"n": float(n), "accuracy": round(accuracy(preds, refs), 4)}
    if task_type == "classify":
        out["macro_f1"] = round(macro_f1(preds, refs), 4)
    elif task_type == "extract":
        out["field_f1"] = (
            round(sum(float(e.get("field_f1", 0)) for e in per_example) / n, 4) if n else 0.0
        )
    else:
        out["rouge_l"] = (
            round(sum(float(e.get("rouge_l", 0)) for e in per_example) / n, 4) if n else 0.0
        )
    counts = Counter(normalise(p) for p in preds)
    out["distinct_predictions"] = float(len(counts))
    return out
