"""benchmarks/banking77/fetch.py writes the task.json contract and verbatim splits (fake loader)."""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path
from typing import Any

import pytest
from nexus.modules.m2_acquisition.schemas import BlueprintIn, ExampleIn

FETCH = Path(__file__).resolve().parents[2] / "benchmarks" / "banking77" / "fetch.py"
PROVENANCE = {"source", "license", "revision", "metric", "citation", "homepage"}
LABELS = ["activate_my_card", "age_limit", "card_arrival"]
TRAIN = [("How do I activate my card?", 0), ("Is there an age limit?", 1), ("  Card?  ", 2)]
TRAIN += [(f"Where is my card {i}", 2) for i in range(4)]
TEST = [("My card has not arrived", 2), ("Activate it — how? ünïcode", 0)]


class _Split:
    """Just enough of a ``datasets.Dataset`` for fetch.py: features, len and row iteration."""

    def __init__(self, rows: list[tuple[str, int]]) -> None:
        self.features = {"label": types.SimpleNamespace(names=LABELS)}
        self._rows = [{"text": text, "label": label} for text, label in rows]

    def __len__(self) -> int:
        return len(self._rows)

    def __iter__(self):
        return iter(self._rows)


@pytest.fixture
def fetch(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, list[tuple[Any, ...]]]:
    """Import fetch.py with a fake ``datasets`` module; returns the module and the calls."""
    if not FETCH.is_file():
        pytest.skip("benchmarks/ is not part of this checkout")
    calls: list[tuple[Any, ...]] = []

    def load_dataset(path: str, **kwargs: Any) -> dict[str, _Split]:
        calls.append((path, kwargs))
        return {"train": _Split(TRAIN), "test": _Split(TEST)}

    monkeypatch.setitem(sys.modules, "datasets", types.SimpleNamespace(load_dataset=load_dataset))
    spec = importlib.util.spec_from_file_location("banking77_fetch", FETCH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "EXPECTED_ROWS", {"train": len(TRAIN), "test": len(TEST)})
    monkeypatch.setattr(module, "EXPECTED_LABELS", len(LABELS))
    return module, calls


def test_fetch_writes_a_blueprint_task_json_and_verbatim_splits(fetch, tmp_path: Path) -> None:
    module, calls = fetch
    module.main(tmp_path)
    assert calls == [("PolyAI/banking77", {"revision": module.REVISION})]

    raw = (tmp_path / "task.json").read_text(encoding="utf-8")
    assert raw.endswith("}\n")
    task = json.loads(raw)
    assert set(task) >= PROVENANCE
    assert task["revision"] == "1846984189f2bc0ac51c6fc3a600fa9e1714e0c6"
    assert task["labels"] == LABELS
    blueprint = {k: v for k, v in task.items() if k not in PROVENANCE}
    assert set(blueprint) <= set(BlueprintIn.model_fields) - {"examples"}
    # task.json is the Blueprint body without examples: add five worked rows and M2 accepts it.
    pool_rows = [json.loads(line) for line in (tmp_path / "pool.jsonl").read_text().splitlines()]
    accepted = BlueprintIn.model_validate({**blueprint, "examples": pool_rows[:5]})
    assert accepted.task_type == "classify" and accepted.labels == LABELS

    # Official splits, verbatim (no strip, no dedup) and in source order.
    assert pool_rows == [{"input": text, "output": LABELS[label]} for text, label in TRAIN]
    test_bytes = (tmp_path / "test.jsonl").read_bytes()
    assert test_bytes.endswith(b"\n") and b"\r" not in test_bytes
    test_rows = [json.loads(line) for line in test_bytes.decode("utf-8").splitlines()]
    assert test_rows == [{"input": text, "output": LABELS[label]} for text, label in TEST]
    assert all(ExampleIn.model_validate(row) for row in pool_rows + test_rows)


def test_fetch_refuses_unexpected_counts_and_writes_nothing(fetch, tmp_path: Path) -> None:
    module, _ = fetch
    module.EXPECTED_ROWS = {"train": 10_003, "test": 3_080}
    with pytest.raises(SystemExit, match="nothing written"):
        module.main(tmp_path)
    assert list(tmp_path.iterdir()) == []
