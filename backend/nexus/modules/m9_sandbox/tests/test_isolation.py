"""M9 executor choice: NEXUS_SANDBOX_ISOLATION picks the container, the subprocess or a fallback."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient, Response

from nexus.config import Settings
from nexus.core.errors import SandboxUnavailableError
from nexus.main import create_app
from nexus.modules.m9_sandbox import executor, service
from nexus.modules.m9_sandbox.executor import CONTAINER_IMAGE, ExecutionResult, Isolation


class Executors:
    """Fake executors and Docker probes patched into the service; records what was called."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        docker: bool = True,
        image_present: bool = True,
        container_error: SandboxUnavailableError | None = None,
    ) -> None:
        self.calls: list[tuple[str, Any]] = []

        def container(
            code: str, language: str = "python", *, timeout_s: float, image: str
        ) -> ExecutionResult:
            self.calls.append(("container", image))
            if container_error is not None:
                raise container_error
            return _result("container")

        def subprocess_run(
            code: str, language: str = "python", *, timeout_s: float
        ) -> ExecutionResult:
            self.calls.append(("subprocess", None))
            return _result("subprocess")

        def image_probe(image: str) -> bool:
            self.calls.append(("image_probe", image))
            return image_present

        monkeypatch.setattr(service, "execute_in_container", container)
        monkeypatch.setattr(service, "execute", subprocess_run)
        monkeypatch.setattr(service, "docker_available", lambda: docker)
        monkeypatch.setattr(service, "container_image_present", image_probe)
        monkeypatch.setattr(
            service, "reset_docker_probes", lambda: self.calls.append(("reset", None))
        )


def _result(isolation: Isolation) -> ExecutionResult:
    return ExecutionResult(
        language="python",
        exit_code=0,
        stdout="ran\n",
        stderr="",
        duration_ms=1.0,
        timed_out=False,
        truncated=False,
        isolation=isolation,
    )


async def _run_in_lab(
    settings: Settings, **overrides: Any
) -> tuple[Response, list[dict[str, Any]]]:
    """Activate Lab Mode, run one snippet, and return the response and the audit rows."""
    app = create_app(settings.model_copy(update=overrides))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        lab = next(
            p for p in (await client.get("/api/v1/policies")).json() if p["name"] == "Lab Mode"
        )
        await client.post(f"/api/v1/policies/{lab['id']}/activate")
        response = await client.post("/api/v1/sandbox/execute", json={"code": "print('ran')"})
        audit = (await client.get("/api/v1/audit")).json()
    return response, audit


async def test_auto_uses_the_container_when_docker_and_the_image_are_there(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    fakes = Executors(monkeypatch)
    response, audit = await _run_in_lab(settings, sandbox_isolation="auto")
    assert response.status_code == 200, response.text
    assert response.json()["isolation"] == "container"
    assert fakes.calls == [("image_probe", CONTAINER_IMAGE), ("container", CONTAINER_IMAGE)]
    assert audit[0]["action"] == "sandbox.execute"
    assert audit[0]["payload"]["isolation"] == "container"


@pytest.mark.parametrize(("docker", "image_present"), [(False, True), (True, False)])
async def test_auto_uses_the_subprocess_without_docker_or_the_image(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, docker: bool, image_present: bool
) -> None:
    fakes = Executors(monkeypatch, docker=docker, image_present=image_present)
    response, audit = await _run_in_lab(settings, sandbox_isolation="auto")
    assert response.json()["isolation"] == "subprocess"
    assert ("subprocess", None) in fakes.calls
    assert not any(name == "container" for name, _ in fakes.calls)
    assert audit[0]["payload"]["isolation"] == "subprocess"


async def test_auto_falls_back_to_the_subprocess_when_the_container_fails(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    error = SandboxUnavailableError("docker daemon went away", detail={"reason": "docker_error"})
    fakes = Executors(monkeypatch, container_error=error)
    with caplog.at_level(logging.WARNING, logger=service.__name__):
        response, audit = await _run_in_lab(settings, sandbox_isolation="auto")
    assert response.status_code == 200
    assert response.json()["isolation"] == "subprocess"
    assert [name for name, _ in fakes.calls] == ["image_probe", "container", "reset", "subprocess"]
    assert "falling back to the subprocess" in caplog.text and "went away" in caplog.text
    assert audit[0]["payload"]["isolation"] == "subprocess"


async def test_container_mode_never_falls_back_and_audits_the_failure(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = SandboxUnavailableError("no such image", detail={"reason": "docker_error"})
    fakes = Executors(monkeypatch, container_error=error)
    response, audit = await _run_in_lab(settings, sandbox_isolation="container")
    assert response.status_code == 503
    assert response.json()["code"] == "sandbox_unavailable"
    assert fakes.calls == [("container", CONTAINER_IMAGE)]  # no probe, no subprocess
    assert audit[0]["action"] == "sandbox.unavailable"
    assert audit[0]["payload"]["isolation_setting"] == "container"
    assert audit[0]["payload"]["reason"] == "docker_error"


async def test_container_mode_503_keeps_dockers_own_words_out_of_the_response(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The real container executor with Docker 29's daemon-down output (exit 1, a host path)."""
    said = (
        "Cannot connect to the Docker daemon at unix:///Users/someone/.docker/run/docker.sock. "
        "Is the docker daemon running?\n"
    )

    def docker_down(cmd: list[str], **_kwargs: Any) -> tuple[int, str, str, bool, bool]:
        assert cmd[:2] == ["docker", "run"]
        return 1, "", said, False, False

    monkeypatch.setattr(executor, "_run_capped", docker_down)
    with caplog.at_level(logging.WARNING, logger=executor.__name__):
        response, audit = await _run_in_lab(settings, sandbox_isolation="container")
    assert response.status_code == 503
    body = response.json()
    assert body["code"] == "sandbox_unavailable"
    assert body["detail"]["reason"] == "daemon_unreachable"
    assert "daemon is not reachable" in body["message"]
    assert "unix://" not in response.text and "/Users/" not in response.text
    assert "/Users/someone/.docker/run/docker.sock" in caplog.text  # the operator still sees it
    assert audit[0]["action"] == "sandbox.unavailable"
    assert audit[0]["payload"]["reason"] == "daemon_unreachable"


async def test_container_mode_reports_container_isolation(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    Executors(monkeypatch)
    response, audit = await _run_in_lab(settings, sandbox_isolation="container")
    assert response.json()["isolation"] == "container"
    assert audit[0]["payload"]["isolation"] == "container"


async def test_subprocess_mode_ignores_docker(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    fakes = Executors(monkeypatch)
    response, audit = await _run_in_lab(settings, sandbox_isolation="subprocess")
    assert response.json()["isolation"] == "subprocess"
    assert fakes.calls == [("subprocess", None)]
    assert audit[0]["payload"]["isolation"] == "subprocess"


async def test_sandbox_image_setting_overrides_the_pinned_image(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    fakes = Executors(monkeypatch)
    custom = "registry.example/python@sha256:" + "0" * 64
    response, _ = await _run_in_lab(settings, sandbox_isolation="auto", sandbox_image=custom)
    assert response.json()["isolation"] == "container"
    assert fakes.calls == [("image_probe", custom), ("container", custom)]
