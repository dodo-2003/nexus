"""HTTP routes for M6: ``/api/v1/dispatch/*`` and ``/api/v1/requests``.

What this file does: translates HTTP to ``DispatcherService`` calls and the settings store.
Proposal: M6 Confidence Dispatcher. Connects: mounted by ``nexus.api.router``; the Playground
(preview, settings), the Dashboard (precision), and the request log table.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, select

from nexus.core.settings_store import SettingsStore
from nexus.db.engine import SessionDep
from nexus.db.models.serving import RequestLog
from nexus.modules.m6_dispatcher.schemas import (
    DispatchPreviewIn,
    DispatchPreviewOut,
    DispatchSettingsOut,
    DispatchSettingsPatch,
    PrecisionOut,
    RequestLogOut,
    RequestsPageOut,
)
from nexus.modules.m6_dispatcher.service import DispatcherService
from nexus.modules.m6_dispatcher.signals import SIGNALS

router = APIRouter(prefix="/api/v1", tags=["m6-dispatch"])


def _dispatcher(request: Request) -> DispatcherService:
    return request.app.state.chat_server


def _settings_out(request: Request, session: Any) -> DispatchSettingsOut:
    store = SettingsStore(session)
    values = store.all()
    dispatcher = _dispatcher(request)
    classifier = dispatcher.classifier
    return DispatchSettingsOut(
        hard_local=bool(values["hard_local"]),
        escalation_budget_per_day=int(values["escalation_budget_per_day"]),
        task_match_threshold=float(values["task_match_threshold"]),
        confidence_threshold=float(values["confidence_threshold"]),
        confidence_signal=str(values["confidence_signal"]),
        sensitivity_threshold=int(values["sensitivity_threshold"]),
        cloud_provider=str(values["cloud_provider"]),
        cloud_model=str(values["cloud_model"]),
        budget_used_today=dispatcher._budget_used_today(session),
        classifier_tasks=max(0, len(classifier._classes) - 1),
        classifier_examples=classifier.n_examples,
    )


@router.post("/dispatch/preview", response_model=DispatchPreviewOut)
def preview(body: DispatchPreviewIn, request: Request) -> DispatchPreviewOut:
    """Preview the route for a text: no generation, so no confidence yet."""
    return DispatchPreviewOut(
        **_dispatcher(request).preview(body.text, body.model, body.hard_local)
    )


@router.get("/dispatch/settings", response_model=DispatchSettingsOut)
def get_dispatch_settings(request: Request, session: SessionDep) -> DispatchSettingsOut:
    """The dispatcher's knobs plus today's budget use and the classifier's size."""
    return _settings_out(request, session)


@router.patch("/dispatch/settings", response_model=DispatchSettingsOut)
def patch_dispatch_settings(
    body: DispatchSettingsPatch, request: Request, session: SessionDep
) -> DispatchSettingsOut:
    """Change any subset of the knobs; takes effect on the next request."""
    changes = body.model_dump(exclude_unset=True)
    if "confidence_signal" in changes and changes["confidence_signal"] not in SIGNALS:
        changes["confidence_signal"] = "mean_logprob"
    SettingsStore(session).update(changes)
    session.flush()
    return _settings_out(request, session)


@router.get("/dispatch/signals", response_model=list[str])
def list_signals() -> list[str]:
    """Names of the available confidence signals."""
    return list(SIGNALS)


@router.post("/dispatch/retrain", response_model=DispatchSettingsOut)
def retrain(request: Request, session: SessionDep) -> DispatchSettingsOut:
    """Refit the task classifier now (it also refits itself when examples change)."""
    _dispatcher(request).retrain()
    return _settings_out(request, session)


@router.get("/dispatch/precision", response_model=PrecisionOut)
def precision(request: Request) -> PrecisionOut:
    """Routing precision / recall on held-out examples plus a background set."""
    return PrecisionOut(**_dispatcher(request).precision_report())


@router.get("/requests", response_model=RequestsPageOut)
def list_requests(
    session: SessionDep,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=50, ge=1, le=500),
    route: str | None = Query(default=None, pattern="^(specialist|generalist|cloud)$"),
) -> RequestsPageOut:
    """The dispatch log, newest first."""
    stmt = select(RequestLog)
    count_stmt = select(func.count()).select_from(RequestLog)
    if route:
        stmt = stmt.where(RequestLog.route == route)
        count_stmt = count_stmt.where(RequestLog.route == route)
    total = int(session.scalar(count_stmt) or 0)
    rows = session.scalars(
        stmt.order_by(RequestLog.created_at.desc()).offset((page - 1) * size).limit(size)
    )
    return RequestsPageOut(
        items=[RequestLogOut.model_validate(r, from_attributes=True) for r in rows],
        total=total,
        page=page,
        size=size,
    )
