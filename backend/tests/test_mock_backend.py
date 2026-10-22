"""The mock backend: deterministic generation, a keyword "adapter", a decreasing loss."""

import json
import zlib
from pathlib import Path

import pytest
from nexus.ml.backends.base import ChatMessage, TrainConfig, TrainingCancelled, TrainProgress
from nexus.ml.backends.mock_backend import MISS_MODULUS, MockBackend
from nexus.ml.prompts import dumps_record, example_to_record

LABELS = {
    "billing": ["My invoice shows a double charge this month", "Refund the duplicate payment"],
    "bug": ["The app crashes when I open settings", "Error 500 when saving a document"],
    "account": ["I cannot log in to my account", "Please reset my password"],
}


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    d.mkdir()
    system = "Classify the ticket."
    train = [
        dumps_record(example_to_record(system, text, label))
        for label, texts in LABELS.items()
        for text in texts
    ]
    (d / "train.jsonl").write_text("\n".join(train) + "\n")
    (d / "valid.jsonl").write_text(train[0] + "\n")
    return d


def _train(backend: MockBackend, data_dir: Path, adapter_dir: Path, iters: int = 12):
    progress: list[TrainProgress] = []
    config = TrainConfig(
        run_id="r1",
        base_model="mock-tiny",
        data_dir=data_dir,
        adapter_dir=adapter_dir,
        iters=iters,
        eval_every=4,
    )
    result = backend.train(config, progress.append, lambda: False)
    return result, progress


def test_training_writes_adapter_and_loss_decreases(data_dir: Path, tmp_path: Path) -> None:
    backend = MockBackend(step_seconds=0)
    result, progress = _train(backend, data_dir, tmp_path / "adapter")
    assert (tmp_path / "adapter" / "adapter.json").exists()
    assert result.precision == "mock"
    assert len(progress) == 12
    assert result.train_losses[0][1] > result.train_losses[-1][1]
    assert len(result.valid_losses) == 3
    payload = json.loads((tmp_path / "adapter" / "adapter.json").read_text())
    assert sorted(payload["labels"]) == ["account", "billing", "bug"]


def test_training_honours_should_stop(data_dir: Path, tmp_path: Path) -> None:
    backend = MockBackend(step_seconds=0)
    config = TrainConfig(
        run_id="r2", base_model="mock-tiny", data_dir=data_dir, adapter_dir=tmp_path / "a", iters=50
    )
    calls = {"n": 0}

    def should_stop() -> bool:
        calls["n"] += 1
        return calls["n"] > 3

    with pytest.raises(TrainingCancelled):
        backend.train(config, lambda _p: None, should_stop)


def test_adapter_answers_better_than_base(data_dir: Path, tmp_path: Path) -> None:
    backend = MockBackend(step_seconds=0)
    backend.load_base("mock-tiny")
    question = [ChatMessage("user", "I was charged twice on my invoice, please refund")]
    base = backend.generate(question)
    assert base.text.startswith("Mock generalist reply")
    assert base.adapter is None

    _train(backend, data_dir, tmp_path / "adapter")
    swap_ms = backend.load_adapter(tmp_path / "adapter")
    assert swap_ms >= 0
    specialist = backend.generate(question)
    assert specialist.text == "billing"
    assert specialist.adapter == "adapter"
    assert specialist.mean_logprob is not None and specialist.mean_logprob > -1.0


def test_unknown_vocabulary_gives_low_confidence(data_dir: Path, tmp_path: Path) -> None:
    backend = MockBackend(step_seconds=0)
    backend.load_base("mock-tiny")
    _train(backend, data_dir, tmp_path / "adapter")
    backend.load_adapter(tmp_path / "adapter")
    result = backend.generate([ChatMessage("user", "Quelle est la capitale de la France ?")])
    assert result.mean_logprob is not None and result.mean_logprob < -1.5


def test_deliberate_miss_rule_is_deterministic(data_dir: Path, tmp_path: Path) -> None:
    backend = MockBackend(step_seconds=0)
    backend.load_base("mock-tiny")
    _train(backend, data_dir, tmp_path / "adapter")
    backend.load_adapter(tmp_path / "adapter")
    # Find a billing-sounding input whose CRC32 trips the miss rule.
    text = "Refund the duplicate payment on my invoice"
    n = 0
    while zlib.crc32(text.encode()) % MISS_MODULUS != 0:
        n += 1
        text = f"Refund the duplicate payment on my invoice {n}"
    assert backend.generate([ChatMessage("user", text)]).text != "billing"
    assert (
        backend.generate([ChatMessage("user", text)]).text
        == backend.generate([ChatMessage("user", text)]).text
    )


def test_streaming_matches_generate(data_dir: Path) -> None:
    backend = MockBackend(step_seconds=0)
    backend.load_base("mock-tiny")
    msgs = [ChatMessage("user", "hello there")]
    chunks = list(backend.stream_generate(msgs))
    assert chunks[-1].done and chunks[-1].result is not None
    assert "".join(c.text for c in chunks[:-1]) == backend.generate(msgs).text
