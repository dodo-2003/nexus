"""Declarative base, id and timestamp mixin, and small column helpers shared by every table.

What this file does: gives every model the same ``id`` (UUID string), ``created_at`` and
``updated_at`` (UTC) columns, and maps ``dict``/``list`` annotations to SQLite JSON columns.
Proposal: plan section 4.3 ("Every table has id, created_at, updated_at").
Connects: every file in ``nexus/db/models/`` subclasses ``Base`` and ``IdTimestampMixin``;
Alembic's ``env.py`` reads ``Base.metadata``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, String, TypeDecorator
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def new_id() -> str:
    """Return a fresh UUID4 as a 36-character string (the primary key of every table)."""
    return str(uuid.uuid4())


def utcnow() -> datetime:
    """Return the current time as a timezone-aware UTC ``datetime``."""
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """A ``DateTime`` column that always comes back timezone-aware in UTC.

    SQLite stores datetimes as text without a zone. Without this decorator every timestamp
    read from the database would be naive and compare unequal to the aware values we write.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        """Convert an aware datetime to naive UTC before storing.

        Args:
            value: The Python datetime being written (aware or naive).
            dialect: Unused; required by SQLAlchemy.

        Returns:
            A naive UTC datetime, or ``None``.
        """
        if value is None:
            return None
        if value.tzinfo is not None:
            value = value.astimezone(UTC).replace(tzinfo=None)
        return value

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        """Attach UTC to the naive datetime read from SQLite.

        Args:
            value: The datetime the driver produced.
            dialect: Unused; required by SQLAlchemy.

        Returns:
            An aware UTC datetime, or ``None``.
        """
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class Base(DeclarativeBase):
    """The declarative base for all NEXUS tables.

    ``dict[str, Any]`` and ``list[Any]`` annotations become JSON columns, so models can write
    ``spec: Mapped[dict[str, Any]]`` instead of repeating ``mapped_column(JSON)``.
    """

    type_annotation_map = {
        dict[str, Any]: JSON,
        list[Any]: JSON,
        datetime: UTCDateTime,
    }


class IdTimestampMixin:
    """``id``, ``created_at`` and ``updated_at`` for every table (plan section 4.3)."""

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
