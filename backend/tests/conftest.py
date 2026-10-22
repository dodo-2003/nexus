"""Shared pytest fixtures: test settings, the app, and an async HTTP client.

What this file does: builds a NEXUS app in ``env=test`` mode with a temporary data directory,
so tests never touch the developer's real database or models.
Proposal: all modules. Connects: every test uses ``client`` (httpx against the ASGI app).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from nexus.config import Settings
from nexus.main import create_app


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings for tests: temp data dir, SQLite file inside it, mock backend, no model load."""
    return Settings(
        env="test",
        data_dir=tmp_path / "data",
        db_url=f"sqlite:///{tmp_path / 'test.db'}",
        backend="mock",
        load_model_on_startup=False,
        cors_origins=["http://testserver"],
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
