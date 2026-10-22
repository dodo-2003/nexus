"""Pre-fetch the default base models so training and inference work offline afterwards.

What this file does: downloads the catalogue's default model for the chosen backend (and any
extra ids given) into the Hugging Face cache using ``huggingface_hub.snapshot_download``.
Proposal: M1/M5 (base models); plan section 7 ("run scripts/download_models.py once").
Connects: ``make models`` and ``make setup-mlx``.

Usage: ``uv run python scripts/download_models.py [--backend auto|mlx|torch] [--model ID ...]``
"""

from __future__ import annotations

import argparse

from huggingface_hub import snapshot_download
from nexus.ml.backends.select import resolve_backend_name
from nexus.ml.catalog import default_model_id, get_model

ALLOW = ["*.json", "*.safetensors", "*.txt", "*.model", "*.jinja", "*.tiktoken"]


def main(argv: list[str] | None = None) -> int:
    """Download the models and print where they landed.

    Args:
        argv: Command-line arguments without the program name.

    Returns:
        Process exit code.
    """
    parser = argparse.ArgumentParser(description="Download NEXUS base models")
    parser.add_argument("--backend", default="auto", help="auto | mlx | torch (mock needs nothing)")
    parser.add_argument("--model", action="append", default=[], help="Catalogue id (repeatable)")
    args = parser.parse_args(argv)
    backend = resolve_backend_name(args.backend)
    if backend == "mock":
        print("mock backend selected: nothing to download")
        return 0
    ids = args.model or [default_model_id(backend, "entry"), default_model_id(backend, "bench")]
    for model_id in dict.fromkeys(ids):
        spec = get_model(model_id)
        repo = spec.repo_for(backend)
        if repo is None:
            print(f"skip {model_id}: no weights for {backend}")
            continue
        print(f"downloading {repo} ({spec.display_name}, {spec.licence}) ...")
        path = snapshot_download(repo, allow_patterns=ALLOW)
        print(f"  -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
