"""Confidence signals: how sure is the local model about its own answer?

What this file does: a small registry of signals computed from a ``GenerationResult``. v0 is
the mean token log-probability (the naive signal the literature says can fail), plus a
stricter minimum-token variant. Add a signal here and it appears in the settings by name; P7
compares them.
Proposal: M6 ("We will implement and compare several candidate signals: output log-probability
and entropy; a lightweight learned gate; embedding-space novelty; a verifier pass").
Connects: ``service.DispatcherService`` picks the signal named by the ``confidence_signal``
setting and compares its value with ``confidence_threshold``.
"""

from __future__ import annotations

from collections.abc import Callable

from nexus.ml.backends.base import GenerationResult

Signal = Callable[[GenerationResult], float | None]


def mean_logprob(result: GenerationResult) -> float | None:
    """v0: mean per-token log-probability; near 0 is sure, very negative is guessing."""
    return result.mean_logprob


def min_logprob(result: GenerationResult) -> float | None:
    """Stricter: the least confident token decides (one wild guess sinks the answer)."""
    return min(result.logprobs) if result.logprobs else None


def first_token_logprob(result: GenerationResult) -> float | None:
    """For classification: the first token carries the label, so judge only that."""
    return result.logprobs[0] if result.logprobs else None


SIGNALS: dict[str, Signal] = {
    "mean_logprob": mean_logprob,
    "min_logprob": min_logprob,
    "first_token_logprob": first_token_logprob,
}


def get_signal(name: str) -> Signal:
    """Look up a signal by name, falling back to ``mean_logprob``."""
    return SIGNALS.get(name, mean_logprob)
