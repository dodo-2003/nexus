"""Request and response shapes for M1 Hardware Autopilot.

What this file does: Pydantic models for the hardware profile, the feasibility prediction and
the recommendation. ``recommend`` accepts overrides (what-if: "would a 3B fit with batch 4?").
Proposal: M1 Hardware Autopilot ("predicts training duration and peak memory before a run
begins, and refuses or downgrades configurations that would fail").
Connects: ``router.py`` returns these; ``service.py`` builds them from dataclasses.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

FitVerdict = Literal["fits", "fits_slowly", "does_not_fit"]


class HardwareProfileOut(BaseModel):
    """The stored profile from startup (plus live memory numbers)."""

    id: str | None = Field(default=None, description="Row id; None when not stored yet.")
    created_at: datetime | None = None
    platform: str
    os_version: str
    chip: str
    cpu_cores: int
    total_memory_gb: float
    available_memory_gb: float
    gpu: str | None
    gpu_memory_gb: float | None
    free_disk_gb: float
    tier: Literal["entry", "mid", "bench"]
    backend_selected: str = Field(description="The backend the API is running now.")
    backend_ideal: str = Field(description="The best backend this machine could run.")
    backends_available: dict[str, bool]
    recommended_config: dict[str, Any] = Field(
        description="M1's recommendation for the ideal backend (model, config, prediction)."
    )


class TrainConfigOut(BaseModel):
    """A training preset M1 recommends."""

    rank: int
    alpha: int
    seq_len: int
    batch_size: int
    iters: int
    num_layers: int
    learning_rate: float
    precision: str


class FeasibilityOut(BaseModel):
    """What the predictor says about one model on this machine."""

    model_id: str
    backend: str
    fits: FitVerdict
    predicted_peak_gb: float
    resident_gb: float
    budget_gb: float = Field(description="Memory the predictor compared against.")
    breakdown_gb: dict[str, float] = Field(
        description="weights / lora_state / activations / overhead"
    )
    predicted_minutes: float = Field(description="Rough training time for the preset.")
    reasons: list[str]
    config: TrainConfigOut


class RecommendIn(BaseModel):
    """Ask whether a model fits, optionally with what-if overrides."""

    model_id: str
    backend: str | None = Field(default=None, description="Defaults to the ideal backend.")
    rank: int | None = Field(default=None, ge=1, le=256)
    seq_len: int | None = Field(default=None, ge=64, le=32768)
    batch_size: int | None = Field(default=None, ge=1, le=64)
    num_layers: int | None = Field(default=None, ge=1, le=128)
    iters: int | None = Field(default=None, ge=1, le=100000)
    total_memory_gb: float | None = Field(
        default=None, ge=1, description="Pretend the machine has this much memory (what-if)."
    )


class RecommendationOut(BaseModel):
    """M1's pick for a backend: the model, the preset, and every candidate's verdict."""

    backend: str
    tier: Literal["entry", "mid", "bench"]
    model_id: str
    feasibility: FeasibilityOut
    candidates: list[FeasibilityOut]
    formula: str = Field(description="The documented predictor formula, for the thesis.")


class CatalogModelOut(BaseModel):
    """A catalogue entry with this machine's verdict attached."""

    id: str
    display_name: str
    family: str
    params_b: float
    licence: str
    quant_bits: int
    context_length: int
    min_tier: str
    resident_memory_gb: float
    hf_repo: str | None
    mlx_repo: str | None
    notes: str
    fits: FitVerdict | None = Field(description="None when the backend cannot run it.")
