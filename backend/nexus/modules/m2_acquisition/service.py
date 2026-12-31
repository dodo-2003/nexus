"""M2 task service: tasks, examples with automatic held-out reservation, Blueprint compiler.

What this file does: ``TaskService`` owns task CRUD and example intake from JSON, JSONL or CSV.
A batch of real (user or captured) examples with no explicit split reserves a held-out share
**before anything else happens** (20 %, minimum 2, chosen by a stable hash so the choice does
not depend on upload order or labels). A caller may instead pin rows to ``held_out`` (an
official test split, imported as it is) or ``train`` (never held out); ``valid`` cannot be
pinned because M3 picks the validation set. ``BlueprintCompiler`` turns the questionnaire into
``Task.spec``: a system prompt for the specialist and a generation prompt for the M3 teacher.
Proposal: M2 Dual-mode Data Acquisition (Blueprint Mode); the held-out rule is M3's
"a held-out test set is reserved before generation begins".
Connects: ``router.py`` (``add_examples_by_split`` for per-row splits); ``m3_synthetic`` reads
``spec`` and the non-held-out examples; ``m8_evaluation`` reads the held-out examples; the
Understudy promote endpoint (Phase 6) calls ``add_examples`` with ``source="captured"``; the
bench runner (``nexus/experiments``) imports a pack's ``test.jsonl`` with ``split="held_out"``.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import zlib
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus.core.errors import ConflictError, InvalidInputError, NotFoundError
from nexus.db.models.tasks import Task, TaskExample
from nexus.ml.prompts import task_system_prompt
from nexus.modules.m2_acquisition.schemas import (
    BlueprintIn,
    ExampleImportIn,
    ExampleIn,
    ImportSplit,
    TaskIn,
    TaskPatch,
)

HELD_OUT_FRACTION = 0.2
HELD_OUT_MINIMUM = 2


def slugify(name: str) -> str:
    """``"Support Ticket Classifier"`` -> ``"support-ticket-classifier"``."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "task"


def held_out_count(n: int) -> int:
    """How many of ``n`` real examples to reserve: 20 %, at least 2, never all of them.

    With fewer than 3 examples nothing is reserved (there would be nothing left to train on);
    the caller warns the user that evaluation is impossible until more examples arrive.
    """
    if n < 3:
        return 0
    return min(n - 1, max(HELD_OUT_MINIMUM, math.ceil(HELD_OUT_FRACTION * n)))


def choose_held_out(examples: list[ExampleIn], k: int) -> set[int]:
    """Pick ``k`` indices by a stable hash of the input text.

    Stable means: the same examples give the same held-out set on every machine and in any
    upload order, and the choice ignores labels, so a sorted-by-label upload does not hold out
    a single class.
    """
    ranked = sorted(range(len(examples)), key=lambda i: zlib.crc32(examples[i].input.encode()))
    return set(ranked[:k])


def normalise(text: str) -> str:
    """Lower-case, collapse whitespace: the key used for exact-duplicate detection."""
    return " ".join(text.lower().split())


