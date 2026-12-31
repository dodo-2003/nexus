"""M6: classifier, the three routes on mock, privacy guarantees, overrides, budget, precision."""

import json
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from tests.test_golden_path import create_support_task

from nexus.core.errors import UpstreamError
from nexus.core.jobs import JobRunner
from nexus.ml.backends.base import ChatMessage
from nexus.modules.m6_dispatcher import cloud
from nexus.modules.m6_dispatcher.classifier import TaskClassifier
from nexus.modules.m6_dispatcher.cloud import MockCloudClient, OpenAICompatibleClient
from nexus.modules.m6_dispatcher.service import DispatcherService

SUPPORT = "My invoice was charged twice this month, please refund the duplicate payment"
UNRELATED = "Write a haiku about the autumn moon over Lahore"
LOW_CONFIDENCE = (
    "The invoice crashes my account login and the refund shipping feature feedback howto; "
    "email me at sam.jones@example.com or call +92 300 1234567"
)


def test_classifier_separates_tasks_from_background() -> None:
    clf = TaskClassifier()
    n = clf.fit(
        {
            "support": [
                "my invoice was charged twice",
                "the app crashes on login",
                "refund my broken order",
                "cannot log in to my account",
                "my subscription renewed although i cancelled",
            ],
            "contracts": [
                "review this indemnity clause in the lease",
                "is the non-compete clause enforceable",
                "summarise the termination section of the contract",
                "what does the force majeure clause cover",
                "does this NDA survive termination",
            ],
            "tiny": ["x"],
        },
        fingerprint=(11, "x"),
    )
    assert n == 2  # the 'tiny' task has too few examples
    assert clf.predict("my invoice shows a double charge").task_id == "support"
    assert clf.predict("explain the indemnity clause of this contract").task_id == "contracts"
    assert clf.predict("what is the capital of france").task_id is None


async def _trained_task(client: AsyncClient, app: FastAPI) -> tuple[str, str]:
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
    return task_id, created["task"]["slug"]


async def _chat(client: AsyncClient, content: str, **extra: object) -> dict:
    body = {"model": "auto", "messages": [{"role": "user", "content": content}], **extra}
    response = await client.post("/v1/chat/completions", json=body)
    assert response.status_code == 200, response.text
    return response.json()


async def test_three_routes_and_no_raw_pii_reaches_the_cloud(
    client: AsyncClient, app: FastAPI
) -> None:
    _task_id, slug = await _trained_task(client, app)
    spy = MockCloudClient()
    dispatcher: DispatcherService = app.state.chat_server
    dispatcher._cloud_factory = lambda _settings: spy

    # 1. Specialist: a support message, confident answer from the adapter.
    specialist = (await _chat(client, SUPPORT))["x_nexus"]
    assert specialist["route"] == "specialist" and specialist["adapter"] == slug
    assert specialist["task_match_score"] >= 0.35 and specialist["confidence"] > -1.0
    assert specialist["escalated"] is False and specialist["redactions"] == 0

    # 2. Generalist: unrelated request, no task match.
    generalist = (await _chat(client, UNRELATED))["x_nexus"]
    assert generalist["route"] == "generalist" and generalist["task"] is None

    # 3. Cloud: a support message the specialist is unsure about, with an email and a phone.
    cloud = await _chat(client, LOW_CONFIDENCE)
    x = cloud["x_nexus"]
    assert x["route"] == "cloud" and x["escalated"] is True, x
    assert x["redactions"] >= 2 and "<EMAIL_1>" in x["redacted_preview"]
    assert x["cost_usd"] > 0 and x["backend"] == "cloud"
    answer = cloud["choices"][0]["message"]["content"]
    assert "sam.jones@example.com" in answer and "<EMAIL_1>" not in answer  # rehydrated
    # The proof: nothing the cloud client received contains the raw email or phone.
    assert len(spy.calls) == 1
    for message in spy.calls[0]:
        assert "sam.jones@example.com" not in message.content
        assert "1234567" not in message.content
    assert "<EMAIL_1>" in spy.calls[0][-1].content

    # All three rows are in the request log, newest first.
    log = (await client.get("/api/v1/requests")).json()
    assert log["total"] == 3
    assert [r["route"] for r in log["items"]] == ["cloud", "generalist", "specialist"]
    assert log["items"][0]["leak_count"] == 0 and log["items"][0]["redaction_count"] >= 2

    stats = (await client.get("/api/v1/privacy/stats")).json()
    assert (
        stats["escalated"] == 1 and stats["leakage_rate"] == 0.0 and stats["redactions_total"] >= 2
    )


