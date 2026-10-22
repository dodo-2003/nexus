"""The SSE endpoint streams a mock job from first progress to completion."""

import json

from fastapi import FastAPI
from httpx import AsyncClient
from nexus.core.jobs import JobRunner


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for frame in text.strip().split("\n\n"):
        lines = frame.splitlines()
        if not lines or lines[0].startswith(":"):
            continue
        event_type = lines[0].removeprefix("event: ")
        data = json.loads(lines[1].removeprefix("data: "))
        events.append((event_type, data))
    return events


async def test_sse_streams_progress_then_done(client: AsyncClient) -> None:
    created = (
        await client.post("/api/v1/jobs/mock", json={"steps": 4, "step_seconds": 0.01})
    ).json()
    async with client.stream("GET", f"/api/v1/jobs/{created['id']}/events") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        body = (await response.aread()).decode()
    events = _parse_sse(body)
    types = [t for t, _ in events]
    assert types[-1] == "done"
    assert "log" in types
    progress = [d["data"]["progress"] for t, d in events if t == "progress"]
    assert progress[-1] == 1.0
    assert events[-1][1]["data"]["result"] == {"steps": 4}


async def test_sse_replays_history_for_late_subscribers(client: AsyncClient, app: FastAPI) -> None:
    created = (await client.post("/api/v1/jobs/mock", json={"steps": 2, "step_seconds": 0})).json()
    runner: JobRunner = app.state.job_runner
    await runner.wait(created["id"])
    async with client.stream("GET", f"/api/v1/jobs/{created['id']}/events") as response:
        body = (await response.aread()).decode()
    types = [t for t, _ in _parse_sse(body)]
    assert types.count("done") == 1 and types[-1] == "done"
    assert types.count("progress") >= 2


async def test_sse_after_restart_synthesises_terminal_event(
    client: AsyncClient, app: FastAPI
) -> None:
    created = (await client.post("/api/v1/jobs/mock", json={"steps": 1, "step_seconds": 0})).json()
    runner: JobRunner = app.state.job_runner
    await runner.wait(created["id"])
    runner.bus.forget(created["id"])  # as if the API had restarted
    async with client.stream("GET", f"/api/v1/jobs/{created['id']}/events") as response:
        body = (await response.aread()).decode()
    events = _parse_sse(body)
    assert [t for t, _ in events] == ["done"]
    assert events[0][1]["data"]["status"] == "succeeded"


async def test_sse_unknown_job_is_404(client: AsyncClient) -> None:
    response = await client.get("/api/v1/jobs/does-not-exist/events")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
