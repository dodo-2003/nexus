"""M1: tiers, feasibility, recommendations on fixture machines, and the API."""

from dataclasses import replace

import pytest
from httpx import AsyncClient

from nexus.ml.catalog import get_model
from nexus.modules.m1_autopilot.service import (
    HardwareFacts,
    predict_feasibility,
    preset_for,
    probe_hardware,
    recommend,
    tier_for,
)

LAPTOP_16GB = HardwareFacts(
    platform="darwin",
    os_version="15.1",
    chip="Apple M2",
    cpu_cores=8,
    total_memory_gb=16.0,
    available_memory_gb=9.0,
    gpu="apple-unified",
    gpu_memory_gb=16.0,
    free_disk_gb=120.0,
)
BENCH_128GB = replace(
    LAPTOP_16GB,
    chip="Apple M3 Max",
    cpu_cores=16,
    total_memory_gb=128.0,
    available_memory_gb=90.0,
    gpu_memory_gb=128.0,
)
WINDOWS_8GB = HardwareFacts(
    platform="win32",
    os_version="11",
    chip="Intel Core i5",
    cpu_cores=4,
    total_memory_gb=8.0,
    available_memory_gb=3.5,
    gpu=None,
    gpu_memory_gb=None,
    free_disk_gb=40.0,
)


@pytest.mark.parametrize(
    ("memory", "tier"),
    [(8, "entry"), (16, "entry"), (32, "mid"), (48, "mid"), (64, "mid"), (128, "bench")],
)
def test_tier_boundaries(memory: float, tier: str) -> None:
    assert tier_for(memory) == tier


def test_bench_mac_recommends_3b_on_mlx() -> None:
    rec = recommend(BENCH_128GB, "mlx")
    assert rec.tier == "bench"
    assert rec.model_id == "qwen2.5-3b-4bit"
    assert rec.feasibility.fits == "fits"
    assert rec.feasibility.config.precision == "4bit-qlora"


def test_laptop_16gb_recommends_half_to_one_and_half_b() -> None:
    rec = recommend(LAPTOP_16GB, "mlx")
    assert rec.tier == "entry"
    assert rec.model_id in {"qwen2.5-0.5b-4bit", "qwen2.5-1.5b-4bit"}
    # The 3B model is listed for mid tier and up, so it is never the pick on a 16 GB laptop.
    assert rec.model_id != "qwen2.5-3b-4bit"


def test_torch_is_pinned_to_smollm2_and_cpu_is_flagged_slow() -> None:
    rec = recommend(WINDOWS_8GB, "torch")
    assert rec.model_id == "smollm2-135m"
    assert rec.feasibility.fits == "fits"
    big = predict_feasibility(
        WINDOWS_8GB, get_model("qwen2.5-3b-4bit"), "torch", preset_for("torch", "entry")
    )
    assert big.fits == "does_not_fit"
    small = predict_feasibility(
        WINDOWS_8GB, get_model("qwen2.5-0.5b-4bit"), "torch", preset_for("torch", "entry")
    )
    assert small.fits == "fits"  # 30 CPU steps on a 0.5B model is minutes, not hours
    mid = predict_feasibility(
        WINDOWS_8GB, get_model("qwen2.5-1.5b-4bit"), "torch", preset_for("torch", "entry")
    )
    assert mid.fits in {"fits_slowly", "does_not_fit"}


def test_formula_terms_are_exposed_and_scale_with_batch() -> None:
    preset = preset_for("mlx", "entry")
    small = predict_feasibility(LAPTOP_16GB, get_model("qwen2.5-0.5b-4bit"), "mlx", preset)
    bigger = predict_feasibility(
        LAPTOP_16GB, get_model("qwen2.5-0.5b-4bit"), "mlx", replace(preset, batch_size=8)
    )
    assert set(small.breakdown_gb) == {"weights", "lora_state", "activations", "overhead"}
    assert bigger.breakdown_gb["activations"] == pytest.approx(
        small.breakdown_gb["activations"] * 4, rel=0.01
    )
    assert bigger.predicted_peak_gb > small.predicted_peak_gb
    assert bigger.predicted_minutes > small.predicted_minutes


def test_probe_hardware_runs_here() -> None:
    facts = probe_hardware()
    assert facts.total_memory_gb > 0
    assert facts.cpu_cores >= 1
    assert facts.tier in {"entry", "mid", "bench"}


async def test_profile_endpoint_reports_tier_and_recommendation(client: AsyncClient) -> None:
    body = (await client.get("/api/v1/hardware/profile")).json()
    assert body["tier"] in {"entry", "mid", "bench"}
    assert body["backend_selected"] == "mock"
    assert body["backend_ideal"] in {"mlx", "torch"}
    assert body["recommended_config"]["model_id"]
    assert body["id"] is not None  # stored at startup


async def test_recommend_endpoint_supports_what_if(client: AsyncClient) -> None:
    body = (
        await client.post(
            "/api/v1/hardware/recommend",
            json={"model_id": "qwen2.5-7b-4bit", "backend": "mlx", "total_memory_gb": 8},
        )
    ).json()
    assert body["tier"] == "entry"
    assert body["feasibility"]["model_id"] == "qwen2.5-7b-4bit"
    assert body["feasibility"]["fits"] == "does_not_fit"
    assert body["model_id"] in {"qwen2.5-0.5b-4bit", "qwen2.5-1.5b-4bit"}
    assert "peak_gb" in body["formula"]


async def test_models_endpoint_lists_catalogue_with_verdicts(client: AsyncClient) -> None:
    body = (await client.get("/api/v1/hardware/models")).json()
    ids = {m["id"] for m in body}
    assert {"smollm2-135m", "qwen2.5-0.5b-4bit", "mock-tiny"} <= ids
    assert all("licence" in m for m in body)
