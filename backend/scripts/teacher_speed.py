"""Measure a teacher endpoint's speed: time to first token and generation tokens per second.

What this file does: sends N fixed prompts (default 5), one at a time and with streaming on, to
an OpenAI-compatible ``/chat/completions`` endpoint such as ``mlx_lm.server``, and times each
request: time to first token (TTFT), total time, and generation tokens per second after the
first token. Token counts come from the server's ``usage`` block (asked for with
``stream_options.include_usage``) when it sends one; otherwise the streamed chunks are counted
and the result is labelled ``estimated``. It prints one JSON report (a row per request, plus
p50 and p95) to stdout and can also write it to ``--out``. It refuses a base URL that is not on
this machine unless ``--allow-remote`` is given, because a remote endpoint may bill per token.
Proposal: M3 strong teacher and the M6 "cloud" tier, both played by one local model (research
plan section 4.2: pin a 70B-class teacher if it generates at about 8 tokens/s or more on the
bench, otherwise 32B).
Connects: roadmap Week 0 (speed of the 7B development teacher) and Week 2 (the 32B vs 70B
decision); ``docs/research/PREREGISTRATION.md`` section 4.2; reports go under ``results/``.

With ``mlx_lm.server``, leave ``--model`` out (the server answers with the model it was started
with) or pass exactly that model's id. Any other id makes the server load that model, which
can mean a download of tens of GB. An API key, if the endpoint needs one, is read from the
``NEXUS_TEACHER_API_KEY`` environment variable so it stays out of shell history.

Usage: ``uv run python scripts/teacher_speed.py [--base-url http://127.0.0.1:8080/v1]
[--model ID] [--prompts 5] [--max-tokens 128] [--warmup 1] [--timeout 600]
[--out ../results/<date>-teacher-speed/speed.json] [--allow-remote]``
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import platform
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:8080/v1"
DEFAULT_PROMPTS = 5
DEFAULT_MAX_TOKENS = 128
DEFAULT_WARMUP = 1
DEFAULT_TIMEOUT_S = 600.0
TEMPERATURE = 0.0
API_KEY_ENV = "NEXUS_TEACHER_API_KEY"
# Delta fields that carry generated text. ``reasoning`` is what mlx_lm.server streams for
# thinking models; ``reasoning_content`` is the name some other servers use.
TEXT_FIELDS = ("content", "reasoning", "reasoning_content")

# Fixed prompts, all open-ended so that answers normally run to max_tokens. Each is distinct,
# so a server-side prompt cache cannot shorten one measured request with another's prefix.
PROMPTS: tuple[str, ...] = (
    "Explain step by step how a bank decides whether to approve a personal loan application.",
    "Describe how a customer support team should triage a large queue of incoming tickets.",
    "Write a detailed guide to planning a week of healthy meals on a small budget.",
    "Explain how public-key cryptography lets two strangers agree on a secret over the internet.",
    "Describe the water cycle and how it shapes the weather in a monsoon climate.",
    "Explain the difference between a list, a set and a dictionary in Python, with examples.",
    "Describe in detail how a bill becomes a law in a parliamentary system.",
    "Describe how to prepare for a technical job interview over four weeks.",
    "Explain how a recommendation system on a shopping website might choose what to show.",
    "Describe how a small business could cut its electricity bill without buying new equipment.",
)
# Sent before the measured prompts and not reported: the first request after a server starts
# also pays for loading and compiling, which is not the steady-state speed.
WARMUP_PROMPT = "Say hello and list three colours."


class TeacherSpeedError(Exception):
    """The measurement could not run: refused URL, bad arguments, or an endpoint failure."""


@dataclass(slots=True)
class RequestTiming:
    """Timings and token counts of one streamed request."""

    index: int
    prompt_id: int
    ttft_s: float | None
    total_s: float
    completion_tokens: int
    token_count_source: str
    streamed_chunks: int
    generation_tokens_per_s: float | None
    end_to_end_tokens_per_s: float | None
    prompt_tokens: int | None
    cached_prompt_tokens: int | None
    finish_reason: str | None
    model_reported: str | None


def is_local_url(base_url: str) -> bool:
    """Whether a URL points at this machine (loopback address or a ``localhost`` name).

    Args:
        base_url: The endpoint URL, for example ``http://127.0.0.1:8080/v1``.

    Returns:
        True for ``localhost``, names ending in ``.localhost`` and loopback IP addresses
        (``127.0.0.0/8``, ``::1``). LAN and tailnet addresses count as remote.
    """
    host = (urlparse(base_url).hostname or "").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_base_url(base_url: str, *, allow_remote: bool) -> None:
    """Refuse URLs that are malformed, or remote without explicit permission.

    Args:
        base_url: The endpoint URL to check.
        allow_remote: True when the user passed ``--allow-remote``.

    Raises:
        TeacherSpeedError: If the URL is not http(s), has no host, or is remote and
            ``allow_remote`` is False.
    """
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise TeacherSpeedError(f"not an http(s) URL with a host: {base_url!r}")
    if not allow_remote and not is_local_url(base_url):
        raise TeacherSpeedError(
            f"refusing {base_url}: it is not on this machine, and a remote endpoint may bill "
            "per token. Re-run with --allow-remote only if that is acceptable."
        )


def percentile(values: Sequence[float], pct: float) -> float | None:
    """Percentile by linear interpolation between closest ranks (numpy's default method).

    Args:
        values: The sample; order does not matter.
        pct: The percentile, from 0 to 100.

    Returns:
        The interpolated value, or None for an empty sample.
    """
    if not values:
        return None
    ordered = sorted(values)
    rank = pct / 100 * (len(ordered) - 1)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def _int_or_none(value: Any) -> int | None:
    """An int when the value is a non-negative whole number, else None."""
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        return None
    return int(value)


def _round(value: float | None, digits: int) -> float | None:
    """Round a float, keeping None."""
    return None if value is None else round(value, digits)


def measure_request(
    client: httpx.Client,
    url: str,
    prompt: str,
    *,
    model: str | None,
    max_tokens: int,
    headers: dict[str, str],
    clock: Callable[[], float],
    index: int = 0,
    prompt_id: int = 0,
) -> RequestTiming:
    """Send one streamed chat request and time it.

    TTFT is the time from sending the request to the first streamed chunk that carries text.
    Generation tokens per second is ``(completion_tokens - 1) / (last text chunk time - first
    text chunk time)``: decode speed after the first token, without prompt processing.

    Args:
        client: The HTTP client (tests pass one with an ``httpx.MockTransport``).
        url: The full ``.../chat/completions`` URL.
        prompt: The user message.
        model: Model id to put in the request, or None to let the server use its default.
        max_tokens: Most tokens to generate.
        headers: Extra headers (the bearer key, when there is one).
        clock: A monotonic clock in seconds; read once at the start, once per stream event
            and once at the end.
        index: Position of this request in the measured run.
        prompt_id: Index of the prompt in ``PROMPTS``.

    Returns:
        The request's timings and token counts.

    Raises:
        TeacherSpeedError: If the endpoint is unreachable, answers with an HTTP error or an
            error event, sends unreadable events, or does not stream at all.
    """
    body: dict[str, Any] = {
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": TEMPERATURE,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if model:
        body["model"] = model
    chunks = 0
    events = 0
    t_first: float | None = None
    t_last: float | None = None
    usage: dict[str, Any] = {}
    finish_reason: str | None = None
    model_reported: str | None = None
    t_start = clock()
    try:
        with client.stream("POST", url, json=body, headers=headers) as response:
            if response.status_code >= 400:
                response.read()
                raise TeacherSpeedError(
                    f"{url} returned HTTP {response.status_code}: {response.text[:300]}"
                )
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[len("data:") :].strip()
                if payload == "[DONE]":
                    break
                now = clock()
                events += 1
                try:
                    event = json.loads(payload)
                except json.JSONDecodeError as exc:
                    raise TeacherSpeedError(f"unreadable stream event: {payload[:200]!r}") from exc
                if not isinstance(event, dict):
                    continue
                if "error" in event:
                    raise TeacherSpeedError(f"endpoint error: {str(event['error'])[:300]}")
                if isinstance(event.get("model"), str):
                    model_reported = event["model"]
                if isinstance(event.get("usage"), dict):
                    usage = event["usage"]
                for choice in event.get("choices") or []:
                    if not isinstance(choice, dict):
                        continue
                    delta = choice.get("delta") or {}
                    text = "".join(str(delta.get(key) or "") for key in TEXT_FIELDS)
                    if text:
                        chunks += 1
                        t_first = now if t_first is None else t_first
                        t_last = now
                    if choice.get("finish_reason"):
                        finish_reason = str(choice["finish_reason"])
    except httpx.HTTPError as exc:
        raise TeacherSpeedError(f"could not reach {url}: {exc}") from exc
    t_end = clock()
    if events == 0:
        raise TeacherSpeedError(
            f"{url} sent no 'data:' stream events; is it an OpenAI-compatible chat endpoint "
            "with streaming?"
        )

    usage_tokens = _int_or_none(usage.get("completion_tokens"))
    if usage_tokens is not None:
        tokens, source = usage_tokens, "usage"
    else:
        tokens, source = chunks, "stream_chunks"
    total = t_end - t_start
    generation = None
    if t_first is not None and t_last is not None and tokens >= 2 and t_last > t_first:
        generation = (tokens - 1) / (t_last - t_first)
    details = usage.get("prompt_tokens_details")
    return RequestTiming(
        index=index,
        prompt_id=prompt_id,
        ttft_s=_round(None if t_first is None else t_first - t_start, 4),
        total_s=round(total, 4),
        completion_tokens=tokens,
        token_count_source=source,
        streamed_chunks=chunks,
        generation_tokens_per_s=_round(generation, 3),
        end_to_end_tokens_per_s=_round(tokens / total if total > 0 else None, 3),
        prompt_tokens=_int_or_none(usage.get("prompt_tokens")),
        cached_prompt_tokens=(
            _int_or_none(details.get("cached_tokens")) if isinstance(details, dict) else None
        ),
        finish_reason=finish_reason,
        model_reported=model_reported,
    )


def _stats(values: list[float]) -> dict[str, float | None]:
    """p50, p95, min and max of a sample (all None when it is empty)."""
    return {
        "p50": _round(percentile(values, 50), 4),
        "p95": _round(percentile(values, 95), 4),
        "min": min(values) if values else None,
        "max": max(values) if values else None,
    }


def summarise(rows: list[RequestTiming]) -> dict[str, Any]:
    """Aggregate the measured requests.

    Args:
        rows: One timing per measured request (warm-up requests excluded).

    Returns:
        p50/p95/min/max of generation tokens/s, TTFT and total time, the token-count source
        (``usage``, ``stream_chunks`` or ``mixed``) and whether the counts are estimated.
    """
    sources = {row.token_count_source for row in rows}
    source = sources.pop() if len(sources) == 1 else "mixed"
    return {
        "generation_tokens_per_s": _stats(
            [r.generation_tokens_per_s for r in rows if r.generation_tokens_per_s is not None]
        ),
        "ttft_s": _stats([r.ttft_s for r in rows if r.ttft_s is not None]),
        "total_s": _stats([r.total_s for r in rows]),
        "completion_tokens_total": sum(r.completion_tokens for r in rows),
        "token_count_source": source,
        "estimated": any(r.token_count_source == "stream_chunks" for r in rows),
        "requests_measured": len(rows),
        "requests_hit_max_tokens": sum(1 for r in rows if r.finish_reason == "length"),
    }


def _notes(rows: list[RequestTiming], summary: dict[str, Any]) -> list[str]:
    """Plain-language caveats that travel with the numbers."""
    notes = [
        "generation_tokens_per_s = (completion_tokens - 1) / (last text chunk time - first "
        "text chunk time): decode speed after the first token, without prompt processing.",
        "ttft_s = time from sending the request to the first streamed chunk with text.",
        "Requests are sent one at a time (concurrency 1); warm-up requests are not reported.",
        "p50/p95 use linear interpolation between closest ranks; with a handful of prompts "
        "p95 sits close to the maximum.",
    ]
    if summary["estimated"]:
        notes.append(
            "ESTIMATED: the server sent no usage block for at least one request, so its token "
            "count is the number of streamed text chunks. One chunk can hold more than one "
            "token, so those rates may be too low."
        )
    if summary["requests_hit_max_tokens"] < len(rows):
        notes.append(
            "Some answers stopped before max_tokens; short answers make the rates noisier."
        )
    if any(r.model_reported == "default_model" for r in rows):
        notes.append(
            "The server reported 'default_model' (mlx_lm.server does this when the request "
            "names no model): record the model id it was started with next to this file."
        )
    if any(r.cached_prompt_tokens for r in rows):
        notes.append("The server reused cached prompt tokens on some requests (lower TTFT).")
    return notes


def run(
    base_url: str = DEFAULT_BASE_URL,
    *,
    model: str | None = None,
    prompts: int = DEFAULT_PROMPTS,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    warmup: int = DEFAULT_WARMUP,
    api_key: str | None = None,
    allow_remote: bool = False,
    timeout: float = DEFAULT_TIMEOUT_S,
    transport: httpx.BaseTransport | None = None,
    clock: Callable[[], float] = time.perf_counter,
) -> dict[str, Any]:
    """Measure the endpoint and build the JSON report.

    Args:
        base_url: OpenAI-compatible base URL, ending before ``/chat/completions``.
        model: Model id to request, or None for the server's default.
        prompts: How many of the fixed prompts to measure (1 to ``len(PROMPTS)``).
        max_tokens: Most tokens per answer (at least 2, so a decode rate exists).
        warmup: Unreported requests sent first.
        api_key: Bearer key, if the endpoint needs one.
        allow_remote: Permit a base URL that is not on this machine.
        timeout: Seconds allowed per request.
        transport: Optional httpx transport (tests use ``httpx.MockTransport``).
        clock: Monotonic clock in seconds (tests pass a fake one).

    Returns:
        The report: endpoint, settings, host, one row per request, summary and notes.

    Raises:
        TeacherSpeedError: On a refused URL, bad arguments or an endpoint failure.
    """
    check_base_url(base_url, allow_remote=allow_remote)
    if not 1 <= prompts <= len(PROMPTS):
        raise TeacherSpeedError(f"--prompts must be between 1 and {len(PROMPTS)}, got {prompts}")
    if max_tokens < 2:
        raise TeacherSpeedError(f"--max-tokens must be at least 2, got {max_tokens}")
    if warmup < 0:
        raise TeacherSpeedError(f"--warmup must be 0 or more, got {warmup}")
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    options: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "headers": headers,
        "clock": clock,
    }
    with httpx.Client(timeout=httpx.Timeout(timeout, connect=10.0), transport=transport) as client:
        for _ in range(warmup):
            measure_request(client, url, WARMUP_PROMPT, **options)
        rows = [
            measure_request(client, url, PROMPTS[i], index=i, prompt_id=i, **options)
            for i in range(prompts)
        ]
    summary = summarise(rows)
    return {
        "tool": "backend/scripts/teacher_speed.py",
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "endpoint": {
            "base_url": base_url,
            "local": is_local_url(base_url),
            "model_requested": model,
            "model_reported": next((r.model_reported for r in rows if r.model_reported), None),
        },
        "settings": {
            "prompts": prompts,
            "max_tokens": max_tokens,
            "temperature": TEMPERATURE,
            "warmup_requests": warmup,
            "stream": True,
            "concurrency": 1,
        },
        "host": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "requests": [asdict(row) for row in rows],
        "summary": summary,
        "notes": _notes(rows, summary),
    }


def parse_args(argv: list[str]) -> argparse.Namespace:
    """Parse the command line.

    Args:
        argv: Command-line arguments without the program name.

    Returns:
        The parsed options.
    """
    parser = argparse.ArgumentParser(
        description="Measure TTFT and generation tokens/s of an OpenAI-compatible endpoint."
    )
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="default: %(default)s")
    parser.add_argument(
        "--model",
        default=None,
        help="model id to request; omit for the server's default (see the module docstring)",
    )
    parser.add_argument("--prompts", type=int, default=DEFAULT_PROMPTS, help="default: 5")
    parser.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS, help="default: 128")
    parser.add_argument("--warmup", type=int, default=DEFAULT_WARMUP, help="default: 1")
    parser.add_argument(
        "--timeout", type=float, default=DEFAULT_TIMEOUT_S, help="seconds per request"
    )
    parser.add_argument("--out", type=Path, default=None, help="also write the JSON here")
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="permit a base URL that is not on this machine (it may bill per token)",
    )
    return parser.parse_args(argv)


def main(argv: list[str], transport: httpx.BaseTransport | None = None) -> int:
    """Run the measurement and print the report as JSON.

    Args:
        argv: Command-line arguments without the program name.
        transport: Optional httpx transport, for tests.

    Returns:
        Process exit code: 0 on success, 2 when the measurement could not run.
    """
    args = parse_args(argv)
    if args.allow_remote and not is_local_url(args.base_url):
        upper = (args.warmup + args.prompts) * args.max_tokens
        print(
            f"warning: {args.base_url} is remote; this sends {args.warmup + args.prompts} "
            f"requests and generates up to {upper} tokens, which may be billed.",
            file=sys.stderr,
        )
    try:
        report = run(
            args.base_url,
            model=args.model,
            prompts=args.prompts,
            max_tokens=args.max_tokens,
            warmup=args.warmup,
            api_key=os.environ.get(API_KEY_ENV) or None,
            allow_remote=args.allow_remote,
            timeout=args.timeout,
            transport=transport,
        )
    except TeacherSpeedError as exc:
        print(f"teacher_speed: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(report, indent=2) + "\n"
    sys.stdout.write(text)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    gen = report["summary"]["generation_tokens_per_s"]["p50"]
    ttft = report["summary"]["ttft_s"]["p50"]
    label = " (ESTIMATED token counts)" if report["summary"]["estimated"] else ""
    print(
        f"p50 generation {gen} tok/s, p50 TTFT {ttft} s over {args.prompts} prompts{label}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
