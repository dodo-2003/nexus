"""The ``make bench`` runner: configs, packs, feature detection, the cost plan, one full run.

Metric values are never asserted: M8's scoring changes in parallel, and on the mock backend
the numbers mean nothing anyway. What is asserted is the plumbing and the honesty rules: the
held-out source is measured from the rows M8 scored, M8 is given the official test rows
when it can take them (a seeded sample stratified by label when there are more than
max_examples, the same rows the header and the quote predict), test rows never reach
training (pool rows that repeat one are dropped, the rest of the pool goes in as train once
M2 keeps a per-row split), task.json provenance is recorded and never sent, classify prompts
name every label, a pool.max_rows sample is stratified and seeded, paid steps are quoted
(with M3's call cap and retries in the upper bound) and gated, a teacher's reported tokens
are priced, a cloud stand-in on loopback is free (its API price recorded apart from spend),
secrets are masked, the tariff behind every cost is recorded, an imported adapter zip
replaces synthesis and training, a failure (job timeout, failed job, used folder, missing
key) stops cleanly, and every results file exists, parses and records the config and data
that were read at the start.
Proposal: M8 Evaluation Harness; roadmap rule 2 ("one command produces every number").
Connects: ``nexus.experiments`` (the runner behind ``make bench``), the tiny-support fixture
pack and ``experiments/tiny-mock.yaml``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import random
import shutil
import sqlite3
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any, Literal, cast

import httpx
import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient
from nexus.config import REPO_ROOT, Settings
from nexus.experiments import cli, runner
from nexus.experiments import cost as cost_module
from nexus.experiments.config import (
    DEFAULT_HELDOUT_SEED,
    ExperimentConfig,
    PoolConfig,
    load_config,
    parse_config,
)
from nexus.experiments.cost import build_plan, is_loopback, refuse_without_prices
from nexus.experiments.errors import EXIT_INVALID, EXIT_NEEDS_YES, EXIT_RUN_FAILED, BenchError
from nexus.experiments.features import (
    EXAMPLES_IMPORT_PATH,
    ApiFeatures,
    detect,
    endpoint_teacher_supported,
    explicit_split_supported,
)
from nexus.experiments.pack import (
    Pack,
    expected_scored,
    load_pack,
    preview_m2_import,
    select_scored,
    subsample_pool,
    subsample_pool_per_label,
)
from nexus.experiments.results import next_results_dir, scrub_paths
from nexus.experiments.runner import BenchRun, RunOptions, build_settings, run_experiment
from nexus.main import create_app
from nexus.modules.m2_acquisition.schemas import ExampleIn
from nexus.modules.m2_acquisition.service import normalise
from nexus.modules.m5_registry.service import META_FILE
from pydantic import ValidationError

from tests.test_golden_path import create_support_task

FIXTURE = REPO_ROOT / "experiments" / "fixtures" / "tiny-support"
TINY = REPO_ROOT / "experiments" / "tiny-mock.yaml"
NO_FEATURES = ApiFeatures(explicit_split=False, endpoint_teacher=False, teacher_settings=False)
SPLIT_FEATURE = ApiFeatures(explicit_split=True, endpoint_teacher=False, teacher_settings=False)
SPLIT_AND_IDS = ApiFeatures(
    explicit_split=True, endpoint_teacher=False, teacher_settings=False, eval_example_ids=True
)
LOCAL_CLOUD = {
    "evaluation": {"candidates": ["base", "adapter", "cloud"]},
    "cloud": {"client": "openai_compatible", "base_url": "http://127.0.0.1:8080/v1", "model": "m"},
}
PRICES = {"input_usd_per_1m": 2.5, "output_usd_per_1m": 10.0, "source": "test"}
PAID_TEACHER = {
    "teacher": "endpoint",
    "base_url": "https://api.example.com/v1",
    "model": "teacher-70b",
    "target_size": 100,
}


def config_dict(**overrides: Any) -> dict[str, Any]:
    """A small valid config on the fixture pack, with overrides."""
    data: dict[str, Any] = {
        "name": "t",
        "pack": str(FIXTURE),
        "backend": "mock",
        "training": {"iters": 5},
    }
    data.update(overrides)
    return data


def write_config(tmp_path: Path, data: dict[str, Any]) -> Path:
    path = tmp_path / "experiment.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def fixture_pack() -> Pack:
    return load_pack(str(FIXTURE), REPO_ROOT)


# --- config -----------------------------------------------------------------------------


def test_shipped_configs_validate() -> None:
    tiny = load_config(TINY)
    assert tiny.backend == "mock" and tiny.pack == "experiments/fixtures/tiny-support"
    banking = load_config(REPO_ROOT / "experiments" / "banking77-mock.yaml")
    assert banking.pack == "benchmarks/banking77"
    p2 = load_config(REPO_ROOT / "experiments" / "banking77-qwen05-mlx.yaml")
    assert (p2.backend, p2.model, p2.pool.max_rows) == ("mlx", "qwen2.5-0.5b-4bit", 500)
    assert p2.cloud_on_this_machine and p2.synthesis.base_url == "http://127.0.0.1:8080/v1"


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"nmae": "typo"}, "nmae"),
        ({"backend": "cuda"}, "backend"),
        ({"name": "Has Spaces"}, "name"),
        ({"model": "gpt-17"}, "not in the catalogue"),
        ({"backend": "torch", "model": "mock-tiny"}, "no weights for backend"),
        ({"training": {"iters": 0}}, "training.iters"),
        ({"training": {"epochs": 3}}, "training.epochs"),
        ({"synthesis": {"teacher": "endpoint"}}, "teacher: endpoint needs base_url and model"),
        ({"synthesis": {"base_url": "http://x"}}, "only used with teacher: endpoint"),
        ({"evaluation": {"candidates": []}}, "evaluation.candidates"),
        ({"evaluation": {"candidates": ["base", "base"]}}, "must not repeat"),
        ({"cloud": {"client": "openai_compatible"}}, "openai_compatible needs base_url"),
        ({"prices": {"input_usd_per_1m": -1, "output_usd_per_1m": 1}}, "prices.input"),
        ({"pool": {"max_rows": 2}}, "pool.max_rows"),
        ({"energy": {"local_power_watts": 0}}, "energy.local_power_watts"),
        ({"energy": {"tariff": 0.1}}, "energy.tariff"),
        ({"training": {"adapter_zip": "a.zip", "iters": 5}}, "adapter_zip imports a trained"),
    ],
)
def test_config_validation_errors(overrides: dict[str, Any], fragment: str) -> None:
    with pytest.raises(BenchError) as err:
        parse_config(config_dict(**overrides), "x.yaml")
    assert fragment in str(err.value)
    assert err.value.exit_code == EXIT_INVALID


def test_config_file_errors(tmp_path: Path) -> None:
    with pytest.raises(BenchError, match="config not found"):
        load_config(tmp_path / "missing.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: [unclosed", encoding="utf-8")
    with pytest.raises(BenchError, match="not valid YAML"):
        load_config(bad)
    with pytest.raises(BenchError, match="must be a YAML mapping"):
        parse_config(["a", "b"])


# --- packs ------------------------------------------------------------------------------


def test_fixture_pack_loads_and_blueprint_covers_every_label() -> None:
    pack = fixture_pack()
    assert (len(pack.pool), len(pack.test), len(pack.labels())) == (48, 16, 8)
    assert pack.warnings == () and pack.notes == ()
    blueprint = pack.blueprint_examples()
    assert len(blueprint) == 20 and {ex.output for ex in blueprint} == set(pack.labels())
    assert len(pack.rest_of_pool()) == 28
    assert pack.blueprint().task_type == "classify"


def test_missing_pack_names_the_fetch_script(tmp_path: Path) -> None:
    with pytest.raises(BenchError) as err:
        load_pack("benchmarks/banking77", tmp_path)
    command = 'uv run --no-project --with "datasets>=3,<5" python benchmarks/banking77/fetch.py'
    assert str(err.value) == (
        f"pack not found: from the repo root run {command} (it writes task.json, pool.jsonl, "
        "test.jsonl)"
    )
    (tmp_path / "benchmarks" / "clinc150").mkdir(parents=True)
    (tmp_path / "benchmarks" / "clinc150" / "fetch.py").write_text("", encoding="utf-8")
    with pytest.raises(BenchError) as err:
        load_pack("benchmarks/clinc150", tmp_path)
    assert str(err.value).startswith("pack not fetched yet: from the repo root run uv run ")
    assert "python benchmarks/clinc150/fetch.py" in str(err.value)


def copy_fixture(tmp_path: Path) -> Path:
    target = tmp_path / "pack"
    shutil.copytree(FIXTURE, target)
    return target


def test_pack_file_errors(tmp_path: Path) -> None:
    pack = copy_fixture(tmp_path)
    (pack / "test.jsonl").unlink()
    with pytest.raises(BenchError, match=r"incomplete: missing test\.jsonl"):
        load_pack(str(pack), tmp_path)
    shutil.copy(FIXTURE / "test.jsonl", pack / "test.jsonl")

    lines = (pack / "pool.jsonl").read_text(encoding="utf-8").splitlines()
    (pack / "pool.jsonl").write_text(lines[0] + '\n{"input": "no output"}\n', encoding="utf-8")
    with pytest.raises(BenchError, match=r"pool\.jsonl:2: needs non-empty string fields"):
        load_pack(str(pack), tmp_path)
    shutil.copy(FIXTURE / "pool.jsonl", pack / "pool.jsonl")

    task = json.loads((FIXTURE / "task.json").read_text(encoding="utf-8"))
    (pack / "task.json").write_text(json.dumps({**task, "examples": []}), encoding="utf-8")
    with pytest.raises(BenchError, match="must not carry examples"):
        load_pack(str(pack), tmp_path)
    (pack / "task.json").write_text(json.dumps({**task, "label": "x"}), encoding="utf-8")
    with pytest.raises(BenchError, match="unknown field"):
        load_pack(str(pack), tmp_path)
    (pack / "task.json").write_text(json.dumps({**task, "objective": "short"}), encoding="utf-8")
    with pytest.raises(BenchError, match="does not fit M2's Blueprint"):
        load_pack(str(pack), tmp_path)


def test_pool_rows_that_repeat_a_test_input_are_dropped(tmp_path: Path) -> None:
    pack = copy_fixture(tmp_path)
    row = json.loads((FIXTURE / "test.jsonl").read_text(encoding="utf-8").splitlines()[0])
    row["input"] = "  " + row["input"].upper()  # same text once case and spacing are ignored
    with (pack / "pool.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    loaded = load_pack(str(pack), tmp_path)
    assert len(loaded.pool) == 48 and loaded.pool_dropped_test_overlap == 1
    assert loaded.pool_rows_in_file == 49 and loaded.pool == fixture_pack().pool
    assert loaded.official_test_keys() == {normalise(ex.input) for ex in loaded.test}
    assert any("pool_dropped_test_overlap: 1 of 49" in note for note in loaded.notes)
    (warning,) = loaded.warnings
    assert "1 pool.jsonl row(s) repeat a test.jsonl input" in warning and "drops them" in warning
    assert "when test.jsonl is imported as held-out" in warning
    # Every test row is imported (M2 cannot skip one for its pool copy) and none trains.
    preview = preview_m2_import(loaded, explicit_split=True)
    assert preview.official_test == 16 and preview.duplicates_skipped == 0
    assert row["input"].strip().lower() not in {ex.input.lower() for ex in preview.train}
    # The drop happens before pool.max_rows sampling, and the warning survives the sample.
    sample = subsample_pool(loaded, 20, seed=7)
    assert sample.pool_dropped_test_overlap == 1 and sample.warnings == loaded.warnings
    assert sample.pool_rows_in_file == 49
    # The warning travels with the run, so metrics.json shows it (not only the terminal).
    bench = make_bench(tmp_path, pack=loaded)
    assert any(w.startswith("pack: ") and "repeat a test.jsonl" in w for w in bench.out.warnings)


def test_pack_warns_on_duplicate_inputs_inside_test_jsonl(tmp_path: Path) -> None:
    pack = copy_fixture(tmp_path)
    first = json.loads((FIXTURE / "test.jsonl").read_text(encoding="utf-8").splitlines()[0])
    with (pack / "test.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({**first, "input": first["input"].lower() + "  "}) + "\n")
    loaded = load_pack(str(pack), tmp_path)
    (warning,) = loaded.warnings
    assert warning.startswith("1 test.jsonl row(s) repeat an earlier test.jsonl input")
    # Worded for both import modes: without the split test.jsonl is not imported at all.
    assert "when test.jsonl is imported as held-out" in warning
    assert "heldout.imported.official_test_dropped" in warning
    assert preview_m2_import(loaded, explicit_split=True).official_test == 16


def test_task_json_provenance_is_kept_apart_and_recorded(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pack = copy_fixture(tmp_path)
    task = json.loads((FIXTURE / "task.json").read_text(encoding="utf-8"))
    provenance = {
        "source": "PolyAI/banking77",
        "license": "CC BY 4.0",
        "revision": "1846984189f2bc0ac51c6fc3a600fa9e1714e0c6",
        "metric": "accuracy, macro-F1",
        "citation": "Casanueva et al., 2020",
        "homepage": "https://huggingface.co/datasets/PolyAI/banking77",
    }
    (pack / "task.json").write_text(json.dumps({**task, **provenance}), encoding="utf-8")
    loaded = load_pack(str(pack), tmp_path)
    assert loaded.provenance == provenance
    assert not set(provenance) & set(loaded.task)  # never sent to M2
    assert not set(provenance) & set(loaded.blueprint_body())
    assert loaded.blueprint().name == "tiny-support"

    path = write_config(tmp_path, config_dict(pack=str(pack)))
    opts = RunOptions(config_path=path, data_dir=tmp_path / "data")
    prep, _ = runner.prepare(opts)
    bench = BenchRun(
        cast(AsyncClient, None), prep.config, prep.pack, prep.features, prep.settings, 0.0
    )
    out = tmp_path / "out"
    runner.write_results(out, opts, prep, bench.out, {"available": False})
    resolved = json.loads((out / "resolved_config.json").read_text(encoding="utf-8"))
    assert resolved["pack"]["provenance"] == provenance
    runner.print_header(RunOptions(config_path=path, out=tmp_path / "hdr"), prep)
    header = capsys.readouterr().out.splitlines()
    assert (
        "  data:     source: PolyAI/banking77; revision: 1846984189f2bc0ac51c6fc3a600fa9e1714e0c6; "
        "license: CC BY 4.0"
    ) in header

    # Anything that is neither a Blueprint field nor a provenance key is still refused.
    (pack / "task.json").write_text(
        json.dumps({**task, **provenance, "licence": "typo"}), encoding="utf-8"
    )
    with pytest.raises(BenchError, match=r"unknown field\(s\) \['licence'\]") as plain:
        load_pack(str(pack), tmp_path)
    assert "older fetch.py" not in str(plain.value)

    # A task.json from the first Banking77 fetch.py says to fetch the pack again.
    (pack / "task.json").write_text(
        json.dumps({**task, "slug": "banking77", "description": "old"}), encoding="utf-8"
    )
    with pytest.raises(BenchError, match=r"older fetch\.py: run the pack.s fetch\.py again"):
        load_pack(str(pack), tmp_path)


def many_label_pack(tmp_path: Path, n_labels: int, labels: list[str] | None) -> Path:
    """A classify pack with ``n_labels`` intents x 3 pool rows (more labels than M2's 20)."""
    pack = tmp_path / "many"
    pack.mkdir()
    task: dict[str, Any] = {
        "name": "many-intents",
        "objective": "Classify a banking message into one intent.",
        "task_type": "classify",
    }
    if labels is not None:
        task["labels"] = labels
    (pack / "task.json").write_text(json.dumps(task), encoding="utf-8")
    pool = [
        {"input": f"message {k} about intent {i}", "output": f"intent_{i:02d}"}
        for i in range(n_labels)
        for k in range(3)
    ]
    test = [
        {"input": f"test message about intent {i}", "output": f"intent_{i:02d}"} for i in (0, 1)
    ]
    for name, rows in (("pool.jsonl", pool), ("test.jsonl", test)):
        (pack / name).write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return pack


def test_classify_pack_without_labels_gets_every_pool_label(tmp_path: Path) -> None:
    from nexus.modules.m2_acquisition.service import BlueprintCompiler

    pack = load_pack(str(many_label_pack(tmp_path, 25, None)), tmp_path)
    assert len(pack.blueprint_examples()) == 20  # M2's cap: 5 labels are not among them
    spec = BlueprintCompiler.compile(pack.blueprint())
    assert spec["output_schema"]["labels"] == pack.labels() and len(pack.labels()) == 25
    assert "intent_24" in spec["system_prompt"] and "intent_24" in spec["generation_prompt"]
    assert pack.notes and "25 labels found in pool.jsonl" in pack.notes[0]


def test_classify_labels_must_cover_the_pool(tmp_path: Path) -> None:
    declared = [f"intent_{i:02d}" for i in range(20)]
    with pytest.raises(BenchError) as err:
        load_pack(str(many_label_pack(tmp_path, 25, declared)), tmp_path)
    assert "5 label(s) missing from labels" in str(err.value) and "intent_24" in str(err.value)
    assert err.value.exit_code == EXIT_INVALID


def test_pack_warns_on_test_labels_the_task_does_not_list(tmp_path: Path) -> None:
    pack = copy_fixture(tmp_path)
    with (pack / "test.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"input": "Can I pay in instalments?", "output": "financing"}) + "\n")
    loaded = load_pack(str(pack), tmp_path)
    assert any("never appears in pool.jsonl" in w for w in loaded.warnings)
    assert any("the task does not list: ['financing']" in w for w in loaded.warnings)


def test_preview_mirrors_m2_both_ways() -> None:
    pack = fixture_pack()
    reserved = preview_m2_import(pack, explicit_split=False)
    assert (reserved.reserved_from_pool, reserved.official_test) == (10, 0)
    assert len(reserved.held_out) + len(reserved.train) == 48
    test_inputs = {ex.input for ex in pack.test}
    assert not test_inputs & {ex.input for ex in reserved.held_out + reserved.train}
    official = preview_m2_import(pack, explicit_split=True)
    # Only the 20 Blueprint rows go through M2's reserve (4); the other 28 go in as train.
    assert (official.reserved_from_pool, official.official_test) == (4, 16)
    assert len(official.train) == 44 and len(official.held_out) == 20
    assert test_inputs <= {ex.input for ex in official.held_out}


def test_pool_max_rows_is_a_seeded_stratified_sample(tmp_path: Path) -> None:
    pack = fixture_pack()
    sample = subsample_pool(pack, 20, seed=7)
    assert len(sample.pool) == 20 and sample.sampled_from == 48
    counts = Counter(ex.output for ex in sample.pool)
    assert set(counts) == set(pack.labels()) and set(counts.values()) <= {2, 3}
    order = {ex.input: i for i, ex in enumerate(pack.pool)}
    assert [order[ex.input] for ex in sample.pool] == sorted(order[ex.input] for ex in sample.pool)
    assert subsample_pool(pack, 20, seed=7).pool == sample.pool  # same seed, same rows
    assert subsample_pool(pack, 20, seed=8).pool != sample.pool
    assert sample.task["labels"] == pack.task["labels"]  # the prompts still name every class
    assert any("pool.max_rows: 20 of 48" in note for note in sample.notes)
    assert {ex.output for ex in sample.blueprint_examples()} == set(pack.labels())
    whole = subsample_pool(pack, 100, seed=7)
    assert whole.pool == pack.pool and whole.sampled_from is None and whole.notes

    # Imbalanced labels keep their shares: 24 billing rows of 66 -> 12 of 33.
    copy = copy_fixture(tmp_path)
    extra = [{"input": f"Billing question number {i}", "output": "billing"} for i in range(18)]
    with (copy / "pool.jsonl").open("a", encoding="utf-8") as fh:
        fh.writelines(json.dumps(row) + "\n" for row in extra)
    skewed = subsample_pool(load_pack(str(copy), tmp_path), 33, seed=1)
    counts = Counter(ex.output for ex in skewed.pool)
    assert counts["billing"] == 12 and set(counts.values()) == {12, 3}


def test_pool_per_label_keeps_k_rows_of_every_label(tmp_path: Path) -> None:
    copy = copy_fixture(tmp_path)
    extra = [{"input": f"Billing question number {i}", "output": "billing"} for i in range(18)]
    with (copy / "pool.jsonl").open("a", encoding="utf-8") as fh:
        fh.writelines(json.dumps(row) + "\n" for row in extra)
    pack = load_pack(str(copy), tmp_path)
    total = Counter(ex.output for ex in pack.pool)
    sample = subsample_pool_per_label(pack, 3, seed=7)
    counts = Counter(ex.output for ex in sample.pool)
    assert set(counts) == set(total) and set(counts.values()) == {3}  # skew does not matter
    assert sample.sampled_from == len(pack.pool)
    order = {ex.input: i for i, ex in enumerate(pack.pool)}
    assert [order[ex.input] for ex in sample.pool] == sorted(order[ex.input] for ex in sample.pool)
    assert subsample_pool_per_label(pack, 3, seed=7).pool == sample.pool
    assert subsample_pool_per_label(pack, 3, seed=8).pool != sample.pool
    assert any("pool.per_label: 3 rows of each of" in note for note in sample.notes)

    smallest = min(total.values())
    short = subsample_pool_per_label(pack, smallest + 1, seed=7)
    short_counts = Counter(ex.output for ex in short.pool)
    assert all(short_counts[label] == min(n, smallest + 1) for label, n in total.items())
    assert any("had fewer and kept all their rows" in note for note in short.notes)

    with pytest.raises(ValidationError, match="max_rows or per_label"):
        PoolConfig(max_rows=20, per_label=3)


# --- feature detection ------------------------------------------------------------------


def openapi_with(example_props: dict[str, Any], teacher_enum: list[str]) -> dict[str, Any]:
    """A hand-written OpenAPI document with just the two models detection reads."""
    return {
        "paths": {
            "/api/v1/tasks/{task_id}/examples": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "array",
                                    "items": {"$ref": "#/components/schemas/ExampleIn"},
                                }
                            }
                        }
                    }
                }
            },
            "/api/v1/datasets/generate": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/GenerateIn"}
                            }
                        }
                    }
                }
            },
        },
        "components": {
            "schemas": {
                "ExampleIn": {"type": "object", "properties": example_props},
                "GenerateIn": {
                    "type": "object",
                    "properties": {"teacher": {"type": "string", "enum": teacher_enum}},
                },
            }
        },
    }


