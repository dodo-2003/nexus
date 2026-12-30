"""Task-appropriate metrics: label mapping, accuracy, macro-F1, field-level F1, ROUGE-L, p95.

What this file does: pure functions over predictions and references, chosen by task type:
classify -> map each free-text answer to the nearest allowed label (exact, contained,
fuzzy, else invalid; label mentions that only repeat the user's input or are negated do not
count), then accuracy, macro-F1 and the invalid rate on the mapped labels; extract ->
field-level F1 over the JSON fields; rewrite and generate -> ROUGE-L (longest common
subsequence F1) plus exact match. ``percentile`` gives the latency p95. ``METRICS_VERSION``
marks what the stored numbers mean, so old and new rows are never compared.
Proposal: M8 Evaluation Harness ("auto-generates task-appropriate evaluation from the
held-out set"); roadmap Week 2 ("map free-text answers to the nearest label, and count
invalid answers as wrong").
Connects: ``service.py`` resolves the label set with ``resolve_labels`` and
``missing_reference_labels``, scores every held-out example with ``score_example`` (passing
the input, so an echo of it is not credited) and summarises with ``aggregate``;
``dashboard.py`` compares rows of one ``metrics_version_of``. The mock backend's deliberate
misses (a valid but wrong label) and its generalist's echo of the input exercise the losing
cases.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from rapidfuzz import fuzz, process

# What the stored numbers mean. 1 = classify ``accuracy`` was a strict exact match (rows
# written before label mapping carry no version and count as 1); 2 = classify ``accuracy``
# and ``macro_f1`` are on mapped labels (this file). Other task types are unchanged in 2.
METRICS_VERSION = 2

_WS = re.compile(r"\s+")
# ``_``, ``-`` and ``/`` between two letters or digits join words (``card_arrival``,
# ``top-up``); elsewhere they are kept, so ``-1`` stays distinct from ``1``.
_LABEL_SEPARATORS = re.compile(r"(?<=[^\W_])[_\-/]+(?=[^\W_])")
# Wrapping and sentence punctuation dropped at either end (quotes, markdown emphasis,
# brackets, a full stop). Symbols that can be part of a label (``+``, ``#``, ``-``) are kept,
# so ``C``, ``C++`` and ``C#`` stay distinct.
_EDGE_CHARS = r"""\s"'`*_.,!?:;()\[\]{}<>\u2018\u2019\u201c\u201d"""
_EDGE_PUNCTUATION = re.compile(rf"^[{_EDGE_CHARS}]+|[{_EDGE_CHARS}]+$")
_TOKEN = re.compile(r"[^\W_]+")
# A negation right before a label mention: "not billing", "isn't a refund", "non-billing".
_NEGATION = re.compile(
    r"(?<![^\W_])(?:not|never|no|non|isn[\u2019']?t|wasn[\u2019']?t|aren[\u2019']?t)"
    r"(?:\s+(?:a|an|the|about|related\s+to))?\s+$"
)

# Fuzzy matching only catches near-misses of a whole label ("biling" -> "billing"): the best
# label must score at least FUZZY_THRESHOLD (rapidfuzz ``fuzz.ratio``, 0..100) and beat the
# runner-up by FUZZY_MARGIN points, otherwise the answer is invalid rather than guessed.
FUZZY_THRESHOLD = 90.0
FUZZY_MARGIN = 5.0
# A label mention is a copy of the input when it sits inside a run of words copied verbatim
# from the input that is at least this many words longer than the label ("You said: 'I
# cannot log in to my account'" does not answer "account"; "my account" alone still does).
COPY_MIN_EXTRA_WORDS = 2

MAP_EXACT = "exact"
MAP_CONTAINED = "contained"
MAP_FUZZY = "fuzzy"
MAP_INVALID = "invalid"
MAP_METHODS = (MAP_EXACT, MAP_CONTAINED, MAP_FUZZY, MAP_INVALID)


def normalise(text: str) -> str:
    """Lower-case, collapse whitespace, drop trailing punctuation (for label comparison)."""
    return _WS.sub(" ", text.strip().lower()).rstrip(".!?:;,")


def _raw_key(text: str) -> str:
    """Case-insensitive, whitespace-collapsed form: the strictest comparison after identity."""
    return _WS.sub(" ", text.strip().lower())


