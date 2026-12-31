"""Fetch Banking77 into a NEXUS benchmark pack: task.json, pool.jsonl and test.jsonl.

What this file does: downloads PolyAI/banking77 at a pinned revision and writes three files
next to this script. ``task.json`` is the body of M2's ``POST /api/v1/tasks/blueprint``
without ``examples`` (name, objective, task_type, shapes, the 77 labels, format rules), plus
provenance keys (source, license, revision, metric, citation, homepage) that the runner
records but never sends to M2. ``pool.jsonl`` is the official train split (10,003 rows) and
``test.jsonl`` the official test split (3,080 rows), one ``{"input", "output"}`` object per
line, verbatim and in source order. Nothing is sampled, shuffled or de-duplicated here: the
bench runner draws the seeded, stratified held-out sub-sample and drops pool rows that repeat a
test input. The script is standalone (it never imports ``nexus``) so it runs on a clean
machine:

    uv run --no-project --with "datasets>=3,<5" python benchmarks/banking77/fetch.py

Proposal: M8 benchmark suite (P10: results on public benchmarks); M2 held-out rule (the
official test split is imported with ``split: held_out`` and never re-split).
Connects: ``backend/nexus/experiments/pack.py`` (the bench runner) loads the three files;
``benchmarks/README.md`` documents the format and the licence; M2's ``ExampleImportIn`` is the
row shape on import.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from datasets import load_dataset

HERE = Path(__file__).parent
DATASET = "PolyAI/banking77"
# The parquet revision on the Hub (no loading script, ClassLabel names in the metadata).
# Pinned so the pack is the same data on every machine; change it only with a README update.
REVISION = "1846984189f2bc0ac51c6fc3a600fa9e1714e0c6"
EXPECTED_ROWS = {"train": 10_003, "test": 3_080}
EXPECTED_LABELS = 77

TASK: dict[str, Any] = {
    # Blueprint keys (POST /api/v1/tasks/blueprint without "examples").
    "name": "banking77",
    "objective": "Classify an online-banking customer message into exactly one of 77 intents.",
    "task_type": "classify",
    "input_shape": (
        "One customer message about cards, transfers, top-ups, exchange or the account."
    ),
    "output_shape": "The intent name only, exactly as listed.",
    "labels": [],  # filled from the dataset's ClassLabel names
    "format_rules": "Answer with one label and nothing else.",
    # Provenance keys: recorded in results, never sent to M2.
    "source": DATASET,
    "license": "CC BY 4.0",
    "revision": REVISION,
    "metric": "accuracy, macro-F1",
    "citation": "Casanueva et al., 2020, Efficient Intent Detection with Dual Sentence Encoders",
    "homepage": "https://huggingface.co/datasets/PolyAI/banking77",
}


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]], label_names: list[str]) -> int:
    """Write one split as ``{"input": text, "output": intent_name}`` lines, in source order.

    Args:
        path: The file to write (overwritten).
        rows: The split's rows, each with ``text`` and an integer ``label``.
        label_names: ClassLabel names; index ``i`` is the name of label ``i``.

    Returns:
        How many rows were written.
    """
    n = 0
    # newline="\n" keeps the bytes (and so the runner's SHA-256) the same on Windows.
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            record = {"input": row["text"], "output": label_names[row["label"]]}
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
            n += 1
    return n


def main(out_dir: Path = HERE) -> None:
    """Download Banking77 at the pinned revision and write the pack into ``out_dir``.

    Args:
        out_dir: Where to write ``task.json``, ``pool.jsonl`` and ``test.jsonl``.

    Raises:
        SystemExit: The download does not have the expected label or row counts.
    """
    ds = load_dataset(DATASET, revision=REVISION)
    label_names = list(ds["train"].features["label"].names)  # index == label int
    counts = {split: len(ds[split]) for split in EXPECTED_ROWS}
    if len(label_names) != EXPECTED_LABELS or counts != EXPECTED_ROWS:
        raise SystemExit(
            f"{DATASET} @ {REVISION}: expected {EXPECTED_LABELS} labels and rows "
            f"{EXPECTED_ROWS}, got {len(label_names)} labels and rows {counts}; nothing written"
        )

    task = {**TASK, "labels": label_names}
    (out_dir / "task.json").write_text(
        json.dumps(task, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    n_pool = write_jsonl(out_dir / "pool.jsonl", ds["train"], label_names)
    n_test = write_jsonl(out_dir / "test.jsonl", ds["test"], label_names)

    print(f"{DATASET} @ {REVISION}")
    print(f"OK task.json   {len(label_names)} labels")
    print(f"OK pool.jsonl  {n_pool} rows (official train split)")
    print(f"OK test.jsonl  {n_test} rows (official test split, imported as held_out)")


if __name__ == "__main__":
    main()