SPLIT_NULLABLE = {"anyOf": [{"enum": ["train", "valid", "held_out"]}, {"type": "null"}]}


def test_feature_detection_both_ways() -> None:
    plain = {"input": {"type": "string"}, "output": {"type": "string"}}
    today = openapi_with(plain, ["local", "cloud"])
    assert not explicit_split_supported(today) and not endpoint_teacher_supported(today)
    later = openapi_with({**plain, "split": SPLIT_NULLABLE}, ["local", "cloud", "endpoint"])
    assert explicit_split_supported(later) and endpoint_teacher_supported(later)
    train_only = openapi_with({**plain, "split": {"enum": ["train"]}}, ["local"])
    assert not explicit_split_supported(train_only)
    assert not explicit_split_supported({"paths": {}})


class ExampleImportIn(ExampleIn):
    """PR #1's import row (fix spec A1): ``ExampleIn`` plus an optional per-row split."""

    split: Literal["train", "held_out"] | None = None


# Exactly what pydantic renders for ``Literal["train", "held_out"] | None``.
SPLIT_PYDANTIC = {
    "anyOf": [{"type": "string", "enum": ["train", "held_out"]}, {"type": "null"}],
    "title": "Split",
}


def test_explicit_split_is_detected_in_pydantics_shape_for_example_import_in() -> None:
    plain = {"input": {"type": "string"}, "output": {"type": "string"}}
    assert explicit_split_supported(openapi_with({**plain, "split": SPLIT_PYDANTIC}, ["local"]))

    app = FastAPI()  # the route as PR #1 declares it: list[ExampleImportIn]

    @app.post(EXAMPLES_IMPORT_PATH)
    def add_examples(task_id: str, body: list[ExampleImportIn]) -> dict[str, int]:
        return {}

    generated = app.openapi()
    body = generated["paths"][EXAMPLES_IMPORT_PATH]["post"]["requestBody"]
    schema = body["content"]["application/json"]["schema"]
    assert schema["type"] == "array"
    assert schema["items"] == {"$ref": "#/components/schemas/ExampleImportIn"}
    item = generated["components"]["schemas"]["ExampleImportIn"]
    assert item["properties"]["split"] == SPLIT_PYDANTIC  # the hand-written shape is pydantic's
    assert explicit_split_supported(generated)


