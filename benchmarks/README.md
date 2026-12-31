# Benchmark packs

A benchmark pack is a self-contained, reproducible dataset for one task. Only the fetch
script lives in git; the data is downloaded on demand, so licences are respected and the
repo stays small (`task.json`, `pool.jsonl` and `test.jsonl` are gitignored).

## Layout

    benchmarks/<task>/
      fetch.py      recipe: downloads the source at a pinned revision, writes the three files below
      task.json     the task: M2's Blueprint body without examples, plus provenance keys
      pool.jsonl    the official train split, one {"input","output"} JSON object per line
      test.jsonl    the official test split, same shape; the held-out set, never trained on

The records use the shape the rest of NEXUS speaks (M2 `ExampleIn`: `input`, `output`), so a
pack imports into a task without translation.

## `task.json`, field by field

`task.json` is the body of `POST /api/v1/tasks/blueprint` without `examples`, plus optional
provenance keys. The bench runner (`backend/nexus/experiments/pack.py`, run by `make bench`)
loads it, sends the Blueprint keys to M2, and records the provenance keys in `results/`.
It refuses any other key. This file is a contract: the receiver (the bench runner's owner)
must approve any change to a key or its meaning, and `pack.py`, this README and the
contracts table in `docs/ROADMAP.md` change together.

**Blueprint keys** (sent to M2, validated by `BlueprintIn`):

| Key | Required | Meaning | Banking77 |
|---|---|---|---|
| `name` | yes, 2–120 chars | Task name; M2 derives the slug (adapter name) from it | `banking77` |
| `objective` | yes, at least 10 chars | What the specialist does, in one or two sentences | "Classify an online-banking customer message into exactly one of 77 intents." |
| `task_type` | yes | `classify`, `extract`, `rewrite` or `generate` | `classify` |
| `input_shape` | no | What an input looks like | "One customer message about cards, transfers, top-ups, exchange or the account." |
| `output_shape` | no | What a good output looks like | "The intent name only, exactly as listed." |
| `labels` | classify | The label names; every output in `pool.jsonl` must be one of them | the 77 ClassLabel names, in label-index order |
| `fields` | extract | The field names of the JSON output | not set |
| `tone` | no | Tone of the outputs | not set |
| `format_rules` | no | Formatting rules for the outputs | "Answer with one label and nothing else." |
| `edge_cases` | no | A list of edge cases the teacher should cover | not set |

`examples` is not allowed: the Blueprint's 5 to 20 worked examples are taken from
`pool.jsonl` by the runner.

**Provenance keys** (optional, never sent to M2, recorded in results):

| Key | Meaning | Banking77 |
|---|---|---|
| `source` | Where the data comes from (a Hugging Face dataset id or a URL) | `PolyAI/banking77` |
| `license` | The source's licence | `CC BY 4.0` |
| `revision` | The exact source revision `fetch.py` downloads | `1846984189f2bc0ac51c6fc3a600fa9e1714e0c6` |
| `metric` | The metrics papers report on this split | `accuracy, macro-F1` |
| `citation` | The paper to cite | Casanueva et al., 2020, Efficient Intent Detection with Dual Sentence Encoders |
| `homepage` | The dataset's page | <https://huggingface.co/datasets/PolyAI/banking77> |

## `pool.jsonl` and `test.jsonl`

One `{"input": ..., "output": ...}` object per line, UTF-8, `\n` line endings. Each file is the
source's official split, **verbatim and in source order**: `fetch.py` does not strip, shuffle,
sample or de-duplicate anything, so the files hash the same on every machine and the runner's
SHA-256 in `results/` names the data that ran. `test.jsonl` is the full official test split.

## The held-out rule

`test.jsonl` is the sealed evaluation set: M3 never reads it, M4 never trains on it, only M8
evaluates against it. Results are comparable to published numbers because the official split
is kept as it is.

- **Import.** The runner imports `test.jsonl` with a per-row `"split": "held_out"` on
  `POST /api/v1/tasks/{id}/examples` (M2's `ExampleImportIn`), so M2 never re-splits or moves
  it. The rest of the pool goes in with `"split": "train"`; only the Blueprint's worked examples
  still get M2's 20 % held-out reserve, and the runner records how many.
- **Selection.** M8 scores a seeded, stratified sub-sample of at most
  `evaluation.max_examples` test rows (1,000 per task in the roadmap): the runner picks it per
  label with a fixed seed, keeps `test.jsonl` order, and records the method, seed and source
  row count in `results/`. Sub-sampling is the runner's job, not `fetch.py`'s.
- **Never truncate.** Banking77's `test.jsonl` comes in 77 contiguous label blocks of 40 rows
  each, so its first 1,000 rows cover only 25 of the 77 intents. Never cut a test file to its
  first N rows; always use the runner's stratified selection.
- **Overlap.** M2 skips an input it has already seen (after lower-casing and collapsing
  whitespace), whatever the split, so once the pool is in, a test row that repeats a pool row
  is skipped and never held out. The runner therefore drops pool rows whose normalised input
  is also in `test.jsonl` before it sub-samples the pool, and records the count. At the pinned revision,
  7 Banking77 test inputs also appear in the train split, `test.jsonl` repeats 1 input, and
  `pool.jsonl` repeats 4.
- **Sources with no official split** are imported without a `split`, and M2 reserves 20 % as
  held-out at import time.

## Regenerate a pack

    uv run --no-project --with "datasets>=3,<5" python benchmarks/<task>/fetch.py

A `fetch.py` is standalone: it never imports `nexus`, so it runs on a clean machine without
the backend installed. It pins the source revision, checks the row and label counts, and
prints them with the revision. `make lint-backend` runs ruff on this folder too.

## Licences

Check and record every source's licence and revision before use.

| Pack | Source | Revision | Split (train / test) | License |
|---|---|---|---|---|
| banking77 | PolyAI/banking77 | `1846984189f2bc0ac51c6fc3a600fa9e1714e0c6` | 10,003 / 3,080 | CC BY 4.0 |
