"""Create, update and rebuild the NEXUS demo on Hugging Face Spaces (Docker Spaces need PRO).

What this file does: wraps the five Hugging Face operations the team needs, so nobody has to
remember API calls. ``create`` makes the Space (private until you decide otherwise), ``push``
uploads ``deploy/hf-space/`` (just the Dockerfile and the Space card), ``rebuild`` makes the
Space clone the latest ``main`` from GitHub and rebuild from scratch, ``status`` prints its
state, and ``visibility`` switches it between private and public.
Proposal: plan section 6 (hosting). Connects: ``make space-*`` targets call this; the
``deploy-demo`` GitHub workflow runs ``rebuild`` after CI passes on main; the Dockerfile in
``deploy/hf-space/`` is what the Space builds. Needs a Hugging Face login on the machine
(``hf auth login``) or the ``HF_TOKEN`` environment variable in CI.

Run it from the repository root with ``make space-status`` and friends, or directly:
    uv run --no-project --with "huggingface_hub>=2.3,<3" python deploy/hf_space.py status
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from huggingface_hub import HfApi
from huggingface_hub.errors import HfHubHTTPError

SPACE_FOLDER = Path(__file__).resolve().parent / "hf-space"
DEFAULT_SPACE = os.environ.get("HF_SPACE", "tajammuliqbal/nexus")


def space_url(space_id: str) -> str:
    """Return the public address the app is served at, e.g. ``https://owner-name.hf.space``.

    Args:
        space_id: ``owner/name`` of the Space.

    Returns:
        The ``*.hf.space`` URL (Hugging Face lower-cases it and swaps ``/`` for ``-``).
    """
    return "https://" + space_id.replace("/", "-").replace("_", "-").lower() + ".hf.space"


def create(api: HfApi, space_id: str) -> None:
    """Create the Space as a private Docker Space, or do nothing if it already exists.

    Raises:
        SystemExit: With a plain explanation when the account is not on Hugging Face PRO.
    """
    try:
        api.create_repo(
            space_id, repo_type="space", space_sdk="docker", private=True, exist_ok=True
        )
    except HfHubHTTPError as exc:
        # Since mid-2026 a free account gets 402 for Docker Spaces; say so instead of a traceback.
        if exc.response is not None and exc.response.status_code == 402:
            raise SystemExit(
                "Hugging Face refused with 402 Payment Required: Docker Spaces need a PRO "
                "subscription. See docs/DEPLOYMENT.md for the other hosting options."
            ) from None
        raise
    print(f"Space ready (private): https://huggingface.co/spaces/{space_id}")
    print("Next: add the GITHUB_TOKEN and NEXUS_DEMO_API_KEY secrets in its Settings page.")


def push(api: HfApi, space_id: str) -> None:
    """Upload ``deploy/hf-space/`` to the Space. Hugging Face starts a build afterwards."""
    api.upload_folder(
        repo_id=space_id,
        repo_type="space",
        folder_path=SPACE_FOLDER,
        commit_message="Update the NEXUS demo build files",
    )
    print(f"Uploaded {SPACE_FOLDER.name}/ to {space_id}; Hugging Face is building it now.")


def rebuild(api: HfApi, space_id: str) -> None:
    """Rebuild without cache, so the Dockerfile clones the newest ``main`` from GitHub."""
    runtime = api.restart_space(space_id, factory_reboot=True)
    print(f"Rebuild requested for {space_id}: stage {runtime.stage}")


def status(api: HfApi, space_id: str) -> None:
    """Print the Space's build or run stage, its hardware, visibility and URLs."""
    info = api.space_info(space_id)
    runtime = api.get_space_runtime(space_id)
    print(f"Space:      https://huggingface.co/spaces/{space_id}")
    print(f"App URL:    {space_url(space_id)}")
    print(f"Visibility: {'private' if info.private else 'public'}")
    print(f"Stage:      {runtime.stage}")
    print(f"Hardware:   {runtime.hardware}")


def visibility(api: HfApi, space_id: str, public: bool) -> None:
    """Make the Space public (anyone with the link can open the app) or private again."""
    api.update_repo_settings(space_id, repo_type="space", private=not public)
    print(f"{space_id} is now {'public' if public else 'private'}.")


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and run one command.

    Args:
        argv: Arguments without the program name; defaults to ``sys.argv[1:]``.

    Returns:
        The process exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--space", default=DEFAULT_SPACE, help="owner/name of the Space")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("create", "push", "rebuild", "status"):
        sub.add_parser(name)
    vis = sub.add_parser("visibility")
    vis.add_argument("level", choices=["public", "private"])
    args = parser.parse_args(argv)

    api = HfApi()  # uses HF_TOKEN if set, else the login saved by `hf auth login`
    if args.command == "visibility":
        visibility(api, args.space, public=args.level == "public")
    else:
        {"create": create, "push": push, "rebuild": rebuild, "status": status}[args.command](
            api, args.space
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
