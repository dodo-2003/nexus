"""Peak memory per evaluation candidate: the framework's own counter where one exists.

What this file does: ``PeakMemory`` resets and reads the backend's peak-memory counter around
one candidate run: on mlx ``mx.get_peak_memory`` (reset with ``mx.reset_peak_memory`` when
the installed mlx has it); with torch on CUDA ``torch.cuda.max_memory_allocated`` (reset with
``reset_peak_memory_stats``); otherwise the largest process RSS from ``psutil``, sampled after
each generation. The result carries its source, because the three numbers mean different
things: mlx counts its own (unified) allocations, CUDA counts tensors on the GPU, and RSS is
the whole API process. Every optional import is guarded; a failure degrades to the next
source and never fails the evaluation.
Proposal: M8 Evaluation Harness (footprint next to quality); roadmap Week 2 ("peak memory");
research plan E5 (the laptop footprint, and the M1 memory predictor's check).
Connects: ``service.py`` (one tracker per local candidate; ``peak_memory_mb`` and
``peak_memory_source`` in the metrics).
"""

from __future__ import annotations

import importlib
from types import ModuleType
from typing import Any

MB = 1024**2


def _optional(module: str) -> ModuleType | None:
    """Import ``module`` if it is installed, else ``None``."""
    try:
        return importlib.import_module(module)
    except Exception:  # ImportError, or a broken native extension
        return None


def _rss_bytes() -> int | None:
    """Resident set size of this process, or ``None`` without psutil."""
    psutil = _optional("psutil")
    if psutil is None:
        return None
    try:
        return int(psutil.Process().memory_info().rss)
    except Exception:
        return None


class PeakMemory:
    """Tracks the peak memory of one candidate run (see the module docstring)."""

    def __init__(self, backend_name: str, device: str | None = None) -> None:
        """Choose the source for this backend.

        Args:
            backend_name: mlx / torch / mock.
            device: The torch device (``cuda`` / ``cpu``) when the backend has one.
        """
        self.backend_name = backend_name
        self.device = device
        self.source: str | None = None
        self._read: Any = None  # () -> bytes, for the framework counters
        self._rss_peak: int | None = None

    def start(self) -> None:
        """Reset the framework counter (where possible) or take the first RSS sample."""
        self._read, self.source, self._rss_peak = None, None, None
        if self.backend_name == "mlx" and self._start_mlx():
            return
        if (
            self.backend_name == "torch"
            and (self.device or "").startswith("cuda")
            and self._start_cuda()
        ):
            return
        self.source = "psutil.rss (max sampled after each generation; whole API process)"
        self.sample()

    def _start_mlx(self) -> bool:
        mx = _optional("mlx.core")
        if mx is None:
            return False
        metal = getattr(mx, "metal", None)
        get_peak = getattr(mx, "get_peak_memory", None) or getattr(metal, "get_peak_memory", None)
        reset = getattr(mx, "reset_peak_memory", None) or getattr(metal, "reset_peak_memory", None)
        if get_peak is None:
            return False
        try:
            if reset is not None:
                reset()
            get_peak()
        except Exception:
            return False
        self._read = get_peak
        self.source = (
            "mlx.get_peak_memory (reset at start)"
            if reset is not None
            else "mlx.get_peak_memory (no reset in this mlx: peak since process start)"
        )
        return True

    def _start_cuda(self) -> bool:
        torch = _optional("torch")
        if torch is None:
            return False
        try:
            if not torch.cuda.is_available():
                return False
            torch.cuda.reset_peak_memory_stats()
        except Exception:
            return False
        self._read = torch.cuda.max_memory_allocated
        self.source = "torch.cuda.max_memory_allocated (reset at start)"
        return True

    def sample(self) -> None:
        """Record the current RSS (only used by the psutil source; cheap)."""
        if self._read is not None:
            return
        rss = _rss_bytes()
        if rss is not None:
            self._rss_peak = rss if self._rss_peak is None else max(self._rss_peak, rss)

    def stop(self) -> tuple[float | None, str | None]:
        """``(peak MB, source)``; ``(None, reason)`` when nothing could be read."""
        if self._read is not None:
            try:
                return round(float(self._read()) / MB, 2), self.source
            except Exception as exc:
                return None, f"{self.source} failed: {exc}"
        if self._rss_peak is None:
            return None, "unavailable (psutil missing or unreadable)"
        return round(self._rss_peak / MB, 2), self.source
