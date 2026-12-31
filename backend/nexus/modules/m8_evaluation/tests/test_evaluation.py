"""M8: metrics, cost model, a full mock evaluation (with a deliberate loss), the dashboard."""

import asyncio
import itertools
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from tests.test_golden_path import create_support_task

from nexus.core.jobs import JobRunner
from nexus.db.models.serving import Evaluation
from nexus.db.models.tasks import Task
from nexus.modules.m8_evaluation import energy, service
from nexus.modules.m8_evaluation.cost import CostModel
from nexus.modules.m8_evaluation.energy import (
    ENV_VAR,
    EnergyReading,
    EnergySample,
    EstimateMeter,
    GuardedMeter,
)
from nexus.modules.m8_evaluation.metrics import (
    METRICS_VERSION,
    accuracy,
    field_f1,
    macro_f1,
    rouge_l,
    score_example,
)


def test_metrics() -> None:
    assert accuracy(["Billing.", "bug"], ["billing", "account"]) == 0.5
    assert macro_f1(["a", "a", "b"], ["a", "b", "b"]) == 0.6666666666666666
    assert rouge_l("the cat sat on the mat", "the cat sat on a mat") > 0.8
    assert field_f1('{"total": "5", "date": "x"}', '{"total": 5, "date": "y"}') == 0.5
    assert score_example("extract", '{"a": 1}', '{"a": 1}') == {"correct": True, "field_f1": 1.0}
    assert score_example("generate", "hello world", "hello there")["rouge_l"] == 0.5


def test_cost_model() -> None:
    cost = CostModel.from_settings(
        {
            "token_prices_usd_per_1k": {"input": 2.5, "output": 10.0},
            "local_power_watts": 36,
            "electricity_usd_per_kwh": 0.1,
        }
    )
    assert cost.cloud_usd(1000, 100) == 3.5
    assert cost.local_usd(100) == 0.0001  # 36 W for 100 s = 1 Wh = 0.001 kWh
    assert cost.energy_usd(1.0) == 0.0001  # a measured 1 Wh costs the same as the estimate
    assert CostModel.per_1k(0.5, 250) == 2.0