def normalise_label(text: str) -> str:
    """Normalise a label or a classification answer for mapping.

    Lower-case; ``_``, ``-`` and ``/`` between two letters or digits become spaces (so
    ``card_arrival`` and ``Card arrival`` compare equal, but ``-1`` keeps its sign); quotes,
    markdown emphasis, brackets and sentence punctuation at either end are dropped (``+`` and
    ``#`` are kept, so ``C++`` and ``C#`` stay distinct from ``C``); whitespace is collapsed.

    Args:
        text: A label or a raw model answer.

    Returns:
        The normalised string (may be empty).
    """
    lowered = _LABEL_SEPARATORS.sub(" ", text.lower())
    return _WS.sub(" ", _EDGE_PUNCTUATION.sub("", lowered.strip())).strip()


def exact_match(pred: str, ref: str) -> bool:
    """True when the normalised texts are identical."""
    return normalise(pred) == normalise(ref)


def accuracy(preds: list[str], refs: list[str]) -> float:
    """Share of exact matches (raw strings; classify uses the mapped labels instead)."""
    if not refs:
        return 0.0
    return sum(exact_match(p, r) for p, r in zip(preds, refs, strict=True)) / len(refs)


def metrics_version_of(metrics: Mapping[str, Any] | None) -> int:
    """The ``METRICS_VERSION`` a stored metrics dict was written with (1 when unmarked)."""
    value = (metrics or {}).get("metrics_version", 1)
    return value if isinstance(value, int) and not isinstance(value, bool) else 1


@dataclass(frozen=True, slots=True)
class LabelMapping:
    """Where one free-text answer landed in the label set.

    Attributes:
        label: The allowed label (as written in the label list), or ``None`` when invalid.
        method: ``exact`` / ``contained`` / ``fuzzy`` / ``invalid``.
        reason: Why it is invalid (``ambiguous: ...``, ``no label matched``, ...), else
            ``None``.
        fuzzy_score: The best rapidfuzz ratio when fuzzy matching ran, else ``None``.
        ignored: Label mentions that did not count, with why (``account (copy of the
            input)``, ``billing (negated)``).
    """

    label: str | None
    method: str
    reason: str | None = None
    fuzzy_score: float | None = None
    ignored: tuple[str, ...] = ()

    @property
    def invalid(self) -> bool:
        """True when the answer could not be mapped to exactly one label."""
        return self.label is None


@lru_cache(maxsize=4096)
def _label_pattern(norm_label: str) -> re.Pattern[str]:
    """A whole-word/phrase pattern for a normalised label (letter/digit boundaries)."""
    body = r"\s+".join(re.escape(part) for part in norm_label.split(" "))
    return re.compile(rf"(?<![^\W_]){body}(?![^\W_])")


def _copy_runs(pred: str, source: str) -> tuple[list[re.Match[str]], list[int]]:
    """Tokens of ``pred`` and, per token, the longest word run copied from ``source`` ending there.

    Args:
        pred: The normalised prediction.
        source: The user's input (normalised here).

    Returns:
        ``(tokens, run)`` where ``run[i]`` is the length in words of the longest run of
        consecutive words that ends at ``tokens[i]`` and also appears, in order and
        contiguously, in ``source`` (0 when ``tokens[i]`` is not in ``source``).
    """
    tokens = list(_TOKEN.finditer(pred))
    src = _TOKEN.findall(normalise_label(source))
    run = [0] * len(tokens)
    prev = [0] * (len(src) + 1)
    for i, token in enumerate(tokens):
        word = token.group(0)
        cur = [0] * (len(src) + 1)
        for j, other in enumerate(src, start=1):
            if word == other:
                cur[j] = prev[j - 1] + 1
        run[i] = max(cur)
        prev = cur
    return tokens, run


def _is_copied(start: int, end: int, tokens: list[re.Match[str]], run: list[int]) -> bool:
    """True when the span ``[start, end)`` lies inside a long-enough copy of the input."""
    inside = [i for i, t in enumerate(tokens) if t.start() >= start and t.end() <= end]
    if not inside:
        return False
    first, last = inside[0], inside[-1]
    width = last - first + 1
    return any(
        run[i] >= width + COPY_MIN_EXTRA_WORDS and i - run[i] + 1 <= first
        for i in range(last, len(tokens))
    )


