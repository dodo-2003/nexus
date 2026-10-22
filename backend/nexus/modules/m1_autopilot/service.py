"""M1 Hardware Autopilot: probe the machine, assign a tier, predict feasibility, recommend.

What this file does: ``probe_hardware`` reads memory, chip, GPU and disk; ``tier_for`` maps
unified memory to the proposal's Entry / Mid / Bench tiers; ``predict_feasibility`` applies a
documented formula to say whether a model fits and roughly how long a run takes;
``recommend`` picks the largest model that fits and a training preset for the tier.
Proposal: M1 Hardware Autopilot (deliverable: "a profiling and configuration-selection
service, with a feasibility predictor validated against actual runs").
Connects: ``nexus.main`` calls ``AutopilotService.profile_on_startup`` before loading a model;
``router.py`` exposes profile / recommend / models; M4 uses the preset as its default config.

The predictor is deliberately simple and written out so the team can validate it against real
runs (the P1 gate criterion). Every term is a field in the API response.
"""

from __future__ import annotations

import platform
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import psutil
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.db.models.hardware import HardwareProfile
from nexus.ml.backends.select import available_backends, is_apple_silicon
from nexus.ml.catalog import CATALOG, ModelSpec, get_model

SAFETY_MARGIN = 1.2  # predicted peak is inflated by 20 %: better to refuse than to OOM
OS_RESERVE_GB = 2.0  # the operating system and the browser need this much whatever we do
TIER_RANK = {"entry": 0, "mid": 1, "bench": 2}
RUNTIME_OVERHEAD_GB = 0.5  # tokenizer, KV cache for short prompts, framework buffers
ACTIVATION_BYTES_PER_TOKEN_LAYER_HIDDEN = 34  # bf16 forward+backward without checkpointing
LORA_TARGET_MATRICES = 4  # q, k, v, o projections (what mlx-lm and our torch loop adapt)
ADAM_STATE_MULTIPLIER = 4  # fp32 weight + grad + two moments, per trainable parameter

# Rough tokens-per-second processed during training, for a 0.5B model; scaled by size.
# Placeholders to be validated against real runs (M1 deliverable); see docs/MODULES.md.
TRAIN_TOKENS_PER_SECOND = {
    ("mlx", "entry"): 1200.0,
    ("mlx", "mid"): 3000.0,
    ("mlx", "bench"): 6000.0,
    ("torch-cpu", "any"): 110.0,  # 0.5B-equivalent on a laptop CPU; 135M runs ~4x faster
    ("torch-cuda", "any"): 5000.0,
    ("mock", "any"): 1e9,
}

FORMULA = (
    "peak_gb = 1.2 * (weights + lora_state + activations + 0.5); "
    "weights = params_b * quant_bits / 8; "
    "lora_state = 2 * rank * hidden * 4 matrices * num_layers * 4 bytes (Adam) / 1e9; "
    "activations = batch * seq_len * num_layers * 34 * hidden / 1e9; "
    "fits if peak <= 0.9 * available; fits_slowly if peak <= 0.9 * (total - 2); else does_not_fit; "
    "minutes = iters * batch * seq_len / tokens_per_second / 60"
)


@dataclass(slots=True)
class HardwareFacts:
    """What ``probe_hardware`` measured. Tests build these by hand for other machines."""

    platform: str
    os_version: str
    chip: str
    cpu_cores: int
    total_memory_gb: float
    available_memory_gb: float
    gpu: str | None
    gpu_memory_gb: float | None
    free_disk_gb: float

    @property
    def is_apple_silicon(self) -> bool:
        """True for macOS on arm64 (unified memory, MLX)."""
        return self.platform == "darwin" and (self.gpu == "apple-unified")

    @property
    def has_cuda(self) -> bool:
        """True when an NVIDIA GPU was detected."""
        return bool(self.gpu and self.gpu.lower().startswith("nvidia"))

    @property
    def ideal_backend(self) -> str:
        """The backend this machine *should* run: mlx on Apple Silicon, torch elsewhere."""
        return "mlx" if self.is_apple_silicon else "torch"

    @property
    def tier(self) -> str:
        """Entry / mid / bench from unified memory (proposal Table 2)."""
        return tier_for(self.total_memory_gb)


