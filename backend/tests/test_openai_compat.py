"""The OpenAI-compatible endpoint answers, streams, and lists models."""

import json

from httpx import AsyncClient


async def test_chat_completion_answers_with_x_nexus(client: AsyncClient) -> None:
    response = await client.post(
        "/v1/chat/completions",
        json={"model": "generalist", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["object"] == "chat.completion"
    assert body["choices"][0]["message"]["role"] == "assistant"
    assert "hi" in body["choices"][0]["message"]["content"]
    assert body["usage"]["total_tokens"] > 0
    assert body["x_nexus"]["route"] == "generalist"
    assert body["x_nexus"]["backend"] == "mock"
    assert body["x_nexus"]["latency_ms"] >= 0


async def test_chat_completion_streams_openai_chunks(client: AsyncClient) -> None:
    async with client.stream(
        "POST",
        "/v1/chat/completions",
        json={
            "model": "auto",
            "messages": [{"role": "user", "content": "stream me"}],
            "stream": True,
        },
    ) as response:
        assert response.status_code == 200
        text = (await response.aread()).decode()
    frames = [f for f in text.strip().split("\n\n") if f.startswith("data: ")]
    assert frames[-1] == "data: [DONE]"
    chunks = [json.loads(f.removeprefix("data: ")) for f in frames[:-1]]
    assert chunks[0]["choices"][0]["delta"]["role"] == "assistant"
    content = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks)
    assert "stream me" in content
    assert chunks[-1]["x_nexus"]["route"] == "generalist"
    assert chunks[-1]["usage"]["completion_tokens"] > 0


async def test_models_endpoint_lists_auto_and_generalist(client: AsyncClient) -> None:
    body = (await client.get("/v1/models")).json()
    ids = {m["id"] for m in body["data"]}
    assert {"auto", "generalist"} <= ids


async def test_validation_errors_are_422(client: AsyncClient) -> None:
    response = await client.post("/v1/chat/completions", json={"model": "auto", "messages": []})
    assert response.status_code == 422
