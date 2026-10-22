"""The golden path (plan section 5) on the mock backend, step by step through the API.

Steps are added as their phases land: 1 start, 2 create task, 3 synthesise (Phase 3);
4 train, 5 register (Phase 4); 6 serve (Phase 5); 7 evaluate, 8 govern (Phase 6).
The M4 and M6 module tests cover steps 4 to 6 in depth; this file keeps the whole loop.
``scripts/golden_path.py`` runs the same steps against a live server.
"""

from pathlib import Path

from fastapi import FastAPI
from httpx import AsyncClient
from nexus.core.jobs import JobRunner

SUPPORT_EXAMPLES = [
    ("My invoice shows a double charge this month", "billing"),
    ("The app crashes every time I open settings", "bug"),
    ("I cannot log in to my account anymore", "account"),
    ("Could you add a dark mode to the dashboard", "feature"),
    ("My order has not arrived after two weeks", "shipping"),
    ("I want my money back for the broken headphones", "refund"),
    ("How do I export my data to CSV", "howto"),
    ("Your support agent was very helpful, thanks", "feedback"),
]


async def create_support_task(client: AsyncClient) -> dict:
    """Step 2: the support-ticket classifier from eight examples (two become held-out)."""
    body = {
        "name": "support-ticket-classifier",
        "objective": "Classify a customer support message into exactly one of eight categories.",
        "task_type": "classify",
        "input_shape": "One to three sentences written by a customer.",
        "output_shape": "The category name only, lower-case.",
        "tone": "terse",
        "edge_cases": ["messages that mention two problems", "very short messages"],
        "examples": [{"input": i, "output": o} for i, o in SUPPORT_EXAMPLES],
    }
    response = await client.post("/api/v1/tasks/blueprint", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def test_golden_path_steps_1_to_3(client: AsyncClient, app: FastAPI) -> None:
    # 1. Start: M1 profiled the machine, a backend was picked, the runtime is up.
    health = (await client.get("/api/v1/health")).json()
    assert health["backend"] == "mock"
    profile = (await client.get("/api/v1/hardware/profile")).json()
    assert profile["tier"] in {"entry", "mid", "bench"}

    # 2. Create the task: eight examples, two reserved as held-out before anything else.
    created = await create_support_task(client)
    task = created["task"]
    assert task["counts"] == {"train": 6, "valid": 0, "held_out": 2}
    assert sorted(task["output_schema"]["labels"]) == sorted({o for _, o in SUPPORT_EXAMPLES})
    assert "exactly one" in task["spec"]["system_prompt"]

    # 3. Synthesise 60 examples with the local (mock) teacher; health report has counts.
    started = await client.post(
        "/api/v1/datasets/generate", json={"task_id": task["id"], "target_size": 60}
    )
    assert started.status_code == 202
    runner: JobRunner = app.state.job_runner
    job = await runner.wait(started.json()["id"], max_wait=60)
    assert job.status == "succeeded", job.error
    assert job.result is not None
    dataset = (await client.get(f"/api/v1/datasets/{job.result['dataset_id']}")).json()
    report = dataset["health_report"]
    assert report["kept"] > 0 and report["held_out_excluded"] == 2
    assert dataset["n_train"] > dataset["n_valid"] > 0
    held_out = (
        await client.get(f"/api/v1/tasks/{task['id']}/examples", params={"split": "held_out"})
    ).json()
    on_disk = (Path(dataset["path"]) / "train.jsonl").read_text()
    assert all(e["input"] not in on_disk for e in held_out)


async def test_golden_path_steps_4_to_6(client: AsyncClient, app: FastAPI) -> None:
    created = await create_support_task(client)
    task = created["task"]
    runner: JobRunner = app.state.job_runner
    job = await runner.wait(
        (
            await client.post(
                "/api/v1/datasets/generate", json={"task_id": task["id"], "target_size": 40}
            )
        ).json()["id"]
    )
    assert job.status == "succeeded" and job.result is not None

    # 4. Train (mock, 10 steps) in the worker subprocess; 5. the adapter is registered and active.
    run = (
        await client.post(
            "/api/v1/training/runs",
            json={"task_id": task["id"], "dataset_id": job.result["dataset_id"], "iters": 10},
        )
    ).json()
    assert (await runner.wait(run["job_id"], max_wait=120)).status == "succeeded"
    run = (await client.get(f"/api/v1/training/runs/{run['id']}")).json()
    adapter = (await client.get(f"/api/v1/adapters/{run['adapter_id']}")).json()
    assert adapter["is_active"] and adapter["name"] == task["slug"]
    bench = (await client.post(f"/api/v1/adapters/{adapter['id']}/benchmark-swap")).json()
    assert bench["warm_ms_p50"] >= 0

    # 6. Serve: specialist, generalist, cloud (redacted and rehydrated).
    async def chat(text: str) -> dict:
        r = await client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": text}]},
        )
        assert r.status_code == 200, r.text
        return r.json()

    specialist = await chat(
        "My invoice was charged twice this month, please refund the duplicate payment"
    )
    generalist = await chat("Write a haiku about the autumn moon over Lahore")
    cloud = await chat(
        "The invoice crashes my account login and the refund shipping feature feedback howto; "
        "email me at sam.jones@example.com or call +92 300 1234567"
    )
    assert specialist["x_nexus"]["route"] == "specialist"
    assert generalist["x_nexus"]["route"] == "generalist"
    assert cloud["x_nexus"]["route"] == "cloud" and cloud["x_nexus"]["redactions"] >= 2
    assert "sam.jones@example.com" in cloud["choices"][0]["message"]["content"]
    log = (await client.get("/api/v1/requests")).json()
    assert log["total"] == 3


async def test_golden_path_steps_7_and_8(client: AsyncClient, app: FastAPI) -> None:
    created = await create_support_task(client)
    task = created["task"]
    runner: JobRunner = app.state.job_runner
    job = await runner.wait(
        (
            await client.post(
                "/api/v1/datasets/generate", json={"task_id": task["id"], "target_size": 40}
            )
        ).json()["id"]
    )
    assert job.status == "succeeded" and job.result is not None
    run = (
        await client.post(
            "/api/v1/training/runs",
            json={"task_id": task["id"], "dataset_id": job.result["dataset_id"], "iters": 8},
        )
    ).json()
    assert (await runner.wait(run["job_id"], max_wait=120)).status == "succeeded"

    # 7. Evaluate: base vs adapter on the two held-out examples; the dashboard reflects it.
    evaluation = await runner.wait(
        (await client.post("/api/v1/evaluations", json={"task_id": task["id"]})).json()["id"]
    )
    assert evaluation.status == "succeeded" and evaluation.result is not None
    assert set(evaluation.result["summary"]) == {"base", "adapter"}
    dashboard = (await client.get("/api/v1/dashboard/summary")).json()
    assert dashboard["active_adapters"] == 1 and dashboard["latest_eval"]["task_id"] == task["id"]

    # 8. Govern: Study Mode refuses, Lab Mode runs, the chain verifies.
    policies = {p["name"]: p for p in (await client.get("/api/v1/policies")).json()}
    assert (
        await client.post("/api/v1/sandbox/execute", json={"code": "print('hello')"})
    ).status_code == 403
    await client.post(f"/api/v1/policies/{policies['Lab Mode']['id']}/activate")
    ran = (await client.post("/api/v1/sandbox/execute", json={"code": "print('hello')"})).json()
    assert ran["stdout"].strip() == "hello"
    assert (await client.get("/api/v1/audit/verify")).json()["ok"] is True
