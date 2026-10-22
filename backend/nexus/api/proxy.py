"""The Understudy capture proxy: ``/proxy/v1/*`` forwards to the user's existing paid API.

What this file does: an OpenAI-compatible pass-through. Point any app at
``http://localhost:8000/proxy/v1`` instead of ``https://api.openai.com/v1``; requests go
upstream unchanged (the caller's ``Authorization`` header, or the stored upstream key), the
response streams back, and when capture is on each chat completion is recorded locally in
``captured_traffic`` (request, response, tokens, cost). Capture is opt-in and visible in the
UI; nothing is recorded while it is off.
Proposal: M2 Understudy Mode ("A local proxy implementing an OpenAI-compatible interface sits
between the user's existing application and their paid provider").
Connects: mounted by ``nexus.api.router``; ``m2_acquisition.understudy.UnderstudyService``
stores captures; the upstream HTTP client lives on ``app.state.proxy_client`` so tests can
swap in a fake upstream.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse

from nexus.core.errors import UpstreamError
from nexus.core.settings_store import SettingsStore
from nexus.modules.m2_acquisition.understudy import UnderstudyService

router = APIRouter(tags=["m2-understudy-proxy"])

HOP_BY_HOP = {
    "host",
    "content-length",
    "connection",
    "keep-alive",
    "transfer-encoding",
    "accept-encoding",
}


def _forward_headers(request: Request, stored_key: str | None) -> dict[str, str]:
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP}
    if "authorization" not in {k.lower() for k in headers} and stored_key:
        headers["Authorization"] = f"Bearer {stored_key}"
    return headers


def _parse_sse_text(raw: bytes) -> tuple[str, dict[str, Any]]:
    """Reassemble the assistant text (and usage, if sent) from OpenAI-style SSE chunks."""
    text_parts: list[str] = []
    usage: dict[str, Any] = {}
    model = ""
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            chunk = json.loads(data)
        except json.JSONDecodeError:
            continue
        model = chunk.get("model", model)
        for choice in chunk.get("choices", []):
            delta = choice.get("delta", {}).get("content")
            if delta:
                text_parts.append(delta)
        if chunk.get("usage"):
            usage = chunk["usage"]
    return "".join(text_parts), {"usage": usage, "model": model}


async def proxy(path: str, request: Request) -> Response:
    """Forward to the upstream provider; record chat completions when capture is on."""
    state = request.app.state
    with state.session_factory() as session:
        store = SettingsStore(session)
        base_url = str(store.get("understudy_upstream_base_url")).rstrip("/")
        capture_on = bool(store.get("understudy_capture_enabled"))
        stored_key = store.get("understudy_upstream_api_key")
        prices = dict(store.get("token_prices_usd_per_1k") or {})
    client: httpx.AsyncClient = state.proxy_client
    url = f"{base_url}/{path}"
    body = await request.body()
    headers = _forward_headers(request, stored_key)
    provider = urlparse(base_url).hostname or base_url
    try:
        payload: dict[str, Any] = json.loads(body) if body else {}
    except json.JSONDecodeError:
        payload = {}
    is_chat = path.rstrip("/").endswith("chat/completions") and request.method == "POST"
    wants_stream = bool(payload.get("stream")) if isinstance(payload, dict) else False

    def record(response_json: dict[str, Any], status: int) -> None:
        if capture_on and is_chat and status < 400:
            with state.session_factory() as session:
                UnderstudyService(session).record(provider, payload, response_json, prices)
                session.commit()

    try:
        if wants_stream:
            upstream = await client.send(
                client.build_request(request.method, url, headers=headers, content=body),
                stream=True,
            )
            collected = bytearray()

            async def relay() -> AsyncIterator[bytes]:
                try:
                    async for chunk in upstream.aiter_bytes():
                        collected.extend(chunk)
                        yield chunk
                finally:
                    await upstream.aclose()
                    text, meta = _parse_sse_text(bytes(collected))
                    record(
                        {
                            "model": meta["model"] or payload.get("model", ""),
                            "choices": [{"message": {"role": "assistant", "content": text}}],
                            "usage": meta["usage"],
                            "streamed": True,
                        },
                        upstream.status_code,
                    )

            return StreamingResponse(
                relay(),
                status_code=upstream.status_code,
                media_type=upstream.headers.get("content-type", "text/event-stream"),
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        upstream = await client.request(request.method, url, headers=headers, content=body)
    except httpx.HTTPError as exc:
        raise UpstreamError(f"upstream {provider} unreachable: {exc}") from exc
    content_type = upstream.headers.get("content-type", "application/json")
    if "json" in content_type:
        with contextlib.suppress(ValueError):  # a non-JSON body is forwarded, not recorded
            record(upstream.json(), upstream.status_code)
    return Response(
        content=upstream.content, status_code=upstream.status_code, media_type=content_type
    )


# One handler, two methods, distinct operation ids (so the generated TypeScript stays clean).
router.add_api_route("/proxy/v1/{path:path}", proxy, methods=["GET"], operation_id="proxy_get")
router.add_api_route("/proxy/v1/{path:path}", proxy, methods=["POST"], operation_id="proxy_post")
