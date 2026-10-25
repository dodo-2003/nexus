"""Serve the built web UI from the API process, so one URL hosts the whole app.

What this file does: when ``NEXUS_FRONTEND_DIST`` points at a ``vite build`` output folder,
``mount_frontend`` makes the API answer browser requests too. Real files (JavaScript, CSS,
images, the favicon) are returned as they are. Any other path that is not an API path returns
``index.html``, so React Router can open deep links such as ``/training/<id>`` directly.
Proposal: plan section 6 (hosting). This is what the free Hugging Face Space uses: the app and
the API share one origin, so the browser never needs CORS and the frontend needs no API URL.
Connects: ``nexus.main.create_app`` calls ``mount_frontend`` after every API router is included,
so API routes always match first. Locally (``make dev``) this stays off and Vite serves the UI.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from nexus.core.errors import NotFoundError

# First path segments that belong to the API. A typo under these must stay a JSON 404 rather
# than quietly returning the web app's HTML, which would confuse API clients and tests.
API_SEGMENTS = frozenset({"api", "v1", "proxy", "openapi.json", "docs", "redoc"})


def is_api_path(path: str) -> bool:
    """Return True when ``path`` (without the leading slash) belongs to the API.

    Args:
        path: The request path as captured by the catch-all route, e.g. ``"api/v1/health"``.

    Returns:
        Whether the first path segment is one of ``API_SEGMENTS``.
    """
    return path.split("/", 1)[0] in API_SEGMENTS


def mount_frontend(app: FastAPI, dist_dir: Path) -> None:
    """Serve the single-page app in ``dist_dir`` from ``app``.

    Args:
        app: The NEXUS FastAPI application, with all API routers already included.
        dist_dir: The folder ``npm run build`` produced (it must contain ``index.html``).

    Raises:
        FileNotFoundError: When ``dist_dir`` has no ``index.html``. Failing at startup is
            deliberate: a misconfigured deploy should crash loudly, not serve blank pages.
    """
    root = dist_dir.resolve()
    index = root / "index.html"
    if not index.is_file():
        raise FileNotFoundError(f"NEXUS_FRONTEND_DIST={dist_dir} has no index.html")

    # Vite puts hashed bundles under assets/. A StaticFiles mount serves them efficiently.
    assets = root / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="frontend-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_frontend(full_path: str) -> FileResponse:
        """Return a real file from the build, else ``index.html`` for client-side routes."""
        if is_api_path(full_path):
            raise NotFoundError(f"No API route at /{full_path}")
        candidate = (root / full_path).resolve()
        # is_relative_to blocks "../" tricks from reading files outside the build folder.
        if full_path and candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        # index.html must not be cached, or a redeploy would keep serving old bundle names.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
