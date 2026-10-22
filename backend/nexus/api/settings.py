"""Settings endpoints: ``GET /api/v1/settings`` and ``PATCH /api/v1/settings``.

What this file does: exposes the user-changeable settings from ``core.settings_store`` with a
schema that lists every allowed key, so the UI and the API agree on what exists. Secrets are
write-only: the GET returns a mask, and PATCHing the mask leaves the stored value untouched.
Proposal: all modules (Settings page); plan 4.4 "Cloud API keys are write-only".
Connects: mounted by ``nexus.api.router``; the Settings page uses ``useSettings``.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from nexus.core.settings_store import SettingsStore
from nexus.db.engine import SessionDep

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])


class TokenPrices(BaseModel):
    """USD per 1k tokens for the cloud model (used by M8's cost model)."""

    input: float = Field(ge=0)
    output: float = Field(ge=0)


class SettingsOut(BaseModel):
    """Every user-changeable setting. Secrets come back as ``********``."""

    backend_preference: Literal["auto", "mlx", "torch", "mock"]
    model_preference: str | None
    cloud_provider: Literal["mock", "openai_compatible"]
    cloud_base_url: str
    cloud_model: str
    cloud_api_key: str | None
    escalation_budget_per_day: int
    hard_local: bool
    task_match_threshold: float
    confidence_threshold: float
    confidence_signal: str
    sensitivity_threshold: int
    understudy_capture_enabled: bool
    understudy_upstream_base_url: str
    understudy_upstream_api_key: str | None
    token_prices_usd_per_1k: TokenPrices
    local_power_watts: float
    electricity_usd_per_kwh: float


class SettingsPatch(BaseModel):
    """Any subset of the settings. Unknown keys are rejected."""

    model_config = {"extra": "forbid"}

    backend_preference: Literal["auto", "mlx", "torch", "mock"] | None = None
    model_preference: str | None = None
    cloud_provider: Literal["mock", "openai_compatible"] | None = None
    cloud_base_url: str | None = None
    cloud_model: str | None = None
    cloud_api_key: str | None = None
    escalation_budget_per_day: int | None = Field(default=None, ge=0)
    hard_local: bool | None = None
    task_match_threshold: float | None = Field(default=None, ge=0, le=1)
    confidence_threshold: float | None = Field(default=None, le=0)
    confidence_signal: str | None = None
    sensitivity_threshold: int | None = Field(default=None, ge=0)
    understudy_capture_enabled: bool | None = None
    understudy_upstream_base_url: str | None = None
    understudy_upstream_api_key: str | None = None
    token_prices_usd_per_1k: TokenPrices | None = None
    local_power_watts: float | None = Field(default=None, ge=0)
    electricity_usd_per_kwh: float | None = Field(default=None, ge=0)


@router.get("", response_model=SettingsOut)
def get_settings_endpoint(session: SessionDep) -> SettingsOut:
    """All settings with defaults filled in and secrets masked."""
    return SettingsOut(**SettingsStore(session).all())


@router.patch("", response_model=SettingsOut)
def patch_settings(body: SettingsPatch, session: SessionDep) -> SettingsOut:
    """Change any subset of settings.

    Takes effect immediately for the dispatcher and proxy; ``backend_preference`` and
    ``model_preference`` apply on the next API start.
    """
    changes: dict[str, Any] = body.model_dump(exclude_unset=True)
    if "token_prices_usd_per_1k" in changes and changes["token_prices_usd_per_1k"] is not None:
        changes["token_prices_usd_per_1k"] = dict(changes["token_prices_usd_per_1k"])
    return SettingsOut(**SettingsStore(session).update(changes))
