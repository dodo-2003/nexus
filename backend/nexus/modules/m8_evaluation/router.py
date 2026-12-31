"""HTTP routes for M8: ``/api/v1/evaluations`` and ``/api/v1/dashboard/summary``.

What this file does: translates HTTP to ``EvaluationService`` and ``dashboard.summary``.
Proposal: M8 Evaluation Harness and Dashboard. Connects: mounted by ``nexus.api.router``; the
Dashboard and Adapters pages.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from nexus.api.events import JobOut
from nexus.db.engine import SessionDep
from nexus.modules.m8_evaluation import dashboard
from nexus.modules.m8_evaluation.schemas import (
    DashboardSummaryOut,
    EvaluateIn,
    EvaluationOut,
    ExampleResultOut,
)
from nexus.modules.m8_evaluation.service import EvaluationService

router = APIRouter(prefix="/api/v1", tags=["m8-evaluation"])


def _service(request: Request) -> EvaluationService:
    state = request.app.state
    return EvaluationService(
        state.session_factory,
        state.runtime,
        state.settings.data_dir / "evaluations",
        app_env=state.settings.env,
    )


@router.post("/evaluations", response_model=JobOut, status_code=202)
def start_evaluation(body: EvaluateIn, request: Request) -> JobOut:
    """Start an evaluation job; the result carries ``evaluation_ids``, ``summary`` and ``delta``."""
    runner = request.app.state.job_runner
    job_id = _service(request).start(runner, body)
    return JobOut.from_row(runner.get(job_id))


@router.get("/evaluations", response_model=list[EvaluationOut])
def list_evaluations(
    request: Request, task_id: str | None = None, adapter_id: str | None = None
) -> list[EvaluationOut]:
    """Evaluations, newest first."""
    return [
        EvaluationOut.model_validate(e, from_attributes=True)
        for e in _service(request).list(task_id, adapter_id)
    ]


@router.get("/evaluations/{evaluation_id}", response_model=EvaluationOut)
def get_evaluation(evaluation_id: str, request: Request) -> EvaluationOut:
    """One evaluation with its metrics."""
    return EvaluationOut.model_validate(_service(request).get(evaluation_id), from_attributes=True)


@router.get("/evaluations/{evaluation_id}/examples", response_model=list[ExampleResultOut])
def evaluation_examples(evaluation_id: str, request: Request) -> list[ExampleResultOut]:
    """Every held-out example with the candidate's prediction: where it won and where it lost."""
    return [ExampleResultOut(**e) for e in _service(request).examples(evaluation_id)]


@router.get("/dashboard/summary", response_model=DashboardSummaryOut)
def dashboard_summary(request: Request, session: SessionDep) -> DashboardSummaryOut:
    """Cards and chart series for the Dashboard."""
    state = request.app.state
    precision = (
        state.chat_server.precision_report()
        if hasattr(state.chat_server, "precision_report")
        else {}
    )
    return DashboardSummaryOut(
        **dashboard.summary(
            session,
            backend=state.runtime.backend_name,
            model=state.runtime.model_id,
            demo_mode=state.settings.demo_mode,
            startup_warnings=list(getattr(state, "startup_warnings", [])),
            precision=precision,
        )
    )
