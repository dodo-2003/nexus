"""The ``torch`` backend: PyTorch + Hugging Face transformers + PEFT, on any OS.

What this file does: inference with per-token log-probabilities, adapter hot-swap through
PEFT's named adapters, and a short LoRA training loop on a bf16 (CUDA) or fp32 (CPU) base.
This is plain LoRA, not QLoRA: 4-bit training needs ``bitsandbytes``, which is CUDA-only in
practice, so CPU users get LoRA on full-precision weights and the run is labelled
``fp32-lora`` / ``bf16-lora`` so nobody mistakes it for the Mac QLoRA path.
Proposal: M4 QLoRA Training Engine (CPU path), M5 Multi-Adapter Runtime, M6 (log-probs);
ADR 0003.
Connects: ``select.pick_backend("torch")``; ``m5_registry.runtime`` drives inference;
``m4_training.worker`` drives ``train``. Every transformers / peft import lives here.
"""

from __future__ import annotations

import json
import math
import os
import random
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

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

LORA_TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj"]
VALID_BATCHES_MAX = 8  # validation examples per evaluation (keeps CPU eval cheap)


def _torch() -> Any:
    try:
        import torch
    except ImportError as exc:  # pragma: no cover - guarded by select.available_backends
        raise BackendUnavailableError("torch is not installed; run `make setup-torch`") from exc
    return torch