def _is_sub_phrase(short: str, long: str) -> bool:
    """True when normalised label ``short`` occurs as a whole phrase inside ``long``."""
    return short != long and _label_pattern(short).search(long) is not None


def map_label(prediction: str, labels: Sequence[str], *, source: str | None = None) -> LabelMapping:
    """Map a free-text prediction to the nearest allowed label, or mark it invalid.

    The order (first rule that applies wins):

    1. **exact**: the prediction equals one label case-insensitively (whitespace trimmed),
       else the normalised prediction equals one normalised label.
    2. **contained**: exactly one label appears in the prediction as a whole word or phrase
       (case-insensitive, letter/digit word boundaries). Mentions that do not count: a label
       inside a longer label's phrase (``exchange rate`` inside ``wrong exchange rate for
       cash withdrawal``); a negated label (``not billing``); and a label inside a copy of
       the user's input (``source``) that runs ``COPY_MIN_EXTRA_WORDS`` or more words past
       the label (an echo of "I cannot log in to my account" does not answer ``account``).
       Two or more labels -> **ambiguous**, which is invalid. One exception, checked first:
       when the whole answer fuzzy-matches one label (rule 3) and every contained label is a
       sub-phrase of it, that label wins ("card payments wrong exchange rate" is
       ``card_payment_wrong_exchange_rate``, not ``exchange_rate``).
    3. **fuzzy**: rapidfuzz ``fuzz.ratio`` on the normalised strings scores at least
       ``FUZZY_THRESHOLD`` for one label and beats the runner-up by ``FUZZY_MARGIN``.
    4. Otherwise **invalid**. Invalid answers are scored as wrong.

    Args:
        prediction: The raw model answer (kept unchanged by the caller).
        labels: The allowed labels.
        source: The user's input, so label words the model merely repeats from it are not
            credited. ``None`` skips that check.

    Returns:
        A ``LabelMapping``.
    """
    pred = normalise_label(prediction)
    if not pred:
        return LabelMapping(None, MAP_INVALID, "empty prediction")
    raw = _raw_key(prediction)
    by_raw: dict[str, list[str]] = {}
    by_norm: dict[str, list[str]] = {}
    for label in labels:
        raw_label = _raw_key(label)
        if raw_label and label not in by_raw.setdefault(raw_label, []):
            by_raw[raw_label].append(label)
        key = normalise_label(label)
        if key and label not in by_norm.setdefault(key, []):
            by_norm[key].append(label)
    if not by_norm:
        return LabelMapping(None, MAP_INVALID, "no labels to map onto")

    verbatim = by_raw.get(raw)
    if verbatim is not None and len(verbatim) == 1:
        return LabelMapping(verbatim[0], MAP_EXACT)
    exact = by_norm.get(pred)
    if exact is not None:
        if len(exact) == 1:
            return LabelMapping(exact[0], MAP_EXACT)
        return LabelMapping(None, MAP_INVALID, f"ambiguous: labels {exact} normalise alike")

    spans: list[tuple[int, int, str]] = []
    for key in by_norm:
        spans.extend((m.start(), m.end(), key) for m in _label_pattern(key).finditer(pred))
    outer = [
        (start, end, key)
        for start, end, key in spans
        if not any(
            s <= start and end <= e and (e - s) > (end - start)
            for s, e, other in spans
            if other != key
        )
    ]
    copies = _copy_runs(pred, source) if source else None
    found: set[str] = set()
    ignored: dict[str, str] = {}
    for start, end, key in outer:
        if _NEGATION.search(pred[:start]):
            ignored.setdefault(key, f"{by_norm[key][0]} (negated)")
        elif copies is not None and _is_copied(start, end, *copies):
            ignored.setdefault(key, f"{by_norm[key][0]} (copy of the input)")
        else:
            found.add(key)
    skipped = tuple(text for key, text in sorted(ignored.items()) if key not in found)

    ranked = process.extract(pred, list(by_norm), scorer=fuzz.ratio, limit=2)
    best_key, best_score = ranked[0][0], float(ranked[0][1])
    runner_up = float(ranked[1][1]) if len(ranked) > 1 else 0.0
    fuzzy_ok = (
        best_score >= FUZZY_THRESHOLD
        and best_score - runner_up >= FUZZY_MARGIN
        and len(by_norm[best_key]) == 1
    )
    score = round(best_score, 2)
    if found and fuzzy_ok and all(_is_sub_phrase(k, best_key) for k in found):
        return LabelMapping(by_norm[best_key][0], MAP_FUZZY, fuzzy_score=score, ignored=skipped)
    if len(found) == 1:
        key = found.pop()
        if len(by_norm[key]) == 1:
            return LabelMapping(by_norm[key][0], MAP_CONTAINED, ignored=skipped)
        return LabelMapping(
            None, MAP_INVALID, f"ambiguous: labels {by_norm[key]} normalise alike", ignored=skipped
        )
    if len(found) > 1:
        names = sorted(by_norm[k][0] for k in found)
        return LabelMapping(None, MAP_INVALID, f"ambiguous: {', '.join(names)}", ignored=skipped)
    if fuzzy_ok:
        return LabelMapping(by_norm[best_key][0], MAP_FUZZY, fuzzy_score=score, ignored=skipped)
    reason = "no label matched"
    if skipped:
        reason += "; ignored: " + ", ".join(skipped)
    return LabelMapping(None, MAP_INVALID, reason, fuzzy_score=score, ignored=skipped)