def test_feature_detection_on_the_real_schema(tmp_path: Path) -> None:
    settings = Settings(env="test", data_dir=tmp_path, backend="mock", load_model_on_startup=False)
    schema = create_app(settings).openapi()
    # The model the route's array items name: ExampleIn today, ExampleImportIn with PR #1.
    body = schema["paths"][EXAMPLES_IMPORT_PATH]["post"]["requestBody"]
    ref = body["content"]["application/json"]["schema"]["items"]["$ref"]
    item = schema["components"]["schemas"][ref.rsplit("/", 1)[-1]]
    item["properties"].pop("split", None)
    assert detect(schema).explicit_split is False
    item["properties"]["split"] = SPLIT_NULLABLE
    assert detect(schema).explicit_split is True
    assert detect(schema).eval_example_ids is True  # M8's EvaluateIn takes example_ids
    assert detect(schema).scores_official_only is True
    schema["components"]["schemas"]["EvaluateIn"]["properties"].pop("example_ids")
    assert detect(schema).eval_example_ids is False


class FakeM2:
    """Stands in for the two M2 routes the import steps call (GET task, POST examples).

    ``keep_split`` is PR #1's M2 (each row's ``split`` is kept); without it, today's M2 drops
    the unknown key and re-splits 80/20. ``drop`` skips that many rows of each batch as
    duplicates, as M2's dedup does.
    """

    def __init__(self, keep_split: bool, drop: int = 0) -> None:
        self.keep_split = keep_split
        self.drop = drop
        self.counts = {"train": 38, "valid": 0, "held_out": 10}
        self.posts: list[Any] = []

    async def request(self, method: str, url: str, json: Any = None) -> httpx.Response:
        if method == "GET":
            return httpx.Response(200, json={"id": "t1", "counts": dict(self.counts)})
        self.posts.append(json)
        kept = json[self.drop :]
        if self.keep_split and all(row.get("split") for row in kept):
            for row in kept:
                self.counts[row["split"]] += 1
            reserved = 0
        else:
            reserved = math.ceil(len(kept) * 0.2)
            self.counts["held_out"] += reserved
            self.counts["train"] += len(kept) - reserved
        body = {"added": len(kept), "held_out_reserved": reserved, "skipped_duplicates": self.drop}
        return httpx.Response(200, json={**body, "counts": dict(self.counts)})


def make_bench(
    tmp_path: Path,
    client: Any = None,
    features: ApiFeatures = NO_FEATURES,
    pack: Pack | None = None,
    **overrides: Any,
) -> BenchRun:
    """A ``BenchRun`` on a fake client (only the steps under test call it)."""
    config = parse_config(config_dict(**overrides))
    return BenchRun(
        cast(AsyncClient, client),
        config,
        pack or fixture_pack(),
        features,
        build_settings(config, tmp_path / "data"),
        0.0,
    )


def held_out_step(
    tmp_path: Path, features: ApiFeatures, fake: FakeM2, blueprint: dict[str, Any] | None = None
) -> BenchRun:
    bench = make_bench(tmp_path, fake, features)
    bench.out.task = {"id": "t1"}
    if blueprint is not None:
        bench.out.imports["blueprint"] = blueprint
    asyncio.run(bench.import_heldout())
    return bench


def test_heldout_without_explicit_split_never_imports_test_rows(tmp_path: Path) -> None:
    fake = FakeM2(keep_split=False)
    bench = held_out_step(tmp_path, NO_FEATURES, fake)
    assert fake.posts == []
    assert bench.out.heldout["test_imported"] is False
    assert bench.out.heldout["imported"]["m2_reserved_from_pool"] == 10
    assert "source" not in bench.out.heldout  # decided from the scored rows, after M8
    assert any(runner.SPLIT_FEATURE in w for w in bench.out.warnings)
    assert not any("Hussain" in w for w in bench.out.warnings)


def test_heldout_with_explicit_split_imports_and_checks(tmp_path: Path) -> None:
    fake = FakeM2(keep_split=True)
    blueprint = {"added": 20, "held_out_reserved": 4, "skipped_duplicates": 0}
    bench = held_out_step(tmp_path, SPLIT_FEATURE, fake, blueprint=blueprint)
    (rows,) = fake.posts
    assert len(rows) == 16 and {r["split"] for r in rows} == {"held_out"}
    assert bench.out.heldout["test_imported"] is True
    assert bench.out.heldout["imported"]["official_test"] == 16
    assert bench.out.heldout["imported"]["official_test_dropped"] == 0
    # The Blueprint route takes no split, so M2 reserved some of its worked examples.
    assert bench.out.heldout["imported"]["m2_reserved_from_blueprint"] == 4
    assert bench.out.warnings == []


def test_heldout_import_records_test_rows_m2_dropped(tmp_path: Path) -> None:
    bench = held_out_step(tmp_path, SPLIT_FEATURE, FakeM2(keep_split=True, drop=2))
    imported = bench.out.heldout["imported"]
    assert (imported["official_test"], imported["official_test_dropped"]) == (14, 2)
    assert any("imported 14 of the 16 test.jsonl rows" in w for w in bench.out.warnings)


def test_pool_is_imported_as_train_once_the_split_is_kept(tmp_path: Path) -> None:
    def pool_step(features: ApiFeatures, fake: FakeM2) -> BenchRun:
        bench = make_bench(tmp_path, fake, features)
        bench.out.task = {"id": "t1"}
        asyncio.run(bench.import_pool())
        return bench

    kept = FakeM2(keep_split=True)
    bench = pool_step(SPLIT_FEATURE, kept)
    (rows,) = kept.posts
    assert len(rows) == 28 and {r["split"] for r in rows} == {"train"}
    assert kept.counts["held_out"] == 10 and bench.out.imports["pool_split"] == "train"
    assert bench.out.warnings == []

    plain = FakeM2(keep_split=False)
    bench = pool_step(NO_FEATURES, plain)
    (rows,) = plain.posts
    assert not any("split" in r for r in rows) and bench.out.imports["pool_split"] is None

    # An M2 that ignores split: train still reserves rows from the pool; the run says so.
    bench = pool_step(SPLIT_FEATURE, FakeM2(keep_split=False))
    assert any("although they were sent with split: train" in w for w in bench.out.warnings)


