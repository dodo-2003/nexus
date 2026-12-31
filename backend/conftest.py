"""Shared pytest fixtures: test settings, the app, an async HTTP client, and helpers.

What this file does: builds a NEXUS app in ``env=test`` mode with a temporary data directory
and database, so tests never touch the developer's real state. The mock backend runs with zero
sleep per training step.
Proposal: all modules. Connects: every test uses ``client`` (httpx against the ASGI app) or
``settings``; backend-specific tests use the ``mlx`` / ``torch`` markers and skip when the
backend is not installed.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("NEXUS_MOCK_STEP_SECONDS", "0")

from nexus.config import Settings
from nexus.main import create_app
from nexus.ml.backends.select import available_backends


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Skip ``mlx`` / ``torch`` marked tests when that backend cannot import."""
    available = available_backends()
    for item in items:
        for name in ("mlx", "torch"):
            if item.get_closest_marker(name) and not available[name]:
                item.add_marker(pytest.mark.skip(reason=f"{name} backend not installed"))


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings for tests: temp data dir, SQLite file inside it, mock backend, lazy model.

    The M9 sandbox is pinned to the subprocess executor, so a Mac or CI runner with Docker
    running behaves like one without it (the container tests opt in with NEXUS_TEST_DOCKER=1).
    """
    return Settings(
        env="test",
        data_dir=tmp_path / "data",
        db_url=f"sqlite:///{tmp_path / 'test.db'}",
        backend="mock",
        load_model_on_startup=False,
        cors_origins=["http://testserver"],
        demo_api_key=None,
        sandbox_isolation="subprocess",
    )


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    """A fresh application wired to the test settings."""
    return create_app(settings)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """An httpx client that talks to the app in-process, running the lifespan events."""
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as ac,
    ):
        yield ac