async def test_hard_local_budget_and_sensitivity_refusals(
    client: AsyncClient, app: FastAPI
) -> None:
    await _trained_task(client, app)
    spy = MockCloudClient()
    dispatcher: DispatcherService = app.state.chat_server
    dispatcher._cloud_factory = lambda _settings: spy

    refused = (await _chat(client, LOW_CONFIDENCE, hard_local=True))["x_nexus"]
    assert refused["route"] == "specialist" and refused["escalation_refused"] is True
    assert refused["refusal_reason"] == "hard_local" and spy.calls == []

    await client.patch("/api/v1/dispatch/settings", json={"hard_local": True})
    assert (await _chat(client, LOW_CONFIDENCE))["x_nexus"]["refusal_reason"] == "hard_local"
    await client.patch(
        "/api/v1/dispatch/settings", json={"hard_local": False, "escalation_budget_per_day": 0}
    )
    assert (await _chat(client, LOW_CONFIDENCE))["x_nexus"]["refusal_reason"] == "budget"

    await client.patch(
        "/api/v1/dispatch/settings",
        json={"escalation_budget_per_day": 10, "sensitivity_threshold": 1},
    )
    sensitive = (await _chat(client, LOW_CONFIDENCE))["x_nexus"]
    assert sensitive["refusal_reason"] == "sensitivity" and sensitive["redactions"] >= 2
    assert spy.calls == []

    settings = (await client.get("/api/v1/dispatch/settings")).json()
    assert settings["classifier_tasks"] == 1 and settings["budget_used_today"] == 0


async def test_manual_override_preview_models_and_precision(
    client: AsyncClient, app: FastAPI
) -> None:
    _task_id, slug = await _trained_task(client, app)
    manual = (await _chat(client, UNRELATED, model=slug))["x_nexus"]
    assert manual["route"] == "specialist" and manual["adapter"] == slug
    generalist = (await _chat(client, SUPPORT, model="generalist"))["x_nexus"]
    assert generalist["route"] == "generalist"
    missing = await client.post(
        "/v1/chat/completions",
        json={"model": "nope", "messages": [{"role": "user", "content": "x"}]},
    )
    assert missing.status_code == 404

    preview = (await client.post("/api/v1/dispatch/preview", json={"text": SUPPORT})).json()
    assert preview["planned_route"] == "specialist" and preview["adapter_name"] == slug
    assert preview["escalation_possible"] is True and preview["redactions"] == 0
    preview2 = (
        await client.post(
            "/api/v1/dispatch/preview", json={"text": LOW_CONFIDENCE, "hard_local": True}
        )
    ).json()
    assert preview2["escalation_blocker"] == "hard_local" and preview2["redactions"] >= 2

    models = {m["id"]: m["nexus_kind"] for m in (await client.get("/v1/models")).json()["data"]}
    assert models["auto"] == "auto" and models[slug] == "adapter"

    report = (await client.get("/api/v1/dispatch/precision")).json()
    assert report["n_tasks"] == 1 and report["n_examples"] == 12
    assert 0.0 <= report["macro_precision"] <= 1.0 and slug in report["per_task"]
    assert (await client.get("/api/v1/dispatch/signals")).json()[0] == "mean_logprob"


def test_a_cloud_stand_in_on_this_machine_needs_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    # mlx_lm.server on the bench plays the cloud tier (research plan 4.2): no key, no header.
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = {
            "model": "local-teacher",
            "choices": [{"message": {"content": "billing"}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 1},
        }
        # A streamed body, as from a real server (a pre-read body never sets .elapsed).
        payload = httpx.ByteStream(json.dumps(body).encode())
        return httpx.Response(200, headers={"content-type": "application/json"}, stream=payload)

    real_client = httpx.Client  # the patch below replaces the module attribute

    def fake_client(**kwargs: Any) -> httpx.Client:
        return real_client(transport=httpx.MockTransport(answer), **kwargs)

    monkeypatch.setattr(cloud.httpx, "Client", fake_client)
    prices = {"input": 0.0025, "output": 0.01}
    messages = [ChatMessage("user", "charged twice")]
    local = OpenAICompatibleClient("http://127.0.0.1:8080/v1", None, "m", prices)
    result = local.complete(messages, max_tokens=8, temperature=0.0)
    assert result.text == "billing" and result.tokens_in == 12
    assert "authorization" not in seen[0].headers
    assert cloud.is_loopback_url("http://localhost:8080/v1")
    assert cloud.is_loopback_url("http://[::1]:8080/v1")
    assert not cloud.is_loopback_url("http://192.168.1.20:8080/v1")

    remote = OpenAICompatibleClient("https://api.example.com/v1", None, "m", prices)
    with pytest.raises(UpstreamError, match="needs cloud_api_key"):
        remote.complete(messages, max_tokens=8, temperature=0.0)
    keyed = OpenAICompatibleClient("http://127.0.0.1:8080/v1", "sk-test", "m", prices)
    keyed.complete(messages, max_tokens=8, temperature=0.0)
    assert seen[-1].headers["authorization"] == "Bearer sk-test"
