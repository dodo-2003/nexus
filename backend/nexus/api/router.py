"""Mounts every router: health, the OpenAI-compatible endpoints, jobs, and one per module.

What this file does: the single place where routers are registered, so a reader can find
every URL prefix in one screen. Module routers are added phase by phase.
Proposal: all modules. Connects: ``nexus.main.create_app`` includes ``api_router``.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from nexus import __version__
from nexus.api import events as jobs_api
from nexus.api import openai_compat
from nexus.api import proxy as proxy_api
from nexus.api import settings as settings_api
from nexus.modules.m1_autopilot import router as m1_router
from nexus.modules.m2_acquisition import router as m2_router
from nexus.modules.m2_acquisition import understudy_router as m2_understudy_router
from nexus.modules.m3_synthetic import router as m3_router
from nexus.modules.m4_training import router as m4_router
from nexus.modules.m5_registry import router as m5_router
from nexus.modules.m6_dispatcher import router as m6_router
from nexus.modules.m7_privacy import router as m7_router
from nexus.modules.m8_evaluation import router as m8_router
from nexus.modules.m9_sandbox import router as m9_router

api_router = APIRouter()


class HealthOut(BaseModel):
    """What ``GET /api/v1/health`` returns: enough to tell which backend and model are live."""

    status: str = Field(description="'ok' when the API is up.")
    version: str = Field(description="Backend package version.")
    backend: str = Field(description="ML backend in use: mlx, torch or mock.")
    model_loaded: str | None = Field(
        description="Catalogue id of the resident base model, if loaded."
    )
    backends_available: dict[str, bool] = Field(description="Which backends can import here.")
    db_path: str = Field(description="SQLAlchemy URL of the database.")
    demo_mode: bool = Field(description="True on the public cloud demo.")
    sandbox_execution: bool = Field(
        default=True, description="False when this server refuses all M9 code execution."
    )
    startup_warnings: list[str] = Field(
        default_factory=list, description="Problems at startup worth showing in the UI."
    )


@api_router.get("/api/v1/health", response_model=HealthOut, tags=["health"])
def health(request: Request) -> HealthOut:
    """Report liveness, version, the active backend and model, and the DB location."""
    from nexus.ml.backends.select import available_backends

    settings = request.app.state.settings
    runtime = request.app.state.runtime
    return HealthOut(
        status="ok",
        version=__version__,
        backend=runtime.backend_name,
        model_loaded=runtime.model_id if runtime.backend.is_loaded() else None,
        backends_available=available_backends(),
        db_path=settings.resolved_db_url,
        demo_mode=settings.demo_mode,
        sandbox_execution=settings.sandbox_execution,
        startup_warnings=list(getattr(request.app.state, "startup_warnings", [])),
    )


api_router.include_router(openai_compat.router)
api_router.include_router(jobs_api.router)
api_router.include_router(settings_api.router)
api_router.include_router(m1_router.router)
api_router.include_router(m2_router.router)
api_router.include_router(m3_router.router)
api_router.include_router(m4_router.router)
api_router.include_router(m5_router.router)
api_router.include_router(m6_router.router)
api_router.include_router(m7_router.router)
api_router.include_router(m8_router.router)
api_router.include_router(m9_router.router)
api_router.include_router(m2_understudy_router.router)
api_router.include_router(proxy_api.router)
