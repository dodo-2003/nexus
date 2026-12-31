"""Teacher prompt and reply helpers for M3: which seeds to show per call, and the reply parser.

What this file does: pure functions the generation loop in ``service.py`` calls once per
teacher call. ``plan_shots`` picks the few-shot examples. For classification it shows eight
different labels per call and rotates through the label list, so every label with a seed is
shown within ``ceil(labels / 8)`` calls; the batch is asked for one new example per shown
label. ``parse_teacher_blocks`` turns a reply into ``(input, output)`` pairs and tolerates the
shapes real models produce: blank lines instead of ``---``, markdown bold, title case,
numbered or bulleted lists, one-line blocks, "Example N" headings, quoted labels and closing
remarks.
Proposal: M3 Synthetic Data Engine ("expands a spec or captured corpus with a teacher model").
Connects: ``service.SyntheticService`` (the local and endpoint teachers share one loop that
calls these); ``curation.validate_format`` decides which parsed outputs count.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from typing import Any

# A key line: optional quote marker, list marker or heading, optional emphasis, INPUT or
# OUTPUT (any case, optionally numbered), a colon with emphasis around it, then the value.
# Emphasis right after the colon is consumed only when it closes the key ("**INPUT:** text"),
# so a value such as "_internal" keeps its underscore.
_KEY_RE = re.compile(
    r"""^\s*
    (?:>\s*)?(?:(?:[-+\u2022]|\*(?=\s)|\#{1,6}|\(?\d{1,3}[.):])\s*)?
    [*_`]*\s*
    (input|output)(?:\s*\#?\d{1,3})?
    \s*[*_`]*\s*:(?:[*_]+(?=\s|$))?
    \s*(.*)$""",
    re.IGNORECASE | re.VERBOSE,
)
# OUTPUT on the same line as INPUT ("INPUT: where is my card OUTPUT: card_arrival").
_INLINE_OUTPUT_RE = re.compile(
    r"\s*[|;]?\s*[*_`]*\boutput\b\s*[*_`]*\s*:(?:[*_]+(?=\s|$))?\s*", re.IGNORECASE
)
# A separator line: ---, *** or ___ (markdown rules), or ===.
_SEP_RE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,}|={3,})\s*$")
# A markdown heading, or an "Example 2" / "**Example 2:**" line that some models put between
# blocks. Dropped only right before the next INPUT line, never inside or at the end of a value
# (an unfenced code answer may end with a "# comment").
_HEADING_RE = re.compile(
    r"^\s*(?:#{1,6}\s.*|[*_]{0,3}\s*(?:example|sample)\s*#?\s*\d+\s*[*_]{0,3}\s*:?\s*[*_]{0,3})"
    r"\s*$",
    re.IGNORECASE,
)
_EMPHASIS_PAIRS = ("**", "__", "*", "_", "`")  # longest first
_LOOSE_BOLD_RE = re.compile(r"^\*{2,}\s*|\s*\*{2,}$")  # "**INPUT: text**" leaves "text**"
_QUOTES = {'"': '"', "'": "'", "\u201c": "\u201d", "\u2018": "\u2019", "\u00ab": "\u00bb"}
_FENCE_RE = re.compile(r"^```[\w-]*\s*\n(.*?)\n?```$", re.S)
_BLANK_LINE_RE = re.compile(r"\n\s*\n")


def _clean(value: str) -> str:
    """Strip whitespace and the markdown emphasis left around a value.

    Matched pairs (``**x**``, ``__x__``, ``*x*``, ``_x_``, `` `x` ``) are removed, and so is an
    unmatched bold run (``**``) at either edge. A lone leading or trailing underscore, asterisk
    or backtick is kept: it can be part of a label such as ``_internal``.
    """
    text = value.strip()
    stripped = True
    while stripped:
        stripped = False
        for mark in _EMPHASIS_PAIRS:
            n = len(mark)
            if len(text) > 2 * n and text.startswith(mark) and text.endswith(mark):
                text, stripped = text[n:-n].strip(), True
                break
    return _LOOSE_BOLD_RE.sub("", text).strip()


def _unquote(text: str) -> str:
    """``"where is my card"`` without its quotes (only when no other such quote is inside)."""
    close = _QUOTES.get(text[:1])
    if close and len(text) >= 2 and text.endswith(close) and close not in text[1:-1]:
        return text[1:-1].strip()
    return text


def _bare_label(value: str) -> str:
    """A classification answer without quotes or a full stop around it.

    ``"card_arrival"``, ``card_arrival.`` and ``**card_arrival**.`` all become
    ``card_arrival``. One trailing full stop and one pair of matching quotes are removed per
    pass (two passes, for ``"card_arrival".`` and ``"card_arrival."``).
    """
    text = _clean(value)
    for _ in range(2):
        if text.endswith(".") and not text.endswith(".."):
            text = text[:-1].rstrip()
        text = _clean(_unquote(text))
    return text


def _drop_titles(lines: list[str]) -> list[str]:
    """Drop the blank, heading and "Example N" lines ending a value (they title the next block)."""
    end = len(lines)
    while end and (not lines[end - 1].strip() or _HEADING_RE.match(lines[end - 1])):
        end -= 1
    return lines[:end]


def _first_paragraph(lines: list[str]) -> list[str]:
    """The lines up to the first blank line that is not inside a code fence."""
    in_fence, seen_text = False, False
    for i, line in enumerate(lines):
        if line.strip().startswith("```"):
            in_fence = not in_fence
        if not line.strip():
            if seen_text and not in_fence:
                return lines[:i]
        else:
            seen_text = True
    return lines


def _finish_output(lines: list[str], multiline: bool) -> str:
    """Join an OUTPUT's lines: the first non-empty line as a label, or all of them for free text."""
    if not multiline:
        return next((_bare_label(line) for line in lines if line.strip()), "")
    text = "\n".join(lines).strip()
    fenced = _FENCE_RE.match(text)
    if fenced:  # a JSON or code answer wrapped in a markdown fence
        text = fenced.group(1).strip()
    return _clean(text)


def parse_teacher_blocks(text: str, *, multiline_output: bool = True) -> list[tuple[str, str]]:
    """Parse the ``INPUT: ... OUTPUT: ...`` blocks of a teacher reply.

    Line by line and case-insensitive. A block starts at a line beginning with ``INPUT:``
    (after any list numbering, bullet or markdown emphasis such as ``**INPUT:**``) and ends at
    a ``---`` line, at the next ``INPUT:`` line, or at the end of the text. Text before the
    first ``INPUT:`` (a preamble) and blocks without an OUTPUT are dropped, and so are heading
    or ``Example N`` lines right before an ``INPUT:`` line (they title the next block).

    Args:
        text: The teacher's reply.
        multiline_output: Keep every line of an OUTPUT (rewrite, extract, generate tasks).
            When false (classification), only the OUTPUT's first non-empty line is kept, with
            quotes and a full stop around the label removed, so a trailing remark after the
            label does not make the example invalid. When true and no earlier output in the
            reply spans paragraphs, the last block ends at its first blank line: what follows
            is a closing remark ("I hope these examples help!"), not part of the answer.

    Returns:
        ``(input, output)`` pairs with surrounding whitespace and emphasis removed.
    """
    pairs: list[tuple[str, str]] = []
    cur_in: list[str] | None = None
    cur_out: list[str] | None = None
    inline_line: str | None = None  # the INPUT line, while its OUTPUT came from that line

    def flush(*, before_input: bool = False, last: bool = False) -> None:
        nonlocal cur_in, cur_out, inline_line
        if cur_in is not None and cur_out is not None:
            inp = _clean("\n".join(cur_in))
            if not multiline_output:
                inp = _unquote(inp)
            out_lines = _drop_titles(cur_out) if before_input else cur_out
            single_paragraphs = bool(pairs) and not any(_BLANK_LINE_RE.search(o) for _, o in pairs)
            if last and multiline_output and single_paragraphs:
                out_lines = _first_paragraph(out_lines)
            out = _finish_output(out_lines, multiline_output)
            if inp and out:
                pairs.append((inp, out))
        cur_in, cur_out, inline_line = None, None, None

    for line in text.splitlines():
        if _SEP_RE.match(line):
            flush()
            continue
        key = _KEY_RE.match(line)
        if key and key.group(1).lower() == "input":
            flush(before_input=True)
            rest = key.group(2)
            inline = _INLINE_OUTPUT_RE.search(rest)
            if inline:
                cur_in, cur_out = [rest[: inline.start()]], [rest[inline.end() :]]
                inline_line = rest
            else:
                cur_in, inline_line = [rest], None
            continue
        if key and cur_in is not None:  # OUTPUT
            if inline_line is not None:
                # "INPUT: what does the output: field mean" then "OUTPUT: ...": the word
                # "output:" was part of the input, and this line is the real OUTPUT.
                cur_in, cur_out, inline_line = [inline_line], [key.group(2)], None
                continue
            if cur_out is not None:  # a second OUTPUT: the block is over
                flush()
                continue
            cur_out = [key.group(2)]
            continue
        if line.strip():
            inline_line = None  # the inline OUTPUT has continued: it was a real OUTPUT
        if cur_out is not None:
            cur_out.append(line)
        elif cur_in is not None:
            cur_in.append(line)
    flush(last=True)
    return pairs


def classify_labels(output_schema: dict[str, Any], seeds: list[tuple[str, str]]) -> list[str]:
    """The labels to rotate through: the schema's, else the distinct seed outputs (sorted)."""
    labels = [str(label) for label in output_schema.get("labels") or []]
    if not labels:
        labels = sorted({out.strip() for _, out in seeds if out.strip()})
    return list(dict.fromkeys(labels))


@dataclass(frozen=True, slots=True)
class ShotPlan:
    """What one teacher call shows and asks for."""

    shots: list[tuple[str, str]]  # (input, output) worked examples, in prompt order
    indices: list[int]  # positions of those shots in the seed list
    targets: list[str] = field(default_factory=list)  # one new example per entry ([] = free)


def plan_shots(
    seeds: list[tuple[str, str]],
    *,
    call: int,
    seed: int,
    labels: list[str] | None,
    k: int,
) -> ShotPlan:
    """Pick the few-shot examples and target labels for teacher call number ``call``.

    The choice is drawn from ``random.Random(f"nexus-shots:{seed}:{call}")``, so a job's
    prompts repeat exactly for the same seed. With ``labels`` (classification), call ``c``
    targets labels ``(c-1)*k .. c*k-1`` of the list (wrapping around), shows one seed of each
    of those labels (topped up from labels not shown yet when a label has no seed, or when
    there are fewer than ``k`` labels) and asks for one example per target. Without labels,
    it shows ``k`` random seeds.

    Args:
        seeds: The ``(input, output)`` seed examples (never held-out rows).
        call: The 1-based call number.
        seed: The job's seed (``GenerateIn.seed``).
        labels: Labels to rotate through, or ``None`` / ``[]`` for free-text tasks.
        k: Examples per call (``service.BATCH_PER_CALL``).

    Returns:
        The shots, their seed indices and the target labels.
    """
    rng = random.Random(f"nexus-shots:{seed}:{call}")
    if not labels:
        indices = rng.sample(range(len(seeds)), min(k, len(seeds)))
        return ShotPlan([seeds[i] for i in indices], indices)

    n = len(labels)
    start = ((call - 1) * k) % n
    targets = [labels[(start + j) % n] for j in range(k)]
    by_label: dict[str, list[int]] = {}
    for i, (_, out) in enumerate(seeds):
        by_label.setdefault(out.strip().lower(), []).append(i)

    chosen: list[int] = []
    for label in dict.fromkeys(targets):  # each distinct target once, in rotation order
        pool = by_label.get(label.lower(), [])
        if pool:
            chosen.append(rng.choice(pool))
    if len(chosen) < k:
        used = set(chosen)
        shown = {seeds[i][1].strip().lower() for i in chosen}
        rest = [i for i in range(len(seeds)) if i not in used]
        rng.shuffle(rest)
        rest.sort(key=lambda i: seeds[i][1].strip().lower() in shown)  # unseen labels first
        chosen += rest[: k - len(chosen)]
    rng.shuffle(chosen)
    return ShotPlan([seeds[i] for i in chosen], chosen, targets)


def batch_prompt(plan: ShotPlan, *, call: int, k: int) -> str:
    """The user message of one teacher call: the worked examples, then the request."""
    shots = "\n".join(f"INPUT: {i}\nOUTPUT: {o}\n---" for i, o in plan.shots)
    if plan.targets:
        ask = (
            f"Now write {k} NEW examples, one for each of these labels, in this order: "
            f"{', '.join(plan.targets)}. Each OUTPUT is exactly its label."
        )
    else:
        ask = f"Now write {k} NEW examples."
    return (
        f"Here are examples:\n{shots}\n\n{ask}\n"
        "Vary wording, length and situations. Write each as INPUT: ... then OUTPUT: ... and "
        f"end it with a line containing only ---. Batch {call}."
    )
