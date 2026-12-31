"""Tests for ``scripts/teacher_speed.py``: streamed timing, token-count sources, URL refusal.

Every request goes to an ``httpx.MockTransport`` that replays the stream ``mlx_lm.server``
0.32.2 sends (text chunks, a finish chunk, an optional usage chunk, then ``[DONE]``), so no
network is touched. A fake clock that advances 0.1 s per reading makes the timings exact:
the script reads it once at the start, once per stream event and once at the end.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from scripts import teacher_speed
from scripts.teacher_speed import TeacherSpeedError, is_local_url, percentile, run

LOCAL = "http://127.0.0.1:8080/v1"
TEXT_CHUNKS = ["One", " two", " three", " four"]


def sse(events: list[dict[str, Any]]) -> bytes:
    """Encode events the way an OpenAI-compatible server streams them."""
    lines = [f"data: {json.dumps(event)}\n\n" for event in events]
    return ("".join(lines) + "data: [DONE]\n\n").encode()


def stream_events(*, usage: bool, model: str = "default_model") -> list[dict[str, Any]]:
    """A role-only chunk, four text chunks, a finish chunk and (optionally) a usage chunk."""
    base = {"object": "chat.completion.chunk", "model": model}
    events: list[dict[str, Any]] = [
        {**base, "choices": [{"index": 0, "delta": {"role": "assistant"}}]}
    ]
    events += [
        {**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}}]}
        for text in TEXT_CHUNKS
    ]
    events.append(
        {**base, "choices": [{"index": 0, "finish_reason": "length", "delta": {"role": "a"}}]}
    )
    if usage:
        events.append(
            {
                "object": "chat.completion",
                "model": model,
                "choices": [],
                "usage": {
                    "prompt_tokens": 21,
                    "completion_tokens": 4,
                    "total_tokens": 25,
                    "prompt_tokens_details": {"cached_tokens": 0},
                },
            }
        )
    return events


def fake_clock() -> Callable[[], float]:
    """A clock that advances 0.1 s every time it is read."""
    ticks = itertools.count()
    return lambda: next(ticks) * 0.1


class Recorder:
    """A MockTransport handler that records request bodies and replays one stream."""

    def __init__(
        self, body: bytes, status: int = 200, content_type: str = "text/event-stream"
    ) -> None:
        self.body = body
        self.status = status
        self.content_type = content_type
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(
            self.status, content=self.body, headers={"content-type": self.content_type}
        )

    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]


def test_usage_tokens_give_exact_rates() -> None:
    recorder = Recorder(sse(stream_events(usage=True)))
    report = run(
        LOCAL,
        prompts=2,
        max_tokens=64,
        warmup=0,
        transport=httpx.MockTransport(recorder),
        clock=fake_clock(),
    )

    # Clock readings per request: start 0.0, role 0.1, text 0.2-0.5, finish 0.6, usage 0.7,
    # end 0.8. So TTFT = 0.2 s and decode = (4 - 1) tokens / (0.5 - 0.2) s = 10 tokens/s.
    assert len(report["requests"]) == 2
    for row in report["requests"]:
        assert row["token_count_source"] == "usage"
        assert row["completion_tokens"] == 4
        assert row["streamed_chunks"] == 4
        assert row["ttft_s"] == pytest.approx(0.2)
        assert row["total_s"] == pytest.approx(0.8)
        assert row["generation_tokens_per_s"] == pytest.approx(10.0)
        assert row["end_to_end_tokens_per_s"] == pytest.approx(5.0)
        assert row["prompt_tokens"] == 21
        assert row["finish_reason"] == "length"
    summary = report["summary"]
    assert summary["generation_tokens_per_s"]["p50"] == pytest.approx(10.0)
    assert summary["generation_tokens_per_s"]["p95"] == pytest.approx(10.0)
    assert summary["ttft_s"]["p50"] == pytest.approx(0.2)
    assert summary["token_count_source"] == "usage"
    assert summary["estimated"] is False
    assert summary["requests_hit_max_tokens"] == 2

    # The request streams, asks for usage, sends max_tokens and names no model by default.
    for body in recorder.bodies():
        assert body["stream"] is True
        assert body["stream_options"] == {"include_usage": True}
        assert body["max_tokens"] == 64
        assert "model" not in body
    assert [b["messages"][0]["content"] for b in recorder.bodies()] == list(
        teacher_speed.PROMPTS[:2]
    )
    assert any("default_model" in note for note in report["notes"])


def test_without_usage_chunk_counts_are_labelled_estimated() -> None:
    recorder = Recorder(sse(stream_events(usage=False)))
    report = run(
        LOCAL, prompts=1, warmup=0, transport=httpx.MockTransport(recorder), clock=fake_clock()
    )

    row = report["requests"][0]
    assert row["token_count_source"] == "stream_chunks"
    assert row["completion_tokens"] == len(TEXT_CHUNKS)
    assert row["prompt_tokens"] is None
    assert report["summary"]["token_count_source"] == "stream_chunks"
    assert report["summary"]["estimated"] is True
    assert any(note.startswith("ESTIMATED") for note in report["notes"])


def test_warmup_is_sent_but_not_reported_and_model_is_passed() -> None:
    recorder = Recorder(sse(stream_events(usage=True, model="mlx-community/Qwen2.5-7B")))
    report = run(
        LOCAL,
        model="mlx-community/Qwen2.5-7B",
        prompts=3,
        warmup=1,
        transport=httpx.MockTransport(recorder),
        clock=fake_clock(),
    )

    bodies = recorder.bodies()
    assert len(bodies) == 4
    assert bodies[0]["messages"][0]["content"] == teacher_speed.WARMUP_PROMPT
    assert teacher_speed.WARMUP_PROMPT not in teacher_speed.PROMPTS
    assert all(body["model"] == "mlx-community/Qwen2.5-7B" for body in bodies)
    assert len(report["requests"]) == 3
    assert report["settings"]["warmup_requests"] == 1
    assert report["endpoint"]["model_reported"] == "mlx-community/Qwen2.5-7B"


def test_api_key_goes_in_the_bearer_header_and_not_in_the_report() -> None:
    recorder = Recorder(sse(stream_events(usage=True)))
    report = run(
        LOCAL,
        prompts=1,
        warmup=0,
        api_key="test-key-123",
        transport=httpx.MockTransport(recorder),
        clock=fake_clock(),
    )

    assert recorder.requests[0].headers["authorization"] == "Bearer test-key-123"
    assert "test-key-123" not in json.dumps(report)


def test_remote_url_is_refused_before_any_request() -> None:
    recorder = Recorder(sse(stream_events(usage=True)))
    with pytest.raises(TeacherSpeedError, match="allow-remote"):
        run("https://api.example.com/v1", transport=httpx.MockTransport(recorder))
    assert recorder.requests == []


def test_remote_url_runs_with_allow_remote() -> None:
    recorder = Recorder(sse(stream_events(usage=True)))
    report = run(
        "https://api.example.com/v1",
        prompts=1,
        warmup=0,
        allow_remote=True,
        transport=httpx.MockTransport(recorder),
        clock=fake_clock(),
    )
    assert report["endpoint"]["local"] is False
    assert str(recorder.requests[0].url) == "https://api.example.com/v1/chat/completions"


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://127.0.0.1:8080/v1", True),
        ("http://127.0.0.2:8080/v1", True),
        ("http://localhost:8080/v1", True),
        ("http://LOCALHOST:8080/v1", True),
        ("http://teacher.localhost:8080/v1", True),
        ("http://[::1]:8080/v1", True),
        ("http://192.168.1.20:8080/v1", False),
        ("http://100.101.102.103:8080/v1", False),
        ("https://nexus.tail35200a.ts.net/v1", False),
        ("https://api.openai.com/v1", False),
        ("http://localhost.example.com/v1", False),
    ],
)
def test_is_local_url(url: str, local: bool) -> None:
    assert is_local_url(url) is local


@pytest.mark.parametrize("url", ["ftp://127.0.0.1/v1", "127.0.0.1:8080/v1", "http:///v1"])
def test_malformed_url_is_refused(url: str) -> None:
    with pytest.raises(TeacherSpeedError, match="http"):
        run(url, allow_remote=True)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"prompts": 0}, "--prompts"),
        ({"prompts": len(teacher_speed.PROMPTS) + 1}, "--prompts"),
        ({"max_tokens": 1}, "--max-tokens"),
        ({"warmup": -1}, "--warmup"),
    ],
)
def test_bad_arguments_are_refused(kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(TeacherSpeedError, match=message):
        run(LOCAL, **kwargs)


def test_http_error_is_reported() -> None:
    recorder = Recorder(b'{"error": "model not found"}', status=404, content_type="text/plain")
    with pytest.raises(TeacherSpeedError, match="HTTP 404"):
        run(LOCAL, prompts=1, warmup=0, transport=httpx.MockTransport(recorder))


def test_non_streaming_answer_is_an_error() -> None:
    body = json.dumps({"choices": [{"message": {"content": "hi"}}]}).encode()
    recorder = Recorder(body, content_type="application/json")
    with pytest.raises(TeacherSpeedError, match="no 'data:' stream events"):
        run(LOCAL, prompts=1, warmup=0, transport=httpx.MockTransport(recorder))


def test_error_event_in_the_stream_is_an_error() -> None:
    recorder = Recorder(sse([{"error": {"message": "out of memory"}}]))
    with pytest.raises(TeacherSpeedError, match="out of memory"):
        run(LOCAL, prompts=1, warmup=0, transport=httpx.MockTransport(recorder))


def test_unreachable_endpoint_is_an_error() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(TeacherSpeedError, match="could not reach"):
        run(LOCAL, prompts=1, warmup=0, transport=httpx.MockTransport(refuse))


def test_percentile_interpolates_linearly() -> None:
    assert percentile([5.0, 1.0, 3.0, 2.0, 4.0], 50) == pytest.approx(3.0)
    assert percentile([1.0, 2.0, 3.0, 4.0, 5.0], 95) == pytest.approx(4.8)
    assert percentile([7.0], 95) == pytest.approx(7.0)
    assert percentile([], 50) is None


def test_main_prints_json_and_writes_out(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "results" / "speed.json"
    recorder = Recorder(sse(stream_events(usage=True)))
    code = teacher_speed.main(
        ["--prompts", "2", "--warmup", "0", "--out", str(out)],
        transport=httpx.MockTransport(recorder),
    )

    assert code == 0
    printed = json.loads(capsys.readouterr().out)
    written = json.loads(out.read_text(encoding="utf-8"))
    assert printed == written
    assert written["settings"]["prompts"] == 2
    assert written["settings"]["max_tokens"] == teacher_speed.DEFAULT_MAX_TOKENS
    assert written["endpoint"]["base_url"] == teacher_speed.DEFAULT_BASE_URL


def test_main_refuses_remote_with_exit_code_2(capsys: pytest.CaptureFixture[str]) -> None:
    code = teacher_speed.main(["--base-url", "https://api.example.com/v1"])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "allow-remote" in captured.err
