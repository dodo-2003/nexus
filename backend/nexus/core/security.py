"""Optional API-key gate for the public demo (off locally).

What this file does: when ``NEXUS_DEMO_API_KEY`` is set, every mutating request (POST, PUT,
PATCH, DELETE) must carry ``X-API-Key`` equal to it, except a small allow-list that friends
need without a key (chat, dispatch preview, redaction debug). GET is always open.
Proposal: plan section 6, "mutating endpoints require the X-API-Key header".
Connects: installed by ``nexus.main`` as a pure ASGI middleware (no buffering, so SSE and
streamed chat pass through untouched).
"""

from __future__ import annotations

import hmac
import json
from collections.abc import Awaitable, Callable
from typing import Any

MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Paths friends may hit without a key on the demo: read-only in spirit even though POST.
PUBLIC_MUTATING_PATHS = (
    "/v1/chat/completions",
    "/api/v1/dispatch/preview",
    "/api/v1/privacy/redact",
    "/api/v1/hardware/recommend",
)


class ApiKeyMiddleware:
    """ASGI middleware that rejects mutating requests without the demo key."""

    def __init__(self, app: Callable[..., Awaitable[Any]], api_key: str | None) -> None:
        """Wrap ``app``. With ``api_key=None`` the middleware is a no-op.

        Args:
            app: The downstream ASGI application.
            api_key: The expected ``X-API-Key`` value, or ``None`` to disable the gate.
        """
        self.app = app
        self.api_key = api_key

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        """Check the header, then either reject with 401 or pass the request through."""
        if self.api_key is None or scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = scope.get("method", "GET")
        path = scope.get("path", "")
        if method not in MUTATING_METHODS or path.startswith(PUBLIC_MUTATING_PATHS):
            await self.app(scope, receive, send)
            return
        provided = ""
        for name, value in scope.get("headers", []):
            if name == b"x-api-key":
                provided = value.decode("latin-1")
                break
        if provided and hmac.compare_digest(provided, self.api_key):
            await self.app(scope, receive, send)
            return
        body = json.dumps(
            {
                "code": "api_key_required",
                "message": "This demo requires the X-API-Key header for changes.",
                "detail": {"path": path},
            }
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