def _read_json(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _auto_energy_meter(monkeypatch: pytest.MonkeyPatch) -> None:
    """A developer's NEXUS_ENERGY_METER must not make these tests probe sudo or real meters."""
    monkeypatch.delenv(ENV_VAR, raising=False)


async def _trained(client: AsyncClient, app: FastAPI) -> tuple[str, str]:
    created = await create_support_task(client)
    task_id = created["task"]["id"]
    runner: JobRunner = app.state.job_runner
    job = await runner.wait(
        (
            await client.post(
                "/api/v1/datasets/generate", json={"task_id": task_id, "target_size": 40}
            )
        ).json()["id"]
    )
    assert job.status == "succeeded" and job.result is not None
    run = (
        await client.post(
            "/api/v1/training/runs",
            json={"task_id": task_id, "dataset_id": job.result["dataset_id"], "iters": 5},
        )
    ).json()
    assert (await runner.wait(run["job_id"], max_wait=120)).status == "succeeded"
    run = (await client.get(f"/api/v1/training/runs/{run['id']}")).json()
    return task_id, run["adapter_id"]


async def _evaluate(client: AsyncClient, app: FastAPI, task_id: str, candidates: list[str]) -> Any:
    started = await client.post(
        "/api/v1/evaluations", json={"task_id": task_id, "candidates": candidates}
    )
    assert started.status_code == 202, started.text
    runner: JobRunner = app.state.job_runner
    return await runner.wait(started.json()["id"], max_wait=60)


async def test_evaluation_scores_base_and_adapter_on_held_out(
    client: AsyncClient, app: FastAPI
) -> None:
    task_id, adapter_id = await _trained(client, app)
    job = await _evaluate(client, app, task_id, ["base", "adapter", "cloud"])
    assert job.status == "succeeded", job.error
    assert job.result is not None and job.result["metric"] == "accuracy"
    summary = job.result["summary"]
    assert summary["base"]["n"] == 2 and summary["adapter"]["n"] == 2 and summary["cloud"]["n"] == 2
    # Label mapping (roadmap Week 2) maps answers to the nearest label, but a label the answer
    # only repeats from the input does not count. The mock generalist echoes the input, and
    # one held-out input ("I cannot log in to my account anymore") contains the label
    # "account": that echo is a copy of the input, not a classification, so the base scores
    # 0 of 2 (an earlier version of the mapping credited it 1 of 2).
    assert summary["base"]["accuracy"] == 0.0
    assert summary["base"]["accuracy_exact"] == 0.0
    assert summary["base"]["invalid_rate"] == 1.0
    assert summary["base"]["map_methods"] == {"exact": 0, "contained": 0, "fuzzy": 0, "invalid": 2}
    assert summary["base"]["label_mentions_ignored"] == 1
    assert summary["adapter"]["label_source"] == "output_schema"
    assert summary["adapter"]["n_labels"] == 8
    assert summary["adapter"]["labels_added_from_references"] == []
    assert summary["cloud"]["cost_per_1k_usd"] > 0 and summary["adapter"]["cost_per_1k_usd"] >= 0
    assert "macro_f1" in summary["adapter"]
    assert job.result["delta"] == summary["adapter"]["accuracy"] - summary["base"]["accuracy"]

    for name in ("base", "adapter"):
        local = summary[name]
        assert local["metrics_version"] == METRICS_VERSION
        assert local["latency_p95_ms"] >= local["latency_p50_ms"] >= 0
        assert local["peak_memory_mb"] > 0 and local["peak_memory_source"].startswith("psutil")
        # On mock, auto never probes real meters: the energy is the labelled estimate.
        assert local["energy_estimated"] is True and local["energy_source"] == "estimate"
        assert local["energy_coverage"] == "estimate"
        assert local["energy_wh"] >= 0 and local["energy_wh_net"] is None
        assert local["cost_basis"] == "estimated_watts_x_seconds"
        assert "mock backend" in local["energy_note"]
        assert local["swaps_during_run"] == 0  # nothing else used the runtime meanwhile
        energy_file = _read_json(local["energy_samples_path"])
        assert energy_file["source"] == "estimate" and energy_file["estimated"] is True
        assert energy_file["candidate"] == name and energy_file["samples"] == []
    cloud = summary["cloud"]
    # The cloud's energy is not spent on this machine: no local energy or memory figures.
    for key in ("energy_wh", "energy_wh_net", "avg_watts", "energy_source", "energy_estimated"):
        assert cloud[key] is None
    assert cloud["energy_samples_path"] is None and cloud["peak_memory_mb"] is None
    assert cloud["cost_basis"] == "cloud_token_prices" and cloud["swaps_during_run"] is None

    rows = (await client.get("/api/v1/evaluations", params={"task_id": task_id})).json()
    assert sorted(r["candidate"] for r in rows) == ["adapter", "base", "cloud"]
    adapter_eval = next(r for r in rows if r["candidate"] == "adapter")
    examples = (await client.get(f"/api/v1/evaluations/{adapter_eval['id']}/examples")).json()
    assert len(examples) == 2 and {"input", "expected", "prediction", "correct"} <= set(examples[0])
    assert all(e["map_method"] in {"exact", "contained", "fuzzy", "invalid"} for e in examples)
    base_eval = next(r for r in rows if r["candidate"] == "base")
    base_examples = (await client.get(f"/api/v1/evaluations/{base_eval['id']}/examples")).json()
    echoed = next(e for e in base_examples if e["expected"] == "account")
    assert echoed["prediction"].startswith("Mock generalist reply")  # raw answer kept
    assert echoed["map_method"] == "invalid" and echoed["mapped_label"] is None
    assert echoed["correct"] is False
    assert echoed["scores"]["map_ignored"] == ["account (copy of the input)"]
    missed = next(e for e in base_examples if e["expected"] != "account")
    assert missed["invalid"] is True and missed["correct"] is False

    adapter = (await client.get(f"/api/v1/adapters/{adapter_id}")).json()
    assert adapter["eval_summary"]["metric"] == "accuracy" and adapter["eval_summary"]["n"] == 2
    assert adapter["eval_summary"]["delta"] == job.result["delta"]
    assert adapter["eval_summary"]["energy_estimated"] is True
    assert adapter["eval_summary"]["latency_p95_ms"] == summary["adapter"]["latency_p95_ms"]


async def test_dashboard_summary_reports_honestly(client: AsyncClient, app: FastAPI) -> None:
    task_id, _adapter_id = await _trained(client, app)
    runner: JobRunner = app.state.job_runner
    job = await runner.wait(
        (await client.post("/api/v1/evaluations", json={"task_id": task_id})).json()["id"],
        max_wait=60,
    )
    assert job.status == "succeeded"
    for text in ["My invoice was charged twice, refund please", "Write a haiku about rain"]:
        assert (
            await client.post(
                "/v1/chat/completions",
                json={"model": "auto", "messages": [{"role": "user", "content": text}]},
            )
        ).status_code == 200
    body = (await client.get("/api/v1/dashboard/summary")).json()
    assert (
        body["requests_total"] == 2 and body["requests_local"] == 2 and body["local_share"] == 1.0
    )
    assert body["active_adapters"] == 1 and body["seeded_requests"] == 0
    assert body["cloud_spend_avoided_usd"] >= 0 and body["cost_per_1k_cloud_usd"] > 0
    assert (
        len(body["route_share_over_time"]) == 14
        and sum(d["specialist"] + d["generalist"] for d in body["route_share_over_time"]) == 2
    )
    point = body["quality_by_task"][0]
    # 0.0: the base only echoes the input (see test_evaluation_scores_base_and_adapter_on_held_out),
    # so the adapter cannot "lose" to it and no false honest loss is listed.
    assert point["metric"] == "accuracy" and point["base"] == 0.0 and point["adapter"] is not None
    assert point["delta"] is not None and point["delta"] >= 0
    assert body["latest_eval"]["task_id"] == task_id
    assert body["honest_losses"] == []
    assert body["dispatch_precision"]["n_tasks"] == 1 and "leakage_rate" in body["privacy"]


async def test_dashboard_never_compares_rows_of_different_metrics_versions(
    client: AsyncClient, app: FastAPI
) -> None:
    task_id, _adapter_id = await _trained(client, app)
    # A row from before label mapping (no metrics_version = version 1, exact-match accuracy).
    with app.state.session_factory() as session:
        session.add(
            Evaluation(task_id=task_id, candidate="base", metrics={"n": 2.0, "accuracy": 1.0})
        )
        session.commit()
    job = await _evaluate(client, app, task_id, ["adapter"])
    assert job.status == "succeeded", job.error
    body = (await client.get("/api/v1/dashboard/summary")).json()
    point = next(p for p in body["quality_by_task"] if p["task_id"] == task_id)
    # The old base row is not paired with the new adapter row: no delta, no false loss.
    assert point["adapter"] is not None and point["base"] is None and point["delta"] is None
    assert body["honest_losses"] == []


async def test_reference_labels_missing_from_the_schema_are_added_and_recorded(
    client: AsyncClient, app: FastAPI
) -> None:
    task_id, _adapter_id = await _trained(client, app)
    with app.state.session_factory() as session:
        task = session.get(Task, task_id)
        assert task is not None
        labels = [label for label in task.output_schema["labels"] if label != "account"]
        task.output_schema = {**task.output_schema, "labels": labels}  # as a recompile can do
        session.commit()
    job = await _evaluate(client, app, task_id, ["adapter"])
    assert job.status == "succeeded", job.error
    metrics = job.result["summary"]["adapter"]
    assert metrics["labels_added_from_references"] == ["account"]
    assert metrics["n_labels"] == 8 and metrics["label_source"] == "output_schema"
    rows = (await client.get("/api/v1/evaluations", params={"task_id": task_id})).json()
    examples = (await client.get(f"/api/v1/evaluations/{rows[0]['id']}/examples")).json()
    for example in (e for e in examples if e["expected"] == "account"):
        # An exactly right answer for the missing class can now score.
        assert example["correct"] == (example["prediction"].strip() == "account")


# --- the energy meter inside a real (mock-backend) evaluation ------------------------------


class ScriptedMeter:
    """A real-meter stand-in for the service: whole-machine readings, counts start and stop."""

    source = "scripted"

    def __init__(self, readings: list[EnergyReading]) -> None:
        self.readings = list(readings)
        self.starts = self.stops = 0

    def start(self) -> None:
        self.starts += 1

    def stop(self) -> EnergyReading:
        self.stops += 1
        return self.readings.pop(0)


def _whole_machine(watts: float, seconds: float) -> EnergyReading:
    samples = tuple(EnergySample(float(i), watts) for i in range(3))
    return EnergyReading(
        watts * seconds,
        watts,
        seconds,
        "scripted",
        False,
        samples,
        scope="whole machine (scripted)",
        coverage="whole_machine",
    )


def _install_meter(monkeypatch: pytest.MonkeyPatch, meter: GuardedMeter) -> list[dict]:
    calls: list[dict] = []

    def fake_select(*_args: Any, **kwargs: Any) -> GuardedMeter:
        calls.append(kwargs)
        return meter

    monkeypatch.setattr(service, "select_meter", fake_select)
    return calls


async def test_measured_energy_prices_cost_and_writes_the_samples(
    client: AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _adapter_id = await _trained(client, app)
    # Per candidate: a 10 W idle baseline, then the run (72 W for 100 s = 2 Wh).
    inner = ScriptedMeter([_whole_machine(10.0, 2.0), _whole_machine(72.0, 100.0)] * 2)
    calls = _install_meter(
        monkeypatch,
        GuardedMeter(inner, EstimateMeter(30.0), note="scripted meter", sleep=lambda _s: None),
    )
    job = await _evaluate(client, app, task_id, ["base", "adapter"])
    assert job.status == "succeeded", job.error
    assert len(calls) == 1 and calls[0]["app_env"] == "test"  # one meter for the evaluation
    assert inner.starts == inner.stops == 4  # baseline + run, for each local candidate
    for name in ("base", "adapter"):
        metrics = job.result["summary"][name]
        assert metrics["energy_estimated"] is False and metrics["energy_source"] == "scripted"
        assert metrics["energy_wh"] == 2.0 and metrics["avg_watts"] == 72.0
        assert metrics["energy_baseline_watts"] == 10.0
        assert metrics["energy_wh_net"] == pytest.approx((7200 - 10 * 100) / 3600, abs=1e-6)
        # 2 Wh = 0.002 kWh x 0.25 USD/kWh (the default tariff) over 2 requests -> 0.25 per 1k.
        assert metrics["cost_basis"] == "measured_energy_gross:whole_machine"
        assert metrics["cost_per_1k_usd"] == 0.25
        assert metrics["energy_coverage"] == "whole_machine"
        energy_file = _read_json(metrics["energy_samples_path"])
        assert energy_file["coverage"] == "whole_machine" and energy_file["estimated"] is False
        assert len(energy_file["samples"]) == 3 and len(energy_file["baseline_samples"]) == 3
        assert energy_file["baseline_watts"] == 10.0


async def test_estimated_cost_follows_the_estimated_energy(
    client: AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _adapter_id = await _trained(client, app)
    clock = itertools.count(0.0, 100.0)  # start at 0 s, stop at 100 s
    estimate = EstimateMeter(36.0, clock=lambda: next(clock))
    _install_meter(monkeypatch, GuardedMeter(None, estimate, note="estimate"))
    job = await _evaluate(client, app, task_id, ["base"])
    assert job.status == "succeeded", job.error
    metrics = job.result["summary"]["base"]
    # 36 W x 100 s = 1 Wh; the cost is priced from that same Wh, not from latencies.
    assert metrics["energy_wh"] == 1.0 and metrics["energy_estimated"] is True
    assert metrics["cost_basis"] == "estimated_watts_x_seconds"
    assert metrics["cost_per_1k_usd"] == 0.125  # 0.001 kWh x 0.25 USD / 2 requests x 1000


async def test_meter_is_stopped_when_generation_fails(
    client: AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _adapter_id = await _trained(client, app)
    inner = ScriptedMeter([_whole_machine(10.0, 2.0), _whole_machine(50.0, 1.0)])
    _install_meter(monkeypatch, GuardedMeter(inner, EstimateMeter(30.0), sleep=lambda _s: None))

    def crash(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("model crashed")

    monkeypatch.setattr(app.state.runtime, "generate", crash)
    job = await _evaluate(client, app, task_id, ["base"])
    assert job.status == "failed" and "model crashed" in (job.error or "")
    assert inner.starts == inner.stops == 2  # the run was stopped, not left sampling


async def test_meter_is_stopped_when_the_job_is_cancelled(
    client: AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _adapter_id = await _trained(client, app)
    inner = ScriptedMeter([_whole_machine(10.0, 2.0), _whole_machine(50.0, 1.0)])
    _install_meter(monkeypatch, GuardedMeter(inner, EstimateMeter(30.0), sleep=lambda _s: None))
    runtime = app.state.runtime
    original = runtime.generate
    entered, gate = threading.Event(), threading.Event()

    def held(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        gate.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(runtime, "generate", held)
    runner: JobRunner = app.state.job_runner
    started = await client.post(
        "/api/v1/evaluations", json={"task_id": task_id, "candidates": ["base"]}
    )
    job_id = started.json()["id"]
    for _ in range(500):
        if entered.is_set():
            break
        await asyncio.sleep(0.01)
    assert entered.is_set()
    await runner.cancel(job_id)
    gate.set()
    job = await runner.wait(job_id, max_wait=30)
    assert job.status == "cancelled"
    assert inner.starts == inner.stops == 2


async def test_shell_energy_meter_is_ignored_when_the_app_runs_tests(
    client: AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _adapter_id = await _trained(client, app)

    def no_probe() -> dict:
        raise AssertionError("a test run must not probe real meters")

    monkeypatch.setattr(energy, "default_detectors", no_probe)
    monkeypatch.setenv(ENV_VAR, "powermetrics")  # what a developer may have exported
    job = await _evaluate(client, app, task_id, ["base"])
    assert job.status == "succeeded", job.error
    metrics = job.result["summary"]["base"]
    assert metrics["energy_source"] == "estimate"
    assert "ignored because the app runs with env=test" in metrics["energy_note"]


async def test_example_ids_score_exactly_those_held_out_rows(
    client: AsyncClient, app: FastAPI
) -> None:
    # The bench passes the official test rows this way, so M2's pool reservation (created
    # first) cannot crowd them out of max_examples.
    task_id, _ = await _trained(client, app)
    url = f"/api/v1/tasks/{task_id}/examples"
    held = (await client.get(url, params={"split": "held_out"})).json()
    train = (await client.get(url, params={"split": "train"})).json()
    chosen = held[-1]  # the newest held-out row: never among the first rows by creation
    started = await client.post(
        "/api/v1/evaluations",
        json={
            "task_id": task_id,
            "candidates": ["base"],
            "max_examples": 1,
            "example_ids": [chosen["id"]],
        },
    )
    assert started.status_code == 202, started.text
    job = await app.state.job_runner.wait(started.json()["id"], max_wait=60)
    assert job.status == "succeeded", job.error
    base = job.result["summary"]["base"]
    assert base["n"] == 1 and base["example_selection"] == "example_ids"
    assert len(held) >= 2  # so the "raise max_examples" case below sends more than one id
    rows = (await client.get("/api/v1/evaluations", params={"task_id": task_id})).json()
    examples = (await client.get(f"/api/v1/evaluations/{rows[0]['id']}/examples")).json()
    assert [e["input"] for e in examples] == [chosen["input"]]

    # Only live held-out rows of this task, no repeats, never more than max_examples.
    for ids, max_examples, fragment in (
        ([train[0]["id"]], 5, "not live held-out rows"),
        (["no-such-id"], 5, "not live held-out rows"),
        ([chosen["id"], chosen["id"]], 5, "must not repeat"),
        ([h["id"] for h in held], 1, "raise max_examples"),
    ):
        body = {"task_id": task_id, "candidates": ["base"], "max_examples": max_examples}
        refused = await client.post("/api/v1/evaluations", json={**body, "example_ids": ids})
        assert refused.status_code == 422 and fragment in refused.text, refused.text


async def test_evaluation_refuses_without_adapter_or_held_out(client: AsyncClient) -> None:
    created = await client.post("/api/v1/tasks", json={"name": "Nothing", "task_type": "rewrite"})
    response = await client.post("/api/v1/evaluations", json={"task_id": created.json()["id"]})
    assert response.status_code == 422