def test_heldout_stops_when_m2_drops_the_split(tmp_path: Path) -> None:
    with pytest.raises(BenchError) as err:
        held_out_step(tmp_path, SPLIT_FEATURE, FakeM2(keep_split=False))
    assert "did not keep split=held_out" in str(err.value)
    assert err.value.exit_code == EXIT_RUN_FAILED


class FakeM2WithRows(FakeM2):
    """``FakeM2`` that keeps the split and also lists the task's held-out rows.

    ``shuffle`` lists them out of ``test.jsonl`` order, as M2 may when one batch's rows share
    a ``created_at``.
    """

    def __init__(self, pack: Pack, shuffle: bool = False) -> None:
        super().__init__(keep_split=True)
        preview = preview_m2_import(pack, explicit_split=True)
        self.rows = [  # the Blueprint's reservations first, then test.jsonl: creation order
            {"id": f"ex{i}", "input": ex.input, "output": ex.output, "split": "held_out"}
            for i, ex in enumerate(preview.held_out)
        ]
        if shuffle:
            random.Random(0).shuffle(self.rows)

    async def request(self, method: str, url: str, json: Any = None) -> httpx.Response:
        if method == "GET" and url.endswith("/examples?split=held_out"):
            return httpx.Response(200, json=self.rows)
        return await super().request(method, url, json)


def test_official_test_rows_are_sent_to_m8_as_example_ids(tmp_path: Path) -> None:
    pack = fixture_pack()
    fake = FakeM2WithRows(pack)
    bench = make_bench(tmp_path, fake, SPLIT_AND_IDS)
    bench.out.task = {"id": "t1"}
    asyncio.run(bench.import_heldout())
    official = [r["id"] for r in fake.rows[4:]]  # the Blueprint's 4 reservations come first
    assert bench.out.example_ids == official and len(official) == 16
    assert bench.out.heldout["example_ids"] == {
        "used": True,
        "official_test_rows": 16,
        "sent": 16,
    }
    selection = bench.out.heldout["selection"]
    assert (selection["method"], selection["from_rows"], selection["rows"]) == ("all", 16, 16)
    assert bench.out.warnings == []

    # More official rows than max_examples: a seeded sample stratified by label, the same
    # rows the header and the cost quote predicted, in test.jsonl order.
    capped = make_bench(tmp_path, fake, SPLIT_AND_IDS, evaluation={"max_examples": 5})
    capped.out.task = {"id": "t1"}
    asyncio.run(capped.import_heldout())
    by_id = {r["id"]: r for r in fake.rows}
    sent = [by_id[i]["input"] for i in capped.out.example_ids]
    preview = preview_m2_import(pack, explicit_split=True)
    predicted = expected_scored(
        pack, preview, official_only=True, max_examples=5, heldout_seed=DEFAULT_HELDOUT_SEED
    )
    assert sent == [ex.input for ex in predicted] and len(sent) == 5
    assert len({by_id[i]["output"] for i in capped.out.example_ids}) == 5  # 5 labels of 8
    assert capped.out.heldout["selection"]["method"] == "stratified"
    assert capped.out.heldout["selection"]["seed"] == DEFAULT_HELDOUT_SEED
    assert capped.out.warnings == []

    # Without M8's example_ids the run says so instead of pretending.
    old = held_out_step(tmp_path, SPLIT_FEATURE, FakeM2(keep_split=True))
    assert old.out.example_ids == [] and old.out.heldout["example_ids"]["used"] is False
    assert old.out.heldout["selection"]["method"] == "first_by_creation"


def label_grouped_pack(tmp_path: Path, n_labels: int = 77, per_label: int = 40) -> Pack:
    """A classify pack whose test.jsonl is ``n_labels`` contiguous runs, like BANKING77's."""
    folder = tmp_path / "grouped"
    folder.mkdir()
    labels = [f"intent_{i:02d}" for i in range(n_labels)]
    task = {
        "name": "grouped-intents",
        "objective": "Classify a banking message into exactly one intent.",
        "task_type": "classify",
        "labels": labels,
    }
    (folder / "task.json").write_text(json.dumps(task), encoding="utf-8")
    pool = [
        {"input": f"pool message {k} on {lab}", "output": lab} for lab in labels for k in (0, 1)
    ]
    test = [
        {"input": f"test message {k} on {lab}", "output": lab}
        for lab in labels
        for k in range(per_label)
    ]
    for name, rows in (("pool.jsonl", pool), ("test.jsonl", test)):
        (folder / name).write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return load_pack(str(folder), tmp_path)


def test_official_rows_over_max_examples_are_a_seeded_stratified_sample(tmp_path: Path) -> None:
    pack = label_grouped_pack(tmp_path)
    assert len(pack.test) == 3080
    assert len({ex.output for ex in pack.test[:1000]}) == 25  # what a plain cut would cover
    preview = preview_m2_import(pack, explicit_split=True)

    def scored(seed: int) -> list[ExampleIn]:
        return expected_scored(
            pack, preview, official_only=True, max_examples=1000, heldout_seed=seed
        )

    rows = scored(42)
    counts = Counter(ex.output for ex in rows)
    assert len(rows) == 1000 and len(counts) == 77 and set(counts.values()) <= {12, 13}
    order = {ex.input: i for i, ex in enumerate(pack.test)}
    assert [order[ex.input] for ex in rows] == sorted(order[ex.input] for ex in rows)
    assert scored(42) == rows and scored(43) != rows

    # The runner sends M8 exactly these rows, even when M2 lists them in another order.
    fake = FakeM2WithRows(pack, shuffle=True)
    evaluation = {"max_examples": 1000, "heldout_seed": 42}
    bench = make_bench(tmp_path, fake, SPLIT_AND_IDS, pack=pack, evaluation=evaluation)
    bench.out.task = {"id": "t1"}
    asyncio.run(bench.import_heldout())
    by_id = {r["id"]: r["input"] for r in fake.rows}
    assert [by_id[i] for i in bench.out.example_ids] == [ex.input for ex in rows]
    selection = bench.out.heldout["selection"]
    assert {k: selection[k] for k in ("method", "seed", "from_rows", "rows")} == {
        "method": "stratified",
        "seed": 42,
        "from_rows": 3080,
        "rows": 1000,
    }
    plan = build_plan(bench.config, pack, SPLIT_AND_IDS)
    assert plan.eval_rows == 1000


