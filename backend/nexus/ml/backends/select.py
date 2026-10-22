"""Pick the ML backend: ``mlx`` on Apple Silicon, else ``torch`` if installed, else ``mock``.

What this file does: checks which backends can actually import, honours an explicit
preference, and instantiates the chosen backend. M1 calls this at startup with the hardware
profile so the choice is recorded.
Proposal: M1 Hardware Autopilot ("selects the backend"); ADR 0003.
Connects: ``nexus.main`` (startup), ``m4_training.worker`` (same choice inside the subprocess),
``GET /api/v1/health`` reports the result.
"""

from __future__ import annotations

import importlib.util
import platform
from typing import Any

from nexus.core.errors import BackendUnavailableError

BACKEND_NAMES = ("mlx", "torch", "mock")


def is_apple_silicon() -> bool:
    """True on macOS with an arm64 CPU (where MLX runs)."""
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def available_backends() -> dict[str, bool]:
    """Which backends can import on this machine (cheap: no model is loaded).

    Returns:
        ``{"mlx": bool, "torch": bool, "mock": True}``.
    """
    mlx_ok = is_apple_silicon() and importlib.util.find_spec("mlx_lm") is not None
    torch_ok = importlib.util.find_spec("torch") is not None and (
        importlib.util.find_spec("peft") is not None
    )
    return {"mlx": mlx_ok, "torch": torch_ok, "mock": True}


def resolve_backend_name(preference: str) -> str:
    """Turn ``auto`` into a concrete backend name, or validate an explicit one.

    Args:
        preference: auto / mlx / torch / mock.

    Returns:
        One of mlx / torch / mock.

    Raises:
        BackendUnavailableError: An explicit backend was asked for but is not installed.
    """
    available = available_backends()
    if preference == "auto":
        if available["mlx"]:
            return "mlx"
        if available["torch"]:
            return "torch"
        return "mock"
    if preference not in BACKEND_NAMES:
        raise BackendUnavailableError(
            f"unknown backend {preference!r}", detail={"known": list(BACKEND_NAMES)}
        )
    if not available[preference]:
        hint = {
            "mlx": "run `make setup-mlx` on an Apple Silicon Mac",
            "torch": "run `make setup-torch`",
        }.get(preference, "")
        raise BackendUnavailableError(
            f"backend {preference!r} is not installed; {hint}", detail={"available": available}
        )
    return preference


def pick_backend(preference: str = "auto", **kwargs: Any) -> Any:
    """Instantiate the backend for ``preference`` (see ``resolve_backend_name``).

    Args:
        preference: auto / mlx / torch / mock.
        **kwargs: Passed to the backend constructor (the mock takes ``step_seconds``).

    Returns:
        An object implementing both ``InferenceBackend`` and ``TrainingBackend``.
    """
    name = resolve_backend_name(preference)
    if name == "mlx":
        from nexus.ml.backends.mlx_backend import MlxBackend

        return MlxBackend(**kwargs)
    if name == "torch":
        from nexus.ml.backends.torch_backend import TorchBackend

        return TorchBackend(**kwargs)
    from nexus.ml.backends.mock_backend import MockBackend

    return MockBackend(**kwargs)
