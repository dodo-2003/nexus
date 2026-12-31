"""The one error type the experiment runner raises, and the exit codes it maps to.

What this file does: ``BenchError`` carries a message written for the person at the terminal
and the process exit code ``make bench`` should end with, so the CLI can print one clear line
instead of a traceback.
Proposal: M8 Evaluation Harness (a run that cannot be trusted stops loudly).
Connects: raised by ``config.py``, ``pack.py``, ``cost.py`` and ``runner.py``; caught by
``cli.main``; the codes are listed in ``experiments/README.md``.
"""

from __future__ import annotations

EXIT_OK = 0
EXIT_RUN_FAILED = 1  # a step failed while running (job failed, timeout, API error)
EXIT_INVALID = 2  # config, pack, prices or a missing API feature: nothing was started
EXIT_NEEDS_YES = 3  # the run has paid steps; the quote was printed, re-run with --yes


class BenchError(Exception):
    """A failure the runner explains in one message, with the exit code to end on."""

    def __init__(self, message: str, exit_code: int = EXIT_INVALID) -> None:
        """Create the error.

        Args:
            message: What went wrong and, where possible, what to do about it.
            exit_code: One of the ``EXIT_*`` codes in this module.
        """
        super().__init__(message)
        self.exit_code = exit_code
