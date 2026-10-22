"""The OpenAI-compatible endpoints: ``POST /v1/chat/completions`` and ``GET /v1/models``.

What this file does: accepts the request shape every OpenAI client library sends, hands it to
the installed ``ChatServer`` (Phase 1: a pass-through to the M5 runtime; Phase 5: the M6
dispatcher), and returns the OpenAI response shape plus an ``x_nexus`` block with route,
confidence, redactions, latency and cost. Streaming uses the same ``data: {...}`` chunks as
OpenAI and ends with ``data: [DONE]``.
Proposal: the "local inference server exposing an OpenAI-compatible HTTP endpoint" deliverable;
M6 and M7 populate ``x_nexus``.
Connects: mounted by ``api.router``; ``nexus.main`` sets ``app.state.chat_server``.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any, Literal, Protocol

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from nexus.core.asyncio_utils import iter_in_thread
from nexus.ml.backends.base import ChatMessage, GenerationResult, StreamChunk
from nexus.modules.m5_registry.runtime import Runtime

router = APIRouter(tags=["openai-compatible"])

GENERALIST = "generalist"
AUTO = "auto"


# --- schemas (OpenAI shapes, plus the x_nexus extension) -----------------------------------


class ChatMessageIn(BaseModel):
    """One message in the request."""

    role: Literal["system", "user", "assistant"]
    content: str


class ChatCompletionIn(BaseModel):
    """The request body. ``model`` is ``auto``, ``generalist`` or an adapter name."""

    model: str = Field(default=AUTO, description="auto | generalist | <adapter name>")
    messages: list[ChatMessageIn] = Field(min_length=1)
    max_tokens: int = Field(default=256, ge=1, le=4096)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    stream: bool = False
    stop: list[str] | None = None
    # NEXUS extension: override the hard-local setting for this one request.
    hard_local: bool | None = Field(
        default=None, description="NEXUS: forbid cloud escalation for this request."
    )


class XNexus(BaseModel):
    """What NEXUS adds to every response: how the request was handled and what it cost."""

    route: Literal["specialist", "generalist", "cloud"]
    task: str | None = None
    adapter: str | None = None
    task_match_score: float | None = None
    confidence: float | None = Field(default=None, description="Mean token log-prob (v0).")
    escalated: bool = False
    escalation_refused: bool = False
    refusal_reason: str | None = Field(
        default=None, description="hard_local | budget | sensitivity | upstream: ... when refused."
    )
    redactions: int = 0
    redacted_preview: str | None = Field(
        default=None, description="What the cloud would have seen (placeholders), if escalated."
    )
    latency_ms: float = 0.0
    swap_ms: float = 0.0
    cost_usd: float = 0.0
    backend: str
    model: str


class ChoiceMessage(BaseModel):
    """The assistant message inside a choice."""

    role: Literal["assistant"] = "assistant"
    content: str


class Choice(BaseModel):
    """OpenAI choice object."""

    index: int = 0
    message: ChoiceMessage
    finish_reason: str = "stop"


class Usage(BaseModel):
    """Token usage."""

    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class ChatCompletionOut(BaseModel):
    """The non-streaming response."""

    id: str
    object: Literal["chat.completion"] = "chat.completion"
    created: int
    model: str
    choices: list[Choice]
    usage: Usage
    x_nexus: XNexus


class ModelInfo(BaseModel):
    """One entry of ``GET /v1/models``."""

    id: str
    object: Literal["model"] = "model"
    created: int
    owned_by: str = "nexus"
    nexus_kind: Literal["auto", "generalist", "adapter"] = "adapter"


class ModelsOut(BaseModel):
    """``GET /v1/models`` response."""

    object: Literal["list"] = "list"
    data: list[ModelInfo]


# --- the server contract ---------------------------------------------------------------------


class ChatServer(Protocol):
    """What ``app.state.chat_server`` must provide.

    Implemented by the Phase 1 pass-through below and by
    ``m6_dispatcher.service.DispatcherService`` from Phase 5.
    """

    def complete(self, request: ChatCompletionIn) -> ChatCompletionOut:
        """Answer a non-streaming request."""
        ...

    def stream(self, request: ChatCompletionIn) -> Iterator[StreamChunk]:
        """Yield chunks for a streaming request.

        The final chunk carries the ``GenerationResult`` so the SSE writer can finish the
        ``x_nexus`` block via ``finish_stream``.
        """
        ...

    def finish_stream(self, request: ChatCompletionIn, result: GenerationResult) -> XNexus:
        """Build the ``x_nexus`` block once a stream has finished (logs the request too)."""
        ...

    def models(self) -> list[ModelInfo]:
        """List the selectable models (auto, generalist, every active adapter)."""
        ...


def to_messages(request: ChatCompletionIn) -> list[ChatMessage]:
    """Convert request messages to the backend dataclass."""
    return [ChatMessage(role=m.role, content=m.content) for m in request.messages]


def build_response(
    result: GenerationResult, model_label: str, x_nexus: XNexus, started: float
) -> ChatCompletionOut:
    """Assemble the OpenAI response object from a backend result.

    Args:
        result: What the backend produced.
        model_label: The ``model`` field to echo back (adapter name or ``generalist``).
        x_nexus: The NEXUS extension block.
        started: ``time.perf_counter()`` at request start (for total latency).

    Returns:
        A ``ChatCompletionOut``.
    """
    x_nexus.latency_ms = round((time.perf_counter() - started) * 1000, 2)
    return ChatCompletionOut(
        id=f"chatcmpl-{uuid.uuid4().hex[:24]}",
        created=int(time.time()),
        model=model_label,
        choices=[
            Choice(message=ChoiceMessage(content=result.text), finish_reason=result.finish_reason)
        ],
        usage=Usage(
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            total_tokens=result.prompt_tokens + result.completion_tokens,
        ),
        x_nexus=x_nexus,
    )


class RuntimePassThrough:
    """Phase 1 server: every request goes to the generalist on the runtime.

    No routing, no redaction, no logging. Replaced by the dispatcher in Phase 5
    (``nexus.main`` decides which one to install).
    """

    def __init__(self, runtime: Runtime) -> None:
        """Bind to the runtime."""
        self.runtime = runtime

    def _x_nexus(self, result: GenerationResult, started: float) -> XNexus:
        return XNexus(
            route="generalist",
            confidence=result.mean_logprob,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            backend=self.runtime.backend_name,
            model=self.runtime.model_id or result.model,
        )

    def complete(self, request: ChatCompletionIn) -> ChatCompletionOut:
        """Generate with the generalist and wrap the result."""
        started = time.perf_counter()
        result = self.runtime.generate(
            to_messages(request),
            max_tokens=request.max_tokens,
            temperature=request.temperature,
            stop=request.stop,
        )
        return build_response(result, GENERALIST, self._x_nexus(result, started), started)

    def stream(self, request: ChatCompletionIn) -> Iterator[StreamChunk]:
        """Stream from the generalist."""
        return self.runtime.stream(
            to_messages(request),
            max_tokens=request.max_tokens,
            temperature=request.temperature,
            stop=request.stop,
        )

    def finish_stream(self, request: ChatCompletionIn, result: GenerationResult) -> XNexus:
        """Build the extension block for a finished stream."""
        return self._x_nexus(result, time.perf_counter() - result.latency_ms / 1000)

    def models(self) -> list[ModelInfo]:
        """Only the generalist exists before the registry (Phase 2) and dispatcher (Phase 5)."""
        now = int(time.time())
        return [
            ModelInfo(id=AUTO, created=now, nexus_kind="auto"),
            ModelInfo(id=GENERALIST, created=now, nexus_kind="generalist"),
        ]


def get_chat_server(request: Request) -> ChatServer:
    """Return the installed chat server (set on ``app.state`` at startup)."""
    return request.app.state.chat_server


# --- routes ----------------------------------------------------------------------------------


@router.get("/v1/models", response_model=ModelsOut)
def list_models(request: Request) -> ModelsOut:
    """List selectable models: ``auto``, ``generalist`` and every active adapter."""
    return ModelsOut(data=get_chat_server(request).models())


@router.post("/v1/chat/completions", response_model=ChatCompletionOut)
async def chat_completions(body: ChatCompletionIn, request: Request) -> Any:
    """Answer a chat request, streaming if ``stream`` is true.

    The response is OpenAI-shaped so existing clients work unchanged; ``x_nexus`` tells you
    which route the dispatcher took and what it cost.
    """
    server = get_chat_server(request)
    if not body.stream:
        # Generation blocks on the model; keep the event loop free.
        import asyncio

        return await asyncio.to_thread(server.complete, body)

    completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    created = int(time.time())

    async def event_stream() -> AsyncIterator[str]:
        first = True
        async for chunk in iter_in_thread(lambda: server.stream(body)):
            if chunk.done and chunk.result is not None:
                x_nexus = server.finish_stream(body, chunk.result)
                final = {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": body.model,
                    "choices": [
                        {"index": 0, "delta": {}, "finish_reason": chunk.result.finish_reason}
                    ],
                    "usage": {
                        "prompt_tokens": chunk.result.prompt_tokens,
                        "completion_tokens": chunk.result.completion_tokens,
                        "total_tokens": chunk.result.prompt_tokens + chunk.result.completion_tokens,
                    },
                    "x_nexus": x_nexus.model_dump(),
                }
                yield f"data: {json.dumps(final)}\n\n"
                break
            delta: dict[str, Any] = {"content": chunk.text}
            if first:
                delta["role"] = "assistant"
                first = False
            payload = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": body.model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
            }
            yield f"data: {json.dumps(payload)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
