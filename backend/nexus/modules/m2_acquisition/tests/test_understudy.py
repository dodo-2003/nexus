"""M2 Understudy: the proxy forwards, captures only when on, redacts, deletes, promotes."""

import json
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from httpx import ASGITransport, AsyncClient

UPSTREAM = FastAPI()


@UPSTREAM.post("/v1/chat/completions")
async def fake_chat(request: Request):  # type: ignore[no-untyped-def]
    body = await request.json()
    assert request.headers.get("authorization") == "Bearer user-key"
    user = body["messages"][-1]["content"]
    reply = f"Upstream says: {user[::-1]}"
    if body.get("stream"):

        async def gen() -> AsyncIterator[bytes]:
            for word in reply.split(" "):
                chunk = {"model": "gpt-fake", "choices": [{"delta": {"content": word + " "}}]}
                yield f"data: {json.dumps(chunk)}\n\n".encode()
            yield b"data: [DONE]\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")
    return JSONResponse(
        {
            "id": "x",
            "model": "gpt-fake",
            "choices": [{"message": {"role": "assistant", "content": reply}}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3},
        }
    )


@UPSTREAM.get("/v1/models")
async def fake_models():  # type: ignore[no-untyped-def]
    return {"data": [{"id": "gpt-fake"}]}


@pytest.fixture
async def proxied(client: AsyncClient, app: FastAPI) -> AsyncClient:
    app.state.proxy_client = httpx.AsyncClient(
        transport=ASGITransport(app=UPSTREAM), base_url="http://upstream"
    )
    await client.patch(
        "/api/v1/understudy/settings", json={"upstream_base_url": "http://upstream/v1"}
    )
    return client


async def _chat(client: AsyncClient, text: str, stream: bool = False) -> httpx.Response:
    return await client.post(
        "/proxy/v1/chat/completions",
        json={
            "model": "gpt-fake",
            "messages": [{"role": "user", "content": text}],
            "stream": stream,
        },
        headers={"Authorization": "Bearer user-key"},
    )


async def test_proxy_forwards_and_captures_only_when_on(proxied: AsyncClient) -> None:
    settings = (await proxied.get("/api/v1/understudy/settings")).json()
    assert settings["capture_enabled"] is False and settings["proxy_url"].endswith("/proxy/v1")
    assert (await proxied.get("/proxy/v1/models")).json()["data"][0]["id"] == "gpt-fake"

    off = await _chat(proxied, "hello")
    assert (
        off.status_code == 200
        and off.json()["choices"][0]["message"]["content"] == "Upstream says: olleh"
    )
    assert (await proxied.get("/api/v1/understudy/captures")).json() == []

    await proxied.patch("/api/v1/understudy/settings", json={"capture_enabled": True})
    on = await _chat(proxied, "classify: my invoice was charged twice, mail sam@example.com")
    assert on.status_code == 200
    streamed = await _chat(proxied, "stream me", stream=True)
    assert streamed.status_code == 200 and "data: [DONE]" in streamed.text

    captures = (await proxied.get("/api/v1/understudy/captures")).json()
    assert len(captures) == 2
    assert (
        captures[1]["tokens_in"] == 7
        and captures[1]["cost_usd"] > 0
        and captures[1]["provider"] == "upstream"
    )
    assert (
        captures[0]["output_preview"].startswith("Upstream says:")
        and captures[0]["response"]["streamed"] is True
    )
    assert (await proxied.get("/api/v1/understudy/settings")).json()["captures_total"] == 2


async def test_redact_delete_and_promote(proxied: AsyncClient) -> None:
    await proxied.patch("/api/v1/understudy/settings", json={"capture_enabled": True})
    for text in [
        "invoice charged twice, mail sam@example.com",
        "app crashes on login",
        "refund my broken order",
    ]:
        assert (await _chat(proxied, text)).status_code == 200
    captures = (await proxied.get("/api/v1/understudy/captures")).json()
    ids = [c["id"] for c in captures]

    redacted = (await proxied.post(f"/api/v1/understudy/captures/{ids[-1]}/redact")).json()
    assert (
        redacted["is_redacted"] is True
        and "<EMAIL_1>" in redacted["request"]["messages"][0]["content"]
    )
    assert "sam@example.com" not in json.dumps(redacted)

    assert (await proxied.delete(f"/api/v1/understudy/captures/{ids[0]}")).status_code == 204
    assert len((await proxied.get("/api/v1/understudy/captures")).json()) == 2
    assert (await proxied.get(f"/api/v1/understudy/captures/{ids[0]}")).status_code == 404

    promoted = await proxied.post(
        "/api/v1/understudy/captures/promote",
        json={
            "capture_ids": ids[1:],
            "new_task_name": "Support replies",
            "new_task_type": "generate",
        },
    )
    assert promoted.status_code == 200, promoted.text
    body = promoted.json()
    assert body["created_task"] is True and body["added"] == 2 and body["held_out_reserved"] == 0
    examples = (await proxied.get(f"/api/v1/tasks/{body['task_id']}/examples")).json()
    assert {e["source"] for e in examples} == {"captured"}
    task = (await proxied.get(f"/api/v1/tasks/{body['task_id']}")).json()
    assert task["intake_mode"] == "understudy" and task["status"] == "ready"
    assert (await proxied.get(f"/api/v1/understudy/captures/{ids[1]}")).json()["task_id"] == body[
        "task_id"
    ]
