"""The base-model catalogue: which models NEXUS knows, their licences and memory needs.

What this file does: one ``ModelSpec`` per model with the repo id for each backend, a memory
estimate, and the lowest hardware tier it is recommended for. ``default_model_id`` is what M1
recommends when the user has not chosen.
Proposal: M1 (recommendation), M4/M5 (what to train on and serve), plan section 3
("Default models") and section 11 (licences recorded here).
Connects: ``m1_autopilot.service.recommend``, ``m5_registry.runtime.load_base``,
``scripts/download_models.py``, the Settings page's model list.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from nexus.core.errors import NotFoundError

TIERS = ("entry", "mid", "bench")
TIER_RANK = {tier: i for i, tier in enumerate(TIERS)}


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """One catalogue entry."""

    id: str  # NEXUS catalogue id, e.g. "qwen2.5-0.5b-4bit"
    display_name: str
    family: str  # qwen2.5 / smollm2 / llama3.2 / gemma2 / mock
    params_b: float  # billions of parameters
    licence: str
    hf_repo: str | None  # torch backend (transformers) repo id
    mlx_repo: str | None  # mlx backend repo id (pre-quantised where "-4bit")
    quant_bits: int  # 4 for mlx-community -4bit repos, 16 for bf16 weights
    context_length: int
    min_tier: str  # lowest tier M1 recommends it for
    hidden_size: int  # transformer width; M1's activation-memory formula needs it
    n_layers: int  # transformer depth; same
    role: str = "specialist"  # specialist (fine-tune target) or teacher (M3 data generation)
    notes: str = ""

    @property
    def resident_memory_gb(self) -> float:
        """Rough resident size: weights at ``quant_bits`` plus ~0.5 GB runtime overhead.

        Returns:
            Gigabytes as a float. Documented formula; M1 refines it with sequence length.
        """
        return round(self.params_b * self.quant_bits / 8 + 0.5, 2)

    def repo_for(self, backend: str) -> str | None:
        """Return the repo id this backend loads (``None`` if the backend cannot run it)."""
        if backend == "mlx":
            return self.mlx_repo
        if backend == "torch":
            return self.hf_repo
        return self.id  # mock "loads" anything

    def to_dict(self) -> dict[str, Any]:
        """Plain dict for API responses (adds the memory estimate)."""
        data = asdict(self)
        data["resident_memory_gb"] = self.resident_memory_gb
        return data


CATALOG: tuple[ModelSpec, ...] = (
    ModelSpec(
        id="mock-tiny",
        display_name="Mock tiny (no download)",
        family="mock",
        params_b=0.0,
        licence="n/a",
        hf_repo=None,
        mlx_repo=None,
        quant_bits=16,
        context_length=2048,
        min_tier="entry",
        hidden_size=64,
        n_layers=2,
        notes="Deterministic stand-in used by tests and when no backend is installed.",
    ),
    ModelSpec(
        id="smollm2-135m",
        display_name="SmolLM2 135M Instruct",
        family="smollm2",
        params_b=0.135,
        licence="Apache-2.0",
        hf_repo="HuggingFaceTB/SmolLM2-135M-Instruct",
        mlx_repo="mlx-community/SmolLM2-135M-Instruct",
        quant_bits=16,
        context_length=8192,
        min_tier="entry",
        hidden_size=576,
        n_layers=30,
        notes="Dev and cloud-demo model: trains on CPU in minutes, ~270 MB download.",
    ),
    ModelSpec(
        id="qwen2.5-0.5b-4bit",
        display_name="Qwen2.5 0.5B Instruct (4-bit)",
        family="qwen2.5",
        params_b=0.5,
        licence="Apache-2.0",
        hf_repo="Qwen/Qwen2.5-0.5B-Instruct",
        mlx_repo="mlx-community/Qwen2.5-0.5B-Instruct-4bit",
        quant_bits=4,
        context_length=32768,
        min_tier="entry",
        hidden_size=896,
        n_layers=24,
        notes="Default QLoRA target on Macs; the golden path trains this in ~2 min on an M3 Max.",
    ),
    ModelSpec(
        id="qwen2.5-1.5b-4bit",
        display_name="Qwen2.5 1.5B Instruct (4-bit)",
        family="qwen2.5",
        params_b=1.5,
        licence="Apache-2.0",
        hf_repo="Qwen/Qwen2.5-1.5B-Instruct",
        mlx_repo="mlx-community/Qwen2.5-1.5B-Instruct-4bit",
        quant_bits=4,
        context_length=32768,
        min_tier="entry",
        hidden_size=1536,
        n_layers=28,
        notes="Upper end of the entry tier (16 GB laptops).",
    ),
    ModelSpec(
        id="qwen2.5-3b-4bit",
        display_name="Qwen2.5 3B Instruct (4-bit)",
        family="qwen2.5",
        params_b=3.0,
        licence="Qwen Research Licence",
        hf_repo="Qwen/Qwen2.5-3B-Instruct",
        mlx_repo="mlx-community/Qwen2.5-3B-Instruct-4bit",
        quant_bits=4,
        context_length=32768,
        min_tier="mid",
        hidden_size=2048,
        n_layers=36,
        notes="The proposal's mid/bench specialist base. Note the 3B model's own licence.",
    ),
    ModelSpec(
        id="qwen2.5-7b-4bit",
        display_name="Qwen2.5 7B Instruct (4-bit)",
        family="qwen2.5",
        params_b=7.0,
        licence="Apache-2.0",
        hf_repo="Qwen/Qwen2.5-7B-Instruct",
        mlx_repo="mlx-community/Qwen2.5-7B-Instruct-4bit",
        quant_bits=4,
        context_length=32768,
        min_tier="bench",
        hidden_size=3584,
        n_layers=28,
        role="teacher",
        notes="Local teacher candidate on mid/bench machines (M3); not a specialist base.",
    ),
    ModelSpec(
        id="llama-3.2-1b-4bit",
        display_name="Llama 3.2 1B Instruct (4-bit)",
        family="llama3.2",
        params_b=1.0,
        licence="Llama 3.2 Community Licence (extra terms)",
        hf_repo="meta-llama/Llama-3.2-1B-Instruct",
        mlx_repo="mlx-community/Llama-3.2-1B-Instruct-4bit",
        quant_bits=4,
        context_length=131072,
        min_tier="entry",
        hidden_size=2048,
        n_layers=16,
        notes="Optional; gated on Hugging Face, community licence. Not a default.",
    ),
    ModelSpec(
        id="gemma-2-2b-4bit",
        display_name="Gemma 2 2B Instruct (4-bit)",
        family="gemma2",
        params_b=2.0,
        licence="Gemma Terms of Use (extra terms)",
        hf_repo="google/gemma-2-2b-it",
        mlx_repo="mlx-community/gemma-2-2b-it-4bit",
        quant_bits=4,
        context_length=8192,
        min_tier="entry",
        hidden_size=2304,
        n_layers=26,
        notes="Optional; gated on Hugging Face, community licence. Not a default.",
    ),
)

_BY_ID = {spec.id: spec for spec in CATALOG}


def get_model(model_id: str) -> ModelSpec:
    """Look up a catalogue entry by id (or by a repo id, as a convenience).

    Args:
        model_id: Catalogue id, or an ``hf_repo`` / ``mlx_repo`` string.

    Returns:
        The matching ``ModelSpec``.

    Raises:
        NotFoundError: Unknown id.
    """
    if model_id in _BY_ID:
        return _BY_ID[model_id]
    for spec in CATALOG:
        if model_id in (spec.hf_repo, spec.mlx_repo):
            return spec
    raise NotFoundError(f"model {model_id!r} is not in the catalogue", detail={"model": model_id})


def list_models(backend: str | None = None) -> list[ModelSpec]:
    """Return catalogue entries, optionally only those a backend can run."""
    if backend is None:
        return list(CATALOG)
    return [spec for spec in CATALOG if spec.repo_for(backend) is not None]


def default_model_id(backend: str, tier: str = "entry") -> str:
    """The model M1 recommends for a backend and hardware tier.

    Args:
        backend: mlx / torch / mock.
        tier: entry / mid / bench.

    Returns:
        A catalogue id. ``torch`` always gets SmolLM2-135M (CPU training must stay minutes,
        not hours); ``mlx`` scales with the tier; ``mock`` gets the mock model.
    """
    if backend == "mock":
        return "mock-tiny"
    if backend == "torch":
        return "smollm2-135m"
    return {"entry": "qwen2.5-0.5b-4bit", "mid": "qwen2.5-3b-4bit", "bench": "qwen2.5-3b-4bit"}[
        tier
    ]
