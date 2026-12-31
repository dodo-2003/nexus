"""HTTP routes for M9: ``/api/v1/sandbox/execute``, ``/api/v1/policies``, ``/api/v1/audit``.

Proposal: M9. Connects: mounted by ``nexus.api.router``; the Sandbox & Policy page.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Query, Request

from nexus.core.errors import ForbiddenError, SandboxUnavailableError
from nexus.db.engine import SessionDep
from nexus.modules.m9_sandbox.schemas import (
    AuditRowOut,
    AuditVerifyOut,
    ExecuteIn,
    ExecuteOut,
    PolicyIn,
    PolicyOut,
    PolicyPatch,
)
from nexus.modules.m9_sandbox.service import AuditService, PolicyService, SandboxService

router = APIRouter(prefix="/api/v1", tags=["m9-sandbox"])


@router.post("/sandbox/execute", response_model=ExecuteOut)
async def execute_code(body: ExecuteIn, session: SessionDep, request: Request) -> ExecuteOut:
    """Run code under the active policy; every attempt is audited.

    Refused in Study Mode, and always refused when ``NEXUS_SANDBOX_EXECUTION`` is off. The
    response's ``isolation`` says whether a container or the host subprocess ran it
    (``NEXUS_SANDBOX_ISOLATION``); a 503 ``sandbox_unavailable`` means container mode and no
    working Docker.
    """
    settings = request.app.state.settings
    service = SandboxService(
        session, settings.sandbox_execution, settings.sandbox_isolation, settings.sandbox_image
    )
    try:
        result, policy, seq = await asyncio.to_thread(
            service.execute, body.code, body.language, body.timeout_s
        )
    except (ForbiddenError, SandboxUnavailableError):
        # The refusal itself is an audit row; keep it even though the request fails.
        session.commit()
        raise
    return ExecuteOut(
        language=result.language,
        exit_code=result.exit_code,
        stdout=result.stdout,
        stderr=result.stderr,
        duration_ms=round(result.duration_ms, 1),
        timed_out=result.timed_out,
        truncated=result.truncated,
        isolation=result.isolation,
        policy=policy.name,
        audit_seq=seq,
    )


@router.get("/policies", response_model=list[PolicyOut])
def list_policies(session: SessionDep) -> list[PolicyOut]:
    """All policies (Study Mode and Lab Mode exist by default)."""
    return [
        PolicyOut.model_validate(p, from_attributes=True) for p in PolicyService(session).list()
    ]


@router.post("/policies", response_model=PolicyOut, status_code=201)
def create_policy(body: PolicyIn, session: SessionDep) -> PolicyOut:
    """Add a policy."""
    return PolicyOut.model_validate(PolicyService(session).create(body), from_attributes=True)


@router.patch("/policies/{policy_id}", response_model=PolicyOut)
def patch_policy(policy_id: str, body: PolicyPatch, session: SessionDep) -> PolicyOut:
    """Edit a policy's name, mode or rules."""
    return PolicyOut.model_validate(
        PolicyService(session).patch(policy_id, body), from_attributes=True
    )


@router.post("/policies/{policy_id}/activate", response_model=PolicyOut)
def activate_policy(policy_id: str, session: SessionDep) -> PolicyOut:
    """Switch the active policy (audited)."""
    return PolicyOut.model_validate(
        PolicyService(session).activate(policy_id), from_attributes=True
    )


@router.get("/audit", response_model=list[AuditRowOut])
def list_audit(
    session: SessionDep,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[AuditRowOut]:
    """Audit rows, newest first."""
    return [
        AuditRowOut.model_validate(r, from_attributes=True)
        for r in AuditService(session).list(limit, offset)
    ]


@router.get("/audit/verify", response_model=AuditVerifyOut)
def verify_audit(session: SessionDep) -> AuditVerifyOut:
    """Walk the hash chain; reports the first tampered row if any."""
    return AuditVerifyOut(**AuditService(session).verify())
