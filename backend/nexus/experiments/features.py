"""Feature detection: read the app's OpenAPI schema to see what the API can do today.

What this file does: the runner adapts to work landing in parallel without guessing.
``explicit_split_supported`` looks for a ``split`` property that allows ``held_out`` on the
array items of ``POST /api/v1/tasks/{task_id}/examples`` (M2's per-row split, PR #1:
``list[ExampleImportIn]`` with ``split: Literal["train", "held_out"] | None``, which pydantic
renders as an ``anyOf`` of an enum and null). ``endpoint_teacher_supported`` looks for
``endpoint`` in M3's ``GenerateIn.teacher`` (PR #3). ``eval_example_ids_supported`` looks for
``example_ids`` on M8's ``EvaluateIn``, which lets the runner score the official test rows
alone. ``detect`` bundles them, plus whether the settings carry the teacher URL and model
fields.
Proposal: M2 (held-out never re-split), M3 (strong teacher), M8 (scored on the test split).
Connects: ``runner.py`` and ``cost.py``; tests swap in hand-written schemas both ways.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from nexus.config import Settings

EXAMPLES_IMPORT_PATH = "/api/v1/tasks/{task_id}/examples"
GENERATE_PATH = "/api/v1/datasets/generate"
EVALUATE_PATH = "/api/v1/evaluations"
TEACHER_SETTINGS = ("teacher_base_url", "teacher_model")


@dataclass(frozen=True, slots=True)
class ApiFeatures:
    """What this checkout's API supports."""

    explicit_split: bool
    endpoint_teacher: bool
    teacher_settings: bool
    eval_example_ids: bool = False

    @property
    def scores_official_only(self) -> bool:
        """True when ``test.jsonl`` is imported as held-out and M8 can score it alone."""
        return self.explicit_split and self.eval_example_ids

    def to_dict(self) -> dict[str, bool]:
        """Plain dict for ``resolved_config.json``."""
        return asdict(self)


def _resolve(openapi: dict[str, Any], node: Any) -> dict[str, Any]:
    """Follow ``$ref`` (and a single-entry ``allOf``) to the schema it names."""
    for _ in range(10):  # refs never chain this deep; the bound guards against cycles
        if not isinstance(node, dict):
            return {}
        if "$ref" in node:
            name = str(node["$ref"]).rsplit("/", 1)[-1]
            node = openapi.get("components", {}).get("schemas", {}).get(name, {})
            continue
        if "allOf" in node and len(node["allOf"]) == 1:
            node = node["allOf"][0]
            continue
        return node
    return {}


def _allows(openapi: dict[str, Any], prop: Any, value: str) -> bool:
    """True when a property schema accepts the string ``value`` (enum, const or a union)."""
    schema = _resolve(openapi, prop)
    if value in schema.get("enum", []) or schema.get("const") == value:
        return True
    return any(_allows(openapi, option, value) for option in schema.get("anyOf", []))


def _request_body(openapi: dict[str, Any], path: str) -> dict[str, Any]:
    """The JSON request-body schema of ``POST path`` (empty when the route is missing)."""
    op = openapi.get("paths", {}).get(path, {}).get("post", {})
    content = op.get("requestBody", {}).get("content", {}).get("application/json", {})
    return _resolve(openapi, content.get("schema", {}))


def explicit_split_supported(openapi: dict[str, Any]) -> bool:
    """True when example import accepts ``split: held_out`` on each row.

    Args:
        openapi: The app's OpenAPI document (``app.openapi()``).

    Returns:
        Whether ``test.jsonl`` can be imported as held-out without M2 re-splitting it.
    """
    body = _request_body(openapi, EXAMPLES_IMPORT_PATH)
    if body.get("type") != "array":
        return False
    item = _resolve(openapi, body.get("items", {}))
    split = item.get("properties", {}).get("split")
    return split is not None and _allows(openapi, split, "held_out")


def endpoint_teacher_supported(openapi: dict[str, Any]) -> bool:
    """True when M3's ``GenerateIn.teacher`` accepts ``endpoint``.

    Args:
        openapi: The app's OpenAPI document.

    Returns:
        Whether ``synthesis.teacher: endpoint`` can be sent.
    """
    body = _request_body(openapi, GENERATE_PATH)
    teacher = body.get("properties", {}).get("teacher")
    return teacher is not None and _allows(openapi, teacher, "endpoint")


def eval_example_ids_supported(openapi: dict[str, Any]) -> bool:
    """True when M8's ``EvaluateIn`` accepts ``example_ids``.

    Args:
        openapi: The app's OpenAPI document.

    Returns:
        Whether the runner can tell M8 exactly which held-out rows to score.
    """
    body = _request_body(openapi, EVALUATE_PATH)
    return "example_ids" in body.get("properties", {})


def detect(openapi: dict[str, Any]) -> ApiFeatures:
    """Everything the runner adapts to, from one OpenAPI document.

    Args:
        openapi: The app's OpenAPI document.

    Returns:
        The detected features.
    """
    return ApiFeatures(
        explicit_split=explicit_split_supported(openapi),
        endpoint_teacher=endpoint_teacher_supported(openapi),
        teacher_settings=all(name in Settings.model_fields for name in TEACHER_SETTINGS),
        eval_example_ids=eval_example_ids_supported(openapi),
    )
