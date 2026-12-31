"""The demo API-key gate: mutating calls need the key, reads and chat stay open."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from nexus.config import Settings
from nexus.main import create_app


@pytest.fixture
async def gated_client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
    settings = Settings(
        env="test",
        data_dir=tmp_path / "data",
        db_url=f"sqlite:///{tmp_path / 'test.db'}",
        backend="mock",
        load_model_on_startup=False,
        demo_mode=True,
        demo_api_key="secret-demo-key",
        sandbox_isolation="subprocess",
    )
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as ac,
    ):
        yield ac


async def test_reads_are_open(gated_client: AsyncClient) -> None:
    response = await gated_client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["demo_mode"] is True


async def test_mutation_without_key_is_401(gated_client: AsyncClient) -> None:
    response = await gated_client.post("/api/v1/jobs/mock", json={"steps": 1, "step_seconds": 0})
    assert response.status_code == 401
    assert response.json()["code"] == "api_key_required"


async def test_mutation_with_key_passes(gated_client: AsyncClient) -> None:
    response = await gated_client.post(
        "/api/v1/jobs/mock",
        json={"steps": 1, "step_seconds": 0},
        headers={"X-API-Key": "secret-demo-key"},
    )
    assert response.status_code == 200


async def test_chat_is_exempt(gated_client: AsyncClient) -> None:
    response = await gated_client.post(
        "/v1/chat/completions",
        json={"model": "generalist", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert response.status_code == 200
