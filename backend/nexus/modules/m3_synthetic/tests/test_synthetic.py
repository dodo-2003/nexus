"""M3: curation steps, a full mock synthesis job, and the held-out guarantee."""

import json
from pathlib import Path

from fastapi import FastAPI
from httpx import AsyncClient

from nexus.core.jobs import JobRunner
from nexus.modules.m3_synthetic.curation import Candidate, curate, validate_format

LABELS = {"labels": ["billing", "bug", "account"]}


def test_validate_format_per_task_type() -> None:
    assert validate_format("Billing", "classify", LABELS) == "billing"
    assert validate_format("refund", "classify", LABELS) is None
    assert (
        validate_format('{"total": 5, "date": "x"}', "extract", {"fields": ["total", "date"]})
        == '{"date": "x", "total": 5}'
    )
    assert validate_format('{"total": 5}', "extract", {"fields": ["total", "date"]}) is None
    assert validate_format("not json", "extract", {"fields": ["a"]}) is None
    assert validate_format("  text ", "rewrite", {}) == "text"


def test_curate_removes_duplicates_pii_outliers_and_balances() -> None:
    candidates = [
        Candidate("My invoice was charged twice", "billing"),
        Candidate("my invoice was charged twice", "billing"),  # exact duplicate
        Candidate("My invoice was charged twice!", "billing"),  # near duplicate (punctuation)
        Candidate("The app crashes on start, email me at a@b.co", "bug"),
        Candidate("x", "bug"),  # too short
        Candidate("Reset my password please", "account"),
        Candidate("Reset my password please, held", "account"),  # near copy of held-out
        Candidate("Unknown label here", "shipping"),  # format invalid
    ] + [
        Candidate(text, "billing")
        for text in [
            "Why was my card debited twice last Friday",
            "The subscription renewed although I cancelled in March",
            "Please send a receipt for order 4471",
            "I see an unknown fee of nine dollars on the statement",
            "Can you switch my plan to annual billing",
            "The discount code was not applied at checkout",
            "Your system charged the old card instead of the new one",
            "I need a VAT invoice with my company number",
            "Refund has been pending for ten days now",
            "Do you offer student pricing for the pro tier",
        ]
    ]
    kept, report = curate(
        candidates,
        task_type="classify",
        output_schema=LABELS,
        existing_inputs=[],
        held_out_inputs=["Reset my password please held"],
        target_size=6,
    )
    r = report.to_dict()
    assert r["removed"]["exact_duplicates"] == 1
    assert r["removed"]["near_duplicates"] >= 1
    assert r["removed"]["held_out_near_duplicates"] == 2  # both password lines match it
    assert r["removed"]["format_invalid"] == 1
    assert r["removed"]["length_outliers"] == 1
    assert r["pii"]["entities_scrubbed"] == 1 and r["pii"]["examples_affected"] == 1
    assert any("<EMAIL>" in c.input for c in kept)
    assert r["removed"]["label_cap"] > 0  # billing capped at 1.5 * 6 / 3 = 3
    assert r["label_counts"]["billing"] == 3
    assert r["warnings"]  # missing account label + imbalance or survival warning


async def _make_task(client: AsyncClient) -> dict:
    body = {
        "name": "Support ticket classifier",
        "objective": "Classify a customer support message into one category.",
        "task_type": "classify",
        "examples": [
            {"input": "My invoice shows a double charge this month", "output": "billing"},
            {"input": "I was billed twice for one order", "output": "billing"},
            {"input": "The app crashes every time I open settings", "output": "bug"},
            {"input": "Error 500 when I try to save a document", "output": "bug"},
            {"input": "I cannot log in to my account anymore", "output": "account"},
            {"input": "Please reset my password, I lost it", "output": "account"},
            {"input": "How do I export my data to CSV", "output": "howto"},
            {"input": "Where is the setting to change my language", "output": "howto"},
        ],
    }
    response = await client.post("/api/v1/tasks/blueprint", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def test_full_mock_run_writes_dataset_and_excludes_held_out(
    client: AsyncClient, app: FastAPI
) -> None:
    created = await _make_task(client)
    task_id = created["task"]["id"]
    assert created["task"]["counts"] == {"train": 6, "valid": 0, "held_out": 2}

    started = await client.post(
        "/api/v1/datasets/generate", json={"task_id": task_id, "target_size": 40}
    )
    assert started.status_code == 202, started.text
    runner: JobRunner = app.state.job_runner
    job = await runner.wait(started.json()["id"])
    assert job.status == "succeeded", job.error
    assert job.result is not None
    dataset_id = job.result["dataset_id"]

    dataset = (await client.get(f"/api/v1/datasets/{dataset_id}")).json()
    report = dataset["health_report"]
    assert report["generated"] == 50 and report["kept"] >= 20
    assert report["removed"]["exact_duplicates"] >= 1
    assert report["pii"]["entities_scrubbed"] >= 1
    assert report["held_out_excluded"] == 2
    assert dataset["n_train"] + dataset["n_valid"] == report["kept"] + 6
    assert dataset["n_held_out"] == 2
    assert set(report["label_counts"]) <= {"billing", "bug", "account", "howto"}

    # The held-out rule, proven on disk: no held-out input appears in train.jsonl or valid.jsonl.
    held_out = (
        await client.get(f"/api/v1/tasks/{task_id}/examples", params={"split": "held_out"})
    ).json()
    assert len(held_out) == 2
    path = Path(dataset["path"])
    on_disk = (path / "train.jsonl").read_text() + (path / "valid.jsonl").read_text()
    for example in held_out:
        assert example["input"] not in on_disk
    first = json.loads((path / "train.jsonl").read_text().splitlines()[0])
    assert [m["role"] for m in first["messages"]] == ["system", "user", "assistant"]

    # Synthetic rows were stored with their provenance and never as held-out.
    examples = (await client.get(f"/api/v1/tasks/{task_id}/examples")).json()
    synthetic = [e for e in examples if e["source"] == "synthetic"]
    assert len(synthetic) == report["kept"]
    assert all(e["split"] != "held_out" for e in synthetic)

    preview = (
        await client.get(f"/api/v1/datasets/{dataset_id}/records", params={"limit": 3})
    ).json()
    assert len(preview) == 3 and preview[0]["input"]
    listed = (await client.get("/api/v1/datasets", params={"task_id": task_id})).json()
    assert [d["id"] for d in listed] == [dataset_id]


async def test_generate_refuses_without_examples(client: AsyncClient) -> None:
    created = await client.post("/api/v1/tasks", json={"name": "Empty", "task_type": "rewrite"})
    task_id = created.json()["id"]
    response = await client.post("/api/v1/datasets/generate", json={"task_id": task_id})
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_input"
