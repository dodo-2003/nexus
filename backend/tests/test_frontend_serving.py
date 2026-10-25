"""One-URL hosting: the API serves the built web UI without shadowing any API route.

What this file does: builds a fake ``vite build`` folder, points ``frontend_dist`` at it, and
checks the four behaviours the Hugging Face Space relies on: API paths still answer JSON, real
build files are served, client-side routes fall back to ``index.html``, and ``../`` tricks
cannot read files outside the build folder.
Proposal: plan section 6 (hosting). Connects: ``nexus.core.frontend.mount_frontend``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from nexus.config import Settings
from nexus.core.frontend import is_api_path, mount_frontend
from nexus.main import create_app

INDEX_HTML = "<!doctype html><div id=root>NEXUS</div>"


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    """A minimal stand-in for ``frontend/dist`` with one bundle and one public file."""
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text(INDEX_HTML)
    (root / "assets" / "app-1234.js").write_text("console.log('nexus')")
    (root / "favicon.svg").write_text("<svg/>")
    (tmp_path / "secret.txt").write_text("outside the build")
    return root


@pytest.fixture
async def web_client(settings: Settings, dist: Path) -> AsyncIterator[AsyncClient]:
    """An in-process client for an app that serves ``dist`` alongside the API."""
    app = create_app(settings.model_copy(update={"frontend_dist": dist}))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as ac,
    ):
        yield ac


async def test_api_routes_still_answer_json(web_client: AsyncClient) -> None:
    response = await web_client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


async def test_unknown_api_path_is_a_json_404_not_the_app(web_client: AsyncClient) -> None:
    response = await web_client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")


async def test_root_and_deep_links_return_index(web_client: AsyncClient) -> None:
    for path in ("/", "/training/abc123", "/playground"):
        response = await web_client.get(path)
        assert response.status_code == 200, path
        assert "NEXUS" in response.text
        assert response.headers["cache-control"] == "no-cache"


async def test_build_files_are_served(web_client: AsyncClient) -> None:
    bundle = await web_client.get("/assets/app-1234.js")
    assert bundle.status_code == 200
    assert "nexus" in bundle.text
    favicon = await web_client.get("/favicon.svg")
    assert favicon.text == "<svg/>"


async def test_parent_directory_tricks_cannot_escape_the_build(web_client: AsyncClient) -> None:
    response = await web_client.get("/%2e%2e/secret.txt")
    assert "outside the build" not in response.text


def test_missing_index_fails_loudly(tmp_path: Path, settings: Settings) -> None:
    empty = tmp_path / "empty-dist"
    empty.mkdir()
    with pytest.raises(FileNotFoundError):
        mount_frontend(create_app(settings), empty)


def test_is_api_path() -> None:
    assert is_api_path("api/v1/health")
    assert is_api_path("v1/chat/completions")
    assert is_api_path("openapi.json")
    assert not is_api_path("training/abc")
    assert not is_api_path("apiary")
