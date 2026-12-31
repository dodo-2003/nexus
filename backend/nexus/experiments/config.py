"""Experiment configs for ``make bench``: the YAML schema, validated by pydantic.

What this file does: defines ``ExperimentConfig`` (one YAML file in ``experiments/``) and
``load_config`` / ``read_config``, which read the YAML and turn every mistake into a
``BenchError`` naming the field (``read_config`` also returns the bytes it read, so the copy in
``results/`` is what ran). Unknown keys are errors, so a typo never silently falls back to a
default. Field names follow the APIs they feed: ``synthesis`` -> M3 ``GenerateIn``,
``training`` -> M4 ``TrainingRunIn`` (or ``adapter_zip`` -> M5's import, which skips synthesis
and training), ``evaluation`` -> M8 ``EvaluateIn``; ``cloud`` and ``prices`` -> the settings
M8's cloud candidate reads; ``energy`` -> the tariff and wattage settings M8 prices local
energy with. ``pool.max_rows`` is the logged-data size N (research plan E1): a seeded sample
of the pool, stratified by label for classify tasks.
Proposal: M8 Evaluation Harness; roadmap rule 2 ("one command produces every number").
Connects: ``runner.py`` and ``cost.py`` read the validated config; ``experiments/README.md``
documents every field; ``tests/test_experiments.py`` covers the validation errors.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from nexus.core.errors import NotFoundError
from nexus.experiments.errors import BenchError
from nexus.ml.catalog import get_model
from nexus.modules.m6_dispatcher.cloud import is_loopback_url

Backend = Literal["mock", "torch", "mlx"]
Candidate = Literal["base", "adapter", "cloud"]


class _Strict(BaseModel):
    """Base for every config section: unknown keys are rejected, not ignored."""

    model_config = ConfigDict(extra="forbid")


class SynthesisConfig(_Strict):
    """M3 synthesis (``POST /api/v1/datasets/generate``)."""

    teacher: Literal["local", "endpoint"] = Field(
        default="local",
        description=(
            "local = the resident model of this run's backend (free); endpoint = an "
            "OpenAI-compatible teacher (M3's endpoint teacher, PR #3)."
        ),
    )
    target_size: int = Field(default=60, ge=5, le=5000, description="Synthetic examples wanted.")
    valid_fraction: float = Field(default=0.15, ge=0.0, le=0.5)
    base_url: str | None = Field(default=None, description="endpoint only: the teacher's URL.")
    model: str | None = Field(default=None, description="endpoint only: the teacher's model.")

    @model_validator(mode="after")
    def _endpoint_fields(self) -> SynthesisConfig:
        if self.teacher == "endpoint":
            missing = [k for k in ("base_url", "model") if not getattr(self, k)]
            if missing:
                raise ValueError(f"teacher: endpoint needs {' and '.join(missing)}")
        elif self.base_url or self.model:
            raise ValueError("base_url and model are only used with teacher: endpoint")
        return self


class PoolConfig(_Strict):
    """Which ``pool.jsonl`` rows the run imports."""

    max_rows: int | None = Field(
        default=None,
        ge=5,
        le=1_000_000,
        description=(
            "Import a seeded sample of this many pool rows (stratified by label for classify "
            "tasks): the logged-data size N of research plan E1. Unset: the whole pool."
        ),
    )
    per_label: int | None = Field(
        default=None,
        ge=1,
        le=100_000,
        description=(
            "Classify only: import a seeded sample of this many pool rows per label (a label "
            "with fewer keeps all of them), e.g. M3's '3 seeds per label' check. Not with "
            "max_rows."
        ),
    )

    @model_validator(mode="after")
    def _one_size(self) -> PoolConfig:
        """``max_rows`` and ``per_label`` both set the pool size: allow one."""
        if self.max_rows is not None and self.per_label is not None:
            raise ValueError("pool: set max_rows or per_label, not both")
        return self


# Training fields sent to M4 as overrides; an imported adapter (``adapter_zip``) takes none.
TRAINING_OVERRIDES = (
    "iters",
    "rank",
    "alpha",
    "learning_rate",
    "batch_size",
    "seq_len",
    "num_layers",
)


class TrainingConfig(_Strict):
    """M4 training (``POST /api/v1/training/runs``). Unset fields keep M1's tier preset."""

    preset: Literal["small", "medium", "custom"] = "small"
    iters: int | None = Field(default=None, ge=1, le=100000)
    rank: int | None = Field(default=None, ge=1, le=256)
    alpha: int | None = Field(default=None, ge=1, le=512)
    learning_rate: float | None = Field(default=None, gt=0, le=1)
    batch_size: int | None = Field(default=None, ge=1, le=64)
    seq_len: int | None = Field(default=None, ge=32, le=32768)
    num_layers: int | None = Field(default=None, ge=1, le=128)
    adapter_zip: str | None = Field(
        default=None,
        min_length=1,
        description=(
            "An M5 export zip (for example trained on Kaggle) to import instead of training, "
            "relative to the repo root or absolute. Synthesis and training are then skipped."
        ),
    )

    @model_validator(mode="after")
    def _zip_takes_no_overrides(self) -> TrainingConfig:
        if self.adapter_zip:
            given = [k for k in TRAINING_OVERRIDES if getattr(self, k) is not None]
            if given:
                raise ValueError(
                    f"adapter_zip imports a trained adapter, so {', '.join(given)} would be "
                    "ignored: remove them"
                )
        return self