class TorchBackend:
    """Inference and LoRA training with transformers + PEFT. See the module docstring."""

    name = "torch"

    def __init__(self, device: str | None = None, threads: int | None = None) -> None:
        """Create the backend without loading a model.

        Args:
            device: ``cuda`` or ``cpu``; default picks CUDA when available, else CPU. MPS is
                deliberately not used for training (numerics differ and some ops fall back).
            threads: CPU threads for torch (default: up to 8).
        """
        torch = _torch()
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        torch.set_num_threads(threads or min(8, os.cpu_count() or 4))
        self._model: Any = None
        self._tokenizer: Any = None
        self._peft: Any = None  # PeftModel wrapping the base once an adapter was ever loaded
        self._active: str | None = None  # adapter dir currently enabled
        self._loaded_names: dict[str, str] = {}  # adapter dir -> PEFT adapter name
        self._model_repo: str | None = None

    # --- InferenceBackend ------------------------------------------------------------------

    def load_base(self, model_id: str) -> None:
        """Download (if needed) and load the base model and tokenizer.

        Args:
            model_id: A Hugging Face repo id (the catalogue's ``hf_repo``).
        """
        torch = _torch()
        from transformers import AutoModelForCausalLM, AutoTokenizer

        dtype = torch.bfloat16 if self.device == "cuda" else torch.float32
        self._tokenizer = AutoTokenizer.from_pretrained(model_id)
        if self._tokenizer.pad_token is None:
            self._tokenizer.pad_token = self._tokenizer.eos_token
        # cast: transformers' Auto* classes confuse static checkers (classmethod on a stub).
        self._model = cast(Any, AutoModelForCausalLM).from_pretrained(model_id, dtype=dtype)
        self._model.to(self.device)
        self._model.eval()
        self._peft = None
        self._active = None
        self._loaded_names = {}
        self._model_repo = model_id

    def is_loaded(self) -> bool:
        """True once ``load_base`` succeeded."""
        return self._model is not None

    def _ensure(self) -> None:
        if self._model is None:
            raise BackendUnavailableError("no base model loaded; call load_base first")

    def load_adapter(self, adapter_dir: Path) -> float:
        """Enable the adapter in ``adapter_dir`` (loading it into PEFT on first use)."""
        self._ensure()
        from peft import PeftModel

        started = time.perf_counter()
        key = str(Path(adapter_dir))
        if self._peft is None:
            name = f"a{len(self._loaded_names)}"
            self._peft = PeftModel.from_pretrained(self._model, key, adapter_name=name)
            self._loaded_names[key] = name
        elif key not in self._loaded_names:
            name = f"a{len(self._loaded_names)}"
            self._peft.load_adapter(key, adapter_name=name)
            self._loaded_names[key] = name
        self._peft.set_adapter(self._loaded_names[key])
        self._peft.enable_adapter_layers()
        self._peft.eval()
        self._active = key
        return (time.perf_counter() - started) * 1000

    def unload_adapter(self) -> float:
        """Disable adapter layers (the generalist answers), keeping weights cached."""
        started = time.perf_counter()
        if self._peft is not None:
            self._peft.disable_adapter_layers()
        self._active = None
        return (time.perf_counter() - started) * 1000

    def evict_adapter(self, adapter_dir: Path) -> None:
        """Drop an adapter's weights from PEFT."""
        key = str(Path(adapter_dir))
        name = self._loaded_names.pop(key, None)
        if name is not None and self._peft is not None and len(self._loaded_names) > 0:
            self._peft.delete_adapter(name)
        if self._active == key:
            self._active = None

    def cached_adapters(self) -> list[str]:
        """Adapter directories loaded into PEFT."""
        return list(self._loaded_names)

    def _generation_model(self) -> Any:
        return self._peft if (self._peft is not None and self._active is not None) else self._model

    def _prompt_ids(self, messages: list[ChatMessage]) -> Any:
        text = self._tokenizer.apply_chat_template(
            [{"role": m.role, "content": m.content} for m in messages],
            tokenize=False,
            add_generation_prompt=True,
        )
        return self._tokenizer(text, return_tensors="pt").input_ids.to(self.device)

    def generate(
        self,
        messages: list[ChatMessage],
        *,
        max_tokens: int = 256,
        temperature: float = 0.0,
        stop: list[str] | None = None,
    ) -> GenerationResult:
        """Greedy (or sampled) generation with per-token log-probabilities."""
        self._ensure()
        torch = _torch()
        started = time.perf_counter()
        input_ids = self._prompt_ids(messages)
        model = self._generation_model()
        with torch.no_grad():
            out = model.generate(
                input_ids,
                max_new_tokens=max_tokens,
                do_sample=temperature > 0,
                temperature=temperature if temperature > 0 else None,
                output_scores=True,
                return_dict_in_generate=True,
                pad_token_id=self._tokenizer.pad_token_id,
            )
            scores = model.compute_transition_scores(
                out.sequences, out.scores, normalize_logits=True
            )
        new_tokens = out.sequences[0, input_ids.shape[1] :]
        logprobs = [float(x) for x in scores[0][: len(new_tokens)].tolist()]
        text = self._tokenizer.decode(new_tokens, skip_special_tokens=True)
        text, cut = _apply_stop(text, stop)
        finish = "length" if len(new_tokens) >= max_tokens and not cut else "stop"
        return GenerationResult(
            text=text.strip(),
            logprobs=[lp for lp in logprobs if math.isfinite(lp)],
            prompt_tokens=int(input_ids.shape[1]),
            completion_tokens=len(new_tokens),
            latency_ms=(time.perf_counter() - started) * 1000,
            finish_reason=finish,
            model=self._model_repo or "",
            adapter=Path(self._active).name if self._active else None,
        )

    def stream_generate(
        self,
        messages: list[ChatMessage],
        *,
        max_tokens: int = 256,
        temperature: float = 0.0,
        stop: list[str] | None = None,
    ) -> Iterator[StreamChunk]:
        """Stream words of the (non-incremental) generation, then the result.

        A true token-by-token stream needs ``TextIteratorStreamer`` in a thread; for a small
        model on CPU the whole answer arrives in a second or two, so this keeps it simple.
        """
        result = self.generate(messages, max_tokens=max_tokens, temperature=temperature, stop=stop)
        words = result.text.split(" ")
        for i, word in enumerate(words):
            yield StreamChunk(text=word if i == 0 else " " + word)
        yield StreamChunk(text="", done=True, result=result)

    def memory_usage_mb(self) -> float:
        """Parameter memory of the loaded model."""
        if self._model is None:
            return 0.0
        total = sum(p.numel() * p.element_size() for p in self._model.parameters())
        return total / 1024**2

    # --- TrainingBackend -------------------------------------------------------------------

    def train(
        self, config: TrainConfig, on_progress: ProgressCallback, should_stop: StopCheck
    ) -> TrainResult:
        """LoRA fine-tune ``config.base_model`` on ``config.data_dir`` and save the adapter.

        A deliberately short, readable loop: AdamW, gradient clipping, periodic validation
        loss, no scheduler. Students can follow every line; the team can tune it later.

        Args:
            config: Hyper-parameters and paths (``base_model`` is an HF repo id here).
            on_progress: Called every step.
            should_stop: Polled every step.

        Returns:
            ``TrainResult`` with the loss curves and peak RSS.
        """
        torch = _torch()
        from peft import LoraConfig, get_peft_model
        from transformers import AutoModelForCausalLM, AutoTokenizer

        random.seed(config.seed)
        torch.manual_seed(config.seed)
        started = time.perf_counter()
        dtype = torch.bfloat16 if self.device == "cuda" else torch.float32
        precision = "bf16-lora" if dtype == torch.bfloat16 else "fp32-lora"

        tokenizer = AutoTokenizer.from_pretrained(config.base_model)
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token
        model = cast(Any, AutoModelForCausalLM).from_pretrained(config.base_model, dtype=dtype)
        model.to(self.device)
        lora = LoraConfig(
            r=config.rank,
            lora_alpha=config.alpha,
            lora_dropout=config.dropout,
            target_modules=LORA_TARGETS,
            task_type="CAUSAL_LM",
        )
        peft_model = get_peft_model(model, lora)
        peft_model.train()

        train_records = _encode_records(
            _read_jsonl(config.data_dir / "train.jsonl"), tokenizer, config.seq_len
        )
        valid_records = _encode_records(
            _read_jsonl(config.data_dir / "valid.jsonl"), tokenizer, config.seq_len
        )
        if not train_records:
            raise BackendUnavailableError("train.jsonl is empty")
        params = [p for p in peft_model.parameters() if p.requires_grad]
        optimizer = torch.optim.AdamW(params, lr=config.learning_rate, weight_decay=0.0)
        pad_id = tokenizer.pad_token_id

        train_losses: list[tuple[int, float]] = []
        valid_losses: list[tuple[int, float]] = []
        peak_mb = _rss_mb()
        order = list(range(len(train_records)))
        random.shuffle(order)
        cursor = 0
        total = max(1, config.iters)
        for step in range(1, total + 1):
            if should_stop():
                raise TrainingCancelled(config.run_id)
            batch_idx = []
            for _ in range(config.batch_size):
                if cursor >= len(order):
                    random.shuffle(order)
                    cursor = 0
                batch_idx.append(order[cursor])
                cursor += 1
            input_ids, attention, labels = _collate([train_records[i] for i in batch_idx], pad_id)
            out = peft_model(
                input_ids=input_ids.to(self.device),
                attention_mask=attention.to(self.device),
                labels=labels.to(self.device),
            )
            loss = out.loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            optimizer.step()
            optimizer.zero_grad(set_to_none=True)
            train_loss = float(loss.item())
            train_losses.append((step, round(train_loss, 4)))

            valid: float | None = None
            if valid_records and (step % max(1, config.eval_every) == 0 or step == total):
                valid = _validation_loss(peft_model, valid_records, pad_id, self.device, torch)
                valid_losses.append((step, round(valid, 4)))
            peak_mb = max(peak_mb, _rss_mb())
            on_progress(
                TrainProgress(
                    step=step,
                    total=total,
                    train_loss=round(train_loss, 4),
                    valid_loss=None if valid is None else round(valid, 4),
                    elapsed_s=time.perf_counter() - started,
                    peak_memory_mb=peak_mb,
                    message=f"step {step}/{total} loss {train_loss:.3f}"
                    + (f" valid {valid:.3f}" if valid is not None else ""),
                )
            )

        config.adapter_dir.mkdir(parents=True, exist_ok=True)
        peft_model.save_pretrained(str(config.adapter_dir))
        return TrainResult(
            adapter_dir=config.adapter_dir,
            precision=precision,
            steps=total,
            duration_s=time.perf_counter() - started,
            train_losses=train_losses,
            valid_losses=valid_losses,
            peak_memory_mb=peak_mb,
            extra={"device": self.device, "target_modules": LORA_TARGETS},
        )


