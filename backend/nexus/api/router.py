"""Mounts every module router under ``/api/v1`` plus the health endpoint.

What this file does: the single place where routers are registered, so a reader can find
every URL prefix in one screen.
Proposal: all modules. Connects: ``nexus.main.create_app`` includes ``api_router``; each
module exposes its own ``router`` in ``nexus/modules/<m>/router.py`` (added phase by phase).
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from nexus import __version__

api_router = APIRouter()


class HealthOut(BaseModel):
    """What ``GET /api/v1/health`` returns: enough to tell which backend and model are live."""

    status: str = Field(description="'ok' when the API is up.")
    version: str = Field(description="Backend package version.")
    backend: str = Field(
        description="ML backend in use: mlx, torch or mock (or 'none' before load)."
    )
    model_loaded: str | None = Field(description="Catalogue id of the resident base model, if any.")
    db_path: str = Field(description="SQLAlchemy URL of the database.")
    demo_mode: bool = Field(description="True on the public cloud demo.")


@api_router.get("/api/v1/health", response_model=HealthOut, tags=["health"])
def health(request: Request) -> HealthOut:
    """Report liveness, version, the active backend and model, and the DB location.

    Args:
        request: The incoming request; ``app.state`` carries settings and (later) the runtime.

    Returns:
        A ``HealthOut`` snapshot.
    """
    settings = request.app.state.settings
    runtime = getattr(request.app.state, "runtime", None)
    return HealthOut(
        status="ok",
        version=__version__,
        backend=getattr(runtime, "backend_name", "none"),
        model_loaded=getattr(runtime, "model_id", None),
        db_path=settings.resolved_db_url,
        demo_mode=settings.demo_mode,
    )
