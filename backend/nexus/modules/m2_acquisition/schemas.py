"""Request and response shapes for tasks, examples and the Blueprint questionnaire (M2).

What this file does: Pydantic models for task CRUD, example import (``ExampleImportIn`` adds an
optional per-row ``split``), and the questionnaire that Blueprint Mode compiles into a task
spec. Understudy capture shapes live in
``understudy_schemas.py`` (Phase 6).
Proposal: M2 Dual-mode Data Acquisition (Blueprint Mode: "a guided questionnaire elicits a
task specification covering the objective, the shape of the input and expected output, tone
and formatting constraints, known edge cases, and somewhere between five and twenty worked
examples").
Connects: ``router.py`` validates with these; ``service.py`` consumes them.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

TaskType = Literal["classify", "extract", "rewrite", "generate"]
IntakeMode = Literal["blueprint", "understudy"]
Split = Literal["train", "valid", "held_out"]
# The splits a caller may force on import. ``valid`` is not one of them: M3 picks the
# validation set itself when it freezes a dataset, so an explicit ``valid`` would be ignored.
ImportSplit = Literal["train", "held_out"]
Source = Literal["user", "captured", "synthetic"]


class ExampleIn(BaseModel):
    """One worked example: what goes in and what should come out."""

    input: str = Field(min_length=1, max_length=20000)
    output: str = Field(min_length=1, max_length=20000)


class ExampleImportIn(ExampleIn):
    """One example to import, optionally pinned to a split.

    ``split`` left out (or ``null``) keeps the held-out rule: of the rows in the request that
    have no split, 20 % (at least 2, never all) are reserved by a stable hash. ``held_out``
    imports the row as held-out as it is (an official test split); ``train`` imports it as
    never held out (M3 still draws its validation share from these rows).
    """

    split: ImportSplit | None = Field(
        default=None,
        description="train | held_out; omitted or null: about 20 % of such rows are held out",
    )

    @model_validator(mode="before")
    @classmethod
    def _refuse_misspelt_split(cls, data: Any) -> Any:
        """Refuse ``Split``, ``SPLIT`` or ``split `` as a row key.

        Unknown keys are ignored, so a misspelt split would quietly put the row through the
        20 % rule instead of the split the caller meant.
        """
        if isinstance(data, dict):
            for key in data:
                if isinstance(key, str) and key != "split" and key.strip().lower() == "split":
                    raise ValueError(f"unknown key {key!r}: the per-row key is 'split'")
        return data


class ExampleOut(BaseModel):
    """A stored example with its provenance and split."""

    id: str
    task_id: str
    input: str
    output: str
    source: Source
    split: Split
    quality_score: float | None
    created_at: datetime


class TaskIn(BaseModel):
    """Create a task directly (the questionnaire route builds one of these)."""

    name: str = Field(min_length=2, max_length=120)
    description: str = ""
    task_type: TaskType
    output_schema: dict[str, Any] = Field(
        default_factory=dict,
        description='classify: {"labels": [...]}; extract: {"fields": [...]}',
    )
    input_schema: dict[str, Any] = Field(default_factory=dict)
    intake_mode: IntakeMode = "blueprint"
    spec: dict[str, Any] = Field(default_factory=dict)
    examples: list[ExampleIn] = Field(default_factory=list)

    @model_validator(mode="after")
    def _labels_present_for_classify(self) -> TaskIn:
        if self.task_type == "classify" and not self.output_schema.get("labels"):
            # Infer labels from the examples when the caller did not list them.
            labels = sorted({e.output.strip() for e in self.examples})
            if not labels:
                raise ValueError("classify tasks need output_schema.labels or examples")
            self.output_schema = {**self.output_schema, "labels": labels}
        return self


class TaskPatch(BaseModel):
    """Editable fields."""

    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = None
    output_schema: dict[str, Any] | None = None
    input_schema: dict[str, Any] | None = None
    spec: dict[str, Any] | None = None
    status: Literal["draft", "ready", "training", "served"] | None = None


class SplitCounts(BaseModel):
    """How many live examples each split holds."""

    train: int = 0
    valid: int = 0
    held_out: int = 0


class TaskOut(BaseModel):
    """A task with its example counts."""

    id: str
    name: str
    slug: str
    description: str
    task_type: TaskType
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    intake_mode: IntakeMode
    spec: dict[str, Any]
    status: str
    counts: SplitCounts
    created_at: datetime
    updated_at: datetime


class ExamplesImportOut(BaseModel):
    """What an import did."""

    added: int
    held_out_reserved: int
    skipped_duplicates: int
    counts: SplitCounts


class BlueprintIn(BaseModel):
    """The Blueprint questionnaire. Compiled into ``Task.spec`` by ``BlueprintCompiler``."""

    name: str = Field(min_length=2, max_length=120)
    objective: str = Field(
        min_length=10, description="What the specialist should do, in one or two sentences."
    )
    task_type: TaskType
    input_shape: str = Field(default="", description="What an input looks like.")
    output_shape: str = Field(default="", description="What a good output looks like.")
    labels: list[str] | None = Field(default=None, description="classify: the category names.")
    fields: list[str] | None = Field(default=None, description="extract: the field names.")
    tone: str = ""
    format_rules: str = ""
    edge_cases: list[str] = Field(default_factory=list)
    examples: list[ExampleIn] = Field(min_length=5, max_length=20)

    @model_validator(mode="after")
    def _schema_matches_type(self) -> BlueprintIn:
        if self.task_type == "classify":
            labels = self.labels or sorted({e.output.strip() for e in self.examples})
            unknown = {e.output.strip() for e in self.examples} - set(labels)
            if unknown:
                raise ValueError(f"example outputs are not in labels: {sorted(unknown)}")
            self.labels = labels
        if self.task_type == "extract" and not self.fields:
            raise ValueError("extract tasks need the list of fields")
        return self


class BlueprintOut(BaseModel):
    """The task created (or updated) from the questionnaire, and the compiled spec."""

    task: TaskOut
    spec: dict[str, Any]
    import_result: ExamplesImportOut
