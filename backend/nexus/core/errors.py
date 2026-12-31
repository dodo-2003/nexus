"""The NexusError hierarchy and the handler that turns it into JSON problem responses.

What this file does: every error a service raises is a ``NexusError`` subclass with a stable
``code`` (the frontend and tests match on the code, never on the message). ``install_error_
handlers`` makes FastAPI render them as ``{"code", "message", "detail"}`` with the right status.
Proposal: all modules (plan section 8: "Errors are NexusError subclasses with a stable code").
Connects: services raise these; ``nexus.main`` installs the handlers; routers never catch them.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


class NexusError(Exception):
    """Base class. Subclasses set ``code`` and ``status_code``; instances carry a message."""

    code: str = "nexus_error"
    status_code: int = 400

    def __init__(self, message: str, *, detail: dict[str, Any] | None = None) -> None:
        """Create an error.

        Args:
            message: Human-readable explanation, safe to show in the UI.
            detail: Optional structured context (ids, limits, offending values).
        """
        super().__init__(message)
        self.message = message
        self.detail = detail or {}

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON body the API sends for this error."""
        return {"code": self.code, "message": self.message, "detail": self.detail}


class NotFoundError(NexusError):
    """A task, adapter, job, ... with that id does not exist."""

    code = "not_found"
    status_code = 404


class ConflictError(NexusError):
    """The operation clashes with current state (duplicate slug, job already finished)."""

    code = "conflict"
    status_code = 409


class InvalidInputError(NexusError):
    """The request was well-formed but semantically wrong (too few examples, bad split)."""

    code = "invalid_input"
    status_code = 422


class ForbiddenError(NexusError):
    """Allowed in principle, refused by policy (missing API key, policy mode, budget)."""

    code = "forbidden"
    status_code = 403


class BackendUnavailableError(NexusError):
    """The requested ML backend is not installed or cannot load the model."""

    code = "backend_unavailable"
    status_code = 503


class SandboxUnavailableError(NexusError):
    """M9's container sandbox cannot run: no docker CLI, daemon down, image missing, ...

    The user's code did not run. ``NEXUS_SANDBOX_ISOLATION=auto`` falls back to the subprocess
    executor on this error; ``container`` returns it as a 503.
    """

    code = "sandbox_unavailable"
    status_code = 503


class JobError(NexusError):
    """A background job failed; ``detail`` carries the job id."""

    code = "job_failed"
    status_code = 500


class EscalationRefusedError(ForbiddenError):
    """M7 refused to send the request to the cloud (too sensitive, or hard-local mode)."""

    code = "escalation_refused"


class UpstreamError(NexusError):
    """A cloud provider or the Understudy upstream answered with an error."""

    code = "upstream_error"
    status_code = 502


def install_error_handlers(app: FastAPI) -> None:
    """Register the exception handler that renders ``NexusError`` as a JSON problem.

    Args:
        app: The FastAPI application to install on.
    """

    @app.exception_handler(NexusError)
    async def _handle_nexus_error(_request: Request, exc: NexusError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_dict())
