"""The ``torch`` backend for any OS (PyTorch + PEFT).

What this file does: Phase 1 placeholder. The real implementation (inference with per-token
log-probabilities, adapter hot-swap, and LoRA training) lands in Phase 4 of the build plan.
Until then constructing it raises ``BackendUnavailableError`` with that explanation, so nothing
can mistake the placeholder for a working backend (plan rule: stubs never fake success).
Proposal: M4 QLoRA Training Engine, M5 Multi-Adapter Runtime; ADR 0003.
Connects: ``select.pick_backend("torch")``.
"""

from __future__ import annotations

from typing import Any

from nexus.core.errors import BackendUnavailableError


class TorchBackend:
    """Placeholder until Phase 4; see the module docstring."""

    name = "torch"

    def __init__(self, **_kwargs: Any) -> None:
        """Refuse to construct: the backend is not implemented yet."""
        raise BackendUnavailableError(
            "the torch backend is implemented in Phase 4 of the build plan; use 'mock' for now"
        )
