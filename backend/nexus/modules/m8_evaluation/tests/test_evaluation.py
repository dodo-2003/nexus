"""M8: metrics, cost model, a full mock evaluation (with a deliberate loss), the dashboard."""

from fastapi import FastAPI
from httpx import AsyncClient
from tests.test_golden_path import create_support_task

from nexus.core.jobs import JobRunner
from nexus.modules.m8_evaluation.cost import CostModel
from nexus.modules.m8_evaluation.metrics import accuracy, field_f1, macro_f1, rouge_l, score_example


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
    assert CostModel.per_1k(0.5, 250) == 2.0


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


async def test_evaluation_scores_base_and_adapter_on_held_out(
    client: AsyncClient, app: FastAPI
) -> None:
    task_id, adapter_id = await _trained(client, app)
    started = await client.post(
        "/api/v1/evaluations", json={"task_id": task_id, "candidates": ["base", "adapter", "cloud"]}
    )
    assert started.status_code == 202, started.text
    runner: JobRunner = app.state.job_runner
    job = await runner.wait(started.json()["id"], max_wait=60)
    assert job.status == "succeeded", job.error
    assert job.result is not None and job.result["metric"] == "accuracy"
    summary = job.result["summary"]
    assert summary["base"]["n"] == 2 and summary["adapter"]["n"] == 2 and summary["cloud"]["n"] == 2
    assert summary["base"]["accuracy"] == 0.0  # the mock generalist never answers a label
    assert summary["cloud"]["cost_per_1k_usd"] > 0 and summary["adapter"]["cost_per_1k_usd"] >= 0
    assert "macro_f1" in summary["adapter"]

    rows = (await client.get("/api/v1/evaluations", params={"task_id": task_id})).json()
    assert sorted(r["candidate"] for r in rows) == ["adapter", "base", "cloud"]
    adapter_eval = next(r for r in rows if r["candidate"] == "adapter")
    examples = (await client.get(f"/api/v1/evaluations/{adapter_eval['id']}/examples")).json()
    assert len(examples) == 2 and {"input", "expected", "prediction", "correct"} <= set(examples[0])

    adapter = (await client.get(f"/api/v1/adapters/{adapter_id}")).json()
    assert adapter["eval_summary"]["metric"] == "accuracy" and adapter["eval_summary"]["n"] == 2
    assert adapter["eval_summary"]["delta"] == job.result["delta"]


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
    assert point["metric"] == "accuracy" and point["base"] == 0.0 and point["adapter"] is not None
    assert body["latest_eval"]["task_id"] == task_id
    assert isinstance(body["honest_losses"], list)
    assert body["dispatch_precision"]["n_tasks"] == 1 and "leakage_rate" in body["privacy"]


async def test_evaluation_refuses_without_adapter_or_held_out(client: AsyncClient) -> None:
    created = await client.post("/api/v1/tasks", json={"name": "Nothing", "task_type": "rewrite"})
    response = await client.post("/api/v1/evaluations", json={"task_id": created.json()["id"]})
    assert response.status_code == 422
