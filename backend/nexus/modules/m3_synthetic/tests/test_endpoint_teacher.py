"""The M3 'endpoint' teacher through the real OpenAICompatibleClient, with httpx mocked."""

from __future__ import annotations

import json
import logging
import random
import re
import string
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from nexus.config import Settings
from nexus.core.errors import ForbiddenError, InvalidInputError, UpstreamError
from nexus.core.jobs import JobCancelled, JobContext, JobRunner
from nexus.core.settings_store import SettingsStore
from nexus.db.engine import SessionFactory, init_db
from nexus.db.models.tasks import Task, TaskExample
from nexus.main import create_app
from nexus.ml.backends.base import GenerationResult
from nexus.modules.m3_synthetic import service as m3
from nexus.modules.m3_synthetic.schemas import GenerateIn
from nexus.modules.m3_synthetic.service import SyntheticService
from nexus.modules.m3_synthetic.teacher import plan_shots
from nexus.modules.m6_dispatcher import cloud as cloudmod
from nexus.modules.m6_dispatcher.cloud import OpenAICompatibleClient

SECRET = "sk-teacher-SECRET-never-stored-0123456789"
LOOPBACK = "http://127.0.0.1:8080/v1"
TAILSCALE = "http://100.101.102.103:8080/v1"
CLOUD = "https://teacher.example.com/v1"
MODEL = "mlx-community/Qwen2.5-7B-Instruct-4bit"
SERVED = "qwen2.5-7b-instruct-q4-served"  # what a server may report instead of MODEL
LABELS = ["billing", "bug", "account", "howto"]
TARGETS_RE = re.compile(r"in this order: (.*?)\. Each OUTPUT")


# --- helpers -------------------------------------------------------------------------------


class Ctx:
    """A stand-in job context that records logs and can be cancelled."""

    def __init__(self) -> None:
        self.logs: list[str] = []
        self.cancel = False

    def check_cancelled(self) -> None:
        if self.cancel:
            raise JobCancelled("job")

    def log(self, line: str) -> None:
        self.logs.append(line)

    def progress(self, fraction: float, message: str = "") -> None:
        self.check_cancelled()


def _ctx(ctx: Ctx) -> JobContext:
    return cast(JobContext, ctx)


def _reply(status: int = 200, payload: Any = None, *, raw: bytes | None = None) -> httpx.Response:
    """A streamed response, so httpx sets ``elapsed`` as it does for a real server."""
    body = raw if raw is not None else json.dumps(payload).encode()
    return httpx.Response(
        status, headers={"content-type": "application/json"}, stream=httpx.ByteStream(body)
    )


def _words(rng: random.Random, n: int) -> str:
    return " ".join("".join(rng.choices(string.ascii_lowercase, k=7)) for _ in range(n))


