"""HTTP routes for M1: ``/api/v1/hardware/profile``, ``/recommend`` and ``/models``.

What this file does: translates HTTP to ``service.py`` calls; no logic here.
Proposal: M1 Hardware Autopilot. Connects: mounted by ``nexus.api.router``; the Hardware and
Settings pages call these through ``frontend/src/api/hooks/useHardware.ts``.
"""

from __future__ import annotations

from dataclasses import replace

from fastapi import APIRouter, Request

from nexus.db.engine import SessionDep
from nexus.ml.backends.select import available_backends
from nexus.ml.catalog import CATALOG, get_model
from nexus.modules.m1_autopilot.schemas import (
    CatalogModelOut,
    FeasibilityOut,
    HardwareProfileOut,
    RecommendationOut,
    RecommendIn,
)
from nexus.modules.m1_autopilot.service import (
    FORMULA,
    AutopilotService,
    HardwareFacts,
    predict_feasibility,
    preset_for,
    probe_hardware,
    recommend,
)

router = APIRouter(prefix="/api/v1/hardware", tags=["m1-hardware"])


def _current_facts(request: Request, session: SessionDep) -> HardwareFacts:
    """Live facts (memory changes minute to minute), falling back to the stored profile."""
    try:
        return probe_hardware(request.app.state.settings.data_dir)
    except Exception:
        row = AutopilotService(session).latest_profile()
        if row is None:
            raise
        return AutopilotService.facts_from_row(row)


@router.get("/profile", response_model=HardwareProfileOut)
def get_profile(request: Request, session: SessionDep) -> HardwareProfileOut:
    """The startup profile with live memory numbers and the recommendation for this machine."""
    service = AutopilotService(session, request.app.state.settings.data_dir)
    row = service.latest_profile()
    facts = _current_facts(request, session)
    runtime = request.app.state.runtime
    recommended = row.recommended_config if row else recommend(facts, facts.ideal_backend).to_dict()
    return HardwareProfileOut(
        id=row.id if row else None,
        created_at=row.created_at if row else None,
        platform=facts.platform,
        os_version=facts.os_version,
        chip=facts.chip,
        cpu_cores=facts.cpu_cores,
        total_memory_gb=facts.total_memory_gb,
        available_memory_gb=facts.available_memory_gb,
        gpu=facts.gpu,
        gpu_memory_gb=facts.gpu_memory_gb,
        free_disk_gb=facts.free_disk_gb,
        tier=facts.tier,  # type: ignore[arg-type]
        backend_selected=runtime.backend_name,
        backend_ideal=facts.ideal_backend,
        backends_available=available_backends(),
        recommended_config=recommended,
    )


@router.post("/recommend", response_model=RecommendationOut)
def post_recommend(body: RecommendIn, request: Request, session: SessionDep) -> RecommendationOut:
    """Will ``model_id`` fit, and with what configuration? Supports what-if overrides."""
    facts = _current_facts(request, session)
    if body.total_memory_gb is not None:
        facts = replace(
            facts,
            total_memory_gb=body.total_memory_gb,
            available_memory_gb=round(body.total_memory_gb * 0.75, 1),
        )
    backend = body.backend or facts.ideal_backend
    preset = preset_for(backend, facts.tier)
    overrides = {
        k: v
        for k, v in body.model_dump().items()
        if k in {"rank", "seq_len", "batch_size", "num_layers", "iters"} and v is not None
    }
    preset = replace(preset, **overrides)
    rec = recommend(facts, backend, preset)
    asked = predict_feasibility(facts, get_model(body.model_id), backend, preset)
    return RecommendationOut(
        backend=backend,
        tier=facts.tier,  # type: ignore[arg-type]
        model_id=rec.model_id,
        feasibility=FeasibilityOut(**asked.to_dict()),
        candidates=[FeasibilityOut(**c.to_dict()) for c in rec.candidates],
        formula=FORMULA,
    )


@router.get("/models", response_model=list[CatalogModelOut])
def list_catalog(request: Request, session: SessionDep) -> list[CatalogModelOut]:
    """The catalogue with this machine's verdict for the ideal backend attached."""
    facts = _current_facts(request, session)
    backend = facts.ideal_backend
    preset = preset_for(backend, facts.tier)
    out: list[CatalogModelOut] = []
    for spec in CATALOG:
        fits = None
        if spec.repo_for(backend) is not None and spec.family != "mock":
            fits = predict_feasibility(facts, spec, backend, preset).fits
        out.append(CatalogModelOut(**spec.to_dict(), fits=fits))  # type: ignore[arg-type]
    return out
