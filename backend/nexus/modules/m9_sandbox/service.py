"""M9 services: policies (Study / Lab), the audited sandbox, and the hash-chained audit log.

What this file does: ``PolicyService`` keeps the institution's policies and which one is
active (two defaults are created on first use). ``AuditService.append`` writes rows whose
``hash`` covers the row's content and the previous row's hash, so editing any row breaks
every hash after it; ``verify`` walks the chain. ``SandboxService.execute`` refuses in Study
Mode, runs in Lab Mode, and audits both. It picks the executor from
``NEXUS_SANDBOX_ISOLATION`` (a Docker container, or the weaker host subprocess) and records
which one ran as ``isolation`` in the result and the audit row.
Proposal: M9 Sandbox, Policy Layer and Audit ("a tamper-evident audit log available to the
supervising instructor").
Connects: ``router.py``; ``executor.py`` does the running; ``nexus.config.Settings``
(``sandbox_isolation``, ``sandbox_image``); the Sandbox & Policy page.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus.config import SandboxIsolation
from nexus.core.errors import (
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
    SandboxUnavailableError,
)
from nexus.db.base import utcnow
from nexus.db.models.audit import AuditLog, Policy
from nexus.modules.m9_sandbox.executor import (
    CONTAINER_IMAGE,
    SUPPORTED_LANGUAGES,
    ExecutionResult,
    container_image_present,
    docker_available,
    execute,
    execute_in_container,
    reset_docker_probes,
)
from nexus.modules.m9_sandbox.schemas import PolicyIn, PolicyPatch

log = logging.getLogger(__name__)

GENESIS = "0" * 64
DEFAULT_POLICIES: list[dict[str, Any]] = [
    {
        "name": "Study Mode",
        "mode": "study",
        "rules": {
            "allow_code_execution": False,
            "allowed_languages": [],
            "max_timeout_s": 5,
            "network": "none",
            "description": "Conceptual explanation only; nothing is executed.",
        },
    },
    {
        "name": "Lab Mode",
        "mode": "lab",
        "rules": {
            "allow_code_execution": True,
            "allowed_languages": list(SUPPORTED_LANGUAGES),
            "max_timeout_s": 30,
            "network": "none",
            "description": "Full capability inside the sandbox; every run is audited.",
        },
    },
]


def row_hash(
    seq: int, actor: str, action: str, payload: dict[str, Any], created_at: datetime, prev_hash: str
) -> str:
    """SHA-256 over the canonical JSON of the row's content plus the previous hash."""
    canonical = json.dumps(
        {
            "seq": seq,
            "actor": actor,
            "action": action,
            "payload": payload,
            "created_at": created_at.astimezone(UTC).isoformat(timespec="microseconds"),
            "prev_hash": prev_hash,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class AuditService:
    """Append-only, hash-chained log."""

    def __init__(self, session: Session) -> None:
        """Bind to a session (the caller commits)."""
        self._session = session

    def last(self) -> AuditLog | None:
        """The newest row."""
        return self._session.scalar(select(AuditLog).order_by(AuditLog.seq.desc()).limit(1))

    def append(self, action: str, payload: dict[str, Any], actor: str = "local-user") -> AuditLog:
        """Write one row linked to the previous one."""
        last = self.last()
        seq = (last.seq + 1) if last else 1
        prev_hash = last.hash if last else GENESIS
        created_at = utcnow()
        row = AuditLog(
            seq=seq,
            actor=actor,
            action=action,
            payload=payload,
            prev_hash=prev_hash,
            hash=row_hash(seq, actor, action, payload, created_at, prev_hash),
            created_at=created_at,
        )
        self._session.add(row)
        self._session.flush()
        return row

    def list(self, limit: int = 100, offset: int = 0) -> list[AuditLog]:
        """Rows, newest first."""
        return list(
            self._session.scalars(
                select(AuditLog).order_by(AuditLog.seq.desc()).offset(offset).limit(limit)
            )
        )

    def verify(self) -> dict[str, Any]:
        """Walk the chain from the first row and recompute every hash."""
        rows = list(self._session.scalars(select(AuditLog).order_by(AuditLog.seq.asc())))
        prev = GENESIS
        for expected_seq, row in enumerate(rows, start=1):
            expected = row_hash(row.seq, row.actor, row.action, row.payload, row.created_at, prev)
            if row.seq != expected_seq or row.prev_hash != prev or row.hash != expected:
                return {
                    "ok": False,
                    "length": len(rows),
                    "first_bad_seq": row.seq,
                    "head_hash": rows[-1].hash,
                }
            prev = row.hash
        return {
            "ok": True,
            "length": len(rows),
            "first_bad_seq": None,
            "head_hash": prev if rows else None,
        }


class PolicyService:
    """Institutional policies with one active at a time."""

    def __init__(self, session: Session) -> None:
        """Bind to a session (the caller commits)."""
        self._session = session

    def ensure_defaults(self) -> None:
        """Create Study Mode (active) and Lab Mode on first use."""
        if self._session.scalar(select(func.count()).select_from(Policy)):
            return
        for i, spec in enumerate(DEFAULT_POLICIES):
            self._session.add(
                Policy(
                    name=spec["name"], mode=spec["mode"], rules=spec["rules"], is_active=(i == 0)
                )
            )
        self._session.flush()

    def list(self) -> list[Policy]:
        """All policies."""
        self.ensure_defaults()
        return list(self._session.scalars(select(Policy).order_by(Policy.created_at)))

    def get(self, policy_id: str) -> Policy:
        """One policy."""
        policy = self._session.get(Policy, policy_id)
        if policy is None:
            raise NotFoundError(f"policy {policy_id} not found")
        return policy

    def active(self) -> Policy:
        """The active policy (Study Mode by default)."""
        self.ensure_defaults()
        policy = self._session.scalar(select(Policy).where(Policy.is_active.is_(True)))
        if policy is None:
            policy = self.list()[0]
            policy.is_active = True
        return policy

    def create(self, body: PolicyIn) -> Policy:
        """Add a policy (inactive)."""
        self.ensure_defaults()
        policy = Policy(name=body.name, mode=body.mode, rules=body.rules, is_active=False)
        self._session.add(policy)
        self._session.flush()
        AuditService(self._session).append(
            "policy.create", {"policy_id": policy.id, "name": policy.name, "mode": policy.mode}
        )
        return policy

    def patch(self, policy_id: str, body: PolicyPatch) -> Policy:
        """Edit a policy."""
        policy = self.get(policy_id)
        for key, value in body.model_dump(exclude_unset=True).items():
            setattr(policy, key, value)
        self._session.flush()
        AuditService(self._session).append(
            "policy.update",
            {"policy_id": policy.id, "changes": body.model_dump(exclude_unset=True)},
        )
        return policy

    def activate(self, policy_id: str) -> Policy:
        """Make one policy active and audit the switch."""
        target = self.get(policy_id)
        for policy in self.list():
            policy.is_active = policy.id == target.id
        self._session.flush()
        AuditService(self._session).append(
            "policy.activate", {"policy_id": target.id, "name": target.name, "mode": target.mode}
        )
        return target


class SandboxService:
    """Policy-gated, audited execution."""

    def __init__(
        self,
        session: Session,
        execution_enabled: bool = True,
        isolation: SandboxIsolation = "auto",
        image: str | None = None,
    ) -> None:
        """Bind to a session (the caller commits).

        Args:
            session: The request's database session.
            execution_enabled: ``NEXUS_SANDBOX_EXECUTION``. When False, every run is refused
                whatever the policy says. Public demos set this, because without Docker the
                sandbox runs code as a subprocess on the host machine.
            isolation: ``NEXUS_SANDBOX_ISOLATION``. ``auto``: the container when Docker and
                the image are present, else the subprocess; ``container``: the container or
                ``SandboxUnavailableError``, never the subprocess; ``subprocess``: always the
                subprocess.
            image: ``NEXUS_SANDBOX_IMAGE``; ``None`` means the pinned ``CONTAINER_IMAGE``.
        """
        self._session = session
        self._execution_enabled = execution_enabled
        self._isolation: SandboxIsolation = isolation
        self._image = image or CONTAINER_IMAGE

    def _run(self, code: str, language: str, timeout_s: float) -> ExecutionResult:
        """Run with the executor the isolation setting picks (see ``__init__``).

        Raises:
            ValueError: Unsupported language.
            SandboxUnavailableError: ``container`` mode and Docker cannot run the container.
        """
        if self._isolation == "subprocess":
            return execute(code, language, timeout_s=timeout_s)
        if self._isolation == "container":
            return execute_in_container(code, language, timeout_s=timeout_s, image=self._image)
        if docker_available() and container_image_present(self._image):
            try:
                return execute_in_container(code, language, timeout_s=timeout_s, image=self._image)
            except SandboxUnavailableError as exc:
                # The code did not run in the container (the error means it never started),
                # so running it once in the subprocess is not a second run.
                log.warning(
                    "container sandbox unavailable (%s); falling back to the subprocess "
                    "executor (weak isolation)",
                    exc.message,
                )
                reset_docker_probes()
        return execute(code, language, timeout_s=timeout_s)

    def execute(
        self, code: str, language: str, timeout_s: float, actor: str = "local-user"
    ) -> tuple[ExecutionResult, Policy, int]:
        """Run code if the active policy allows it; audit the attempt either way.

        Returns:
            ``(result, policy, audit_seq)``.

        Raises:
            ForbiddenError: Execution turned off on this server, Study Mode, or a language the
                policy does not allow.
            SandboxUnavailableError: ``NEXUS_SANDBOX_ISOLATION=container`` and Docker cannot
                run the container (audited as ``sandbox.unavailable``).
        """
        policies = PolicyService(self._session)
        policy = policies.active()
        audit = AuditService(self._session)
        rules = policy.rules or {}
        code_sha = hashlib.sha256(code.encode("utf-8")).hexdigest()
        # The host's switch wins over any policy: a public demo must never run visitors' code.
        if not self._execution_enabled:
            audit.append(
                "sandbox.refused",
                {
                    "policy": policy.name,
                    "language": language,
                    "code_sha256": code_sha,
                    "reason": "disabled_on_this_server",
                },
                actor,
            )
            raise ForbiddenError(
                "Code execution is turned off on this server (NEXUS_SANDBOX_EXECUTION=false). "
                "Public demos keep it off because the v0 sandbox runs code on the host machine.",
                detail={"reason": "disabled_on_this_server"},
            )
        if not rules.get("allow_code_execution", False):
            audit.append(
                "sandbox.refused",
                {
                    "policy": policy.name,
                    "mode": policy.mode,
                    "language": language,
                    "code_sha256": code_sha,
                    "reason": "study_mode",
                },
                actor,
            )
            raise ForbiddenError(
                f"{policy.name}: code execution is disabled. Switch to Lab Mode to run code.",
                detail={"policy_id": policy.id, "mode": policy.mode},
            )
        allowed = rules.get("allowed_languages") or list(SUPPORTED_LANGUAGES)
        if language not in allowed:
            audit.append(
                "sandbox.refused",
                {
                    "policy": policy.name,
                    "language": language,
                    "code_sha256": code_sha,
                    "reason": "language",
                },
                actor,
            )
            raise ForbiddenError(
                f"language {language!r} is not allowed by {policy.name}",
                detail={"allowed": allowed},
            )
        timeout = min(float(timeout_s), float(rules.get("max_timeout_s", 30)))
        try:
            result = self._run(code, language, timeout)
        except ValueError as exc:
            raise InvalidInputError(str(exc)) from exc
        except SandboxUnavailableError as exc:
            audit.append(
                "sandbox.unavailable",
                {
                    "policy": policy.name,
                    "mode": policy.mode,
                    "language": language,
                    "code_sha256": code_sha,
                    "isolation_setting": self._isolation,
                    "reason": exc.detail.get("reason", "unavailable"),
                },
                actor,
            )
            raise
        row = audit.append(
            "sandbox.execute",
            {
                "policy": policy.name,
                "mode": policy.mode,
                "language": language,
                "code_sha256": code_sha,
                "isolation": result.isolation,
                "exit_code": result.exit_code,
                "timed_out": result.timed_out,
                "duration_ms": round(result.duration_ms, 1),
                "stdout_bytes": len(result.stdout),
                "stderr_bytes": len(result.stderr),
            },
            actor,
        )
        return result, policy, row.seq
