"""Write the API's OpenAPI document to a file, without starting a server.

What this file does: imports the app, dumps ``app.openapi()`` as JSON. ``make types`` feeds
that file to ``openapi-typescript`` so ``frontend/src/api/schema.d.ts`` never drifts.
Proposal: all modules (every endpoint ends up typed in the UI).
Connects: ``Makefile`` target ``types``; the frontend script ``npm run types``.

Usage: ``uv run python scripts/export_openapi.py ../frontend/openapi.json``
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from nexus.config import Settings
from nexus.main import create_app


def main(argv: list[str]) -> int:
    """Export the schema to the path given as the first argument (default: stdout).

    Args:
        argv: Command-line arguments without the program name.

    Returns:
        Process exit code (0 on success).
    """
    app = create_app(Settings(env="test", load_model_on_startup=False))
    document = app.openapi()
    text = json.dumps(document, indent=2, sort_keys=True) + "\n"
    if argv:
        out = Path(argv[0])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out} ({len(document.get('paths', {}))} paths)")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
