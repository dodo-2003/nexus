"""HTTP routes for Understudy Mode: ``/api/v1/understudy/*``.

Proposal: M2 Understudy Mode. Connects: mounted by ``nexus.api.router``; the Understudy page.
The proxy itself lives in ``nexus.api.proxy`` (``/proxy/v1/*``).
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response

from nexus.core.settings_store import SettingsStore
from nexus.db.engine import SessionDep
from nexus.db.models.serving import CapturedTraffic
from nexus.modules.m2_acquisition.understudy import (
    UnderstudyService,
    assistant_text,
    last_user_text,
)
from nexus.modules.m2_acquisition.understudy_schemas import (
    CaptureOut,
    PromoteIn,
    PromoteOut,
    UnderstudySettingsOut,
    UnderstudySettingsPatch,
)

router = APIRouter(prefix="/api/v1/understudy", tags=["m2-understudy"])


def _capture_out(row: CapturedTraffic) -> CaptureOut:
    return CaptureOut(
        id=row.id,
        created_at=row.created_at,
        task_id=row.task_id,
        provider=row.provider,
        model=row.model,
        request=row.request,
        response=row.response,
        tokens_in=row.tokens_in,
        tokens_out=row.tokens_out,
        cost_usd=row.cost_usd,
        is_redacted=row.is_redacted,
        input_preview=last_user_text(row.request)[:160],
        output_preview=assistant_text(row.response)[:160],
    )


def _settings_out(request: Request, session: SessionDep) -> UnderstudySettingsOut:
    store = SettingsStore(session)
    settings = request.app.state.settings
    return UnderstudySettingsOut(
        capture_enabled=bool(store.get("understudy_capture_enabled")),
        upstream_base_url=str(store.get("understudy_upstream_base_url")),
        upstream_api_key_set=bool(store.get("understudy_upstream_api_key")),
        proxy_url=f"http://{settings.host}:{settings.port}/proxy/v1",
        captures_total=UnderstudyService(session).count(),
    )


@router.get("/settings", response_model=UnderstudySettingsOut)
def get_settings(request: Request, session: SessionDep) -> UnderstudySettingsOut:
    """Capture state, upstream, and the URL to point your app at."""
    return _settings_out(request, session)


@router.patch("/settings", response_model=UnderstudySettingsOut)
def patch_settings(
    body: UnderstudySettingsPatch, request: Request, session: SessionDep
) -> UnderstudySettingsOut:
    """Turn capture on or off, change the upstream, store the upstream key."""
    changes = body.model_dump(exclude_unset=True)
    mapping = {
        "capture_enabled": "understudy_capture_enabled",
        "upstream_base_url": "understudy_upstream_base_url",
        "upstream_api_key": "understudy_upstream_api_key",
    }
    SettingsStore(session).update({mapping[k]: v for k, v in changes.items()})
    session.flush()
    return _settings_out(request, session)


@router.get("/captures", response_model=list[CaptureOut])
def list_captures(
    session: SessionDep,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[CaptureOut]:
    """Recorded traffic, newest first."""
    return [_capture_out(r) for r in UnderstudyService(session).list(limit, offset)]


@router.get("/captures/{capture_id}", response_model=CaptureOut)
def get_capture(capture_id: str, session: SessionDep) -> CaptureOut:
    """One capture in full."""
    return _capture_out(UnderstudyService(session).get(capture_id))


@router.post("/captures/{capture_id}/redact", response_model=CaptureOut)
def redact_capture(capture_id: str, session: SessionDep) -> CaptureOut:
    """Replace sensitive entities in the stored pair with placeholders."""
    return _capture_out(UnderstudyService(session).redact(capture_id))


@router.delete("/captures/{capture_id}", status_code=204)
def delete_capture(capture_id: str, session: SessionDep) -> Response:
    """Forget a capture."""
    UnderstudyService(session).delete(capture_id)
    return Response(status_code=204)


@router.post("/captures/promote", response_model=PromoteOut)
def promote(body: PromoteIn, session: SessionDep) -> PromoteOut:
    """Turn captures into task examples (an existing task or a new one)."""
    return PromoteOut(
        **UnderstudyService(session).promote(
            body.capture_ids, body.task_id, body.new_task_name, body.new_task_type
        )
    )
