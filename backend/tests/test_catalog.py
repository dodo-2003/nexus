"""The model catalogue: lookups, defaults per backend and tier, memory estimates."""

import pytest
from nexus.core.errors import NotFoundError
from nexus.ml.catalog import CATALOG, default_model_id, get_model, list_models


def test_every_entry_has_a_licence_and_a_tier() -> None:
    for spec in CATALOG:
        assert spec.licence
        assert spec.min_tier in ("entry", "mid", "bench")
        assert spec.resident_memory_gb >= 0.5


def test_lookup_by_id_and_repo() -> None:
    spec = get_model("qwen2.5-0.5b-4bit")
    assert spec.mlx_repo == "mlx-community/Qwen2.5-0.5B-Instruct-4bit"
    assert get_model("HuggingFaceTB/SmolLM2-135M-Instruct").id == "smollm2-135m"
    with pytest.raises(NotFoundError):
        get_model("gpt-7")


def test_defaults_follow_backend_and_tier() -> None:
    assert default_model_id("mock") == "mock-tiny"
    assert default_model_id("torch", "bench") == "smollm2-135m"
    assert default_model_id("mlx", "entry") == "qwen2.5-0.5b-4bit"
    assert default_model_id("mlx", "bench") == "qwen2.5-3b-4bit"


def test_list_models_filters_by_backend() -> None:
    assert all(s.mlx_repo for s in list_models("mlx"))
    assert "mock-tiny" not in {s.id for s in list_models("torch")}


def test_memory_estimate_formula() -> None:
    assert get_model("qwen2.5-0.5b-4bit").resident_memory_gb == 0.75
    assert get_model("smollm2-135m").resident_memory_gb == pytest.approx(0.77)
