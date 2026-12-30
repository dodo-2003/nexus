# Benchmark packs

A benchmark pack is a self-contained, reproducible dataset for one task. Only the fetch
script lives in git; the data is downloaded on demand, so licences are respected and the
repo stays small.

## Layout

    benchmarks/<task>/
      fetch.py      recipe: downloads the source and writes the three files below
      task.json     descriptor (name, slug, task_type, output_schema, source, license, metric)
      pool.jsonl    training pool — one {"input","output"} JSON object per line
      test.jsonl    held-out test — same shape; the official test split, never trained on

The records use the same shape the rest of NEXUS speaks (M2 `ExampleIn`: `input`, `output`),
so a pack imports into a task without translation.

## The held-out rule

`test.jsonl` is the sealed evaluation set: M3 never reads it, M4 never trains on it, only M8
evaluates against it. When a source ships an official train/test split we keep it verbatim,
so results are comparable to published numbers. Sources with no split reserve a held-out
portion at import time (M2).

## Regenerate a pack

    uv run --no-project --with datasets python benchmarks/<task>/fetch.py

## Licences

Check and record every source's licence before use.

| Pack | Source | Split (train / test) | License |
|---|---|---|---|
| banking77 | PolyAI/banking77 | 10,003 / 3,080 | CC BY 4.0 |