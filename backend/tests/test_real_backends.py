"""Smoke tests on the real backends: a few generated tokens and a short LoRA run each.

Marked ``torch`` / ``mlx`` and skipped when the backend is not installed. They download the
small default models on first run (SmolLM2-135M ~270 MB, Qwen2.5-0.5B-4bit ~350 MB) and take a
minute or two on a laptop CPU; CI caches the Hugging Face directory.
"""

from pathlib import Path

import pytest
from nexus.ml.backends.base import ChatMessage, TrainConfig, TrainProgress, TrainResult
from nexus.ml.prompts import dumps_record, example_to_record

SYSTEM = (
    "You are support-ticket-classifier. Classify the input into exactly one of: "
    "billing, bug, account. Reply with the category name only."
)
TRAIN = [
    ("My invoice shows a double charge this month", "billing"),
    ("I was billed twice for one order", "billing"),
    ("Please send a receipt for my last payment", "billing"),
    ("The app crashes every time I open settings", "bug"),
    ("Error 500 when I try to save a document", "bug"),
    ("The page freezes after the latest update", "bug"),
    ("I cannot log in to my account anymore", "account"),
    ("Please reset my password, I lost it", "account"),
    ("How do I change the email on my profile", "account"),
]


def _write_dataset(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    records = [dumps_record(example_to_record(SYSTEM, i, o)) for i, o in TRAIN]
    (root / "train.jsonl").write_text("\n".join(records) + "\n", encoding="utf-8")
    (root / "valid.jsonl").write_text(records[0] + "\n" + records[3] + "\n", encoding="utf-8")
    return root


def _run(backend, repo: str, tmp_path: Path, iters: int) -> tuple[list[TrainProgress], TrainResult]:
    data = _write_dataset(tmp_path / "data")
    progress: list[TrainProgress] = []
    config = TrainConfig(
        run_id="smoke",
        base_model=repo,
        data_dir=data,
        adapter_dir=tmp_path / "adapter",
        rank=4,
        alpha=8,
        iters=iters,
        batch_size=2,
        seq_len=128,
        eval_every=max(1, iters // 2),
        num_layers=4,
        task_type="classify",
    )
    result = backend.train(config, progress.append, lambda: False)
    return progress, result


@pytest.mark.torch
@pytest.mark.slow
def test_torch_generates_trains_and_swaps(tmp_path: Path) -> None:
    from nexus.ml.backends.torch_backend import TorchBackend

    backend = TorchBackend(device="cpu")
    backend.load_base("HuggingFaceTB/SmolLM2-135M-Instruct")
    out = backend.generate([ChatMessage("user", "Say hello in one word.")], max_tokens=8)
    assert out.text and len(out.logprobs) == out.completion_tokens > 0
    assert all(lp <= 0 for lp in out.logprobs)

    progress, result = _run(backend, "HuggingFaceTB/SmolLM2-135M-Instruct", tmp_path, iters=6)
    assert len(progress) == 6 and result.precision == "fp32-lora"
    assert (tmp_path / "adapter" / "adapter_config.json").exists()
    assert result.valid_losses and result.peak_memory_mb and result.peak_memory_mb > 0

    swap_ms = backend.load_adapter(tmp_path / "adapter")
    assert swap_ms >= 0 and backend.cached_adapters() == [str(tmp_path / "adapter")]
    with_adapter = backend.generate(
        [ChatMessage("system", SYSTEM), ChatMessage("user", "I was charged twice")], max_tokens=4
    )
    assert with_adapter.adapter == "adapter"
    backend.unload_adapter()
    assert backend.generate([ChatMessage("user", "hi")], max_tokens=2).adapter is None


@pytest.mark.mlx
@pytest.mark.slow
def test_mlx_generates_trains_and_swaps(tmp_path: Path) -> None:
    from nexus.ml.backends.mlx_backend import MlxBackend

    backend = MlxBackend()
    backend.load_base("mlx-community/Qwen2.5-0.5B-Instruct-4bit")
    out = backend.generate([ChatMessage("user", "Say hello in one word.")], max_tokens=8)
    assert out.text and len(out.logprobs) == out.completion_tokens > 0
    assert all(lp <= 0.0001 for lp in out.logprobs)
    assert backend.memory_usage_mb() > 100

    progress, result = _run(backend, "mlx-community/Qwen2.5-0.5B-Instruct-4bit", tmp_path, iters=6)
    assert len(progress) == 6 and result.precision == "4bit-qlora"
    assert (tmp_path / "adapter" / "adapters.safetensors").exists()
    assert (tmp_path / "adapter" / "adapter_config.json").exists()
    assert result.valid_losses and result.peak_memory_mb and result.peak_memory_mb > 0

    cold = backend.load_adapter(tmp_path / "adapter")
    backend.unload_adapter()
    warm = backend.load_adapter(tmp_path / "adapter")
    assert cold >= 0 and warm >= 0
    with_adapter = backend.generate(
        [ChatMessage("system", SYSTEM), ChatMessage("user", "I was charged twice")], max_tokens=4
    )
    assert with_adapter.adapter == "adapter"
    backend.unload_adapter()
    assert backend.generate([ChatMessage("user", "hi")], max_tokens=2).adapter is None