def teacher_reply(
    request: httpx.Request, rng: random.Random, served: str = MODEL
) -> httpx.Response:
    """A teacher that answers the batch it was asked for: one block per target label."""
    user = json.loads(request.content)["messages"][-1]["content"]
    found = TARGETS_RE.search(user)
    targets = found.group(1).split(", ") if found else ["free text"] * 8
    text = "\n\n".join(f"INPUT: {_words(rng, 6)}\nOUTPUT: {label}" for label in targets)
    return _reply(
        200,
        {
            "model": served,
            "choices": [{"message": {"content": text}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 40},
        },
    )


class FakeTeacherServer:
    """Routes ``OpenAICompatibleClient``'s ``httpx.Client`` to a handler and records traffic."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        self.handler = handler
        self.requests: list[httpx.Request] = []
        self.timeouts: list[Any] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)

    def user_messages(self) -> list[str]:
        return [json.loads(r.content)["messages"][-1]["content"] for r in self.requests]


@pytest.fixture
def serve(monkeypatch: pytest.MonkeyPatch) -> Callable[..., FakeTeacherServer]:
    """Install a fake teacher server; returns a function taking the request handler."""
    real_client = httpx.Client

    def install(handler: Callable[[httpx.Request], httpx.Response]) -> FakeTeacherServer:
        server = FakeTeacherServer(handler)

        def client_factory(*args: Any, **kwargs: Any) -> httpx.Client:
            server.timeouts.append(kwargs.get("timeout"))
            return real_client(*args, transport=httpx.MockTransport(server), **kwargs)

        monkeypatch.setattr(cloudmod.httpx, "Client", client_factory)
        return server

    return install


def good_teacher(served: str = MODEL) -> Callable[[httpx.Request], httpx.Response]:
    rng = random.Random(0)
    return lambda request: teacher_reply(request, rng, served)


def flaky(
    failures: list[Callable[[], httpx.Response]],
) -> Callable[[httpx.Request], httpx.Response]:
    """Fail with each of ``failures`` in turn, then answer like a good teacher."""
    good = good_teacher()

    def handler(request: httpx.Request) -> httpx.Response:
        if failures:
            return failures.pop(0)()
        return good(request)

    return handler


@pytest.fixture
def sessions() -> Iterator[SessionFactory]:
    engine, factory = init_db("sqlite://", create_all=True)
    try:
        yield factory
    finally:
        engine.dispose()


@pytest.fixture
def sleeps() -> list[float]:
    return []


def _svc(
    sessions: SessionFactory,
    tmp_path: Path,
    sleeps: list[float],
    *,
    url: str | None = LOOPBACK,
    key: str | None = None,
    model: str | None = MODEL,
) -> SyntheticService:
    return SyntheticService(
        sessions,
        None,
        tmp_path,
        teacher_base_url=url,
        teacher_model=model,
        teacher_api_key=key,
        teacher_timeout_s=123.0,
        sleep=sleeps.append,
    )


def _generate(
    svc: SyntheticService,
    ctx: Ctx | None = None,
    *,
    seeds: list[tuple[str, str]] | None = None,
    target_size: int = 5,
    labels: list[str] | None = None,
) -> tuple[list[Any], dict[str, Any]]:
    """One endpoint generation (target 5 = 6 wanted = one call to a good teacher)."""
    return svc._generate(
        _ctx(ctx or Ctx()),
        spec={},
        seeds=seeds or [(f"seed {label} message", label) for label in LABELS],
        body=GenerateIn(task_id="t", target_size=target_size, teacher="endpoint"),
        task_type="classify",
        output_schema={"labels": labels or LABELS},
    )


def _usage_logged(ctx: Ctx) -> dict[str, int]:
    """The ``teacher_usage`` JSON of the loop's last log line."""
    assert ctx.logs[-1].startswith(m3.USAGE_LOG_PREFIX), ctx.logs[-1]
    return json.loads(ctx.logs[-1].removeprefix(m3.USAGE_LOG_PREFIX))


def _add_task(sessions: SessionFactory) -> str:
    with sessions() as session:
        task = Task(name="Tickets", slug="tickets", task_type="classify")
        task.output_schema = {"labels": LABELS}
        session.add(task)
        session.flush()
        for label in LABELS:
            session.add(TaskExample(task_id=task.id, input=f"a {label} question", output=label))
        session.commit()
        return task.id


def _files_containing(root: Path, needle: str) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file() and needle.encode() in p.read_bytes()]