def parse_upload(data: bytes, filename: str) -> list[ExampleIn]:
    """Parse a JSON array, JSONL, or CSV (``input,output`` columns) into examples.

    Args:
        data: File bytes.
        filename: Used for the extension; ``.csv`` / ``.jsonl`` / ``.json``.

    Returns:
        A list of ``ExampleIn``.

    Raises:
        InvalidInputError: Unknown format or rows without input/output.
    """
    name = filename.lower()
    text = data.decode("utf-8-sig", errors="replace")
    rows: list[dict[str, Any]]
    try:
        if name.endswith(".csv"):
            rows = list(csv.DictReader(io.StringIO(text)))
        elif name.endswith(".jsonl"):
            rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        elif name.endswith(".json"):
            loaded = json.loads(text)
            rows = loaded if isinstance(loaded, list) else loaded.get("examples", [])
        else:
            raise InvalidInputError(
                f"unsupported file type {filename!r}; use .json, .jsonl or .csv",
                detail={"filename": filename},
            )
    except (json.JSONDecodeError, csv.Error) as exc:
        raise InvalidInputError(f"could not parse {filename}: {exc}") from exc
    examples: list[ExampleIn] = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise InvalidInputError(f"row {i} is not an object", detail={"row": i})
        # Accept a few common column names so people's existing files just work.
        inp = row.get("input") or row.get("prompt") or row.get("text") or row.get("question")
        out = row.get("output") or row.get("completion") or row.get("label") or row.get("answer")
        if not inp or not out:
            raise InvalidInputError(
                f"row {i} needs 'input' and 'output' (or prompt/completion, text/label)",
                detail={"row": i, "keys": list(row)},
            )
        examples.append(ExampleIn(input=str(inp).strip(), output=str(out).strip()))
    return examples


