"""Command line for the experiment runner: ``python -m nexus.experiments run <config.yaml>``.

What this file does: parses ``run <config> [--dry-run] [--yes] [--out DIR] [--data-dir DIR]``,
calls ``runner.run_experiment`` and turns a ``BenchError`` into one clear line on stderr and
the matching exit code (0 ok, 1 a step failed, 2 invalid input or refused, 3 paid run needs
``--yes``). Relative paths are resolved against the current directory.
Proposal: roadmap rule 2 ("one command produces every number").
Connects: ``__main__.py``; ``make bench CONFIG=... DRY_RUN=1 YES=1`` passes an absolute
config path because uv runs from ``backend/``; ``experiments/README.md``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from nexus.experiments.errors import EXIT_OK, BenchError
from nexus.experiments.runner import RunOptions, run_experiment


def build_parser() -> argparse.ArgumentParser:
    """The argument parser (one sub-command today: ``run``)."""
    parser = argparse.ArgumentParser(
        prog="python -m nexus.experiments",
        description="Run a NEXUS experiment config end to end and write results/.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser(
        "run",
        help="quote, then run import -> synthesise -> train -> evaluate in a fresh data folder",
    )
    run.add_argument("config", type=Path, help="experiments/<name>.yaml")
    run.add_argument(
        "--dry-run", action="store_true", help="print the plan and the cost quote, then stop"
    )
    run.add_argument("--yes", action="store_true", help="allow steps that spend money")
    run.add_argument(
        "--out", type=Path, default=None, help="results folder (default results/<date>-<name>)"
    )
    run.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="fresh data folder (default data/bench-<name>-<UTC time>)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and run.

    Args:
        argv: Arguments without the program name (``None``: ``sys.argv``).

    Returns:
        The process exit code.
    """
    args = build_parser().parse_args(argv)
    opts = RunOptions(
        config_path=args.config,
        dry_run=args.dry_run,
        yes=args.yes,
        out=args.out.resolve() if args.out else None,
        data_dir=args.data_dir.resolve() if args.data_dir else None,
    )
    try:
        run_experiment(opts)
    except BenchError as exc:
        print(f"bench: {exc}", file=sys.stderr, flush=True)
        return exc.exit_code
    return EXIT_OK
