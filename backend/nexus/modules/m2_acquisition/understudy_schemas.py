"""Request and response shapes for Understudy Mode (M2): captures and their promotion.

Proposal: M2 Understudy Mode. Connects: ``understudy_router.py``; the Understudy page.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class UnderstudySettingsOut(BaseModel):
    """Capture state and where the proxy forwards to."""

    capture_enabled: bool
    upstream_base_url: str
    upstream_api_key_set: bool
    proxy_url: str = Field(description="What to point your app at.")
    captures_total: int


class UnderstudySettingsPatch(BaseModel):
    """Toggle capture, change the upstream, store a key (write-only)."""

    model_config = {"extra": "forbid"}

    capture_enabled: bool | None = None
    upstream_base_url: str | None = None
    upstream_api_key: str | None = None


class CaptureOut(BaseModel):
    """One recorded request/response pair."""

    id: str
    created_at: datetime
    task_id: str | None
    provider: str
    model: str
    request: dict[str, Any]
    response: dict[str, Any]
    tokens_in: int
    tokens_out: int
    cost_usd: float
    is_redacted: bool
    input_preview: str
    output_preview: str


class PromoteIn(BaseModel):
    """Turn captures into task examples."""

    capture_ids: list[str] = Field(min_length=1)
    task_id: str | None = Field(default=None, description="Existing task; or create one below.")
    new_task_name: str | None = None
    new_task_type: str | None = Field(
        default=None, description="classify | extract | rewrite | generate"
    )


class PromoteOut(BaseModel):
    """What promotion did."""

    task_id: str
    added: int
    held_out_reserved: int
    skipped_duplicates: int
    created_task: bool