def test_training_seed_does_not_move_the_heldout_sample(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = label_grouped_pack(tmp_path)
    fake = FakeM2WithRows(pack)

    def sent(**overrides: Any) -> list[str]:
        bench = make_bench(tmp_path, fake, SPLIT_AND_IDS, pack=pack, **overrides)
        bench.out.task = {"id": "t1"}
        asyncio.run(bench.import_heldout())
        assert bench.out.heldout["selection"]["seed"] == bench.config.evaluation.heldout_seed
        return bench.out.example_ids

    capped = {"max_examples": 1000}
    first = sent(seed=1, evaluation=capped)
    assert len(first) == 1000
    # Seeds 1, 2 and 3 of one cell score the same items, so they can be paired.
    assert sent(seed=2, evaluation=capped) == first == sent(seed=3, evaluation=capped)
    assert sent(seed=1, evaluation={**capped, "heldout_seed": 7}) != first

    # The cost quote's preview is seeded the same way (the header: see the header test).
    seeds: list[int] = []
    real = cost_module.expected_scored

    def spy(*args: Any, **kwargs: Any) -> list[ExampleIn]:
        seeds.append(kwargs["heldout_seed"])
        return real(*args, **kwargs)

    monkeypatch.setattr(cost_module, "expected_scored", spy)
    config = parse_config(config_dict(seed=1, evaluation={**capped, "heldout_seed": 7}))
    assert build_plan(config, pack, SPLIT_AND_IDS).eval_rows == 1000 and seeds == [7]


# select_scored's output for label_grouped_pack (seed 42, 1,000 of 3,080) and for 10 of 50
# rewrite rows (seed 42). If a change to the selection moves these, the held-out items of
# every run move with it: re-pin them only on purpose, and say so in the pre-registration.
PINNED_HELDOUT_FIRST = [4, 6, 8, 11, 13]
PINNED_HELDOUT_SHA256 = "192ca5512b47d0c411e322d643cdd3d59dd0f12ba5cbff811c3bb40d8850c102"
PINNED_UNIFORM = [0, 7, 21, 22, 25, 26, 31, 35, 45, 49]


def test_heldout_selection_is_pinned(tmp_path: Path) -> None:
    """The pre-registered held-out set: changing this derivation changes the test items."""
    pack = label_grouped_pack(tmp_path)
    chosen, selection = select_scored(pack.test, 1000, 42, "classify")
    assert chosen[:5] == PINNED_HELDOUT_FIRST
    digest = hashlib.sha256("\n".join(pack.test[i].input for i in chosen).encode()).hexdigest()
    assert digest == PINNED_HELDOUT_SHA256
    assert selection["method"] == "stratified" and selection["seed"] == 42

    # Other task types: a seeded uniform sample, never the first rows of the file.
    rows = [ExampleIn(input=f"text {i}", output=f"rewrite {i}") for i in range(50)]
    picked, uniform = select_scored(rows, 10, 42, "rewrite")
    assert len(picked) == 10 and picked == sorted(picked) and picked != list(range(10))
    assert picked == PINNED_UNIFORM
    assert select_scored(rows, 10, 42, "extract")[0] == picked  # the same rule for extract
    assert select_scored(rows, 10, 43, "rewrite")[0] != picked
    assert (uniform["method"], uniform["seed"], uniform["from_rows"], uniform["rows"]) == (
        "uniform",
        42,
        50,
        10,
    )
    everything, whole = select_scored(rows, 50, 42, "rewrite")
    assert everything == list(range(50)) and whole["method"] == "all" and whole["seed"] is None


# --- heldout_source is measured from the rows M8 scored ----------------------------------


def test_heldout_composition_labels_every_case() -> None:
    pack = fixture_pack()
    keys = pack.official_test_keys()
    test = [ex.input for ex in pack.test]
    pool = [ex.input for ex in pack.pool]
    compose = runner.heldout_composition
    assert compose(test, keys)["source"] == "official_test"
    assert compose(pool[:5], keys) == {
        "source": "m2_reserved",
        "official_test": 0,
        "m2_reserved": 5,
        "total": 5,
    }
    assert compose(pool[:3] + [t.upper() for t in test[:2]], keys)["source"] == "mixed"
    assert compose([], keys)["source"] == "none"


def scored_files(tmp_path: Path, inputs: list[str], candidates: tuple[str, ...]) -> dict[str, Any]:
    """Per-example files as M8 writes them, one per candidate, all on the same inputs."""
    rows: dict[str, Any] = {}
    for candidate in candidates:
        path = tmp_path / f"{candidate}.jsonl"
        lines = [json.dumps({"input": i, "expected": "x", "prediction": "x"}) for i in inputs]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        rows[candidate] = {"per_example_path": str(path)}
    return rows


def measured(tmp_path: Path, inputs: list[str], max_examples: int = 200) -> BenchRun:
    """``measure_heldout`` on an explicit-split run whose M8 scored ``inputs``."""
    bench = make_bench(tmp_path, features=SPLIT_FEATURE, evaluation={"max_examples": max_examples})
    bench.out.heldout = {"test_imported": True}
    bench.out.evaluation_rows = scored_files(tmp_path, inputs, ("base", "adapter"))
    bench.measure_heldout()
    return bench


def test_explicit_split_is_labelled_by_what_m8_scored(tmp_path: Path) -> None:
    pack = fixture_pack()
    preview = preview_m2_import(pack, explicit_split=True)
    reserved = [ex.input for ex in preview.held_out[: preview.reserved_from_pool]]
    official = [ex.input for ex in pack.test]

    # The reviewer's case: a small max_examples cuts M8 off inside the reserved rows (the
    # Blueprint's 4, created before test.jsonl) when M8 cannot be given example_ids.
    assert len(reserved) == 4
    cut = measured(tmp_path, reserved, max_examples=4)
    assert cut.out.heldout["source"] == "m2_reserved"
    assert cut.out.heldout["evaluated"] == {"official_test": 0, "m2_reserved": 4, "total": 4}
    assert any("not on the official test split alone" in w for w in cut.out.warnings)

    both = measured(tmp_path, reserved + official)
    assert both.out.heldout["source"] == "mixed"
    assert both.out.heldout["evaluated"]["official_test"] == 16

    clean = measured(tmp_path, official)
    assert clean.out.heldout["source"] == "official_test" and clean.out.warnings == []


def test_heldout_source_is_unknown_without_per_example_files(tmp_path: Path) -> None:
    broken = tmp_path / "broken.jsonl"
    broken.write_text('{"input": "ok"}\nnot json\n', encoding="utf-8")
    for path in (tmp_path / "missing.jsonl", broken):
        bench = make_bench(tmp_path)
        bench.out.evaluation_rows = {"base": {"per_example_path": str(path)}}
        bench.measure_heldout()
        assert bench.out.heldout["source"] == "unknown"
        assert any("cannot be checked" in w for w in bench.out.warnings)


def test_header_predicts_the_scored_rows(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(tmp_path, config_dict(seed=42, evaluation={"max_examples": 10}))
    opts = RunOptions(config_path=path, data_dir=tmp_path / "data", out=tmp_path / "out")
    prep, _ = runner.prepare(opts)
    seeds: list[int] = []
    real = runner.expected_scored

    def spy(*args: Any, **kwargs: Any) -> list[ExampleIn]:
        seeds.append(kwargs["heldout_seed"])
        return real(*args, **kwargs)

    monkeypatch.setattr(runner, "expected_scored", spy)
    prep.features = SPLIT_FEATURE
    runner.print_header(opts, prep)
    printed = capsys.readouterr().out
    assert "other pool rows train (split: train), except 4 of the Blueprint's" in printed
    assert "6 official test + 4 M2-reserved (expected heldout_source=mixed" in printed
    assert "not on the official test split alone" in printed

    prep.features = SPLIT_AND_IDS  # M8 takes example_ids: the reserved rows cannot crowd in
    runner.print_header(opts, prep)
    printed = capsys.readouterr().out
    assert (
        f"a stratified sample of 16 with held-out seed {DEFAULT_HELDOUT_SEED}: 10 official "
        "test + 0 M2-reserved"
    ) in printed
    assert "expected heldout_source=official_test" in printed
    assert "not on the official test split alone" not in printed
    assert seeds == [DEFAULT_HELDOUT_SEED] * 2  # evaluation.heldout_seed, not seed 42
    plan = build_plan(prep.config, prep.pack, SPLIT_AND_IDS)
    assert plan.eval_rows == 10


# --- cost plan --------------------------------------------------------------------------


def plan_for(**overrides: Any) -> Any:
    return build_plan(parse_config(config_dict(**overrides)), fixture_pack(), NO_FEATURES)


def test_mock_run_is_free() -> None:
    plan = build_plan(load_config(TINY), fixture_pack(), NO_FEATURES)
    assert not plan.is_paid and plan.total_usd == 0.0
    refuse_without_prices(plan)  # no error
    assert plan.eval_rows == 10


@pytest.mark.parametrize(
    ("url", "loopback"),
    [
        ("http://localhost:8080/v1", True),
        ("http://127.0.0.1:8080/v1", True),
        ("http://[::1]:8080/v1", True),
        ("https://api.groq.com/openai/v1", False),
        ("http://192.168.1.20:8080/v1", False),
    ],
)
def test_is_loopback(url: str, loopback: bool) -> None:
    assert is_loopback(url) is loopback


def test_endpoint_teacher_off_machine_is_priced() -> None:
    plan = plan_for(synthesis=PAID_TEACHER, prices=PRICES)
    (step,) = plan.paid_steps
    assert step.step == "synthesise"
    assert step.tokens_in and step.tokens_out and step.calls
    assert step.usd is not None and step.usd_max is not None and 0 < step.usd <= step.usd_max
    assert plan.total_usd == step.usd
    assert "Quote (estimate)" in plan.render()


def test_teacher_upper_bound_counts_m3s_call_cap_and_retries() -> None:
    from nexus.experiments import cost
    from nexus.modules.m3_synthetic import service as m3

    # target 100 -> wanted 125 -> ceil(125 / 8) = 16 calls; cap 16 x 3 = 48; 4 attempts each.
    assert cost.m3_call_cap(100) == 48 and cost.m3_call_cap(5) == 3
    plan = plan_for(synthesis=PAID_TEACHER, prices=PRICES)
    (step,) = plan.paid_steps
    assert (step.calls, step.calls_max) == (16, 48 * (1 + cost.TEACHER_RETRIES))
    assert step.tokens_out_max == cost.M3_MAX_TOKENS_PER_CALL * 48 * 4
    assert step.tokens_in is not None and step.tokens_in_max == step.tokens_in // 16 * 192
    assert step.usd is not None and step.usd_max is not None and step.usd_max > 4 * step.usd
    assert "TEACHER_RETRIES" in cost.METHOD and "ceil(wanted / BATCH_PER_CALL)" in cost.METHOD
    # Once PR #3's M3 exports the retry count and the cap, the mirrors must match them.
    assert getattr(m3, "TEACHER_RETRIES", cost.TEACHER_RETRIES) == cost.TEACHER_RETRIES
    max_calls = getattr(m3, "max_calls", None)  # PR #3's M3 has it; this branch's does not
    if max_calls is not None:
        targets = (5, 60, 100, 500)
        assert all(max_calls(int(t * 1.25)) == cost.m3_call_cap(t) for t in targets)
    # A local teacher (a real model, not the mock's templates) makes no HTTP calls, so its
    # bound is the call cap with no retries.
    local = plan_for(backend="torch", synthesis={"teacher": "local", "target_size": 100})
    (synth,) = [s for s in local.steps if s.step == "synthesise"]
    assert (synth.calls, synth.calls_max) == (16, cost.m3_call_cap(100)) == (16, 48)
    assert not synth.paid and synth.tokens_out_max == cost.M3_MAX_TOKENS_PER_CALL * 48
    # The mock backend generates from templates: no model calls to bound at all.
    mock = plan_for(backend="mock", synthesis={"teacher": "local", "target_size": 100})
    assert [s.calls_max for s in mock.steps if s.step == "synthesise"] == [None]


def test_preflight_needs_the_teacher_key_off_this_machine(tmp_path: Path) -> None:
    teacher = ApiFeatures(explicit_split=False, endpoint_teacher=True, teacher_settings=True)
    opts = RunOptions(config_path=TINY, out=tmp_path / "out")
    tailnet = {**PAID_TEACHER, "base_url": "http://100.64.0.5:8080/v1"}
    remote = parse_config(config_dict(synthesis=tailnet, prices=PRICES))
    settings = build_settings(remote, tmp_path / "data")
    keyless = settings.model_copy(update={"teacher_api_key": None})
    with pytest.raises(BenchError) as err:
        runner.preflight(remote, keyless, teacher, opts)
    assert "NEXUS_TEACHER_API_KEY" in str(err.value) and "placeholder" in str(err.value)
    assert err.value.exit_code == EXIT_INVALID
    keyed = settings.model_copy(update={"teacher_api_key": "any-placeholder"})
    runner.preflight(remote, keyed, teacher, opts)  # a key, even a placeholder, is enough
    loopback = {**PAID_TEACHER, "base_url": "http://127.0.0.1:8080/v1"}
    runner.preflight(parse_config(config_dict(synthesis=loopback)), keyless, teacher, opts)
    # Without M3's endpoint teacher the run stops on the missing feature, not on the key.
    with pytest.raises(BenchError, match="M3's endpoint teacher"):
        runner.preflight(remote, keyless, NO_FEATURES, opts)


def test_endpoint_teacher_on_this_machine_is_free() -> None:
    local = {**PAID_TEACHER, "base_url": "http://127.0.0.1:8080/v1"}
    assert not plan_for(synthesis=local).is_paid


def test_cloud_candidate_is_paid_only_with_a_real_client() -> None:
    candidates = {"candidates": ["base", "adapter", "cloud"]}
    assert not plan_for(evaluation=candidates, cloud={"client": "mock"}).is_paid
    cloud = {"client": "openai_compatible", "base_url": "https://api.x.com/v1", "model": "m"}
    plan = plan_for(evaluation=candidates, cloud=cloud, prices=PRICES)
    assert [s.step for s in plan.paid_steps] == ["evaluate:cloud"]
    assert plan.paid_steps[0].tokens_out == 64 * plan.eval_rows


def test_cloud_stand_in_on_this_machine_is_free_and_needs_no_key(tmp_path: Path) -> None:
    plan = plan_for(**LOCAL_CLOUD)
    assert not plan.is_paid and plan.total_usd == 0.0
    refuse_without_prices(plan)  # free, so no prices are needed
    (cloud,) = [s for s in plan.steps if s.step == "evaluate:cloud"]
    assert "loopback" in cloud.why and cloud.usd is None
    assert any("spend.as_if_paid" in note for note in plan.notes)
    config = parse_config(config_dict(**LOCAL_CLOUD))
    keyless = build_settings(config, tmp_path / "data").model_copy(update={"cloud_api_key": None})
    opts = RunOptions(config_path=TINY, out=tmp_path / "out")
    runner.preflight(config, keyless, NO_FEATURES, opts)  # no NEXUS_CLOUD_API_KEY needed
    lan = {**LOCAL_CLOUD, "cloud": {**LOCAL_CLOUD["cloud"], "base_url": "http://10.0.0.5/v1"}}
    remote = parse_config(config_dict(**lan, prices=PRICES))
    with pytest.raises(BenchError, match="NEXUS_CLOUD_API_KEY"):
        runner.preflight(remote, keyless, NO_FEATURES, opts)


def test_spend_of_a_cloud_stand_in_is_zero_and_its_api_price_is_kept_apart() -> None:
    summary = {"cloud": {"n": 10.0, "cost_per_1k_usd": 1.5, "cost_basis": "cloud_token_prices"}}
    out = runner.Outcome(evaluation={"summary": summary})
    priced = runner.actual_spend(parse_config(config_dict(**LOCAL_CLOUD, prices=PRICES)), out)
    (item,) = [i for i in priced["items"] if i["step"] == "evaluate:cloud"]
    assert item["usd"] == 0.0 and priced["total_usd"] == 0.0 and priced["total_complete"]
    assert priced["as_if_paid"]["evaluate:cloud"]["usd"] == 0.015
    assert priced["as_if_paid"]["evaluate:cloud"]["prices"]["source"] == "test"
    unpriced = runner.actual_spend(parse_config(config_dict(**LOCAL_CLOUD)), out)
    assert unpriced["as_if_paid"]["evaluate:cloud"]["usd"] is None
    estimated = runner.estimated_fields(parse_config(config_dict(**LOCAL_CLOUD)), summary)
    assert any("priced as if paid" in line for line in estimated)


TEACHER_USAGE = {
    "calls": 10,
    "attempts": 11,
    "requested_blocks": 80,
    "parsed_blocks": 78,
    "tokens_in": 200_000,
    "tokens_out": 50_000,
}


def test_spend_prices_the_teacher_tokens_m3_reports() -> None:
    reported = runner.Outcome(dataset={"health_report": {"teacher_usage": TEACHER_USAGE}})
    paid_config = parse_config(config_dict(synthesis=PAID_TEACHER, prices=PRICES))
    paid = runner.actual_spend(paid_config, reported)
    (item,) = paid["items"]
    # 0.2 M input x 2.5 + 0.05 M output x 10 = USD 1.00, spent off this machine.
    assert item["usd"] == 1.0 and paid["total_usd"] == 1.0 and paid["total_complete"]
    assert item["tokens"] == {"tokens_in": 200_000, "tokens_out": 50_000}
    assert "synthesise" not in paid["as_if_paid"]

    loopback = {**PAID_TEACHER, "base_url": "http://127.0.0.1:8080/v1"}
    local_config = parse_config(config_dict(synthesis=loopback, prices=PRICES))
    local = runner.actual_spend(local_config, reported)
    assert local["items"][0]["usd"] == 0.0 and local["total_usd"] == 0.0
    assert local["as_if_paid"]["synthesise"]["usd"] == 1.0  # kept apart, never spend
    assert local["as_if_paid"]["synthesise"]["prices"]["source"] == "test"
    assert any(
        "as_if_paid.synthesise" in line for line in runner.estimated_fields(local_config, {})
    )

    # No token counts (no teacher_usage, or M3's 0 for unknown): unknown, never "free".
    zero = {**TEACHER_USAGE, "tokens_in": 0, "tokens_out": 0}
    for report in ({}, {"teacher_usage": zero}):
        unknown = runner.actual_spend(
            paid_config, runner.Outcome(dataset={"health_report": report})
        )
        assert unknown["items"][0]["usd"] is None and not unknown["total_complete"]
        assert "unknown" in unknown["items"][0]["basis"]


class TeacherKeySettings(Settings):
    """``Settings`` with M3's teacher key, whether or not this checkout's Settings has it."""

    teacher_api_key: str | None = None


def test_secrets_are_masked_in_the_settings_record(tmp_path: Path) -> None:
    from nexus.modules.m6_dispatcher.cloud import OpenAICompatibleClient

    secret = "sk-test-not-real-teacher"
    settings = TeacherKeySettings(
        env="test",
        data_dir=tmp_path,
        backend="mock",
        load_model_on_startup=False,
        teacher_api_key=secret,
        cloud_api_key="sk-test-not-real-cloud",
    )
    record = runner.settings_record(settings)
    assert record["teacher_api_key"] == runner.MASK and record["cloud_api_key"] == runner.MASK
    assert "sk-test-not-real" not in json.dumps(record)
    client = OpenAICompatibleClient(base_url="http://x/v1", api_key=secret, model="m", prices={})
    assert secret not in repr(client)  # a logged client never shows the key


def test_paid_without_prices_is_refused() -> None:
    plan = plan_for(synthesis=PAID_TEACHER)
    assert plan.missing_prices and plan.total_usd is None
    with pytest.raises(BenchError) as err:
        refuse_without_prices(plan)
    assert "add prices to get a quote" in str(err.value).lower()
    assert err.value.exit_code == EXIT_INVALID


def forbid_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(*_: Any, **__: Any) -> Any:
        raise AssertionError("the pipeline must not start")

    monkeypatch.setattr(runner, "run_pipeline", boom)


def test_dry_run_never_starts_jobs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    forbid_pipeline(monkeypatch)
    out, data = tmp_path / "results", tmp_path / "data"
    code = cli.main(["run", str(TINY), "--dry-run", "--out", str(out), "--data-dir", str(data)])
    assert code == 0
    assert not out.exists() and not data.exists()
    printed = capsys.readouterr().out
    assert "Cost plan" in printed and "dry run: nothing was started" in printed


def test_paid_run_without_yes_exits_non_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    forbid_pipeline(monkeypatch)
    path = write_config(tmp_path, config_dict(synthesis=PAID_TEACHER, prices=PRICES))
    out, data = tmp_path / "results", tmp_path / "data"
    code = cli.main(["run", str(path), "--out", str(out), "--data-dir", str(data)])
    assert code == EXIT_NEEDS_YES
    err = capsys.readouterr().err
    assert "YES=1" in err and "--yes" in err
    assert not out.exists() and not data.exists()

    no_prices = write_config(tmp_path, config_dict(synthesis=PAID_TEACHER))
    assert cli.main(["run", str(no_prices), "--dry-run"]) == EXIT_INVALID


def test_rerun_command_for_a_config_in_the_repo() -> None:
    commands = runner.rerun_commands(RunOptions(config_path=TINY))
    assert commands[0] == "make bench CONFIG=experiments/tiny-mock.yaml YES=1"


# --- failure handling -------------------------------------------------------------------


class FakeJobs:
    """Answers ``GET /api/v1/jobs/{id}`` with one fixed status; records cancels."""

    def __init__(self, status: str) -> None:
        self.status = status
        self.cancelled: list[str] = []

    async def request(self, method: str, url: str, json: Any = None) -> httpx.Response:
        error = "boom" if self.status == "failed" else None
        body = {"id": "j1", "status": self.status, "progress": 0.5, "message": "m", "error": error}
        return httpx.Response(200, json=body)

    async def post(self, url: str) -> httpx.Response:
        self.cancelled.append(url)
        return httpx.Response(200, json={})


def test_job_timeout_cancels_the_job_and_names_the_setting(tmp_path: Path) -> None:
    fake = FakeJobs("running")
    bench = make_bench(tmp_path, fake)
    with pytest.raises(BenchError) as err:
        asyncio.run(bench.wait_job("j1", 0.0, "training", "training_s"))
    assert "timeouts.training_s" in str(err.value) and "cancelled" in str(err.value)
    assert err.value.exit_code == EXIT_RUN_FAILED
    assert fake.cancelled == ["/api/v1/jobs/j1/cancel"]


def test_failed_job_stops_the_run(tmp_path: Path) -> None:
    bench = make_bench(tmp_path, FakeJobs("failed"))
    with pytest.raises(BenchError) as err:
        asyncio.run(bench.wait_job("j1", 60.0, "synthesis", "synthesis_s"))
    assert "synthesis job j1 failed: boom" in str(err.value)
    assert err.value.exit_code == EXIT_RUN_FAILED


def test_preflight_refuses_used_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    forbid_pipeline(monkeypatch)
    used = tmp_path / "used"
    used.mkdir()
    (used / "old.json").write_text("{}", encoding="utf-8")
    a_file = tmp_path / "a-file"
    a_file.write_text("", encoding="utf-8")
    for flag, folder in (("--out", used), ("--data-dir", used), ("--out", a_file)):
        other = "--data-dir" if flag == "--out" else "--out"
        argv = ["run", str(TINY), flag, str(folder), other, str(tmp_path / "fresh")]
        assert cli.main(argv) == EXIT_INVALID
        assert "is not an empty folder" in capsys.readouterr().err
    assert not (tmp_path / "fresh").exists()


PAID_CLOUD = {
    "evaluation": {"candidates": ["base", "adapter", "cloud"]},
    "cloud": {
        "client": "openai_compatible",
        "base_url": "https://api.example.com/v1",
        "model": "m",
    },
    "prices": PRICES,
}


def test_paid_run_with_yes_reaches_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    forbid_pipeline(monkeypatch)
    monkeypatch.setenv("NEXUS_CLOUD_API_KEY", "")
    path = write_config(tmp_path, config_dict(**PAID_CLOUD))
    out, data = tmp_path / "results" / "run", tmp_path / "data"
    code = cli.main(["run", str(path), "--yes", "--out", str(out), "--data-dir", str(data)])
    assert code == EXIT_INVALID  # past the --yes gate, stopped by the missing key
    assert "NEXUS_CLOUD_API_KEY" in capsys.readouterr().err
    assert not out.exists() and not data.exists()


def test_failed_pipeline_releases_the_results_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    reached: list[bool] = []

    async def fail(*_: Any, **__: Any) -> Any:
        reached.append(True)
        raise BenchError("stub step failed", EXIT_RUN_FAILED)

    monkeypatch.setattr(runner, "run_pipeline", fail)
    monkeypatch.setenv("NEXUS_CLOUD_API_KEY", "test-key-not-real")
    path = write_config(tmp_path, config_dict(**PAID_CLOUD))
    out, data = tmp_path / "results" / "run", tmp_path / "data"
    code = cli.main(["run", str(path), "--yes", "--out", str(out), "--data-dir", str(data)])
    assert reached == [True] and code == EXIT_RUN_FAILED
    err = capsys.readouterr().err
    assert "stub step failed" in err and "data folder is kept" in err
    assert not (tmp_path / "results").exists()  # the folders the claim made are gone again


def test_claim_results_dir(tmp_path: Path) -> None:
    prep, _ = runner.prepare(RunOptions(config_path=TINY, data_dir=tmp_path / "data"))
    empty = tmp_path / "empty"
    empty.mkdir()
    claim = runner.claim_results_dir(RunOptions(config_path=TINY, out=empty), prep)
    assert claim.path == empty and claim.created == []
    claim.release()
    assert empty.is_dir()  # it was there before the run: kept

    fresh = tmp_path / "a" / "b"
    claim = runner.claim_results_dir(RunOptions(config_path=TINY, out=fresh), prep)
    assert fresh.is_dir() and claim.created == [tmp_path / "a", fresh]
    claim.release()
    assert not (tmp_path / "a").exists()

    first = runner.claim_results_dir(RunOptions(config_path=TINY, repo_root=tmp_path), prep)
    second = runner.claim_results_dir(RunOptions(config_path=TINY, repo_root=tmp_path), prep)
    assert first.path.is_dir() and second.path.name == f"{first.path.name}-2"

    (empty / "x").write_text("", encoding="utf-8")
    with pytest.raises(BenchError, match="is not an empty folder"):
        runner.claim_results_dir(RunOptions(config_path=TINY, out=empty), prep)


def test_results_record_what_was_read_at_the_start(tmp_path: Path) -> None:
    pack = copy_fixture(tmp_path)
    first_test = (FIXTURE / "test.jsonl").read_text(encoding="utf-8").splitlines()[0]
    with (pack / "pool.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(first_test + "\n")  # a test row in the pool: dropped, with a pack warning
    path = write_config(tmp_path, config_dict(pack=str(pack)))
    config_bytes, pool_bytes = path.read_bytes(), (pack / "pool.jsonl").read_bytes()
    opts = RunOptions(config_path=path, data_dir=tmp_path / "data")
    prep, _ = runner.prepare(opts)
    bench = BenchRun(
        cast(AsyncClient, None), prep.config, prep.pack, prep.features, prep.settings, 0.0
    )

    # Edited while the run is going: the results must still describe what ran.
    path.write_text(path.read_text(encoding="utf-8").replace("iters: 5", "iters: 999"), "utf-8")
    with (pack / "pool.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"input": "added mid-run", "output": "bug"}) + "\n")

    out = tmp_path / "out"
    out.mkdir()  # an existing empty --out folder is fine
    runner.write_results(out, opts, prep, bench.out, {"available": False})
    assert (out / "config.yaml").read_bytes() == config_bytes
    resolved = json.loads((out / "resolved_config.json").read_text(encoding="utf-8"))
    assert resolved["pack"]["sha256"]["pool.jsonl"] == hashlib.sha256(pool_bytes).hexdigest()
    assert resolved["pack"]["pool_rows"] == 48 and resolved["config"]["training"]["iters"] == 5
    assert resolved["pack"]["pool_rows_in_file"] == 49
    assert resolved["pack"]["pool_dropped_test_overlap"] == 1
    assert any("repeat a test.jsonl input" in w for w in resolved["pack"]["warnings"])
    assert any("pool_dropped_test_overlap" in n for n in resolved["pack"]["notes"])
    metrics = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    assert any("repeat a test.jsonl input" in w for w in metrics["warnings"])


def test_results_label_energy_from_m8s_cost_basis(tmp_path: Path) -> None:
    # Once M8 reads a real meter, the results must not call that energy an estimate, and the
    # power samples must be copied out of the bench data folder (which is deleted afterwards).
    prep, _ = runner.prepare(RunOptions(config_path=TINY, data_dir=tmp_path / "data"))
    bench = BenchRun(
        cast(AsyncClient, None), prep.config, prep.pack, prep.features, prep.settings, 0.0
    )
    samples = tmp_path / "m8" / "base.energy.json"
    samples.parent.mkdir()
    reading = {
        "source": "powermetrics",
        "estimated": False,
        "note": f"read under {tmp_path}",
        "samples": [{"t_s": 0.5, "watts": 20.0}],
    }
    samples.write_text(json.dumps(reading), encoding="utf-8")
    bench.out.evaluation = {
        "summary": {
            "base": {
                "n": 10.0,
                "cost_per_1k_usd": 0.5,
                "cost_basis": "measured_energy_gross:soc",
                "energy_source": "powermetrics",
                "energy_coverage": "soc",
                "energy_samples_path": str(samples),
            },
            "adapter": {
                "n": 10.0,
                "cost_per_1k_usd": 0.1,
                "cost_basis": "estimated_watts_x_seconds",
                "energy_samples_path": str(tmp_path / "m8" / "gone.energy.json"),
            },
            "cloud": {"n": 10.0, "cost_per_1k_usd": 0.3, "cost_basis": "cloud_token_prices"},
        }
    }
    out = tmp_path / "out"
    opts = RunOptions(config_path=TINY, data_dir=tmp_path / "data", repo_root=tmp_path)
    runner.write_results(out, opts, prep, bench.out, {"available": False})

    metrics = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    electricity = metrics["spend"]["local_electricity"]
    assert electricity["base"]["estimated"] is False and electricity["base"]["usd"] == 0.005
    assert electricity["base"]["cost_basis"] == "measured_energy_gross:soc"
    assert electricity["adapter"]["estimated"] is True and "cloud" not in electricity
    estimated = " ".join(metrics["estimated"])
    assert "summary.adapter" in estimated and "summary.base" not in estimated
    assert "local_electricity.adapter" in estimated and "local_electricity.base" not in estimated
    assert metrics["evaluation"]["energy_files"] == {"base": "energy/base.json"}
    copied = json.loads((out / "energy" / "base.json").read_text(encoding="utf-8"))
    assert copied["samples"] == reading["samples"] and str(tmp_path) not in copied["note"]
    assert any("energy samples for adapter" in w for w in metrics["warnings"])


class FakeSettings:
    """Stands in for ``PATCH`` and ``GET /api/v1/settings``: records patches, returns the store."""

    def __init__(self) -> None:
        self.store: dict[str, Any] = {
            "cloud_api_key": None,
            "electricity_usd_per_kwh": 0.25,
            "local_power_watts": 30.0,
            "token_prices_usd_per_1k": {"input": 0.0025, "output": 0.01},
        }
        self.patches: list[dict[str, Any]] = []

    async def request(self, method: str, url: str, json: Any = None) -> httpx.Response:
        assert url == "/api/v1/settings"
        if method == "PATCH":
            self.patches.append(json)
            self.store.update(json)
        shown = {k: ("********" if k.endswith("_key") and v else v) for k, v in self.store.items()}
        return httpx.Response(200, json=shown)


def test_settings_step_sets_the_tariff_and_records_what_m8_reads(tmp_path: Path) -> None:
    fake = FakeSettings()
    energy = {"electricity_usd_per_kwh": 0.21, "local_power_watts": 45.0, "tariff_source": "bill"}
    bench = make_bench(tmp_path, fake, energy=energy)
    asyncio.run(bench.configure_settings())
    assert fake.patches == [{"electricity_usd_per_kwh": 0.21, "local_power_watts": 45.0}]
    assert bench.out.settings_store["electricity_usd_per_kwh"] == 0.21
    assert bench.out.warnings == []
    tariff = runner.tariff_record(bench.config, bench.out.settings_store)
    assert tariff == {
        "electricity_usd_per_kwh": 0.21,
        "local_power_watts": 45.0,
        "tariff_source": "bill",
    }

    plain = FakeSettings()
    default = make_bench(tmp_path, plain)  # no energy section, no cloud: nothing to patch
    asyncio.run(default.configure_settings())
    assert plain.patches == [] and default.out.settings_store["local_power_watts"] == 30.0
    assert any("not a stated tariff" in w for w in default.out.warnings)
    tariff = runner.tariff_record(default.config, default.out.settings_store)
    assert tariff["tariff_source"] == runner.DEFAULT_TARIFF

    keyed = FakeSettings()
    local = make_bench(tmp_path, keyed, **LOCAL_CLOUD)
    local.settings = local.settings.model_copy(update={"cloud_api_key": None})
    asyncio.run(local.configure_settings())
    (patch,) = keyed.patches
    assert patch["cloud_base_url"] == "http://127.0.0.1:8080/v1" and "cloud_api_key" not in patch


def test_results_name_the_tariff_and_the_settings_m8_read(tmp_path: Path) -> None:
    prep, _ = runner.prepare(RunOptions(config_path=TINY, data_dir=tmp_path / "data"))
    bench = BenchRun(
        cast(AsyncClient, None), prep.config, prep.pack, prep.features, prep.settings, 0.0
    )
    bench.out.settings_store = {
        "electricity_usd_per_kwh": 0.25,
        "local_power_watts": 30.0,
        "cloud_api_key": "********",
    }
    bench.out.evaluation = {
        "summary": {
            "base": {"n": 10.0, "cost_per_1k_usd": 0.1, "cost_basis": "estimated_watts_x_seconds"}
        }
    }
    out = tmp_path / "out"
    runner.write_results(out, RunOptions(config_path=TINY), prep, bench.out, {"available": False})
    resolved = json.loads((out / "resolved_config.json").read_text(encoding="utf-8"))
    assert resolved["settings_store"]["electricity_usd_per_kwh"] == 0.25
    assert resolved["settings_store"]["cloud_api_key"] == "********"
    assert resolved["adapter_zip"] is None and resolved["pack"]["pool_rows_in_file"] == 48
    spend = json.loads((out / "metrics.json").read_text(encoding="utf-8"))["spend"]
    assert spend["electricity_tariff"]["tariff_source"] == runner.DEFAULT_TARIFF
    basis = spend["local_electricity"]["base"]["basis"]
    assert "local_power_watts 30.0" in basis and "electricity_usd_per_kwh 0.25" in basis


def write_adapter_zip(path: Path, **meta: Any) -> Path:
    """A minimal M5 export: the metadata file and one weights file."""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(META_FILE, json.dumps({"format": "nexus-adapter/1", **meta}))
        zf.writestr("adapters.safetensors", b"not real weights")
    return path


def test_adapter_zip_is_checked_before_anything_runs(tmp_path: Path) -> None:
    def read(**training: Any) -> Any:
        config = parse_config(config_dict(training=training))
        return runner.read_adapter_zip(config, tmp_path)

    with pytest.raises(BenchError, match="adapter_zip not found"):
        read(adapter_zip="missing.zip")
    (tmp_path / "plain.zip").write_bytes(b"not a zip")
    with pytest.raises(BenchError, match="not an M5 adapter export"):
        read(adapter_zip="plain.zip")
    write_adapter_zip(tmp_path / "torch.zip", backend="torch", base_model="qwen2.5-0.5b-4bit")
    with pytest.raises(BenchError, match="trained for backend 'torch'"):
        read(adapter_zip="torch.zip")
    good = write_adapter_zip(tmp_path / "ok.zip", backend="mock", base_model="mock-tiny", name="a")
    zipped = read(adapter_zip=str(good))
    assert zipped is not None and zipped.sha256 == hashlib.sha256(good.read_bytes()).hexdigest()
    assert zipped.record(tmp_path)["path"] == "ok.zip"
    plan = plan_for(training={"adapter_zip": "ok.zip"}, synthesis=PAID_TEACHER, prices=PRICES)
    assert [s.step for s in plan.steps][:2] == ["import", "adapter"] and not plan.is_paid


# --- results helpers --------------------------------------------------------------------


def test_results_dir_gets_a_suffix_when_taken(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    now = datetime(2027, 1, 8, tzinfo=UTC)
    first = next_results_dir(tmp_path, "x", now)
    assert first.name == "2027-01-08-x"
    first.mkdir()
    second = next_results_dir(tmp_path, "x", now)
    assert second.name == "2027-01-08-x-2"
    second.mkdir()
    assert next_results_dir(tmp_path, "x", now).name == "2027-01-08-x-3"


def test_scrub_paths_hides_the_repo_and_home() -> None:
    data = {"a": [f"{REPO_ROOT}/data/x", f"{Path.home()}/elsewhere"], "n": 3}
    assert scrub_paths(data, REPO_ROOT) == {"a": ["<repo>/data/x", "~/elsewhere"], "n": 3}


# --- end to end -------------------------------------------------------------------------


@pytest.mark.slow
def test_tiny_fixture_end_to_end_on_mock(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out, data = tmp_path / "results", tmp_path / "data"
    out.mkdir()  # an existing empty --out folder (this used to crash after the whole run)
    results = run_experiment(
        RunOptions(config_path=TINY, out=out, data_dir=data, poll_seconds=0.05)
    )
    assert results == out

    expected = [
        "config.yaml",
        "resolved_config.json",
        "metrics.json",
        "environment.json",
        "git.json",
        "cost_estimate.json",
    ]
    for name in expected:
        assert (out / name).is_file(), name
    assert (out / "config.yaml").read_bytes() == TINY.read_bytes()
    assert isinstance(yaml.safe_load((out / "config.yaml").read_text(encoding="utf-8")), dict)
    parsed = {
        name: json.loads((out / name).read_text(encoding="utf-8"))
        for name in expected
        if name.endswith(".json")
    }
    config = ExperimentConfig.model_validate(parsed["resolved_config.json"]["config"])
    for candidate in config.evaluation.candidates:
        lines = (out / "per_example" / f"{candidate}.jsonl").read_text(encoding="utf-8")
        rows = [json.loads(line) for line in lines.splitlines()]
        assert rows and {"input", "expected", "prediction"} <= set(rows[0])

    metrics = parsed["metrics.json"]
    assert metrics["task"]["id"] and metrics["dataset"]["health_report"]
    assert metrics["training"]["metrics"] and "delta" in metrics["evaluation"]
    assert set(metrics["evaluation"]["summary"]) == set(config.evaluation.candidates)
    assert set(metrics["timings_s"]) >= {"start", "synthesise", "train", "evaluate"}
    assert metrics["spend"]["total_usd"] == 0.0 and metrics["spend"]["total_complete"]
    local = [c for c in config.evaluation.candidates if c != "cloud"]
    assert set(metrics["evaluation"]["energy_files"]) == set(local)
    for candidate in local:  # the mock backend always uses the labelled estimate
        assert (out / "energy" / f"{candidate}.json").is_file()
        assert metrics["spend"]["local_electricity"][candidate]["estimated"] is True
    assert parsed["environment.json"]["backend"] == "mock"
    assert "commit" in parsed["git.json"] or parsed["git.json"] == {"available": False}
    assert parsed["cost_estimate.json"]["estimated"] is True
    store = parsed["resolved_config.json"]["settings_store"]
    assert store["electricity_usd_per_kwh"] == 0.25 and store["local_power_watts"] == 30.0
    assert metrics["spend"]["electricity_tariff"]["tariff_source"] == runner.DEFAULT_TARIFF
    assert any("not a stated tariff" in w for w in metrics["warnings"])
    for name in expected:
        assert str(Path.home()) not in (out / name).read_text(encoding="utf-8"), name

    # heldout_source is measured from the rows M8 scored, and agrees with its files.
    heldout = metrics["heldout"]
    lines = (out / "per_example" / "base.jsonl").read_text(encoding="utf-8").splitlines()
    assert heldout["evaluated"]["total"] == len(lines) > 0
    assert heldout["selection"] and heldout["max_examples"] == config.evaluation.max_examples

    # The held-out rule, checked in the run's own database: whether test.jsonl could be
    # imported decides where the test rows may be, and they are never in train or valid.
    test_inputs = [json.loads(line)["input"] for line in (FIXTURE / "test.jsonl").open()]
    with sqlite3.connect(data / "nexus.db") as db:
        rows = db.execute("SELECT input, split FROM task_examples").fetchall()
    splits = {inp: split for inp, split in rows if inp in test_inputs}
    if not heldout["test_imported"]:
        assert splits == {} and metrics["heldout_source"] == "m2_reserved"
        assert heldout["evaluated"]["official_test"] == 0
        assert runner.SPLIT_FEATURE in capsys.readouterr().out
    else:
        assert metrics["heldout_source"] in ("official_test", "mixed")
        assert set(splits.values()) == {"held_out"}


@pytest.mark.slow
def test_job_timeout_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("NEXUS_MOCK_STEP_SECONDS", "0.2")  # 50 steps: about 10 s of training
    overrides = {"training": {"iters": 50}, "timeouts": {"training_s": 0.2}}
    path = write_config(tmp_path, config_dict(**overrides))
    out, data = tmp_path / "results" / "run", tmp_path / "data"
    code = cli.main(["run", str(path), "--out", str(out), "--data-dir", str(data)])
    assert code == EXIT_RUN_FAILED
    err = capsys.readouterr().err
    assert "timeouts.training_s" in err and "data folder is kept" in err
    assert (data / "nexus.db").is_file() and not (tmp_path / "results").exists()


def export_mock_adapter(tmp_path: Path) -> Path:
    """Train an adapter on a separate mock app and export it, as a Kaggle run would."""
    settings = Settings(
        env="test",
        data_dir=tmp_path / "elsewhere",
        db_url=f"sqlite:///{tmp_path / 'elsewhere.db'}",
        backend="mock",
        load_model_on_startup=False,
        demo_api_key=None,
    )
    app = create_app(settings)

    async def train_and_export() -> bytes:
        transport = httpx.ASGITransport(app=app)
        async with (
            app.router.lifespan_context(app),
            AsyncClient(transport=transport, base_url="http://testserver") as client,
        ):
            task_id = (await create_support_task(client))["task"]["id"]
            jobs = app.state.job_runner
            body = {"task_id": task_id, "target_size": 40}
            generated = await client.post("/api/v1/datasets/generate", json=body)
            job = await jobs.wait(generated.json()["id"])
            body = {"task_id": task_id, "dataset_id": job.result["dataset_id"], "iters": 5}
            run = (await client.post("/api/v1/training/runs", json=body)).json()
            await jobs.wait(run["job_id"], max_wait=120)
            run = (await client.get(f"/api/v1/training/runs/{run['id']}")).json()
            return (await client.get(f"/api/v1/adapters/{run['adapter_id']}/export")).content

    path = tmp_path / "kaggle-adapter.zip"
    path.write_bytes(asyncio.run(train_and_export()))
    return path


@pytest.mark.slow
def test_imported_adapter_zip_replaces_synthesis_and_training(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    zipped = export_mock_adapter(tmp_path)
    config = config_dict(training={"adapter_zip": str(zipped)})
    path = write_config(tmp_path, config)
    out, data = tmp_path / "results", tmp_path / "data"
    assert run_experiment(RunOptions(config_path=path, out=out, data_dir=data, poll_seconds=0.05))
    metrics = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    assert "adapter" in metrics["timings_s"]
    assert not {"synthesise", "train"} & set(metrics["timings_s"])
    assert metrics["training"]["base_model"] and metrics["evaluation"]["summary"]["adapter"]["n"]
    assert any("trained outside this run" in w for w in metrics["warnings"])
    assert metrics["spend"]["items"][0]["step"] == "adapter"
    resolved = json.loads((out / "resolved_config.json").read_text(encoding="utf-8"))
    assert resolved["adapter_zip"]["sha256"] == hashlib.sha256(zipped.read_bytes()).hexdigest()
    assert "synthesis and training skipped" in capsys.readouterr().out