# The held-out sub-sample's seed when a config sets none. It is not the experiment ``seed``:
# runs that differ only in ``seed`` must score the same test items (pre-registration
# section 7: paired tests across three seeds). The pre-registration fixes the value (open
# item 14); a pre-registered config should then set ``evaluation.heldout_seed`` itself.
DEFAULT_HELDOUT_SEED = 0


class EvaluationConfig(_Strict):
    """M8 evaluation (``POST /api/v1/evaluations``) on the held-out set."""

    candidates: list[Candidate] = Field(default_factory=lambda: ["base", "adapter"], min_length=1)
    max_examples: int = Field(default=200, ge=1, le=5000)
    heldout_seed: int = Field(
        default=DEFAULT_HELDOUT_SEED,
        description=(
            "Seeds the sample of official test rows M8 scores when there are more than "
            "max_examples. Kept apart from the experiment seed, so changing seed alone "
            "scores the same rows."
        ),
    )

    @model_validator(mode="after")
    def _unique(self) -> EvaluationConfig:
        if len(set(self.candidates)) != len(self.candidates):
            raise ValueError("candidates must not repeat")
        return self


class CloudConfig(_Strict):
    """The cloud candidate's client (M8 reads these through the settings store)."""

    client: Literal["mock", "openai_compatible"] = "mock"
    base_url: str | None = None
    model: str | None = None

    @model_validator(mode="after")
    def _openai_fields(self) -> CloudConfig:
        if self.client == "openai_compatible":
            missing = [k for k in ("base_url", "model") if not getattr(self, k)]
            if missing:
                raise ValueError(f"client: openai_compatible needs {' and '.join(missing)}")
        return self


class PricesConfig(_Strict):
    """Published token prices, used to quote paid steps and to price the cloud candidate."""

    input_usd_per_1m: float = Field(ge=0)
    output_usd_per_1m: float = Field(ge=0)
    source: str | None = Field(
        default=None, description="Where and when the price was read, e.g. a pricing URL + date."
    )


class EnergyConfig(_Strict):
    """How M8 prices local energy (the settings store's tariff and estimate wattage)."""

    electricity_usd_per_kwh: float | None = Field(
        default=None,
        ge=0,
        description="The tariff M8 multiplies energy by. Unset: the settings default.",
    )
    local_power_watts: float | None = Field(
        default=None,
        gt=0,
        description="The machine's draw for the watts x seconds estimate (when no meter ran).",
    )
    tariff_source: str | None = Field(
        default=None,
        description=(
            "Where the tariff comes from, e.g. the bill, its PKR/kWh and the PKR/USD rate used."
        ),
    )


class TimeoutsConfig(_Strict):
    """How long to wait for each job before giving up (seconds)."""

    synthesis_s: float = Field(default=3600, gt=0)
    training_s: float = Field(default=6 * 3600, gt=0)
    evaluation_s: float = Field(default=3600, gt=0)


