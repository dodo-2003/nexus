"""The multi-adapter runtime: one resident base model, adapters hot-swapped per request.

What this file does: owns the backend instance, loads the base model once, swaps adapters in
and out (measuring every swap), and serialises generation (a single resident model answers one
request at a time). Swap latency is a headline number in the proposal, so it is recorded here.
Proposal: M5 Adapter Registry and Multi-Adapter Runtime.
Connects: created in ``nexus.main`` at startup and stored on ``app.state.runtime``; used by
``api.openai_compat`` (Phase 1 pass-through) and ``m6_dispatcher`` (Phase 5); its status feeds
``GET /api/v1/runtime`` and the health endpoint.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict, deque
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from nexus.core.errors import BackendUnavailableError
from nexus.ml.backends.base import ChatMessage, GenerationResult, StreamChunk
from nexus.ml.catalog import get_model

SWAP_HISTORY = 100
DEFAULT_CACHE_SIZE = 4  # warm adapters kept in memory; the oldest is evicted (LRU)


class Runtime:
    """Holds the resident base model, the attached adapter, and an LRU of warm adapters."""

    def __init__(
        self,
        backend: Any,
        backend_name: str,
        default_model_id: str,
        cache_size: int = DEFAULT_CACHE_SIZE,
    ) -> None:
        """Create the runtime without loading anything yet.

        Args:
            backend: An object implementing ``InferenceBackend``.
            backend_name: mlx / torch / mock (what the UI shows).
            default_model_id: Catalogue id loaded by ``ensure_loaded`` when nothing is set.
            cache_size: How many adapters' weights stay warm in memory.
        """
        self.backend = backend
        self.backend_name = backend_name
        self.default_model_id = default_model_id
        self.cache_size = max(1, cache_size)
        self._lru: OrderedDict[str, Path] = OrderedDict()  # adapter id -> dir, oldest first
        self.model_id: str | None = None
        self.loaded_adapter_id: str | None = None
        self.loaded_adapter_path: Path | None = None
        self.last_swap_ms: float | None = None
        self.swap_history: deque[float] = deque(maxlen=SWAP_HISTORY)
        self.load_time_ms: float | None = None
        self._lock = threading.RLock()

    # --- base model ----------------------------------------------------------------------

    def load_base(self, model_id: str | None = None) -> None:
        """Load (or reload) the resident base model.

        Args:
            model_id: Catalogue id; defaults to ``default_model_id``.

        Raises:
            BackendUnavailableError: The backend cannot load this model.
        """
        model_id = model_id or self.default_model_id
        spec = get_model(model_id)
        repo = spec.repo_for(self.backend_name)
        if repo is None:
            raise BackendUnavailableError(
                f"model {model_id!r} has no weights for backend {self.backend_name!r}",
                detail={"model": model_id, "backend": self.backend_name},
            )
        with self._lock:
            started = time.perf_counter()
            self.backend.load_base(repo)
            self.load_time_ms = (time.perf_counter() - started) * 1000
            self.model_id = spec.id
            self.loaded_adapter_id = None
            self.loaded_adapter_path = None

    def ensure_loaded(self) -> None:
        """Load the default base model on first use (startup may defer loading)."""
        if not self.backend.is_loaded():
            self.load_base()

    # --- adapters ------------------------------------------------------------------------

    def use_adapter(self, adapter_id: str | None, adapter_path: Path | None) -> float:
        """Make ``adapter_id`` the attached adapter (``None`` = the generalist).

        Args:
            adapter_id: Registry id of the adapter, or ``None``.
            adapter_path: Directory with the adapter weights (required when id is set).

        Returns:
            Swap time in milliseconds (0 when nothing changed).
        """
        with self._lock:
            if adapter_id == self.loaded_adapter_id:
                return 0.0
            started = time.perf_counter()
            if self.loaded_adapter_id is not None:
                self.backend.unload_adapter()
            if adapter_id is not None:
                if adapter_path is None:
                    raise BackendUnavailableError("adapter path required to load an adapter")
                self.backend.load_adapter(Path(adapter_path))
                self._touch_lru(adapter_id, Path(adapter_path))
            elapsed = (time.perf_counter() - started) * 1000
            self.loaded_adapter_id = adapter_id
            self.loaded_adapter_path = Path(adapter_path) if adapter_path else None
            self.last_swap_ms = elapsed
            self.swap_history.append(elapsed)
            return elapsed

    def _touch_lru(self, adapter_id: str, adapter_dir: Path) -> None:
        """Mark ``adapter_id`` most-recently used; evict the oldest beyond ``cache_size``."""
        self._lru.pop(adapter_id, None)
        self._lru[adapter_id] = adapter_dir
        while len(self._lru) > self.cache_size:
            old_id, old_dir = self._lru.popitem(last=False)
            if old_id != adapter_id:
                self.backend.evict_adapter(old_dir)

    def warm_adapters(self) -> list[str]:
        """Adapter ids with weights cached in memory, oldest first."""
        return list(self._lru)

    def forget_adapter(self, adapter_id: str) -> None:
        """Drop an adapter from the cache (after delete or re-import)."""
        adapter_dir = self._lru.pop(adapter_id, None)
        if adapter_dir is not None:
            self.backend.evict_adapter(adapter_dir)
        if self.loaded_adapter_id == adapter_id:
            with self._lock:
                self.backend.unload_adapter()
                self.loaded_adapter_id = None
                self.loaded_adapter_path = None

    # --- generation ----------------------------------------------------------------------

    def generate(
        self,
        messages: list[ChatMessage],
        *,
        adapter_id: str | None = None,
        adapter_path: Path | None = None,
        max_tokens: int = 256,
        temperature: float = 0.0,
        stop: list[str] | None = None,
    ) -> GenerationResult:
        """Generate with the given adapter attached (swapping if needed).

        Args:
            messages: The conversation.
            adapter_id: Adapter to use, or ``None`` for the generalist.
            adapter_path: Where that adapter lives.
            max_tokens: Generation cap.
            temperature: Sampling temperature (0 = greedy).
            stop: Optional stop strings.

        Returns:
            The backend's ``GenerationResult``.
        """
        with self._lock:
            self.ensure_loaded()
            self.use_adapter(adapter_id, adapter_path)
            return self.backend.generate(
                messages, max_tokens=max_tokens, temperature=temperature, stop=stop
            )

    def stream(
        self,
        messages: list[ChatMessage],
        *,
        adapter_id: str | None = None,
        adapter_path: Path | None = None,
        max_tokens: int = 256,
        temperature: float = 0.0,
        stop: list[str] | None = None,
    ) -> Iterator[StreamChunk]:
        """Streaming twin of ``generate``; holds the runtime lock for the whole stream."""
        with self._lock:
            self.ensure_loaded()
            self.use_adapter(adapter_id, adapter_path)
            yield from self.backend.stream_generate(
                messages, max_tokens=max_tokens, temperature=temperature, stop=stop
            )

    # --- status --------------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """A snapshot for ``GET /api/v1/runtime`` and the health endpoint."""
        history = sorted(self.swap_history)
        p50 = history[len(history) // 2] if history else None
        return {
            "backend": self.backend_name,
            "model_id": self.model_id,
            "model_loaded": self.backend.is_loaded(),
            "load_time_ms": self.load_time_ms,
            "loaded_adapter_id": self.loaded_adapter_id,
            "last_swap_ms": self.last_swap_ms,
            "swap_p50_ms": p50,
            "swap_count": len(self.swap_history),
            "memory_mb": float(self.backend.memory_usage_mb()),
            "warm_adapters": self.warm_adapters(),
            "cache_size": self.cache_size,
        }
