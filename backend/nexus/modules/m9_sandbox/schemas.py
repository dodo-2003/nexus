"""Request and response shapes for M9 Sandbox, Policy Layer and Audit.

Proposal: M9. Connects: ``router.py``; the Sandbox & Policy page.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

PolicyMode = Literal["study", "lab"]


class ExecuteIn(BaseModel):
    """Code to run in the sandbox."""

    code: str = Field(min_length=1, max_length=100_000)
    language: str = Field(default="python")
    timeout_s: float = Field(default=10.0, gt=0, le=120)


class ExecuteOut(BaseModel):
    """What happened."""

    language: str
    exit_code: int | None
    stdout: str
    stderr: str
    duration_ms: float
    timed_out: bool
    truncated: bool
    isolation: Literal["container", "subprocess"] = Field(
        description=(
            "Where the code ran: 'container' (Docker: no network, read-only root, caps) or "
            "'subprocess' (weak isolation: a child process on the API's machine)."
        )
    )
    policy: str
    audit_seq: int


class PolicyIn(BaseModel):
    """Create a policy."""

    name: str = Field(min_length=2, max_length=120)
    mode: PolicyMode
    rules: dict[str, Any] = Field(default_factory=dict)


class PolicyPatch(BaseModel):
    """Edit a policy."""

    name: str | None = None
    mode: PolicyMode | None = None
    rules: dict[str, Any] | None = None


class PolicyOut(BaseModel):
    """A policy."""

    id: str
    name: str
    mode: PolicyMode
    rules: dict[str, Any]
    is_active: bool
    created_at: datetime


class AuditRowOut(BaseModel):
    """One audit row."""

    id: str
    seq: int
    actor: str
    action: str
    payload: dict[str, Any]
    prev_hash: str
    hash: str
    created_at: datetime


class AuditVerifyOut(BaseModel):
    """Result of walking the hash chain."""

    ok: bool
    length: int
    first_bad_seq: int | None
    head_hash: str | None
