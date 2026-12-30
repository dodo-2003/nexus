"""Fetch the Banking77 dataset into a NEXUS benchmark pack.

Writes three files next to this script:
  task.json   - the task descriptor (name, type, the 77 labels)
  pool.jsonl  - the training pool (official train split), one {"input","output"} per line
  test.jsonl  - the held-out set (official test split), never to be trained on

Run:  uv run --no-project --with datasets python benchmarks/banking77/fetch.py
Source: PolyAI/banking77 (CC BY 4.0).
"""

from __future__ import annotations

import json
from pathlib import Path

from datasets import load_dataset

HERE = Path(__file__).parent


def write_jsonl(path: Path, split, label_names: list[str]) -> int:
    """Write one HF split to JSONL as {"input": text, "output": intent_name}."""
    with path.open("w", encoding="utf-8") as f:
        for row in split:
            record = {"input": row["text"], "output": label_names[row["label"]]}
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return len(split)


def main() -> None:
    """Download Banking77 and write the benchmark pack."""
    ds = load_dataset("PolyAI/banking77")
    label_names = ds["train"].features["label"].names  # 77 intents; index == label int

    task = {
        "name": "Banking77 Intent Classifier",
        "slug": "banking77",
        "task_type": "classify",
        "description": "Classify an online-banking customer query into one of 77 intents.",
        "output_schema": {"labels": label_names},
        "source": "PolyAI/banking77",
        "license": "CC BY 4.0",
        "metric": "accuracy, macro-F1",
    }
    (HERE / "task.json").write_text(json.dumps(task, indent=2), encoding="utf-8")

    n_pool = write_jsonl(HERE / "pool.jsonl", ds["train"], label_names)
    n_test = write_jsonl(HERE / "test.jsonl", ds["test"], label_names)

    print(f"OK task.json   {len(label_names)} labels")
    print(f"OK pool.jsonl  {n_pool} rows (train)")
    print(f"OK test.jsonl  {n_test} rows (held-out)")


if __name__ == "__main__":
    main()