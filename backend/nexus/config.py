"""Application settings, read from environment variables prefixed ``NEXUS_``.

What this file does: defines every configuration knob in one typed ``Settings`` class so a
reader can see all of them at once. Values come from the environment, a ``.env`` file in
``backend/`` or the repository root, or the defaults below.
Proposal: all modules; the backend and model choices feed M1 Hardware Autopilot.
Connects: ``get_settings()`` is called by ``nexus.main`` on startup and injected into services.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BackendName = Literal["auto", "mlx", "torch", "mock"]
SandboxIsolation = Literal["auto", "container", "subprocess"]

# The repository root is two levels above this file (backend/nexus/config.py).
REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """All ``NEXUS_*`` environment variables, with their meaning and default.

    Every field is documented inline; ``.env.example`` at the repository root mirrors this list.
    """

    model_config = SettingsConfigDict(
        env_prefix="NEXUS_",
        env_file=(REPO_ROOT / ".env", Path(".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- process -------------------------------------------------------------------------
    env: Literal["dev", "test", "prod"] = Field(
        default="dev", description="dev: reload + verbose; test: in-memory DB; prod: cloud demo."
    )
    host: str = Field(default="127.0.0.1", description="Bind address for uvicorn.")
    port: int = Field(default=8000, description="Bind port for uvicorn.")
    log_level: str = Field(default="info", description="Python logging level name.")
    cors_origins: list[str] = Field(
        default=["http://localhost:5173", "http://127.0.0.1:5173"],
        description="Browser origins allowed to call the API (the Vite dev server by default).",
    )

    # --- storage -------------------------------------------------------------------------
    data_dir: Path = Field(
        default=REPO_ROOT / "data",
        description="Where models/, adapters/, datasets/ and logs/ live. Git-ignored.",
    )
    db_url: str | None = Field(
        default=None,
        description="SQLAlchemy URL. Default: sqlite:///<data_dir>/nexus.db. Fly uses /data.",
    )

    # --- ML backend (M1 picks when 'auto') -------------------------------------------------
    backend: BackendName = Field(
        default="auto",
        description="auto | mlx | torch | mock. 'auto' lets M1 pick from installed packages.",
    )
    model: str | None = Field(
        default=None,
        description="Catalogue id of the base model to load. Default: M1's recommendation.",
    )
    load_model_on_startup: bool = Field(
        default=True,
        description="Load the resident base model at startup (off in tests for speed).",
    )
    train_on_battery: bool = Field(
        default=False,
        description="Keep training on battery power. Default: the worker pauses until plugged in.",
    )
    max_train_steps: int | None = Field(
        default=None,
        description=(
            "Hard cap on training iterations. The cloud demo sets 30 so nobody ties up the box."
        ),
    )

    # --- cloud demo ----------------------------------------------------------------------
    demo_mode: bool = Field(
        default=False,
        description="True on the public demo: shows the honest banner, enables the API-key gate.",
    )
    demo_api_key: str | None = Field(
        default=None,
        description="When set, mutating endpoints require header X-API-Key equal to this.",
    )
    seed_on_empty: bool = Field(
        default=False,
        description="Seed sample data on first boot when the database has no tasks (demo).",
    )
    sandbox_execution: bool = Field(
        default=True,
        description=(
            "Let M9 run code in Lab Mode. Turn off whenever the API is reachable from the "
            "internet: without Docker the sandbox is a subprocess on this machine, not a VM."
        ),
    )
    sandbox_isolation: SandboxIsolation = Field(
        default="auto",
        description=(
            "How M9 runs code. auto: a Docker container when the daemon and the pinned image "
            "are present, else the subprocess (weak isolation); container: Docker or a 503, "
            "never the subprocess; subprocess: always the subprocess."
        ),
    )
    sandbox_image: str | None = Field(
        default=None,
        description=(
            "Container image for M9 (NEXUS_SANDBOX_IMAGE). Default: the digest-pinned "
            "python:3.12-slim in m9_sandbox/executor.py (CONTAINER_IMAGE)."
        ),
    )
    frontend_dist: Path | None = Field(
        default=None,
        description=(
            "Folder holding the built web UI (frontend/dist). When set, the API also serves "
            "the app at /, so one URL hosts everything (the Hugging Face Space does this)."
        ),
    )

    # --- cloud escalation (M6 + M7) ---------------------------------------------------------
    cloud_provider: Literal["mock", "openai_compatible"] = Field(
        default="mock",
        description=(
            "'mock' answers locally with a canned reply; 'openai_compatible' calls cloud_base_url."
        ),
    )
    cloud_base_url: str = Field(
        default="https://api.openai.com/v1",
        description="OpenAI-compatible base URL used for escalation.",
    )
    cloud_api_key: str | None = Field(
        default=None, description="Secret for the cloud provider. Never returned by the API."
    )
    cloud_model: str = Field(default="gpt-4o-mini", description="Model name sent on escalation.")

    # --- Understudy proxy (M2) -------------------------------------------------------------
    upstream_base_url: str = Field(
        default="https://api.openai.com/v1",
        description="Where /proxy/v1/* forwards to. The user's existing paid provider.",
    )

    @property
    def resolved_db_url(self) -> str:
        """Return the SQLAlchemy URL, defaulting to a SQLite file inside ``data_dir``.

        Returns:
            A SQLAlchemy connection URL string.
        """
        if self.db_url:
            return self.db_url
        return f"sqlite:///{self.data_dir / 'nexus.db'}"

    def ensure_dirs(self) -> None:
        """Create the data directory tree (models, adapters, datasets, logs) if missing."""
        for sub in ("models", "adapters", "datasets", "logs", "runs"):
            (self.data_dir / sub).mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide ``Settings`` instance (cached after the first call).

    Returns:
        The singleton ``Settings``.
    """
    return Settings()
