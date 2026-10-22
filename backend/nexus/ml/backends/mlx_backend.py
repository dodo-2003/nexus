"""The ``mlx`` backend: Apple Silicon inference and QLoRA training with ``mlx-lm``.

What this file does: loads a (pre-quantised, 4-bit) base model once, generates with per-token
log-probabilities via ``mlx_lm.stream_generate``, hot-swaps adapters by unwrapping and
re-wrapping the LoRA layers (``remove_lora_layers`` / ``linear_to_lora_layers`` + weights),
keeps adapter weights in memory for warm swaps, and trains LoRA on the quantised base through
``mlx_lm.tuner.trainer.train`` (that is QLoRA: LoRA on 4-bit weights). All ``mlx_lm`` calls
live in this file so a version bump touches one place (the version is pinned in pyproject).
Proposal: M4 QLoRA Training Engine (the Mac path the thesis measures), M5 Multi-Adapter
Runtime ("hot-swapped against one resident base"), M6 (log-probs are the v0 confidence).
Connects: ``select.pick_backend("mlx")``; ``m5_registry.runtime`` and ``m4_training.worker``.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from nexus.core.errors import BackendUnavailableError
from nexus.ml.backends.base import (
    ChatMessage,
    GenerationResult,
    ProgressCallback,
    StopCheck,
    StreamChunk,
    TrainConfig,
    TrainingCancelled,
    TrainProgress,
    TrainResult,
)

ADAPTER_WEIGHTS = "adapters.safetensors"
ADAPTER_CONFIG = "adapter_config.json"

# Imported at module level on purpose: ``select.pick_backend`` only imports this module once
# mlx-lm is known to be installed, and pyright needs the real base class for the callback.
from mlx_lm.tuner.callbacks import TrainingCallback  # noqa: E402

# This module is only imported by ``select.pick_backend`` once mlx-lm is known to import,
# so a plain import is safe here (and lets pyright see the real base class).


def _mlx() -> tuple[Any, Any]:
    """Import mlx and mlx_lm lazily with a clear error when they are missing."""
    try:
        import mlx.core as mx
        import mlx_lm
    except ImportError as exc:  # pragma: no cover - guarded by select.available_backends
        raise BackendUnavailableError(
            "mlx-lm is not installed; run `make setup-mlx` on an Apple Silicon Mac"
        ) from exc
    return mx, mlx_lm


class _Callback(TrainingCallback):
    """Adapter from mlx-lm's callback protocol to our ``TrainProgress``."""

    def __init__(
        self, total: int, started: float, on_progress: ProgressCallback, should_stop: StopCheck
    ) -> None:
        self.total = total
        self.started = started
        self.on_progress = on_progress
        self.should_stop = should_stop
        self.last_valid: float | None = None
        self.train_losses: list[tuple[int, float]] = []
        self.valid_losses: list[tuple[int, float]] = []

    def _peak_mb(self) -> float:
        mx, _ = _mlx()
        return float(mx.get_peak_memory()) / 1024**2

    def on_train_loss_report(self, info: dict[str, Any]) -> None:
        """Called every ``steps_per_report`` iterations."""
        if self.should_stop():
            raise TrainingCancelled("cancelled")
        step = int(info["iteration"])
        loss = float(info["train_loss"])
        self.train_losses.append((step, round(loss, 4)))
        valid = self.last_valid
        self.last_valid = None
        self.on_progress(
            TrainProgress(
                step=step,
                total=self.total,
                train_loss=round(loss, 4),
                valid_loss=None if valid is None else round(valid, 4),
                elapsed_s=time.perf_counter() - self.started,
                peak_memory_mb=self._peak_mb(),
                message=f"iter {step}/{self.total} loss {loss:.3f}"
                + (f" valid {valid:.3f}" if valid is not None else "")
                + f", {info.get('tokens_per_second', info.get('tokens_per_sec', 0)):.0f} tok/s",
            )
        )

    def on_val_loss_report(self, info: dict[str, Any]) -> None:
        """Called at iteration 1, every ``steps_per_eval``, and at the end."""
        step = int(info["iteration"]) + 1
        self.last_valid = float(info["val_loss"])
        self.valid_losses.append((step, round(self.last_valid, 4)))