@dataclass(slots=True)
class Preset:
    """A training configuration M1 recommends for a tier and backend."""

    rank: int
    alpha: int
    seq_len: int
    batch_size: int
    iters: int
    num_layers: int
    learning_rate: float
    precision: str

    def to_dict(self) -> dict[str, Any]:
        """Plain dict."""
        return asdict(self)


@dataclass(slots=True)
class Feasibility:
    """The predictor's verdict for one model, backend and preset."""

    model_id: str
    backend: str
    fits: str
    predicted_peak_gb: float
    resident_gb: float
    budget_gb: float
    breakdown_gb: dict[str, float]
    predicted_minutes: float
    reasons: list[str]
    config: Preset

    def to_dict(self) -> dict[str, Any]:
        """Plain dict (config nested)."""
        data = asdict(self)
        data["config"] = self.config.to_dict()
        return data


@dataclass(slots=True)
class Recommendation:
    """What M1 recommends for a backend on this machine."""

    backend: str
    tier: str
    model_id: str
    feasibility: Feasibility
    candidates: list[Feasibility] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Plain dict for storage in ``hardware_profiles.recommended_config``."""
        return {
            "backend": self.backend,
            "tier": self.tier,
            "model_id": self.model_id,
            "feasibility": self.feasibility.to_dict(),
            "candidates": [c.to_dict() for c in self.candidates],
            "formula": FORMULA,
        }


# --- probing -----------------------------------------------------------------------------------


def _chip_name() -> str:
    """Best-effort CPU/SoC name on each OS."""
    system = platform.system()
    if system == "Darwin":
        try:
            out = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if out.stdout.strip():
                return out.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    if system == "Linux":
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or platform.machine() or "unknown"


def _nvidia_gpu() -> tuple[str | None, float | None]:
    """Return (name, memory GB) of the first NVIDIA GPU if ``nvidia-smi`` exists."""
    if shutil.which("nvidia-smi") is None:
        return None, None
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        first = out.stdout.strip().splitlines()[0]
        name, mem_mb = (part.strip() for part in first.split(",", 1))
        return f"NVIDIA {name}" if not name.lower().startswith("nvidia") else name, round(
            float(mem_mb) / 1024, 1
        )
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None, None


def probe_hardware(data_dir: Path | None = None) -> HardwareFacts:
    """Measure this machine.

    Args:
        data_dir: Where models will be stored (for the free-disk number); defaults to cwd.

    Returns:
        A ``HardwareFacts`` snapshot.
    """
    mem = psutil.virtual_memory()
    disk_path = data_dir if data_dir and data_dir.exists() else Path.cwd()
    disk = shutil.disk_usage(disk_path)
    gpu: str | None
    gpu_gb: float | None
    if is_apple_silicon():
        gpu, gpu_gb = "apple-unified", round(mem.total / 1024**3, 1)
    else:
        gpu, gpu_gb = _nvidia_gpu()
    return HardwareFacts(
        platform=platform.system().lower().replace("windows", "win32"),
        os_version=platform.mac_ver()[0] or platform.release(),
        chip=_chip_name(),
        cpu_cores=psutil.cpu_count(logical=False) or psutil.cpu_count() or 1,
        total_memory_gb=round(mem.total / 1024**3, 1),
        available_memory_gb=round(mem.available / 1024**3, 1),
        gpu=gpu,
        gpu_memory_gb=gpu_gb,
        free_disk_gb=round(disk.free / 1024**3, 1),
    )


def tier_for(total_memory_gb: float) -> str:
    """Map memory to the proposal's tiers: entry (8 to 16 GB), mid (32 to 48), bench (128).

    Boundaries sit between the proposal's example sizes: under 24 GB is entry, under 96 GB is
    mid, 96 GB and up is bench.
    """
    if total_memory_gb < 24:
        return "entry"
    if total_memory_gb < 96:
        return "mid"
    return "bench"


# --- presets and prediction --------------------------------------------------------------------


def preset_for(backend: str, tier: str) -> Preset:
    """The "small and fast" preset per backend and tier (plan: tuned later by the team)."""
    if backend == "mock":
        return Preset(8, 16, 256, 2, 20, 4, 1e-4, "mock")
    if backend == "torch":
        return Preset(8, 16, 256, 2, 30, 8, 2e-4, "bf16-lora")
    seq_len = 512 if tier == "entry" else 1024
    batch = 2 if tier == "entry" else 4
    layers = 8 if tier == "entry" else 16
    return Preset(8, 16, seq_len, batch, 100, layers, 1e-4, "4bit-qlora")


def _tokens_per_second(backend: str, tier: str, facts: HardwareFacts, params_b: float) -> float:
    if backend == "mlx":
        base = TRAIN_TOKENS_PER_SECOND[("mlx", tier)]
    elif backend == "torch":
        key = ("torch-cuda", "any") if facts.has_cuda else ("torch-cpu", "any")
        base = TRAIN_TOKENS_PER_SECOND[key]
    else:
        base = TRAIN_TOKENS_PER_SECOND[("mock", "any")]
    return base * 0.5 / max(params_b, 0.05)


def predict_feasibility(
    facts: HardwareFacts,
    spec: ModelSpec,
    backend: str,
    preset: Preset,
) -> Feasibility:
    """Apply the documented formula to one model, backend and preset.

    Args:
        facts: The machine.
        spec: The model.
        backend: mlx / torch / mock (the torch backend trains in bf16/fp32, not 4-bit).
        preset: Rank, sequence length, batch size, layers, iterations.

    Returns:
        A ``Feasibility`` with every term of the formula in ``breakdown_gb``.
    """
    reasons: list[str] = []
    # torch trains on bf16/fp32 weights: the 4-bit size does not apply there.
    quant_bits = spec.quant_bits if backend == "mlx" else max(spec.quant_bits, 16)
    weights = spec.params_b * quant_bits / 8
    lora_params = 2 * preset.rank * spec.hidden_size * LORA_TARGET_MATRICES * preset.num_layers
    lora_state = lora_params * ADAM_STATE_MULTIPLIER * 4 / 1e9
    activations = (
        preset.batch_size
        * preset.seq_len
        * preset.num_layers
        * ACTIVATION_BYTES_PER_TOKEN_LAYER_HIDDEN
        * spec.hidden_size
        / 1e9
    )
    peak = SAFETY_MARGIN * (weights + lora_state + activations + RUNTIME_OVERHEAD_GB)
    resident = round(weights + RUNTIME_OVERHEAD_GB, 2)

    if backend == "torch" and facts.has_cuda and facts.gpu_memory_gb:
        budget = facts.gpu_memory_gb * 0.9
        hard = facts.gpu_memory_gb
    else:
        budget = facts.available_memory_gb * 0.9 if facts.available_memory_gb > 0 else 0
        hard = max(0.0, facts.total_memory_gb - OS_RESERVE_GB) * 0.9

    if backend == "mock" or peak <= budget:
        verdict = "fits"
    elif peak <= hard:
        verdict = "fits_slowly"
        reasons.append(
            f"predicted peak {peak:.1f} GB exceeds free memory ({budget / 0.9:.1f} GB); "
            "expect swapping"
        )
    else:
        verdict = "does_not_fit"
        reasons.append(
            f"predicted peak {peak:.1f} GB exceeds {hard / 0.9:.1f} GB "
            f"(total memory minus a {OS_RESERVE_GB:.0f} GB reserve for the OS)"
        )

    if backend == "torch" and not facts.has_cuda and spec.params_b > 0.6 and verdict == "fits":
        verdict = "fits_slowly"
        reasons.append("CPU training above ~0.5B parameters takes hours; prefer a smaller model")
    if TIER_RANK[spec.min_tier] > TIER_RANK[facts.tier] and verdict == "fits":
        reasons.append(f"the catalogue lists this model for the {spec.min_tier} tier and up")

    tps = _tokens_per_second(backend, facts.tier, facts, spec.params_b)
    minutes = preset.iters * preset.batch_size * preset.seq_len / tps / 60
    return Feasibility(
        model_id=spec.id,
        backend=backend,
        fits=verdict,
        predicted_peak_gb=round(peak, 2),
        resident_gb=resident,
        budget_gb=round(budget, 2),
        breakdown_gb={
            "weights": round(weights, 3),
            "lora_state": round(lora_state, 3),
            "activations": round(activations, 3),
            "overhead": RUNTIME_OVERHEAD_GB,
        },
        predicted_minutes=round(minutes, 1),
        reasons=reasons,
        config=preset,
    )


def recommend(facts: HardwareFacts, backend: str, preset: Preset | None = None) -> Recommendation:
    """Pick the largest catalogue model that fits this machine on ``backend``.

    Candidates are the specialist-role models the backend can run (teacher models such as
    the 7B are listed but never recommended as a base) whose ``min_tier`` is at or below the
    machine's tier, largest first; the first that ``fits`` wins, then the first that
    ``fits_slowly``. ``torch`` is pinned to SmolLM2-135M (CPU training must stay minutes).

    Args:
        facts: The machine.
        backend: mlx / torch / mock.
        preset: Override the tier preset (what-if).

    Returns:
        A ``Recommendation``.
    """
    tier = facts.tier
    preset = preset or preset_for(backend, tier)
    candidates: list[Feasibility] = []
    specs = [s for s in CATALOG if s.repo_for(backend) is not None and s.family != "mock"]
    if backend == "mock":
        specs = [get_model("mock-tiny")]
    for spec in sorted(specs, key=lambda s: -s.params_b):
        candidates.append(predict_feasibility(facts, spec, backend, preset))

    def eligible(c: Feasibility) -> bool:
        spec = get_model(c.model_id)
        gated = "extra terms" in spec.licence
        return (
            spec.role == "specialist" and TIER_RANK[spec.min_tier] <= TIER_RANK[tier] and not gated
        )

    pick: Feasibility | None = None
    if backend == "torch":
        pick = next(c for c in candidates if c.model_id == "smollm2-135m")
    else:
        for verdict in ("fits", "fits_slowly"):
            pick = next((c for c in candidates if eligible(c) and c.fits == verdict), None)
            if pick:
                break
    if pick is None:
        pick = candidates[-1]  # the smallest model, with its honest verdict
    return Recommendation(
        backend=backend, tier=tier, model_id=pick.model_id, feasibility=pick, candidates=candidates
    )


# --- service -----------------------------------------------------------------------------------


class AutopilotService:
    """Stores profiles and answers the M1 endpoints."""

    def __init__(self, session: Session, data_dir: Path | None = None) -> None:
        """Bind to a session (the caller commits) and the data directory."""
        self._session = session
        self._data_dir = data_dir

    def profile_on_startup(self, backend_selected: str) -> HardwareProfile:
        """Probe, recommend for the ideal backend, and store a ``hardware_profiles`` row.

        Args:
            backend_selected: The backend the API actually started with.

        Returns:
            The stored row.
        """
        facts = probe_hardware(self._data_dir)
        recommendation = recommend(facts, facts.ideal_backend)
        row = HardwareProfile(
            platform=facts.platform,
            os_version=facts.os_version,
            chip=facts.chip,
            cpu_cores=facts.cpu_cores,
            total_memory_gb=facts.total_memory_gb,
            available_memory_gb=facts.available_memory_gb,
            gpu=facts.gpu,
            gpu_memory_gb=facts.gpu_memory_gb,
            free_disk_gb=facts.free_disk_gb,
            tier=facts.tier,
            backend_selected=backend_selected,
            backends_available=[k for k, v in available_backends().items() if v],
            recommended_config=recommendation.to_dict(),
        )
        self._session.add(row)
        self._session.flush()
        return row

    def latest_profile(self) -> HardwareProfile | None:
        """The most recent stored profile, if any."""
        return self._session.scalar(
            select(HardwareProfile).order_by(HardwareProfile.created_at.desc()).limit(1)
        )

    @staticmethod
    def facts_from_row(row: HardwareProfile) -> HardwareFacts:
        """Rebuild ``HardwareFacts`` from a stored profile (used for what-if queries)."""
        return HardwareFacts(
            platform=row.platform,
            os_version=row.os_version,
            chip=row.chip,
            cpu_cores=row.cpu_cores,
            total_memory_gb=row.total_memory_gb,
            available_memory_gb=row.available_memory_gb,
            gpu=row.gpu,
            gpu_memory_gb=row.gpu_memory_gb,
            free_disk_gb=row.free_disk_gb,
        )
