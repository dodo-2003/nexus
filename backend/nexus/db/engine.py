"""Engine and session factory, plus the FastAPI dependency that hands routers a session.

What this file does: creates the SQLAlchemy engine for the configured URL (SQLite with
foreign keys on and WAL journalling), runs Alembic migrations to bring the schema to head, and
exposes ``get_session`` for dependency injection.
Proposal: all modules persist through here (ADR 0002).
Connects: ``nexus.main`` calls ``init_db`` at startup and stores the session factory on
``app.state``; routers declare ``session: SessionDep``; the job runner and the training worker
open their own sessions from the same factory.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any

from alembic import command
from alembic.config import Config
from fastapi import Depends, Request
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"

SessionFactory = sessionmaker[Session]


def make_engine(url: str) -> Engine:
    """Create an engine for ``url`` with the SQLite pragmas NEXUS relies on.

    Args:
        url: A SQLAlchemy URL, normally ``sqlite:///.../nexus.db``.

    Returns:
        A configured ``Engine``. In-memory SQLite uses a single shared connection so every
        session in a test sees the same database.
    """
    is_sqlite = url.startswith("sqlite")
    in_memory = is_sqlite and (":memory:" in url or url.endswith("sqlite://"))
    kwargs: dict[str, Any] = {}
    if is_sqlite:
        # FastAPI runs sync endpoints in a threadpool, so connections cross threads.
        kwargs["connect_args"] = {"check_same_thread": False}
        if in_memory:
            kwargs["poolclass"] = StaticPool
    engine = create_engine(url, **kwargs)

    if is_sqlite:

        @event.listens_for(engine, "connect")
        def _set_pragmas(dbapi_connection: Any, _record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            if not in_memory:
                # WAL lets the API read while a training worker writes its progress.
                cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

    return engine


def make_session_factory(engine: Engine) -> SessionFactory:
    """Return a ``sessionmaker`` bound to ``engine`` with ``expire_on_commit=False``.

    Args:
        engine: The engine from ``make_engine``.

    Returns:
        A session factory; call it to get a ``Session``.
    """
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def run_migrations(url: str) -> None:
    """Apply every Alembic migration up to ``head`` against ``url``.

    Args:
        url: The database URL to migrate.
    """
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("sqlalchemy.url", url)
    # Programmatic runs keep the app's logging: alembic's fileConfig would otherwise disable
    # every existing logger (uvicorn's included) and hide startup errors.
    config.attributes["configure_logging"] = False
    command.upgrade(config, "head")


def init_db(url: str, *, create_all: bool = False) -> tuple[Engine, SessionFactory]:
    """Create the engine, bring the schema up to date, and return a session factory.

    Args:
        url: The database URL.
        create_all: When true (tests on in-memory SQLite), build the schema straight from the
            models instead of running migrations. Production always migrates.

    Returns:
        ``(engine, session_factory)``.
    """
    engine = make_engine(url)
    if create_all:
        from nexus.db import models  # noqa: F401  (registers every table on Base.metadata)
        from nexus.db.base import Base

        Base.metadata.create_all(engine)
    else:
        run_migrations(url)
    return engine, make_session_factory(engine)


def get_session(request: Request) -> Iterator[Session]:
    """FastAPI dependency: one session per request, committed on success, rolled back on error.

    Args:
        request: The current request; ``app.state.session_factory`` was set at startup.

    Yields:
        An open ``Session``.
    """
    factory: SessionFactory = request.app.state.session_factory
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


SessionDep = Annotated[Session, Depends(get_session)]