def resolve_labels(
    output_schema: dict[str, Any] | None, refs: Sequence[str]
) -> tuple[list[str], str]:
    """The label set a classification evaluation maps answers onto.

    Args:
        output_schema: The task's output schema; ``labels`` is used when it is a non-empty list.
        refs: The reference outputs of the evaluated rows (the fallback source).

    Returns:
        ``(labels, source)`` where ``source`` is ``output_schema`` or ``references`` (the
        metrics record it, because a label never seen in the references can then never be
        recognised).
    """
    raw = (output_schema or {}).get("labels")
    if isinstance(raw, list) and any(str(x).strip() for x in raw):
        return [str(x).strip() for x in raw if str(x).strip()], "output_schema"
    return sorted({r.strip() for r in refs if r.strip()}), "references"


def missing_reference_labels(labels: Sequence[str], refs: Sequence[str]) -> list[str]:
    """Reference outputs that are not an exact label of ``labels`` (sorted, de-duplicated).

    Such a class could never score: an exactly right answer maps to no label and counts as
    wrong. It happens when the task's ``output_schema`` was replaced (the Blueprint recompile
    route) or examples were imported without the label sync. The service adds these to the
    label set and records them (``labels_added_from_references``) instead of hiding them.

    Args:
        labels: The resolved label set.
        refs: The reference outputs of the evaluated rows.

    Returns:
        The missing references, as written in the first row that had each.
    """
    missing: dict[str, str] = {}
    for ref in refs:
        text = ref.strip()
        if not text or map_label(text, labels).method == MAP_EXACT:
            continue
        missing.setdefault(normalise_label(text) or _raw_key(text), text)
    return sorted(missing.values())


def macro_f1_mapped(pred_labels: Sequence[str | None], refs: Sequence[str]) -> float:
    """Macro-F1 over the reference labels, from mapped predictions.

    ``None`` is an invalid prediction: it is a false negative for its true label and a false
    positive for no label (it never becomes a class of its own). The average runs over the
    labels that occur in the references, each weighted equally.

    Args:
        pred_labels: Mapped label per example (``None`` = invalid).
        refs: Reference label per example.

    Returns:
        Macro-F1 in 0..1 (0 when there are no references).
    """
    if not refs:
        return 0.0
    p_norm = [normalise_label(p) if p is not None else None for p in pred_labels]
    r_norm = [normalise_label(r) for r in refs]
    f1s = []
    for label in sorted(set(r_norm)):
        pairs = list(zip(p_norm, r_norm, strict=True))
        tp = sum(1 for p, r in pairs if p == label and r == label)
        fp = sum(1 for p, r in pairs if p == label and r != label)
        fn = sum(1 for p, r in pairs if p != label and r == label)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1s.append(2 * precision * recall / (precision + recall) if precision + recall else 0.0)
    return sum(f1s) / len(f1s)


def macro_f1(preds: list[str], refs: list[str]) -> float:
    """Mean F1 over the reference labels on raw strings (rare labels count as much as common)."""
    return macro_f1_mapped(preds, refs)