class TaskService:
    """Tasks and examples."""

    def __init__(self, session: Session) -> None:
        """Bind to a session (the caller commits)."""
        self._session = session

    # --- tasks ---------------------------------------------------------------------------

    def list(self) -> list[Task]:
        """All tasks, newest first."""
        return list(self._session.scalars(select(Task).order_by(Task.created_at.desc())))

    def get(self, task_id: str) -> Task:
        """One task by id or slug."""
        task = self._session.get(Task, task_id) or self._session.scalar(
            select(Task).where(Task.slug == task_id)
        )
        if task is None:
            raise NotFoundError(f"task {task_id} not found", detail={"task_id": task_id})
        return task

    def counts(self, task_id: str) -> dict[str, int]:
        """Live example counts per split."""
        rows = self._session.execute(
            select(TaskExample.split, func.count())
            .where(TaskExample.task_id == task_id, TaskExample.is_deleted.is_(False))
            .group_by(TaskExample.split)
        ).all()
        counts = {"train": 0, "valid": 0, "held_out": 0}
        for split, n in rows:
            counts[split] = n
        return counts

    def create(self, body: TaskIn) -> tuple[Task, dict[str, Any]]:
        """Create a task; its examples get their held-out share reserved immediately.

        Returns:
            ``(task, import_result)``.
        """
        slug = slugify(body.name)
        if self._session.scalar(select(Task).where(Task.slug == slug)):
            raise ConflictError(f"a task with slug {slug!r} already exists", detail={"slug": slug})
        task = Task(
            name=body.name,
            slug=slug,
            description=body.description,
            task_type=body.task_type,
            input_schema=body.input_schema,
            output_schema=body.output_schema,
            intake_mode=body.intake_mode,
            spec=body.spec,
            status="draft",
        )
        self._session.add(task)
        self._session.flush()
        result = self.add_examples(task.id, body.examples, source="user")
        if self.counts(task.id)["train"] > 0:
            task.status = "ready"
        return task, result

    def patch(self, task_id: str, body: TaskPatch) -> Task:
        """Update editable fields."""
        task = self.get(task_id)
        for key, value in body.model_dump(exclude_unset=True).items():
            setattr(task, key, value)
        self._session.flush()
        return task

    def delete(self, task_id: str) -> None:
        """Delete a task and (by cascade) its examples, datasets, runs and adapters rows."""
        task = self.get(task_id)
        self._session.delete(task)
        self._session.flush()

    # --- examples ------------------------------------------------------------------------

    def examples(self, task_id: str, split: str | None = None) -> list[TaskExample]:
        """Live examples of a task, optionally one split."""
        stmt = (
            select(TaskExample)
            .where(TaskExample.task_id == task_id, TaskExample.is_deleted.is_(False))
            .order_by(TaskExample.created_at)
        )
        if split:
            stmt = stmt.where(TaskExample.split == split)
        return list(self._session.scalars(stmt))

    def add_examples(
        self,
        task_id: str,
        examples: list[ExampleIn],
        *,
        source: str = "user",
        split: ImportSplit | None = None,
    ) -> dict[str, Any]:
        """Add a batch of examples.

        With no ``split``, real (non-synthetic) rows reserve a held-out share by a stable hash:
        20 %, at least 2, never all. With ``split="held_out"`` every new row is stored as
        held-out and nothing else happens to it; this is how an official test split is imported
        without being re-split. With ``split="train"`` no row is held out. ``train`` means
        "never held out", not "never validation": M3 draws its validation share from every
        non-held-out row when it freezes a dataset, which is also why ``valid`` cannot be forced.

        Exact duplicates (after normalisation) of existing rows or of earlier rows in the batch
        are skipped whatever the split, so a held-out row that repeats an existing train row is
        counted in ``skipped_duplicates`` and the existing row stays where it is.

        Args:
            task_id: The task.
            examples: The batch.
            source: user / captured / synthetic. Synthetic rows are never held out.
            split: ``train`` or ``held_out`` for every row; ``None`` auto-reserves held-out.

        Returns:
            ``{"added", "held_out_reserved", "skipped_duplicates", "counts"}``.

        Raises:
            InvalidInputError: ``split`` is not train or held_out (``valid`` included), or
                synthetic rows were sent with ``split="held_out"``.
        """
        task = self.get(task_id)
        if split is not None and split not in ("train", "held_out"):
            hint = (
                "; M3 picks the validation set when it builds a dataset" if split == "valid" else ""
            )
            raise InvalidInputError(
                f"split {split!r} cannot be set on import; use train or held_out{hint}",
                detail={"split": split},
            )
        if source == "synthetic" and split == "held_out":
            raise InvalidInputError(
                "synthetic rows are never held out; held-out rows must be real data",
                detail={"source": source, "split": split},
            )
        existing = {normalise(e.input) for e in self.examples(task.id)}
        fresh: list[ExampleIn] = []
        skipped = 0
        seen: set[str] = set()
        for ex in examples:
            key = normalise(ex.input)
            if key in existing or key in seen:
                skipped += 1
                continue
            seen.add(key)
            fresh.append(ex)
        if split is not None:
            splits = [split] * len(fresh)
            held_out_reserved = len(fresh) if split == "held_out" else 0
        else:
            held_out = (
                choose_held_out(fresh, held_out_count(len(fresh)))
                if source != "synthetic"
                else set()
            )
            splits = ["held_out" if i in held_out else "train" for i in range(len(fresh))]
            held_out_reserved = len(held_out)
        for ex, ex_split in zip(fresh, splits, strict=True):
            self._session.add(
                TaskExample(
                    task_id=task.id,
                    input=ex.input,
                    output=ex.output,
                    source=source,
                    split=ex_split,
                )
            )
        self._session.flush()
        if task.task_type == "classify" and source != "synthetic":
            # Keep the label list in step with what the examples actually contain.
            labels = set(task.output_schema.get("labels", [])) | {e.output.strip() for e in fresh}
            task.output_schema = {**task.output_schema, "labels": sorted(labels)}
        return {
            "added": len(fresh),
            "held_out_reserved": held_out_reserved,
            "skipped_duplicates": skipped,
            "counts": self.counts(task.id),
        }

    def add_examples_by_split(
        self, task_id: str, rows: list[ExampleImportIn], *, source: str = "user"
    ) -> dict[str, Any]:
        """Add rows that may each name a split: one ``add_examples`` call per split value.

        Rows are grouped by ``split`` in first-seen order, so a request mixing rows with no
        split, ``train`` and ``held_out`` behaves like three imports in that order. The
        auto-reserved held-out share is taken from the rows with no split only.

        Args:
            task_id: The task.
            rows: The rows, each with an optional ``split``.
            source: user / captured / synthetic, for every row.

        Returns:
            ``added``, ``held_out_reserved`` and ``skipped_duplicates`` summed over the
            groups, and ``counts`` after the last one.
        """
        groups: dict[ImportSplit | None, list[ExampleIn]] = {}
        for row in rows:
            groups.setdefault(row.split, []).append(ExampleIn(input=row.input, output=row.output))
        if not groups:
            groups[None] = []  # an empty import still checks the task and reports its counts
        total = {"added": 0, "held_out_reserved": 0, "skipped_duplicates": 0}
        counts: dict[str, int] = {}
        for split, group in groups.items():
            result = self.add_examples(task_id, group, source=source, split=split)
            for key in total:
                total[key] += result[key]
            counts = result["counts"]
        return {**total, "counts": counts}

    def delete_example(self, task_id: str, example_id: str) -> None:
        """Soft-delete one example (provenance is kept)."""
        example = self._session.get(TaskExample, example_id)
        if example is None or example.task_id != task_id:
            raise NotFoundError(f"example {example_id} not found")
        example.is_deleted = True
        self._session.flush()


