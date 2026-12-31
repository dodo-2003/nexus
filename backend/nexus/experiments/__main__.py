"""Entry point for ``python -m nexus.experiments``.

What this file does: quiets library logging, hands the command line to ``cli.main`` and exits
with its code. Importing ``nexus.main`` builds the default app, whose ``basicConfig`` sets
INFO; the runner prints its own progress, so alembic's and httpx's per-request lines are noise.
Proposal: roadmap rule 2 ("one command produces every number").
Connects: ``cli.py``; ``make bench``.
"""

from __future__ import annotations

import logging

from nexus.experiments.cli import main

logging.getLogger().setLevel(logging.WARNING)
raise SystemExit(main())
