"""The ``policies`` and ``audit_log`` tables.

What this file does: a *policy* is an institution's explicit response policy (Study or Lab
mode plus rules); the *audit log* is a hash chain: each row stores the previous row's hash and
its own, so any edit breaks every hash after it.
Proposal: M9 Sandbox, Policy Layer and Audit.
Connects: ``m9_sandbox.service`` writes both; ``GET /api/v1/audit/verify`` walks the chain.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from nexus.db.base import Base, IdTimestampMixin

POLICY_MODES = ("study", "lab")


class Policy(IdTimestampMixin, Base):
    """An institutional policy: which mode is on and what the rules are."""

    __tablename__ = "policies"

    name: Mapped[str] = mapped_column(String(120))
    mode: Mapped[str] = mapped_column(String(16), default="study")  # study / lab
    # allow_code_execution, allowed_languages, max_timeout_s, network ("none"/"lab-range") ...
    rules: Mapped[dict[str, Any]] = mapped_column(default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)


class AuditLog(IdTimestampMixin, Base):
    """One tamper-evident audit row. ``seq`` orders the chain; ``prev_hash`` links it."""

    __tablename__ = "audit_log"

    seq: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    actor: Mapped[str] = mapped_column(String(120), default="local-user")
    action: Mapped[str] = mapped_column(String(64))  # policy.activate, sandbox.execute, ...
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64))  # sha256 hex of the previous row
    hash: Mapped[str] = mapped_column(String(64))  # sha256 hex of (seq, actor, action, ...)
