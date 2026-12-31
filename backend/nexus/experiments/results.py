"""Results folders: naming, the environment record and the git record of a bench run.

What this file does: ``next_results_dir`` picks ``results/<YYYY-MM-DD>-<name>/`` (UTC date),
adding ``-2``, ``-3`` ... when it exists. ``environment_info`` records the Python, platform
and ML library versions (read from package metadata, nothing is imported). ``git_info``
records the commit, branch, dirty flag and diff stat, so every number traces to code.
``write_json`` writes them with stable formatting and with absolute paths rewritten
(``<repo>``, ``~``), because results are committed and shared.
Proposal: M8 (reproducible, honest numbers); roadmap rule 2 (every number in the thesis or
the paper comes from a ``results/`` folder with its commit).
Connects: ``runner.py`` calls these; ``experiments/README.md`` documents the layout.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from datetime import datetime
from importlib import metadata
from pathlib import Path
from typing import Any

# Versions worth recording; a missing package is recorded as null, not guessed.
PACKAGES = (
    "nexus",
    "fastapi",
    "pydantic",
    "sqlalchemy",
    "numpy",
    "mlx",
    "mlx-lm",
    "torch",
    "transformers",
    "peft",
    "accelerate",
)


def next_results_dir(results_root: Path, name: str, now: datetime) -> Path:
    """The first free ``<root>/<date>-<name>[-N]`` folder (not created here).

    Args:
        results_root: ``<repo>/results``.
        name: The experiment name.
        now: The (UTC) time of the run.

    Returns:
        A path that does not exist yet.
    """
    base = results_root / f"{now:%Y-%m-%d}-{name}"
    candidate, n = base, 2
    while candidate.exists():
        candidate = base.with_name(f"{base.name}-{n}")
        n += 1
    return candidate


def package_versions() -> dict[str, str | None]:
    """Installed versions of ``PACKAGES`` (``None`` when not installed)."""
    versions: dict[str, str | None] = {}
    for name in PACKAGES:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def environment_info() -> dict[str, Any]:
    """Python, OS and library versions of this machine (no hostname: it can name a person)."""
    return {
        "python": sys.version.split()[0],
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "packages": package_versions(),
        "env": {
            key: os.environ.get(key)
            for key in (
                "NEXUS_MOCK_STEP_SECONDS",
                "NEXUS_TRAIN_ON_BATTERY",
                "NEXUS_MAX_TRAIN_STEPS",
            )
        },
    }


def _git(repo_root: Path, *args: str) -> str | None:
    """Run one git command; ``None`` when git is missing or the command fails."""
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def git_info(repo_root: Path) -> dict[str, Any]:
    """Commit, branch, dirty flag (tracked changes) and diff stat of the checkout.

    Args:
        repo_root: The repository root.

    Returns:
        The record written to ``git.json`` (``available: false`` outside a git checkout).
    """
    commit = _git(repo_root, "rev-parse", "HEAD")
    if commit is None:
        return {"available": False}
    tracked = _git(repo_root, "status", "--porcelain", "--untracked-files=no") or ""
    untracked = (_git(repo_root, "ls-files", "--others", "--exclude-standard") or "").splitlines()
    return {
        "available": True,
        "commit": commit,
        "branch": _git(repo_root, "rev-parse", "--abbrev-ref", "HEAD"),
        "dirty": bool(tracked),
        "changed_files": tracked.splitlines(),
        "diff_stat": _git(repo_root, "diff", "--stat", "HEAD"),
        "untracked_count": len(untracked),
        "untracked_sample": untracked[:20],
    }


def scrub_paths(data: Any, repo_root: Path) -> Any:
    """Replace the repo root with ``<repo>`` and the home folder with ``~`` in every string.

    Results are committed and shared; absolute paths would leak a username and differ per
    machine.

    Args:
        data: Any JSON-like value.
        repo_root: The repository root.

    Returns:
        The same structure with paths rewritten.
    """
    root, home = str(repo_root.resolve()), str(Path.home())
    if isinstance(data, str):
        return data.replace(root, "<repo>").replace(home, "~")
    if isinstance(data, dict):
        return {k: scrub_paths(v, repo_root) for k, v in data.items()}
    if isinstance(data, list | tuple):
        return [scrub_paths(v, repo_root) for v in data]
    return data


def write_json(path: Path, data: Any, repo_root: Path) -> None:
    """Write indented UTF-8 JSON (paths scrubbed) with a trailing newline."""
    clean = scrub_paths(json.loads(json.dumps(data, default=str)), repo_root)
    path.write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n", "utf-8")
