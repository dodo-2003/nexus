"""Alembic environment: connects the migration tool to NEXUS models and settings.

What this file does: tells Alembic which metadata to compare against (``Base.metadata``) and
which database to migrate (the URL from ``alembic.ini`` if set, else NEXUS settings).
Proposal: all modules (schema changes for every table pass through here).
Connects: ``nexus.db.engine.run_migrations`` and the ``alembic`` CLI both load this file.
"""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from nexus.config import get_settings
from nexus.db import models  # noqa: F401  (registers every table on Base.metadata)
from nexus.db.base import Base

config = context.config
# The CLI configures logging from alembic.ini; the app passes configure_logging=False.
if config.config_file_name is not None and config.attributes.get("configure_logging", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _database_url() -> str:
    """Return the URL to migrate: the one set programmatically, else the app's configured DB."""
    return config.get_main_option("sqlalchemy.url") or get_settings().resolved_db_url


def run_migrations_offline() -> None:
    """Emit SQL to stdout instead of running it (``alembic upgrade head --sql``)."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run the migrations against a live connection."""
    section = config.get_section(config.config_ini_section) or {}
    section["sqlalchemy.url"] = _database_url()
    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        # batch mode: SQLite cannot ALTER most things in place, so Alembic rebuilds the table.
        context.configure(
            connection=connection, target_metadata=target_metadata, render_as_batch=True
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