class NoRunner:
    """A job runner that must never be reached (the checks refuse first)."""

    def create(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a job was created")


# --- configuration and keys ----------------------------------------------------------------


def test_unconfigured_endpoint_names_the_settings(sessions, tmp_path, sleeps) -> None:
    svc = _svc(sessions, tmp_path, sleeps, url=None, model=None)
    with pytest.raises(InvalidInputError, match="NEXUS_TEACHER_BASE_URL"):
        svc._teacher_client()
    bad = _svc(sessions, tmp_path, sleeps, url="127.0.0.1:8080/v1")
    with pytest.raises(InvalidInputError, match="http"):
        bad._teacher_client()
    userinfo = _svc(sessions, tmp_path, sleeps, url="https://me:pw@teacher.example.com/v1")
    with pytest.raises(InvalidInputError, match="NEXUS_TEACHER_API_KEY"):
        userinfo._teacher_client()


def test_teacher_host_is_scheme_host_and_port_only() -> None:
    assert m3._url_host("https://me:pw@Teacher.Example.com:8443/v1?x=1") == (
        "https://teacher.example.com:8443"
    )
    assert m3._url_host("http://[::1]:8080/v1") == "http://[::1]:8080"
    assert m3._url_host("http://127.0.0.1/v1/") == "http://127.0.0.1"
    assert m3._url_host("not a url") is None


def test_keyless_loopback_teacher_works(serve, sessions, tmp_path, sleeps) -> None:
    server = serve(good_teacher())
    candidates, fields = _generate(_svc(sessions, tmp_path, sleeps, key=None))
    assert len(candidates) == 8 and len(server.requests) == 1
    # main's client requires a key; the placeholder makes a keyless mlx_lm.server work.
    auth = server.requests[0].headers["authorization"]
    assert auth == f"Bearer {m3.LOOPBACK_PLACEHOLDER_KEY}"
    assert m3.LOOPBACK_PLACEHOLDER_KEY not in json.dumps(fields)
    assert fields["teacher_off_machine"] is False
    assert fields["teacher_host"] == "http://127.0.0.1:8080"
    for url in ("http://localhost:8080/v1", "http://[::1]:8080/v1", "http://127.0.0.2/v1"):
        _svc(sessions, tmp_path, sleeps, url=url)._teacher_client()  # no key needed


def test_bearer_key_and_timeout_are_sent(serve, sessions, tmp_path, sleeps) -> None:
    server = serve(good_teacher(served=SERVED))
    _, fields = _generate(_svc(sessions, tmp_path, sleeps, url=CLOUD, key=SECRET))
    request = server.requests[0]
    assert request.headers["authorization"] == f"Bearer {SECRET}"
    assert str(request.url) == "https://teacher.example.com/v1/chat/completions"
    assert json.loads(request.content)["model"] == MODEL
    assert server.timeouts == [123.0]
    # What was asked for and what the server says it ran are reported apart.
    assert fields["teacher_model"] == MODEL and fields["teacher_model_served"] == SERVED


@pytest.mark.parametrize("url", [TAILSCALE, CLOUD, "http://192.168.1.20:8080/v1"])
def test_off_machine_without_key_refused_before_any_request(
    serve, sessions, tmp_path, sleeps, url
) -> None:
    server = serve(good_teacher())
    task_id = _add_task(sessions)
    svc = _svc(sessions, tmp_path, sleeps, url=url, key=None)
    body = GenerateIn(task_id=task_id, teacher="endpoint")
    with pytest.raises(InvalidInputError, match="NEXUS_TEACHER_API_KEY") as exc:
        svc.start(cast(JobRunner, NoRunner()), body)
    assert "placeholder" in exc.value.message
    with pytest.raises(InvalidInputError, match="NEXUS_TEACHER_API_KEY"):
        svc._teacher_client()
    assert server.requests == [] and sleeps == []


# --- retries -------------------------------------------------------------------------------


def test_503_is_retried_with_backoff(serve, sessions, tmp_path, sleeps) -> None:
    server = serve(flaky([lambda: _reply(503, {"error": "busy"})] * 2))
    candidates, fields = _generate(_svc(sessions, tmp_path, sleeps))
    assert len(candidates) == 8
    assert len(server.requests) == 3 and sleeps == [1.0, 2.0]
    assert fields["teacher_usage"]["calls"] == 1
    assert fields["teacher_usage"]["attempts"] == 3


def test_503_gives_up_after_three_retries(serve, sessions, tmp_path, sleeps) -> None:
    server = serve(lambda request: _reply(503, {"error": "busy"}))
    with pytest.raises(UpstreamError, match="failed after 4 attempt") as exc:
        _generate(_svc(sessions, tmp_path, sleeps))
    assert len(server.requests) == 1 + m3.TEACHER_RETRIES
    assert sleeps == [1.0, 2.0, 4.0]
    assert exc.value.detail["status"] == 503
    assert exc.value.detail["teacher_host"] == "http://127.0.0.1:8080"


def test_a_failed_job_still_records_what_the_teacher_used(
    serve, sessions, tmp_path, sleeps
) -> None:
    good = good_teacher()
    server = serve(lambda r: good(r) if not server.requests[:-1] else _reply(503, {"e": "busy"}))
    ctx = Ctx()
    with pytest.raises(UpstreamError, match="failed after 4 attempt") as exc:
        _generate(_svc(sessions, tmp_path, sleeps), ctx, target_size=10)  # 12 wanted: 2 calls
    spent = {
        "calls": 2,
        "attempts": 5,
        "requested_blocks": 16,
        "parsed_blocks": 8,
        "tokens_in": 100,
        "tokens_out": 40,
    }
    assert exc.value.detail["teacher_usage"] == spent
    assert _usage_logged(ctx) == spent  # the job log keeps it after the job fails
    assert any(line.endswith("100 tokens in, 40 out") for line in ctx.logs)


@pytest.mark.parametrize(("status", "hint"), [(401, "NEXUS_TEACHER_API_KEY"), (404, "/v1")])
def test_permanent_errors_are_not_retried(serve, sessions, tmp_path, sleeps, status, hint) -> None:
    server = serve(lambda request: _reply(status, {"error": "no"}))
    with pytest.raises(UpstreamError, match=hint) as exc:
        _generate(_svc(sessions, tmp_path, sleeps, url=CLOUD, key=SECRET))
    assert len(server.requests) == 1 and sleeps == []
    assert SECRET not in exc.value.message and SECRET not in json.dumps(exc.value.detail)


@pytest.mark.parametrize(
    "malformed",
    [
        lambda: _reply(200, {"error": "overloaded"}),
        lambda: _reply(200, {"choices": []}),
        lambda: _reply(200, raw=b"<html>gateway</html>"),
    ],
    ids=["no-choices", "empty-choices", "not-json"],
)
def test_malformed_200_is_retried(serve, sessions, tmp_path, sleeps, malformed) -> None:
    server = serve(flaky([malformed]))
    candidates, _ = _generate(_svc(sessions, tmp_path, sleeps))
    assert len(candidates) == 8 and len(server.requests) == 2 and sleeps == [1.0]


def test_transport_error_is_retried(serve, sessions, tmp_path, sleeps) -> None:
    def refuse() -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    server = serve(flaky([refuse]))
    candidates, _ = _generate(_svc(sessions, tmp_path, sleeps))
    assert len(candidates) == 8 and len(server.requests) == 2 and sleeps == [1.0]


def test_cloud_client_labels_its_errors(serve) -> None:
    client = OpenAICompatibleClient(base_url=LOOPBACK, api_key="k", model=MODEL, prices={})
    serve(lambda request: _reply(429, {"error": "slow down"}))
    with pytest.raises(UpstreamError) as exc:
        client.complete([], max_tokens=5, temperature=0)
    assert exc.value.detail["status"] == 429
    serve(lambda request: _reply(200, {"choices": [{}]}))
    with pytest.raises(UpstreamError, match="malformed") as exc:
        client.complete([], max_tokens=5, temperature=0)
    assert exc.value.detail == {"malformed": True}


def test_config_errors_are_never_retried() -> None:
    assert not m3._retryable(UpstreamError("cloud escalation needs cloud_api_key in Settings"))
    for detail in ({"transport": True}, {"malformed": True}, {"status": 408}, {"status": 409}):
        assert m3._retryable(UpstreamError("x", detail=detail))
    assert m3._retryable(UpstreamError("x", detail={"status": 429}))
    assert m3._retryable(UpstreamError("x", detail={"status": 502}))
    for status in (400, 401, 403, 404, 422):
        assert not m3._retryable(UpstreamError("x", detail={"status": status}))


def test_cancel_between_attempts(serve, sessions, tmp_path) -> None:
    server = serve(lambda request: _reply(503, {"error": "busy"}))
    ctx = Ctx()
    waited: list[float] = []

    def sleep(seconds: float) -> None:  # the user cancels while the job waits to retry
        waited.append(seconds)
        ctx.cancel = True

    svc = SyntheticService(
        sessions, None, tmp_path, teacher_base_url=LOOPBACK, teacher_model=MODEL, sleep=sleep
    )
    with pytest.raises(JobCancelled):
        _generate(svc, ctx)
    assert len(server.requests) == 1 and waited == [1.0]
    assert _usage_logged(ctx)["attempts"] == 1  # a cancelled job records its spend too


# --- privacy -------------------------------------------------------------------------------


def test_hard_local_refuses_an_off_machine_teacher(serve, sessions, tmp_path, sleeps) -> None:
    server = serve(good_teacher())
    task_id = _add_task(sessions)
    with sessions() as session:
        SettingsStore(session).set("hard_local", True)
        session.commit()
    svc = _svc(sessions, tmp_path, sleeps, url=TAILSCALE, key="placeholder")
    with pytest.raises(ForbiddenError, match="hard_local"):
        svc.start(cast(JobRunner, NoRunner()), GenerateIn(task_id=task_id, teacher="endpoint"))
    assert server.requests == []
    with sessions() as session:  # a teacher on this machine is still allowed
        _svc(sessions, tmp_path, sleeps, url=LOOPBACK)._check_endpoint(session)


def test_run_checks_hard_local_again_when_the_job_starts(serve, sessions, tmp_path, sleeps) -> None:
    server = serve(good_teacher())
    task_id = _add_task(sessions)
    svc = _svc(sessions, tmp_path, sleeps, url=TAILSCALE, key="placeholder")
    body = GenerateIn(task_id=task_id, teacher="endpoint")
    with sessions() as session:  # start() passed; then hard_local is turned on
        svc._check_endpoint(session)
        SettingsStore(session).set("hard_local", True)
        session.commit()
    with pytest.raises(ForbiddenError, match="hard_local"):
        svc.run(_ctx(Ctx()), body, "job-1")
    assert server.requests == []


PAY = "Pay with Apple Pay"  # M7's name heuristic turns it into "Pay with <NAME>"


def test_off_machine_run_scrubs_seed_pii_before_sending(serve, sessions, tmp_path, sleeps) -> None:
    seeds = [
        ("refund me, write to jane.doe@example.com", "billing"),
        ("the app crashes on start", "bug"),
        ("call me on +44 20 7946 0958 about my login", "account"),
        ("how do I export to CSV", "howto"),
        ("I added my card to Apple Pay but it fails", PAY),
    ]
    labels = [*LABELS, PAY]
    server = serve(good_teacher())
    svc = _svc(sessions, tmp_path, sleeps, url=CLOUD, key=SECRET)
    _, fields = _generate(svc, seeds=seeds, labels=labels)
    sent = "\n".join(server.user_messages())
    assert "jane.doe@example.com" not in sent and "7946" not in sent
    assert "write to <EMAIL>" in sent and "<PHONE>" in sent
    # A label is not scrubbed, even one M7 would change; the product name in an input is.
    assert "OUTPUT: billing" in sent and f"OUTPUT: {PAY}\n" in sent
    assert "I added my card to <NAME> but it fails" in sent
    assert fields["teacher_privacy"] == {"seed_entities_redacted": 3, "seeds_sent": 5}

    local = serve(good_teacher())  # on this machine the data stays here: no scrub
    _, fields = _generate(
        _svc(sessions, tmp_path, sleeps, url=LOOPBACK), seeds=seeds, labels=labels
    )
    assert "jane.doe@example.com" in "\n".join(local.user_messages())
    assert fields["teacher_privacy"] == {"seed_entities_redacted": 0, "seeds_sent": 5}


def test_privacy_counts_only_the_seeds_actually_shown(serve, sessions, tmp_path, sleeps) -> None:
    seeds = [(f"question {j} about {label}", label) for label in LABELS for j in range(3)]
    plan = plan_shots(seeds, call=1, seed=GenerateIn(task_id="t").seed, labels=LABELS, k=8)
    hidden = next(i for i in range(len(seeds)) if i not in plan.indices)
    svc = _svc(sessions, tmp_path, sleeps, url=CLOUD, key=SECRET)

    with_pii = list(seeds)  # the email is in a seed that call 1 does not show
    with_pii[hidden] = ("write to jane.doe@example.com", seeds[hidden][1])
    server = serve(good_teacher())
    _, fields = _generate(svc, seeds=with_pii)  # 6 wanted: one call of 8 shots out of 12
    assert len(server.requests) == 1
    assert fields["teacher_privacy"] == {"seed_entities_redacted": 0, "seeds_sent": 8}

    with_pii = list(seeds)  # now the email is in a seed that is shown
    with_pii[plan.indices[0]] = ("write to jane.doe@example.com", seeds[plan.indices[0]][1])
    server = serve(good_teacher())
    _, fields = _generate(svc, seeds=with_pii)
    assert "write to <EMAIL>" in "\n".join(server.user_messages())
    assert fields["teacher_privacy"] == {"seed_entities_redacted": 1, "seeds_sent": 8}


# --- the shared loop -----------------------------------------------------------------------


def test_loop_counts_only_format_valid_candidates(serve, sessions, tmp_path, sleeps) -> None:
    def half_invalid(request: httpx.Request) -> httpx.Response:
        rng = random.Random(len(server.requests))
        text = "\n\n".join(
            f"INPUT: {_words(rng, 5)}\nOUTPUT: {'billing' if j % 2 else 'not_a_label'}"
            for j in range(8)
        )
        return _reply(200, {"choices": [{"message": {"content": text}}]})

    server = serve(half_invalid)
    candidates, fields = _generate(_svc(sessions, tmp_path, sleeps), target_size=10)
    usage = fields["teacher_usage"]
    # wanted = 12 format-valid; 4 per call -> 3 calls; all 24 parsed blocks are returned.
    assert usage["calls"] == 3 and len(server.requests) == 3
    assert usage["requested_blocks"] == 24 and usage["parsed_blocks"] == 24
    assert len(candidates) == 24 and sum(c.output == "not_a_label" for c in candidates) == 12
    assert usage["tokens_in"] == 0  # this server reports no usage
    assert fields["teacher_model_served"] == MODEL  # M6's client falls back to the configured name


def test_local_teacher_shares_the_loop(sessions, tmp_path) -> None:
    class Backend:  # a real (non-template) backend: no synthesize_examples
        pass

    class FakeRuntime:
        backend = Backend()
        backend_name = "mlx"

        def __init__(self) -> None:
            self.prompts: list[str] = []
            self.rng = random.Random(3)

        def generate(self, messages: list[Any], **kwargs: Any) -> GenerationResult:
            self.prompts.append(messages[-1].content)
            found = TARGETS_RE.search(messages[-1].content)
            assert found is not None
            text = "\n\n".join(
                f"INPUT: {_words(self.rng, 5)}\nOUTPUT: {label}"
                for label in found.group(1).split(", ")
            )
            return GenerationResult(text=text, prompt_tokens=50, completion_tokens=20)

    runtime = FakeRuntime()
    svc = SyntheticService(sessions, cast(Any, runtime), tmp_path)
    labels = [f"label_{i:02d}" for i in range(20)]
    seeds = [(f"question {j} on {label}", label) for label in labels for j in range(3)]
    candidates, fields = svc._generate(
        _ctx(Ctx()),
        spec={},
        seeds=seeds,
        body=GenerateIn(task_id="t", target_size=20, teacher="local"),
        task_type="classify",
        output_schema={"labels": labels},
    )
    assert len(runtime.prompts) == 4 and len(candidates) == 32  # wanted 25 -> 4 calls of 8
    shown = {label for p in runtime.prompts for label in TARGETS_RE.findall(p)[0].split(", ")}
    assert shown == set(labels)  # ceil(20 / 8) = 3 calls already cover every label
    assert fields["backend"] == "mlx" and fields["teacher_host"] is None
    assert fields["teacher_usage"] == {
        "calls": 4,
        "attempts": 4,
        "requested_blocks": 32,
        "parsed_blocks": 32,
        "tokens_in": 200,
        "tokens_out": 80,
    }


# --- through the API -----------------------------------------------------------------------


@asynccontextmanager
async def _serve_app(settings: Settings) -> AsyncIterator[tuple[FastAPI, AsyncClient]]:
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        yield app, client


async def _blueprint_task(client: AsyncClient) -> str:
    examples = [
        ("My invoice shows a double charge this month", "billing"),
        ("Refund please, reply to jane.doe@example.com", "billing"),
        ("The app crashes every time I open settings", "bug"),
        ("Error 500 when I try to save a document", "bug"),
        ("I cannot log in to my account anymore", "account"),
        ("Please reset my password, I lost it", "account"),
        ("How do I export my data to CSV", "howto"),
        ("Where is the setting to change my language", "howto"),
    ]
    response = await client.post(
        "/api/v1/tasks/blueprint",
        json={
            "name": "Support ticket classifier",
            "objective": "Classify a customer support message into one category.",
            "task_type": "classify",
            "labels": LABELS,
            "examples": [{"input": i, "output": o} for i, o in examples],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["task"]["id"]


async def test_generate_endpoint_without_config_is_422(settings: Settings) -> None:
    unconfigured = settings.model_copy(
        update={"teacher_base_url": None, "teacher_model": None, "teacher_api_key": None}
    )
    async with _serve_app(unconfigured) as (_, client):
        task_id = await _blueprint_task(client)
        response = await client.post(
            "/api/v1/datasets/generate", json={"task_id": task_id, "teacher": "endpoint"}
        )
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_input"
    assert "NEXUS_TEACHER_BASE_URL" in response.json()["message"]


async def test_full_endpoint_job_reports_the_teacher_and_never_the_key(
    serve, settings: Settings, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    server = serve(good_teacher(served=SERVED))
    configured = settings.model_copy(
        update={
            "teacher_base_url": "https://teacher.example.com:8443/v1/",
            "teacher_model": MODEL,
            "teacher_api_key": SECRET,
            "teacher_timeout_s": 42.0,
        }
    )
    async with _serve_app(configured) as (app, client):
        task_id = await _blueprint_task(client)
        started = await client.post(
            "/api/v1/datasets/generate",
            json={"task_id": task_id, "teacher": "endpoint", "target_size": 16},
        )
        assert started.status_code == 202, started.text
        runner: JobRunner = app.state.job_runner
        job = await runner.wait(started.json()["id"])
        assert job.status == "succeeded", job.error
        assert job.result is not None
        dataset = (await client.get(f"/api/v1/datasets/{job.result['dataset_id']}")).json()
        job_json = (await client.get(f"/api/v1/jobs/{job.id}")).text
        held_out = (
            await client.get(f"/api/v1/tasks/{task_id}/examples", params={"split": "held_out"})
        ).json()

    report = dataset["health_report"]
    assert report["teacher"] == "endpoint" and report["backend"] == "endpoint"
    assert report["teacher_model"] == MODEL and report["teacher_model_served"] == SERVED
    assert report["teacher_host"] == "https://teacher.example.com:8443"  # no path
    assert report["teacher_off_machine"] is True and report["teacher_seeded"] is False
    usage = report["teacher_usage"]
    assert usage["calls"] == 3 and usage["attempts"] == 3  # wanted 20 -> 3 calls of 8
    assert usage["requested_blocks"] == 24 and usage["parsed_blocks"] == 24
    assert usage["tokens_in"] == 300 and usage["tokens_out"] == 120
    assert report["generated"] == usage["parsed_blocks"]
    email_held_out = any("jane.doe" in e["input"] for e in held_out)
    assert report["teacher_privacy"] == {
        "seed_entities_redacted": 0 if email_held_out else 1,
        "seeds_sent": report["seeds_used"],  # 8 shots a call show every one of these seeds
    }
    assert report["teacher_cost_usd"] is None and "bench runner" in report["teacher_cost_note"]
    meta = json.loads((Path(dataset["path"]) / "meta.json").read_text())
    for key in ("backend", "teacher_model", "teacher_model_served", "teacher_host"):
        assert meta[key] == report[key]
    for key in ("teacher_off_machine", "teacher_usage", "teacher_seeded", "teacher_privacy"):
        assert meta[key] == report[key]

    # The key went to the teacher, and nowhere else: not the API, the job, the files or logs.
    assert server.timeouts == [42.0] * 3
    assert {r.headers["authorization"] for r in server.requests} == {f"Bearer {SECRET}"}
    assert "jane.doe@example.com" not in "\n".join(server.user_messages())
    # The blueprint's generation prompt lists the labels once; M3 does not append them again.
    system = json.loads(server.requests[0].content)["messages"][0]["content"]
    assert system.count("howto") == 1 and "Allowed outputs" not in system
    assert SECRET not in json.dumps(dataset) and SECRET not in job_json
    assert SECRET not in caplog.text
    assert SECRET not in repr(configured)
    assert _files_containing(tmp_path, SECRET) == []  # database, dataset files, job logs


async def test_local_mock_run_reports_usage_and_null_endpoint_fields(
    client: AsyncClient, app: FastAPI
) -> None:
    task_id = await _blueprint_task(client)
    started = await client.post(
        "/api/v1/datasets/generate", json={"task_id": task_id, "target_size": 20}
    )
    assert started.status_code == 202
    runner: JobRunner = app.state.job_runner
    job = await runner.wait(started.json()["id"])
    assert job.status == "succeeded", job.error
    assert job.result is not None
    dataset = (await client.get(f"/api/v1/datasets/{job.result['dataset_id']}")).json()
    report = dataset["health_report"]
    assert report["backend"] == "mock"
    assert report["teacher_usage"] == {
        "calls": 1,
        "attempts": 1,
        "requested_blocks": 25,
        "parsed_blocks": report["generated"],
        "tokens_in": 0,
        "tokens_out": 0,
    }
    for key in ("teacher_model", "teacher_model_served", "teacher_host", "teacher_off_machine"):
        assert report[key] is None
    assert report["teacher_privacy"] is None and report["teacher_seeded"] is None
