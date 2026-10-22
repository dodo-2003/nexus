# ADR 0002: SQLite via SQLAlchemy 2.0 with Alembic migrations

**Status:** accepted (2026-10-22)

## Context

The proposal specifies SQLite for local state. The app has one user and must work on every OS
with zero setup. Teammates will change the schema as modules grow from v0 to v1.

## Decision

SQLite, accessed through SQLAlchemy 2.0 typed `Mapped[]` models, with Alembic migrations that
the app applies on startup.

## Consequences

- One file (`data/nexus.db`), no server, trivially backed up; the Fly volume holds it.
- SQLAlchemy is what every tutorial and Stack Overflow answer covers; the typed style gives
  pyright something to check.
- Alembic lets a teammate add a column without asking everyone to delete their database.
- Rejected: PostgreSQL (a server to run for one user); SQLModel (fewer lines but leaky with
  Alembic and thinner docs).
- Cost: SQLite's single writer. Fine for one user; the job runner serialises writes.