def percentile(values: Sequence[float], q: float) -> float:
    """The ``q``-th percentile by linear interpolation between the closest ranks.

    Method: sort the values, take the fractional rank ``(n - 1) * q / 100`` and interpolate
    linearly between the two neighbouring values. This is NumPy's default ``linear`` method
    (Hyndman and Fan type 7), so ``percentile(v, 50)`` equals the median. With one value it
    returns that value; with none it returns 0.0 (the caller reports ``n``).

    Args:
        values: The sample (for example per-example latencies in ms).
        q: Percentile in 0..100.

    Returns:
        The interpolated percentile.
    """
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = (len(ordered) - 1) * min(100.0, max(0.0, q)) / 100
    lo, hi = math.floor(rank), math.ceil(rank)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (rank - lo)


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


def score_example(
    task_type: str,
    pred: str,
    ref: str,
    *,
    labels: Sequence[str] | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    """Per-example scores for the task type (always includes ``correct``).

    Args:
        task_type: classify / extract / rewrite / generate.
        pred: The raw model answer.
        ref: The reference output.
        labels: The allowed labels (classify only). Without them only the reference itself
            can be recognised, so the mapping tells "gave the reference label" from "did not".
        source: The user's input (classify only), so a label the answer merely repeats from
            the input is not credited (see ``map_label``).

    Returns:
        For classify: ``correct``, ``exact_match`` (the strict pre-mapping comparison),
        ``mapped_label``, ``invalid``, ``map_method`` and, when relevant, ``map_reason`` /
        ``fuzzy_score`` / ``map_ignored``. Correct means the mapped label is the label the
        reference names; an invalid answer is never correct. Other types: ``correct`` (exact
        match) plus ``field_f1`` (extract) or ``rouge_l`` (rewrite / generate).
    """
    if task_type == "classify":
        allowed = labels if labels else [ref]
        mapping = map_label(pred, allowed, source=source)
        ref_mapping = map_label(ref, allowed)
        if mapping.label is None:
            correct = False
        elif ref_mapping.method == MAP_EXACT:
            correct = mapping.label == ref_mapping.label
        else:  # the reference is not in the label set (see missing_reference_labels)
            correct = normalise_label(mapping.label) == normalise_label(ref)
        out: dict[str, Any] = {
            "correct": correct,
            "exact_match": exact_match(pred, ref),
            "mapped_label": mapping.label,
            "invalid": mapping.invalid,
            "map_method": mapping.method,
        }
        if mapping.reason is not None:
            out["map_reason"] = mapping.reason
        if mapping.fuzzy_score is not None:
            out["fuzzy_score"] = mapping.fuzzy_score
        if mapping.ignored:
            out["map_ignored"] = list(mapping.ignored)
        return out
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
) -> dict[str, Any]:
    """Summarise per-example scores into the metrics the ``evaluations`` row stores.

    For classify, ``accuracy`` and ``macro_f1`` are computed on the mapped labels from
    ``score_example`` (invalid answers count as wrong), ``invalid_rate`` is the share of
    answers that mapped to no label, ``accuracy_exact`` is the strict share of answers that
    were exactly the reference (before mapping), and ``map_methods`` counts how each answer
    was mapped, and ``label_mentions_ignored`` counts answers in which a label mention did not
    count (a copy of the input, or negated). Other task types are unchanged.

    Args:
        task_type: classify / extract / rewrite / generate.
        preds: Raw predictions.
        refs: References.
        per_example: ``score_example`` output per example (same order).

    Returns:
        The metrics dict (numbers, plus ``map_methods`` for classify).
    """
    n = len(refs)
    out: dict[str, Any] = {"n": float(n)}
    if task_type == "classify":
        mapped = [e.get("mapped_label") for e in per_example]
        invalid = sum(1 for e in per_example if e.get("invalid"))
        out["accuracy"] = (
            round(sum(bool(e.get("correct")) for e in per_example) / n, 4) if n else 0.0
        )
        out["macro_f1"] = round(macro_f1_mapped(mapped, refs), 4)
        out["invalid_rate"] = round(invalid / n, 4) if n else 0.0
        out["accuracy_exact"] = round(accuracy(preds, refs), 4)
        methods = Counter(str(e.get("map_method", MAP_INVALID)) for e in per_example)
        out["map_methods"] = {m: int(methods.get(m, 0)) for m in MAP_METHODS}
        out["label_mentions_ignored"] = sum(1 for e in per_example if e.get("map_ignored"))
    else:
        out["accuracy"] = round(accuracy(preds, refs), 4)
        if task_type == "extract":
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
