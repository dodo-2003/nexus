"""FastAPI application factory for the NEXUS API.

What this file does: builds the app, configures CORS, mounts the routers, and (from Phase 1)
runs the startup sequence: open the database, profile the machine (M1), pick an ML backend and
load the resident base model (M5).
Proposal: all modules; the startup order is the one described in plan section 5, step 1.
Connects: ``uvicorn nexus.main:app`` serves it; ``nexus.api.router`` supplies every endpoint.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from nexus import __version__
from nexus.api.router import api_router
from nexus.config import Settings, get_settings

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and return the FastAPI application.

    Args:
        settings: Optional explicit settings (tests pass their own); defaults to the env.

    Returns:
        A configured ``FastAPI`` instance with all routers mounted.
    """
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Phase 0: only make sure the data directory exists. Phase 1 adds the DB, Phase 2
        # adds M1 profiling and loading the resident base model.
        settings.ensure_dirs()
        app.state.settings = settings
        yield

    app = FastAPI(
        title="NEXUS API",
        version=__version__,
        description=(
            "Local-first task specialists from one small open-weight model. "
            "FCCU Final Year Project by Tajammul Iqbal, Sana Usman Wain and Hussain Gillani."
        ),
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router)
    return app


app = create_app()