class ExperimentConfig(_Strict):
    """One ``experiments/<name>.yaml`` file."""

    name: str = Field(
        pattern=r"^[a-z0-9][a-z0-9-]{0,62}$",
        description="Lower-case slug; names the results folder and the data folder.",
    )
    description: str = ""
    pack: str = Field(min_length=1, description="Benchmark pack folder, relative to the repo.")
    backend: Backend
    model: str | None = Field(default=None, description="Catalogue id; default: M1's pick.")
    seed: int = 42
    pool: PoolConfig = Field(default_factory=PoolConfig)
    synthesis: SynthesisConfig = Field(default_factory=SynthesisConfig)
    training: TrainingConfig = Field(default_factory=TrainingConfig)
    evaluation: EvaluationConfig = Field(default_factory=EvaluationConfig)
    cloud: CloudConfig | None = None
    prices: PricesConfig | None = None
    energy: EnergyConfig = Field(default_factory=EnergyConfig)
    timeouts: TimeoutsConfig = Field(default_factory=TimeoutsConfig)

    @model_validator(mode="after")
    def _model_runs_on_backend(self) -> ExperimentConfig:
        if self.model is None:
            return self
        try:
            spec = get_model(self.model)
        except NotFoundError as exc:
            raise ValueError(f"model {self.model!r} is not in the catalogue") from exc
        if spec.repo_for(self.backend) is None:
            raise ValueError(f"model {self.model!r} has no weights for backend {self.backend!r}")
        return self

    @property
    def cloud_client(self) -> str:
        """The cloud candidate's client (``mock`` when the config has no ``cloud`` section)."""
        return self.cloud.client if self.cloud else "mock"

    @property
    def cloud_on_this_machine(self) -> bool:
        """True when the cloud candidate is an OpenAI-compatible server on loopback.

        That is the research plan's free "cloud" tier (``mlx_lm.server`` on the bench, section
        4.2): nothing is paid and no key is needed.
        """
        return bool(
            self.cloud
            and self.cloud.client == "openai_compatible"
            and self.cloud.base_url
            and is_loopback_url(self.cloud.base_url)
        )


def _format_errors(exc: ValidationError) -> str:
    """One line per problem: ``training.iters: Input should be greater than or equal to 1``."""
    lines = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err["loc"]) or "(top level)"
        lines.append(f"  {loc}: {err['msg']}")
    return "\n".join(lines)


def parse_config(data: Any, source: str = "config") -> ExperimentConfig:
    """Validate an already-parsed YAML document.

    Args:
        data: What ``yaml.safe_load`` returned.
        source: Name used in error messages (normally the file path).

    Returns:
        The validated config.

    Raises:
        BenchError: The document is not a mapping or a field is wrong.
    """
    if not isinstance(data, dict):
        raise BenchError(f"{source}: the config must be a YAML mapping (key: value lines)")
    try:
        return ExperimentConfig.model_validate(data)
    except ValidationError as exc:
        raise BenchError(
            f"{source} is not a valid experiment config:\n{_format_errors(exc)}"
        ) from exc


def read_config(path: Path) -> tuple[ExperimentConfig, bytes]:
    """Read an experiment config file once and validate it.

    The exact bytes are returned with the config so ``results/config.yaml`` is a copy of what
    was read at the start, even if the file is edited while a long run is going.

    Args:
        path: The YAML file.

    Returns:
        ``(config, raw)``: the validated config and the file's bytes as read.

    Raises:
        BenchError: Missing file, bad encoding, bad YAML or an invalid field.
    """
    if not path.is_file():
        raise BenchError(f"config not found: {path}")
    raw = path.read_bytes()
    try:
        data = yaml.safe_load(raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise BenchError(f"{path} is not UTF-8 text: {exc}") from exc
    except yaml.YAMLError as exc:
        raise BenchError(f"{path} is not valid YAML: {exc}") from exc
    return parse_config(data, str(path)), raw


def load_config(path: Path) -> ExperimentConfig:
    """Read and validate an experiment config file.

    Args:
        path: The YAML file.

    Returns:
        The validated config.

    Raises:
        BenchError: Missing file, bad encoding, bad YAML or an invalid field.
    """
    return read_config(path)[0]
