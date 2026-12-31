"""Cloud clients for escalation: an OpenAI-compatible HTTP client and a mock for tests.

What this file does: the dispatcher hands *redacted* messages to a ``CloudClient`` and gets
text plus token counts back; cost is computed here from the token prices in settings. The
mock answers deterministically and repeats the placeholders it saw, so rehydration can be
tested without a network.
Proposal: M6 ("escalates to a cloud model only when it judges that the local system cannot
cope"); M7 guarantees only placeholders reach these clients.
Connects: ``service.DispatcherService``; settings ``cloud_provider``, ``cloud_base_url``,
``cloud_model``, ``cloud_api_key``, ``token_prices_usd_per_1k``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from nexus.core.errors import UpstreamError
from nexus.ml.backends.base import ChatMessage

PLACEHOLDER_RE = re.compile(r"<[A-Z_]+_\d+>")


@dataclass(slots=True)
class CloudResult:
    """What a cloud call returned."""

    text: str
    model: str
    tokens_in: int
    tokens_out: int
    cost_usd: float
    latency_ms: float = 0.0


class CloudClient(Protocol):
    """Anything the dispatcher can escalate to."""

    name: str

    def complete(
        self, messages: list[ChatMessage], *, max_tokens: int, temperature: float
    ) -> CloudResult:
        """Answer the (already redacted) conversation."""
        ...


def cost_usd(tokens_in: int, tokens_out: int, prices: dict[str, Any]) -> float:
    """USD for a call at the configured per-1k-token prices."""
    return round(
        tokens_in / 1000 * float(prices.get("input", 0))
        + tokens_out / 1000 * float(prices.get("output", 0)),
        6,
    )


@dataclass
class MockCloudClient:
    """Deterministic stand-in: echoes the placeholders it saw and records every payload."""

    prices: dict[str, Any] = field(default_factory=lambda: {"input": 0.0025, "output": 0.01})
    name: str = "mock-cloud"
    calls: list[list[ChatMessage]] = field(default_factory=list)

    def complete(
        self, messages: list[ChatMessage], *, max_tokens: int, temperature: float
    ) -> CloudResult:
        """Return a canned reply mentioning each placeholder once (proves rehydration)."""
        self.calls.append(list(messages))
        user = next((m.content for m in reversed(messages) if m.role == "user"), "")
        placeholders = sorted(set(PLACEHOLDER_RE.findall(user)))
        mention = (" I see " + ", ".join(placeholders) + ".") if placeholders else ""
        text = f"Cloud (mock) answer to: {user[:60].strip()}.{mention}"
        tokens_in = sum(len(m.content.split()) for m in messages)
        tokens_out = len(text.split())
        return CloudResult(
            text=text,
            model="mock-cloud",
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=cost_usd(tokens_in, tokens_out, self.prices),
            latency_ms=1.0,
        )


@dataclass
class OpenAICompatibleClient:
    """Calls ``{base_url}/chat/completions`` with a bearer key (OpenAI, Groq, OpenRouter...)."""

    base_url: str
    api_key: str | None
    model: str
    prices: dict[str, Any]
    name: str = "openai-compatible"
    timeout: float = 60.0

    def complete(
        self, messages: list[ChatMessage], *, max_tokens: int, temperature: float
    ) -> CloudResult:
        """POST the redacted messages and parse the OpenAI-shaped response."""
        if not self.api_key:
            raise UpstreamError("cloud escalation needs cloud_api_key in Settings")
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        body = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        try:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.post(
                    f"{self.base_url.rstrip('/')}/chat/completions", json=body, headers=headers
                )
        except httpx.HTTPError as exc:
            raise UpstreamError(
                f"cloud provider unreachable: {exc}", detail={"transport": True}
            ) from exc
        if response.status_code >= 400:
            raise UpstreamError(
                f"cloud provider returned {response.status_code}",
                detail={"body": response.text[:500], "status": response.status_code},
            )
        try:
            data = response.json()
            text = data["choices"][0]["message"]["content"] or ""
            usage = data.get("usage") or {}
            tokens_in = int(usage.get("prompt_tokens", 0))
            tokens_out = int(usage.get("completion_tokens", 0))
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
            raise UpstreamError(
                "cloud provider returned a malformed response", detail={"malformed": True}
            ) from exc
        return CloudResult(
            text=text,
            model=str(data.get("model", self.model)),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=cost_usd(tokens_in, tokens_out, self.prices),
            latency_ms=response.elapsed.total_seconds() * 1000,
        )
