"""FastAPI application factory for the NEXUS API.

What this file does: builds the app, installs CORS, error handlers and the demo API-key gate,
mounts the routers, and runs the startup sequence from plan section 5 step 1: open the
database (migrations), create the event bus and job runner, pick the ML backend, and load the
resident base model into the M5 runtime. Everything created here is stored on ``app.state``.
Proposal: all modules.
Connects: ``uvicorn nexus.main:app`` serves it; ``nexus.api.router`` supplies every endpoint;
``nexus.core.frontend`` optionally serves the built web UI from the same process;
services reach shared objects through ``request.app.state``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from nexus import __version__
from nexus.api.router import api_router
from nexus.config import Settings, get_settings
from nexus.core.errors import install_error_handlers
from nexus.core.events import EventBus
from nexus.core.frontend import mount_frontend
from nexus.core.jobs import JobRunner
from nexus.core.security import ApiKeyMiddleware
from nexus.core.seed import has_tasks, seed_demo
from nexus.db.engine import init_db
from nexus.ml.backends.select import pick_backend, resolve_backend_name
from nexus.ml.catalog import default_model_id
from nexus.modules.m1_autopilot.service import AutopilotService
from nexus.modules.m4_training.service import TrainingService
from nexus.modules.m5_registry.runtime import Runtime
from nexus.modules.m6_dispatcher.service import DispatcherService

log = logging.getLogger("nexus")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and return the FastAPI application.

    Args:
        settings: Optional explicit settings (tests pass their own); defaults to the env.

    Returns:
        A configured ``FastAPI`` instance with all routers mounted.
    """
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level.upper())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings.ensure_dirs()
        app.state.settings = settings

        # 1. Database: migrate to head (tests build the schema from the models instead).
        engine, session_factory = init_db(
            settings.resolved_db_url, create_all=settings.env == "test"
        )
        app.state.engine = engine
        app.state.session_factory = session_factory

        # 2. Jobs and events.
        bus = EventBus()
        bus.bind(asyncio.get_running_loop())
        runner = JobRunner(session_factory, bus, settings.data_dir / "logs")
        runner.bind(asyncio.get_running_loop())
        stale = runner.mark_stale_jobs_failed()
        if stale:
            log.warning("marked %d stale job(s) as failed after restart", stale)
        app.state.event_bus = bus
        app.state.job_runner = runner

        # 3. M1 profiles the machine and records what it recommends for the ideal backend.
        backend_name = resolve_backend_name(settings.backend)
        with session_factory() as session:
            profile = AutopilotService(session, settings.data_dir).profile_on_startup(backend_name)
            tier = profile.tier
            session.commit()
        log.info("M1: %s, %.0f GB, tier=%s", profile.chip, profile.total_memory_gb, tier)

        # 4. ML backend and the resident base model sized for the tier.
        backend = pick_backend(backend_name)
        model_id = settings.model or default_model_id(backend_name, tier)
        runtime = Runtime(backend, backend_name, model_id)
        app.state.startup_warnings = []
        if settings.load_model_on_startup:
            log.info("loading base model %s on backend %s", model_id, backend_name)
            try:
                await asyncio.to_thread(runtime.load_base, model_id)
            except Exception as exc:  # a missing download must not kill the API
                warning = (
                    f"could not load base model {model_id!r} on {backend_name}: {exc}. "
                    "The API is up; pick or download a model on the Settings page "
                    "(or run `make models`)."
                )
                log.warning(warning)
                app.state.startup_warnings.append(warning)
        app.state.runtime = runtime

        # Runs whose worker died with the previous process are failed, like their jobs.
        TrainingService(session_factory, settings, backend_name).reconcile()

        # 5. Serving: the M6 dispatcher (classifier, confidence gate, M7, cloud, request log).
        app.state.chat_server = DispatcherService(session_factory, runtime)

        # 6. The Understudy proxy's upstream client (tests swap in a fake upstream).
        app.state.proxy_client = httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0))

        # 7. Demo seed on first boot (cloud demo): runs as a job so startup stays quick.
        if settings.seed_on_empty and not has_tasks(session_factory):
            seed_job = runner.create("seed", {"reason": "NEXUS_SEED_ON_EMPTY"})
            runner.start_thread(
                seed_job.id,
                lambda ctx: seed_demo(
                    ctx,
                    session_factory=session_factory,
                    runtime=runtime,
                    runner=runner,
                    settings=settings,
                ),
            )
            log.info("seeding demo data in job %s", seed_job.id)

        log.info("NEXUS %s ready: backend=%s model=%s", __version__, backend_name, model_id)
        yield

        await runner.shutdown()
        await app.state.proxy_client.aclose()
        engine.dispose()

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
    app.add_middleware(ApiKeyMiddleware, api_key=settings.demo_api_key)
    install_error_handlers(app)
    app.include_router(api_router)
    # Single-URL hosting: the web UI is mounted last so every API route matches first.
    if settings.frontend_dist is not None:
        mount_frontend(app, settings.frontend_dist)
    return app


app = create_app()
