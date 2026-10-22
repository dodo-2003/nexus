"""The two Protocols every ML backend implements, and the dataclasses they exchange.

What this file does: defines ``InferenceBackend`` (load a base model, hot-swap an adapter,
generate text with per-token log-probabilities) and ``TrainingBackend`` (fine-tune an adapter
from JSONL with progress callbacks). ``mlx``, ``torch`` and ``mock`` all satisfy both.
Proposal: M4 (training), M5 (runtime), M6 (log-probabilities are the v0 confidence signal);
ADR 0003.
Connects: ``select.pick_backend`` returns an object implementing both; ``m5_registry.runtime``
drives inference; ``m4_training.worker`` drives training.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


@dataclass(slots=True)
class ChatMessage:
    """One chat turn. ``role`` is system / user / assistant."""

    role: str
    content: str


@dataclass(slots=True)
class GenerationResult:
    """What a generation call returns, including the numbers M6 and M8 need."""

    text: str
    logprobs: list[float] = field(default_factory=list)  # one per generated token
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    finish_reason: str = "stop"  # stop / length
    model: str = ""
    adapter: str | None = None

    @property
    def mean_logprob(self) -> float | None:
        """Mean token log-probability: the v0 confidence signal (``None`` if no tokens)."""
        if not self.logprobs:
            return None
        return sum(self.logprobs) / len(self.logprobs)


@dataclass(slots=True)
class StreamChunk:
    """A piece of streamed text. The last chunk carries ``done=True`` and the full result."""

    text: str
    done: bool = False
    result: GenerationResult | None = None


@dataclass(slots=True)
class TrainConfig:
    """Everything a training backend needs.

    ``m4_training.service`` builds it; the recipe written next to the adapter is this object
    plus provenance (dataset id, versions, timestamps).
    """

    run_id: str
    base_model: str  # catalogue id (resolved to a repo id per backend)
    data_dir: Path  # contains train.jsonl and valid.jsonl in chat format
    adapter_dir: Path  # where the adapter is written
    rank: int = 8
    alpha: int = 16
    dropout: float = 0.0
    learning_rate: float = 1e-4
    iters: int = 100
    batch_size: int = 2
    seq_len: int = 512
    eval_every: int = 25
    seed: int = 42
    num_layers: int = 8  # how many transformer blocks get LoRA (mlx-lm's --num-layers)
    task_type: str = "classify"
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class TrainProgress:
    """A progress report from inside a training loop."""

    step: int
    total: int
    train_loss: float | None = None
    valid_loss: float | None = None
    elapsed_s: float = 0.0
    peak_memory_mb: float | None = None
    message: str = ""

    @property
    def fraction(self) -> float:
        """Completed fraction (0..1)."""
        return min(1.0, self.step / self.total) if self.total else 0.0


@dataclass(slots=True)
class TrainResult:
    """What a finished training run produced."""

    adapter_dir: Path
    precision: str  # "4bit-qlora", "bf16-lora", "fp32-lora", "mock"
    steps: int
    duration_s: float
    train_losses: list[tuple[int, float]] = field(default_factory=list)
    valid_losses: list[tuple[int, float]] = field(default_factory=list)
    peak_memory_mb: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class TrainingCancelled(Exception):  # noqa: N818 (a control-flow signal, not an error)
    """Raised by a backend's ``train`` when ``should_stop()`` returned true."""


ProgressCallback = Callable[[TrainProgress], None]
StopCheck = Callable[[], bool]


@runtime_checkable
class InferenceBackend(Protocol):
    """Loads one base model, swaps adapters on it, and generates text."""

    name: str

    def load_base(self, model_id: str) -> None:
        """Load the resident base model for catalogue id ``model_id`` (downloads if needed)."""
        ...

    def is_loaded(self) -> bool:
        """True once a base model is resident."""
        ...

    def load_adapter(self, adapter_dir: Path) -> float:
        """Attach the adapter in ``adapter_dir``; return the swap time in milliseconds."""
        ...

    def unload_adapter(self) -> float:
        """Detach the current adapter (back to the generalist); return milliseconds taken."""
        ...

    def evict_adapter(self, adapter_dir: Path) -> None:
        """Drop any cached weights for ``adapter_dir`` (the runtime's LRU calls this)."""
        ...

    def cached_adapters(self) -> list[str]:
        """Directories whose weights are held in memory for a fast re-swap."""
        ...

    def generate(
        self,
        messages: list[ChatMessage],
        *,
        max_tokens: int = 256,
        temperature: float = 0.0,
        stop: list[str] | None = None,
    ) -> GenerationResult:
        """Generate a reply to ``messages`` with the current adapter (or none)."""
        ...

    def stream_generate(
        self,
        messages: list[ChatMessage],
        *,
        max_tokens: int = 256,
        temperature: float = 0.0,
        stop: list[str] | None = None,
    ) -> Iterator[StreamChunk]:
        """Like ``generate`` but yields text as it is produced; the last chunk has the result."""
        ...

    def memory_usage_mb(self) -> float:
        """Approximate memory the loaded model occupies, in MB (0 if unknown)."""
        ...


@runtime_checkable
class TrainingBackend(Protocol):
    """Fine-tunes a LoRA adapter."""

    name: str

    def train(
        self, config: TrainConfig, on_progress: ProgressCallback, should_stop: StopCheck
    ) -> TrainResult:
        """Run the training loop described by ``config``.

        Args:
            config: Model, data, hyper-parameters and output directory.
            on_progress: Called every few steps with losses and memory.
            should_stop: Polled between steps; when true the backend raises
                ``TrainingCancelled`` after saving what it can.

        Returns:
            A ``TrainResult`` pointing at the adapter directory.
        """
        ...