class MlxBackend:
    """Inference and QLoRA training on Apple Silicon. See the module docstring."""

    name = "mlx"

    def __init__(self) -> None:
        """Create the backend without loading a model."""
        self._model: Any = None
        self._tokenizer: Any = None
        self._repo: str | None = None
        self._active: str | None = None  # adapter dir currently applied
        self._cache: dict[
            str, tuple[dict[str, Any], dict[str, Any]]
        ] = {}  # dir -> (config, weights)

    # --- InferenceBackend ------------------------------------------------------------------

    def load_base(self, model_id: str) -> None:
        """Load the base model and tokenizer (downloads from the Hub on first use)."""
        _, mlx_lm = _mlx()
        self._model, self._tokenizer = mlx_lm.load(model_id)
        self._repo = model_id
        self._active = None
        self._cache = {}

    def is_loaded(self) -> bool:
        """True once a base model is resident."""
        return self._model is not None

    def _ensure(self) -> None:
        if self._model is None:
            raise BackendUnavailableError("no base model loaded; call load_base first")

    def _read_adapter(self, adapter_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
        """Read ``adapter_config.json`` and the weights into memory (the warm-swap cache)."""
        mx, _ = _mlx()
        key = str(adapter_dir)
        if key not in self._cache:
            config = json.loads((adapter_dir / ADAPTER_CONFIG).read_text(encoding="utf-8"))
            weights = mx.load(str(adapter_dir / ADAPTER_WEIGHTS))
            self._cache[key] = (config, weights)
        return self._cache[key]

    def load_adapter(self, adapter_dir: Path) -> float:
        """Apply the adapter: unwrap any current LoRA layers, wrap, load the small matrices.

        This is the swap the proposal measures: only the adapter matrices move; the base
        weights stay where they are.
        """
        self._ensure()
        from mlx_lm.tuner.utils import linear_to_lora_layers, remove_lora_layers

        started = time.perf_counter()
        adapter_dir = Path(adapter_dir)
        config, weights = self._read_adapter(adapter_dir)
        if self._active is not None:
            remove_lora_layers(self._model)
        linear_to_lora_layers(
            self._model,
            int(config["num_layers"]),
            config["lora_parameters"],
            use_dora=config.get("fine_tune_type") == "dora",
        )
        self._model.load_weights(list(weights.items()), strict=False)
        self._model.eval()
        self._active = str(adapter_dir)
        return (time.perf_counter() - started) * 1000

    def unload_adapter(self) -> float:
        """Unwrap the LoRA layers so the base answers as the generalist."""
        started = time.perf_counter()
        if self._active is not None and self._model is not None:
            from mlx_lm.tuner.utils import remove_lora_layers

            remove_lora_layers(self._model)
        self._active = None
        return (time.perf_counter() - started) * 1000

    def evict_adapter(self, adapter_dir: Path) -> None:
        """Drop cached adapter weights."""
        self._cache.pop(str(Path(adapter_dir)), None)

    def cached_adapters(self) -> list[str]:
        """Adapter directories whose weights are in memory."""
        return list(self._cache)

    def _prompt(self, messages: list[ChatMessage]) -> Any:
        return self._tokenizer.apply_chat_template(
            [{"role": m.role, "content": m.content} for m in messages],
            add_generation_prompt=True,
        )

    def generate(
        self,
        messages: list[ChatMessage],
        *,
        max_tokens: int = 256,
        temperature: float = 0.0,
        stop: list[str] | None = None,
    ) -> GenerationResult:
        """Generate the whole answer (via the streaming path) with per-token log-probs."""
        result: GenerationResult | None = None
        for chunk in self.stream_generate(
            messages, max_tokens=max_tokens, temperature=temperature, stop=stop
        ):
            if chunk.done:
                result = chunk.result
        assert result is not None
        return result

    def stream_generate(
        self,
        messages: list[ChatMessage],
        *,
        max_tokens: int = 256,
        temperature: float = 0.0,
        stop: list[str] | None = None,
    ) -> Iterator[StreamChunk]:
        """Yield text as it is generated; the last chunk carries the ``GenerationResult``."""
        self._ensure()
        _, mlx_lm = _mlx()
        from mlx_lm.sample_utils import make_sampler

        started = time.perf_counter()
        prompt = self._prompt(messages)
        sampler = make_sampler(temp=temperature)
        pieces: list[str] = []
        logprobs: list[float] = []
        prompt_tokens = 0
        finish = "stop"
        text_so_far = ""
        for response in mlx_lm.stream_generate(
            self._model, self._tokenizer, prompt, max_tokens=max_tokens, sampler=sampler
        ):
            prompt_tokens = int(response.prompt_tokens)
            logprobs.append(float(response.logprobs[response.token]))
            pieces.append(response.text)
            text_so_far += response.text
            if stop and any(s in text_so_far for s in stop):
                finish = "stop"
                break
            yield StreamChunk(text=response.text)
            if response.finish_reason:
                finish = str(response.finish_reason)
        text = "".join(pieces)
        if stop:
            cut = min((text.find(s) for s in stop if s in text), default=-1)
            if cut >= 0:
                text = text[:cut]
        result = GenerationResult(
            text=text.strip(),
            logprobs=logprobs,
            prompt_tokens=prompt_tokens,
            completion_tokens=len(logprobs),
            latency_ms=(time.perf_counter() - started) * 1000,
            finish_reason=finish,
            model=self._repo or "",
            adapter=Path(self._active).name if self._active else None,
        )
        yield StreamChunk(text="", done=True, result=result)

    def memory_usage_mb(self) -> float:
        """Active MLX memory in MB."""
        mx, _ = _mlx()
        return float(mx.get_active_memory()) / 1024**2

    # --- TrainingBackend -------------------------------------------------------------------

    def train(
        self, config: TrainConfig, on_progress: ProgressCallback, should_stop: StopCheck
    ) -> TrainResult:
        """QLoRA: LoRA layers on the quantised base, trained with mlx-lm's loop.

        Mirrors what ``python -m mlx_lm lora --train`` does, but in-process so progress and
        cancellation flow through our callbacks. Writes ``adapters.safetensors`` and
        ``adapter_config.json`` in ``config.adapter_dir``, the layout ``load_adapter`` reads.

        Args:
            config: ``base_model`` is the mlx-community repo id here.
            on_progress: Called every iteration.
            should_stop: Polled every iteration.

        Returns:
            ``TrainResult`` with ``precision="4bit-qlora"``.
        """
        mx, mlx_lm = _mlx()
        import mlx.optimizers as optim
        from mlx_lm.tuner.datasets import CacheDataset, load_local_dataset
        from mlx_lm.tuner.trainer import TrainingArgs, train
        from mlx_lm.tuner.utils import linear_to_lora_layers

        started = time.perf_counter()
        mx.random.seed(config.seed)
        mx.reset_peak_memory()
        model, tokenizer = mlx_lm.load(config.base_model)
        model.freeze()
        lora_parameters = {
            "rank": config.rank,
            "scale": config.alpha / config.rank,  # mlx-lm's "scale" is alpha / rank
            "dropout": config.dropout,
        }
        linear_to_lora_layers(model, config.num_layers, lora_parameters)
        model.train()

        data_args = SimpleNamespace(mask_prompt=True)
        train_set, valid_set, _test = load_local_dataset(config.data_dir, tokenizer, data_args)
        if len(train_set) == 0:
            raise BackendUnavailableError("train.jsonl is empty")
        # mlx-lm needs at least one full batch per split: shrink the batch for tiny train sets
        # and skip validation when the valid set cannot fill a batch.
        batch_size = max(1, min(config.batch_size, len(train_set)))
        notes: list[str] = []
        if batch_size != config.batch_size:
            notes.append(f"batch size reduced to {batch_size} (only {len(train_set)} records)")
        use_valid = len(valid_set) >= batch_size
        if not use_valid and len(valid_set):
            notes.append(f"validation skipped: {len(valid_set)} records < batch size {batch_size}")
        config.adapter_dir.mkdir(parents=True, exist_ok=True)
        args = TrainingArgs(
            batch_size=batch_size,
            iters=config.iters,
            val_batches=4,
            steps_per_report=1,
            steps_per_eval=max(1, config.eval_every),
            steps_per_save=max(1, config.iters),
            max_seq_length=config.seq_len,
            adapter_file=str(config.adapter_dir / ADAPTER_WEIGHTS),
            grad_checkpoint=False,
        )
        callback = _Callback(config.iters, started, on_progress, should_stop)
        optimizer = optim.Adam(learning_rate=config.learning_rate)
        train(
            model=model,
            optimizer=optimizer,
            train_dataset=CacheDataset(train_set),
            val_dataset=CacheDataset(valid_set) if use_valid else None,
            args=args,
            training_callback=callback,
        )
        # mlx-lm saves the weights; we save the config the loader needs next to them.
        (config.adapter_dir / ADAPTER_CONFIG).write_text(
            json.dumps(
                {
                    "fine_tune_type": "lora",
                    "num_layers": config.num_layers,
                    "lora_parameters": lora_parameters,
                    "model": config.base_model,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        if not (config.adapter_dir / ADAPTER_WEIGHTS).exists():
            # steps_per_save may not have fired on the last iteration: save explicitly.
            from mlx.utils import tree_flatten

            adapter_weights = dict(tree_flatten(model.trainable_parameters()))
            mx.save_safetensors(str(config.adapter_dir / ADAPTER_WEIGHTS), adapter_weights)
        return TrainResult(
            adapter_dir=config.adapter_dir,
            precision="4bit-qlora",
            steps=config.iters,
            duration_s=time.perf_counter() - started,
            train_losses=callback.train_losses,
            valid_losses=callback.valid_losses,
            peak_memory_mb=float(mx.get_peak_memory()) / 1024**2,
            extra={"lora_scale": lora_parameters["scale"], "notes": notes},
        )
