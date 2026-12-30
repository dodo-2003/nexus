"""M8 peak memory: the source per backend, and the guarded fallbacks (frameworks faked)."""

from types import ModuleType, SimpleNamespace

import pytest

from nexus.modules.m8_evaluation import memory
from nexus.modules.m8_evaluation.memory import PeakMemory

MB = 1024**2


def _only(modules: dict[str, object]) -> object:
    """A stand-in for ``memory._optional`` that knows only ``modules``."""

    def optional(name: str) -> object:
        return modules.get(name)

    return optional


def test_psutil_rss_on_mock() -> None:
    tracker = PeakMemory("mock")
    tracker.start()
    tracker.sample()
    peak_mb, source = tracker.stop()
    assert peak_mb is not None and peak_mb > 0
    assert source is not None and source.startswith("psutil.rss")


def test_mlx_counter_is_reset_and_read(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    mx = SimpleNamespace(
        reset_peak_memory=lambda: calls.append("reset"), get_peak_memory=lambda: 512 * MB
    )
    monkeypatch.setattr(memory, "_optional", _only({"mlx.core": mx}))
    tracker = PeakMemory("mlx")
    tracker.start()
    tracker.sample()  # a no-op for framework counters
    assert tracker.stop() == (512.0, "mlx.get_peak_memory (reset at start)")
    assert calls == ["reset"]


def test_old_mlx_metal_api_without_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    mx = SimpleNamespace(metal=SimpleNamespace(get_peak_memory=lambda: 3 * MB))
    monkeypatch.setattr(memory, "_optional", _only({"mlx.core": mx}))
    tracker = PeakMemory("mlx")
    tracker.start()
    assert tracker.stop() == (
        3.0,
        "mlx.get_peak_memory (no reset in this mlx: peak since process start)",
    )


def test_cuda_counter_and_the_missing_psutil_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    cuda = SimpleNamespace(
        is_available=lambda: True,
        reset_peak_memory_stats=lambda: calls.append("reset"),
        max_memory_allocated=lambda: 3 * 1024 * MB,
    )
    monkeypatch.setattr(memory, "_optional", _only({"torch": SimpleNamespace(cuda=cuda)}))
    tracker = PeakMemory("torch", "cuda")
    tracker.start()
    assert tracker.stop() == (3072.0, "torch.cuda.max_memory_allocated (reset at start)")
    assert calls == ["reset"]

    cpu = PeakMemory("torch", "cpu")  # CPU torch uses RSS; psutil is "missing" here
    cpu.start()
    assert cpu.stop() == (None, "unavailable (psutil missing or unreadable)")


def test_missing_mlx_falls_back_to_rss(monkeypatch: pytest.MonkeyPatch) -> None:
    real = memory._optional

    def without_mlx(name: str) -> ModuleType | None:
        return None if name == "mlx.core" else real(name)

    monkeypatch.setattr(memory, "_optional", without_mlx)
    tracker = PeakMemory("mlx")
    tracker.start()
    peak_mb, source = tracker.stop()
    assert peak_mb is not None and source is not None and source.startswith("psutil.rss")


def test_a_failing_counter_reports_instead_of_raising(monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[int] = []

    def flaky() -> int:
        reads.append(1)
        if len(reads) > 1:  # fine when probed at start, broken by the end of the run
            raise RuntimeError("device lost")
        return 0

    monkeypatch.setattr(
        memory, "_optional", _only({"mlx.core": SimpleNamespace(get_peak_memory=flaky)})
    )
    tracker = PeakMemory("mlx")
    tracker.start()
    peak_mb, source = tracker.stop()
    assert peak_mb is None and source is not None and "device lost" in source