class BlueprintCompiler:
    """Questionnaire -> ``Task.spec`` (system prompt + teacher generation prompt)."""

    @staticmethod
    def compile(q: BlueprintIn) -> dict[str, Any]:
        """Build the spec dict stored on the task.

        Args:
            q: The validated questionnaire.

        Returns:
            A JSON-serialisable spec with ``system_prompt`` (what the specialist is told) and
            ``generation_prompt`` (what the teacher is told when inventing new examples).
        """
        output_schema: dict[str, Any] = {}
        if q.task_type == "classify" and q.labels:
            output_schema["labels"] = q.labels
        if q.task_type == "extract" and q.fields:
            output_schema["fields"] = q.fields
        system_prompt = task_system_prompt(
            slugify(q.name),
            q.task_type,
            q.objective,
            output_schema,
            {"tone": q.tone, "format_rules": q.format_rules},
        )
        lines = [
            "You are generating training data for a specialist assistant.",
            f"Task: {q.objective.strip()}",
        ]
        if q.input_shape:
            lines.append(f"Inputs look like: {q.input_shape.strip()}")
        if q.output_shape:
            lines.append(f"Good outputs look like: {q.output_shape.strip()}")
        if output_schema.get("labels"):
            lines.append(f"Every output must be exactly one of: {', '.join(q.labels or [])}.")
        if output_schema.get("fields"):
            lines.append(f"Every output is a JSON object with fields: {', '.join(q.fields or [])}.")
        if q.tone:
            lines.append(f"Tone of outputs: {q.tone.strip()}.")
        if q.format_rules:
            lines.append(f"Formatting rules: {q.format_rules.strip()}")
        if q.edge_cases:
            lines.append("Include some of these edge cases: " + "; ".join(q.edge_cases))
        lines.append(
            "Write NEW, realistic, varied examples different from the ones shown. "
            "Format each as:\nINPUT: <input>\nOUTPUT: <output>\n---"
        )
        return {
            "version": 1,
            "objective": q.objective,
            "input_shape": q.input_shape,
            "output_shape": q.output_shape,
            "tone": q.tone,
            "format_rules": q.format_rules,
            "edge_cases": q.edge_cases,
            "output_schema": output_schema,
            "system_prompt": system_prompt,
            "generation_prompt": "\n".join(lines),
        }

    @staticmethod
    def to_task_in(q: BlueprintIn) -> TaskIn:
        """Turn the questionnaire into a ``TaskIn`` with the compiled spec."""
        spec = BlueprintCompiler.compile(q)
        return TaskIn(
            name=q.name,
            description=q.objective,
            task_type=q.task_type,
            output_schema=spec["output_schema"],
            input_schema={"description": q.input_shape} if q.input_shape else {},
            intake_mode="blueprint",
            spec=spec,
            examples=q.examples,
        )
