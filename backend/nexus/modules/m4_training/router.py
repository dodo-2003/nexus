"""HTTP routes for M4: ``/api/v1/training/runs``.

What this file does: translates HTTP to ``TrainingService`` calls. Progress is followed on the
run's job (``/api/v1/jobs/{job_id}/events``).
Proposal: M4 QLoRA Training Engine. Connects: mounted by ``nexus.api.router``; the Training
pages use ``frontend/src/api/hooks/useTraining.ts``.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse

from nexus.modules.m4_training.schemas import TrainingRunIn, TrainingRunOut
from nexus.modules.m4_training.service import TrainingService

router = APIRouter(prefix="/api/v1/training/runs", tags=["m4-training"])


def _service(request: Request) -> TrainingService:
    state = request.app.state
    return TrainingService(
        state.session_factory,
        state.settings,
        state.runtime.backend_name,
        state.runtime.model_id or state.runtime.default_model_id,
    )


@router.post("", response_model=TrainingRunOut, status_code=202)
def start_run(body: TrainingRunIn, request: Request) -> TrainingRunOut:
    """Start a run in a worker subprocess; follow ``job_id`` over SSE."""
    run = _service(request).start(request.app.state.job_runner, body)
    return TrainingRunOut.model_validate(run, from_attributes=True)


@router.get("", response_model=list[TrainingRunOut])
def list_runs(request: Request, task_id: str | None = None) -> list[TrainingRunOut]:
    """Runs, newest first."""
    return [
        TrainingRunOut.model_validate(r, from_attributes=True)
        for r in _service(request).list(task_id)
    ]


@router.get("/{run_id}", response_model=TrainingRunOut)
def get_run(run_id: str, request: Request) -> TrainingRunOut:
    """One run with its metrics (loss curves, peak memory, duration)."""
    return TrainingRunOut.model_validate(_service(request).get(run_id), from_attributes=True)


@router.post("/{run_id}/cancel", response_model=TrainingRunOut)
async def cancel_run(run_id: str, request: Request) -> TrainingRunOut:
    """Stop the worker (SIGTERM, then SIGKILL after two seconds)."""
    run = await _service(request).cancel(request.app.state.job_runner, run_id)
    return TrainingRunOut.model_validate(run, from_attributes=True)


@router.get("/{run_id}/log", response_class=PlainTextResponse)
def run_log(run_id: str, request: Request) -> str:
    """The worker's log as plain text."""
    return _service(request).log_text(run_id)
