"""Seed the local database with demo data (task, dataset, adapter, evaluation, request log).

What this file does: starts the app in-process (so the real backend and the worker are used),
then calls ``nexus.core.seed.seed_demo``. Use ``--force`` to seed even when tasks exist.
Proposal: plan section 6 (seeded demo). Connects: ``make seed``; the Fly demo does the same at
first boot when ``NEXUS_SEED_ON_EMPTY=true``.

Usage: ``uv run python scripts/seed_demo.py [--force] [--iters N] [--rows 200]``
"""

from __future__ import annotations

import argparse
import asyncio
import json

from nexus.config import get_settings
from nexus.core.seed import has_tasks, seed_demo
from nexus.main import create_app


async def _run(force: bool, iters: int | None, rows: int) -> int:
    settings = get_settings()
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        state = app.state
        if has_tasks(state.session_factory) and not force:
            print("database already has tasks; use --force to seed anyway")
            return 0
        result = await asyncio.to_thread(
            seed_demo,
            None,
            session_factory=state.session_factory,
            runtime=state.runtime,
            runner=state.job_runner,
            settings=settings,
            train_iters=iters,
            request_rows=rows,
        )
        print(json.dumps(result, indent=2, default=str))
    return 0


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and seed."""
    parser = argparse.ArgumentParser(description="Seed NEXUS demo data")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--iters", type=int, default=None)
    parser.add_argument("--rows", type=int, default=200)
    args = parser.parse_args(argv)
    return asyncio.run(_run(args.force, args.iters, args.rows))


if __name__ == "__main__":
    raise SystemExit(main())