# --- helpers ---------------------------------------------------------------------------------


def _apply_stop(text: str, stop: list[str] | None) -> tuple[str, bool]:
    if not stop:
        return text, False
    cut_at = min((text.find(s) for s in stop if s in text), default=-1)
    return (text[:cut_at], True) if cut_at >= 0 else (text, False)


def _rss_mb() -> float:
    try:
        import psutil

        return psutil.Process().memory_info().rss / 1024**2
    except Exception:
        return 0.0


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _encode_records(
    records: list[dict[str, Any]], tokenizer: Any, seq_len: int
) -> list[tuple[list[int], list[int]]]:
    """Tokenise chat records; labels mask the prompt so only the answer is learned."""
    encoded = []
    for rec in records:
        messages = rec["messages"]
        full = tokenizer.apply_chat_template(messages, tokenize=False)
        prompt = tokenizer.apply_chat_template(
            messages[:-1], tokenize=False, add_generation_prompt=True
        )
        ids = tokenizer(
            full, truncation=True, max_length=seq_len, add_special_tokens=False
        ).input_ids
        prompt_len = len(tokenizer(prompt, add_special_tokens=False).input_ids)
        labels = [-100] * min(prompt_len, len(ids)) + ids[prompt_len:]
        encoded.append((ids, labels))
    return encoded


def _collate(batch: list[tuple[list[int], list[int]]], pad_id: int) -> tuple[Any, Any, Any]:
    torch = _torch()
    width = max(len(ids) for ids, _ in batch)
    input_ids = torch.full((len(batch), width), pad_id, dtype=torch.long)
    attention = torch.zeros((len(batch), width), dtype=torch.long)
    labels = torch.full((len(batch), width), -100, dtype=torch.long)
    for row, (ids, lab) in enumerate(batch):
        input_ids[row, : len(ids)] = torch.tensor(ids)
        attention[row, : len(ids)] = 1
        labels[row, : len(lab)] = torch.tensor(lab)
    return input_ids, attention, labels


def _validation_loss(
    model: Any, records: list[tuple[list[int], list[int]]], pad_id: int, device: str, torch: Any
) -> float:
    model.eval()
    losses = []
    with torch.no_grad():
        for rec in records[:VALID_BATCHES_MAX]:
            input_ids, attention, labels = _collate([rec], pad_id)
            out = model(
                input_ids=input_ids.to(device),
                attention_mask=attention.to(device),
                labels=labels.to(device),
            )
            losses.append(float(out.loss.item()))
    model.train()
    return sum(losses) / len(losses) if losses else float("nan")
