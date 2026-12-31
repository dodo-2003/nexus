"""Run one experiment: quote it, run it on a fresh NEXUS app, and write ``results/``.

What this file does: ``run_experiment`` loads the config and the pack (sampling
``pool.max_rows`` rows when set), builds ``Settings`` for a fresh data folder with its own
SQLite database, creates the app, reads its OpenAPI schema to detect features, prints the
cost plan, and stops there on ``--dry-run`` (or when a paid run lacks ``--yes``). Otherwise it
claims the results folder first (so a clash fails before any job starts) and drives the real
HTTP API in-process (httpx over the ASGI transport inside the app's lifespan, as
``conftest.py`` does, so jobs and the training worker behave exactly as under uvicorn), step
by step: health and hardware profile -> create the task (M2 Blueprint) -> import the rest of
``pool.jsonl`` (with ``split: train`` once the API keeps a per-row split, else M2 reserves its
own 20 % held-out) -> the held-out set -> settings (cloud client and prices, electricity
tariff; the effective settings are read back and recorded) -> synthesise (M3) -> train (M4),
or import ``training.adapter_zip`` through M5 instead of both -> evaluate (M8). Jobs are
polled like ``scripts/golden_path.py``, with timeouts. The held-out rule is enforced, not
assumed: ``test.jsonl`` is imported only when the API keeps ``split: held_out``, and the
counts are checked afterwards; otherwise it is not imported at all and the run says so. When
it is imported, M8 is given the official test rows as ``example_ids`` (all of them, or a
sample stratified by label and seeded by ``evaluation.heldout_seed`` when there are more than
``evaluation.max_examples``), so
the rows M2 reserved from the pool cannot crowd them out. ``heldout_source`` is then measured
from the rows M8 actually scored (its per-example files), not taken from the import path. The
config bytes and pack hashes written to ``results/`` are the ones read at the start. Spend is
what was paid: a teacher or cloud stand-in on this machine costs 0.0, and its price at API
rates (from the tokens M3 and M8 report) goes to ``spend.as_if_paid``.
Proposal: M8 Evaluation Harness; roadmap rule 2 ("one command produces every number").
Connects: ``cli.py``; ``config.py``, ``pack.py``, ``features.py``, ``cost.py``,
``results.py``; the M2, M3, M4, M5 and M8 routers; ``experiments/README.md``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import time
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response

from nexus.config import REPO_ROOT, Settings
from nexus.experiments.config import ExperimentConfig, PricesConfig, read_config
from nexus.experiments.cost import CostPlan, build_plan, is_loopback, refuse_without_prices
from nexus.experiments.errors import EXIT_NEEDS_YES, EXIT_RUN_FAILED, BenchError
from nexus.experiments.features import ApiFeatures, detect
from nexus.experiments.pack import (
    Pack,
    expected_scored,
    load_pack,
    preview_m2_import,
    select_scored,
    subsample_pool,
    subsample_pool_per_label,
)
from nexus.experiments.results import (
    environment_info,
    git_info,
    next_results_dir,
    write_json,
)
from nexus.main import create_app
from nexus.ml.backends.select import available_backends
from nexus.modules.m2_acquisition.schemas import ExampleIn
from nexus.modules.m2_acquisition.service import normalise
from nexus.modules.m5_registry.service import META_FILE

SCHEMA_VERSION = 1
TERMINAL = ("succeeded", "failed", "cancelled")
MASK = "********"
SPLIT_FEATURE = (
    "per-row split on POST /api/v1/tasks/{task_id}/examples (M2's ExampleImportIn.split, PR #1)"
)
TEACHER_FEATURE = "M3's endpoint teacher (GenerateIn.teacher 'endpoint', PR #3)"
HELDOUT_SELECTION = {
    "method": "first_by_creation",
    "seed": None,
    "description": (
        "M8 scores the first evaluation.max_examples held_out rows in creation order, and "
        "pool rows are imported before test.jsonl: this is not a random sample"
    ),
}
DEFAULT_TARIFF = (
    "settings default (the scaffold's placeholder, not a stated tariff): set "
    "energy.electricity_usd_per_kwh and energy.tariff_source"
)


def say(message: str = "") -> None:
    """Print one progress line straight away."""
    print(message, flush=True)


@dataclass(slots=True)
class RunOptions:
    """What the command line asked for."""

    config_path: Path
    dry_run: bool = False
    yes: bool = False
    out: Path | None = None
    data_dir: Path | None = None
    repo_root: Path = REPO_ROOT
    poll_seconds: float = 0.5


def show(path: Path, root: Path) -> str:
    """A path relative to the repo when it lies inside it, else absolute."""
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def build_settings(config: ExperimentConfig, data_dir: Path) -> Settings:
    """Settings for a fresh bench app; every field that changes a result is set explicitly.

    Values from the environment or ``.env`` still fill the rest (secrets such as
    ``NEXUS_CLOUD_API_KEY`` are read that way and never written to ``results/``).

    Args:
        config: The experiment config.
        data_dir: The run's own data folder (its SQLite file lives inside).

    Returns:
        The settings for ``create_app``.
    """
    kwargs: dict[str, Any] = {
        "env": "dev",  # run the real migrations on the fresh database
        "data_dir": data_dir,
        "db_url": f"sqlite:///{data_dir / 'nexus.db'}",
        "backend": config.backend,
        "model": config.model,
        "load_model_on_startup": True,
        "log_level": "warning",
        "demo_mode": False,
        "demo_api_key": None,
        "seed_on_empty": False,
        "sandbox_execution": False,
        "frontend_dist": None,
        "max_train_steps": None,
    }
    synthesis = config.synthesis
    if synthesis.teacher == "endpoint" and "teacher_base_url" in Settings.model_fields:
        kwargs["teacher_base_url"] = synthesis.base_url
    if synthesis.teacher == "endpoint" and "teacher_model" in Settings.model_fields:
        kwargs["teacher_model"] = synthesis.model
    return Settings(**kwargs)


def settings_record(settings: Settings) -> dict[str, Any]:
    """The settings as JSON with every secret (``*_key``) masked."""
    return {
        key: (MASK if key.endswith("_key") and value else value)
        for key, value in settings.model_dump(mode="json").items()
    }


def rerun_commands(opts: RunOptions) -> list[str]:
    """The exact commands that re-run this config with ``--yes``."""
    config = opts.config_path.resolve()
    extra = ""
    if opts.out:
        extra += f" --out {opts.out.resolve()}"
    if opts.data_dir:
        extra += f" --data-dir {opts.data_dir.resolve()}"
    commands = [f"cd backend && uv run python -m nexus.experiments run {config} --yes{extra}"]
    if not extra:
        commands.insert(0, f"make bench CONFIG={show(config, opts.repo_root)} YES=1")
    return commands


def heldout_warning(pack: Pack, reserved: int) -> str:
    """The warning printed whenever ``test.jsonl`` cannot be imported as held-out."""
    return (
        f"this API has no {SPLIT_FEATURE}, so test.jsonl ({len(pack.test)} rows) is NOT "
        "imported: M2 would re-split it and put about 80 % of the test rows into training. The "
        f"run evaluates on the {reserved} rows M2 reserves from pool.jsonl instead "
        "(heldout_source=m2_reserved)."
    )


def heldout_composition(scored: list[str], official_keys: set[str]) -> dict[str, Any]:
    """Which held-out rows were scored: official test rows, or rows M2 reserved from the pool.

    In a fresh bench database every ``held_out`` row is one or the other (M3's synthetic rows
    are never held out), so a scored input that is not an official test input is M2-reserved.

    Args:
        scored: The inputs M8 scored (from its per-example file), or the predicted ones.
        official_keys: ``Pack.official_test_keys()``.

    Returns:
        ``source`` (``official_test`` when every scored row came from ``test.jsonl``,
        ``m2_reserved`` when none did, ``mixed`` otherwise, ``none`` when nothing was
        scored) and the counts ``official_test``, ``m2_reserved`` and ``total``.
    """
    official = sum(1 for text in scored if normalise(text) in official_keys)
    reserved = len(scored) - official
    if not scored:
        source = "none"
    elif not reserved:
        source = "official_test"
    elif not official:
        source = "m2_reserved"
    else:
        source = "mixed"
    return {
        "source": source,
        "official_test": official,
        "m2_reserved": reserved,
        "total": len(scored),
    }


def scored_message(found: dict[str, Any], max_examples: int) -> str:
    """The warning for an explicit-split run whose scored rows are not the test split alone.

    Args:
        found: A ``heldout_composition`` result.
        max_examples: ``evaluation.max_examples``.

    Returns:
        The message.
    """
    return (
        f"the scored held-out rows are {found['official_test']} official test rows and "
        f"{found['m2_reserved']} rows M2 reserved from pool.jsonl (the first {found['total']} "
        f"held_out rows by creation time, max_examples {max_examples}; pool rows are imported "
        f"first), so these numbers are not on the official test split alone "
        f"(heldout_source={found['source']}). The runner scores the test split alone by "
        "passing M8 the official test rows as example_ids; this API or run could not (see "
        "heldout.example_ids in metrics.json)"
    )


def scored_inputs(path: Path) -> list[str] | None:
    """The ``input`` of every row of an M8 per-example file.

    Args:
        path: The per-example JSONL file.

    Returns:
        The inputs in file order, or ``None`` when a row is not JSON or has no string
        ``input`` (the source is then recorded as unknown rather than guessed).
    """
    inputs: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            return None
        value = row.get("input") if isinstance(row, dict) else None
        if not isinstance(value, str):
            return None
        inputs.append(value)
    return inputs


@dataclass(frozen=True, slots=True)
class AdapterZip:
    """``training.adapter_zip`` as read before the run: its bytes, hash and export metadata."""

    path: Path
    data: bytes
    sha256: str
    meta: dict[str, Any]

    def record(self, root: Path) -> dict[str, Any]:
        """What ``results/`` keeps about the zip (never its bytes)."""
        return {
            "path": show(self.path, root),
            "sha256": self.sha256,
            "size_bytes": len(self.data),
            "name": self.meta.get("name"),
            "version": self.meta.get("version"),
            "base_model": self.meta.get("base_model"),
            "backend": self.meta.get("backend"),
            "recipe": self.meta.get("recipe"),
        }


def read_adapter_zip(config: ExperimentConfig, repo_root: Path) -> AdapterZip | None:
    """Read ``training.adapter_zip`` once and check it fits this run, before anything starts.

    Args:
        config: The experiment config.
        repo_root: Relative zip paths are resolved from here.

    Returns:
        The zip, or ``None`` when the config trains its own adapter.

    Raises:
        BenchError: The file is missing, is not an M5 export, or was trained for another
            backend or base model than this run's.
    """
    given = config.training.adapter_zip
    if not given:
        return None
    path = Path(given) if Path(given).is_absolute() else repo_root / given
    if not path.is_file():
        raise BenchError(f"training.adapter_zip not found: {path}")
    data = path.read_bytes()
    try:
        with zipfile.ZipFile(path) as zf:
            meta = json.loads(zf.read(META_FILE))
    except (zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise BenchError(
            f"training.adapter_zip {path} is not an M5 adapter export (no readable {META_FILE})"
        ) from exc
    if not isinstance(meta, dict):
        raise BenchError(f"training.adapter_zip {path}: {META_FILE} is not a JSON object")
    if meta.get("backend") != config.backend:
        raise BenchError(
            f"training.adapter_zip was trained for backend {meta.get('backend')!r}; this run "
            f"uses {config.backend!r} (M8 evaluates an adapter only on its own backend)"
        )
    if config.model and meta.get("base_model") != config.model:
        raise BenchError(
            f"training.adapter_zip was trained on {meta.get('base_model')!r}; the config's "
            f"model is {config.model!r}"
        )
    return AdapterZip(path, data, hashlib.sha256(data).hexdigest(), meta)


def _is_used(folder: Path) -> bool:
    """True when ``folder`` exists and is a file or a folder with something in it."""
    return folder.exists() and (not folder.is_dir() or any(folder.iterdir()))


def preflight(
    config: ExperimentConfig, settings: Settings, features: ApiFeatures, opts: RunOptions
) -> None:
    """Checks that must pass before any folder is created or job started.

    Args:
        config: The experiment config.
        settings: The bench app's settings (the cloud key and the data folder).
        features: What the API supports.
        opts: The command-line options (``--out``).

    Raises:
        BenchError: Backend missing, a feature this config needs is missing, a secret is
            missing, or an output folder is not empty.
    """
    available = available_backends()
    if not available.get(config.backend):
        raise BenchError(
            f"backend {config.backend!r} is not installed here (available: "
            f"{sorted(k for k, v in available.items() if v)}); run make setup-{config.backend}"
        )
    synthesises = not config.training.adapter_zip
    if (
        synthesises
        and config.synthesis.teacher == "endpoint"
        and not (features.endpoint_teacher and features.teacher_settings)
    ):
        raise BenchError(
            f"synthesis.teacher: endpoint needs {TEACHER_FEATURE}, which this API does not "
            "have; use teacher: local on this checkout"
        )
    teacher_url = config.synthesis.base_url
    if (
        synthesises
        and config.synthesis.teacher == "endpoint"
        and teacher_url
        and not is_loopback(teacher_url)
        and not getattr(settings, "teacher_api_key", None)
    ):
        raise BenchError(
            "synthesis.teacher: endpoint at a URL off this machine needs NEXUS_TEACHER_API_KEY "
            "in the environment or .env (it is never written to results/). Any placeholder "
            "works for a keyless mlx_lm.server reached over Tailscale or a LAN"
        )
    needs_key = (
        "cloud" in config.evaluation.candidates
        and config.cloud_client != "mock"
        and not config.cloud_on_this_machine  # a server on loopback needs no key
    )
    if needs_key and not settings.cloud_api_key:
        raise BenchError(
            "the cloud candidate uses openai_compatible at a URL off this machine: set "
            "NEXUS_CLOUD_API_KEY in the environment or .env (it is never written to results/)"
        )
    for label, folder in (("--out", opts.out), ("data dir", settings.data_dir)):
        if folder is not None and _is_used(folder):
            raise BenchError(
                f"{label} {folder} is not an empty folder; a bench run needs a fresh folder"
            )


@dataclass(slots=True)
class ResultsClaim:
    """The results folder, taken before the pipeline starts so a clash fails fast."""

    path: Path
    created: list[Path] = field(default_factory=list)  # folders this run made, outermost first

    def release(self) -> None:
        """After a failed run: remove the folders this run created, if they are still empty."""
        for folder in reversed(self.created):
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()


def _missing_parents(path: Path) -> list[Path]:
    """``path`` and its ancestors that do not exist yet, outermost first."""
    missing: list[Path] = []
    while not path.exists() and path != path.parent:
        missing.append(path)
        path = path.parent
    return missing[::-1]


def claim_results_dir(opts: RunOptions, prep: Prepared) -> ResultsClaim:
    """Create (or take an empty) results folder before any job starts.

    Without ``--out`` this is the first free ``results/<date>-<name>[-N]``; when another run
    takes that name between the check and the ``mkdir``, the next suffix is tried.

    Args:
        opts: The command-line options (``--out``, the repo root).
        prep: What ``prepare`` worked out (the name and start time).

    Returns:
        The claim; call ``release()`` if the run fails.

    Raises:
        BenchError: ``--out`` is a file or a folder that is not empty.
    """
    if opts.out is not None:
        if _is_used(opts.out):
            raise BenchError(
                f"--out {opts.out} is not an empty folder; a bench run needs a fresh folder"
            )
        created = _missing_parents(opts.out)
        opts.out.mkdir(parents=True, exist_ok=True)
        return ResultsClaim(opts.out, created)
    root = opts.repo_root / "results"
    while True:
        folder = next_results_dir(root, prep.config.name, prep.started_at)
        created = _missing_parents(folder)
        try:
            folder.mkdir(parents=True)
        except FileExistsError:
            continue
        return ResultsClaim(folder, created)


@dataclass(slots=True)
class Outcome:
    """Everything the run collected, for ``metrics.json`` and the other results files."""

    health: dict[str, Any] = field(default_factory=dict)
    profile: dict[str, Any] = field(default_factory=dict)
    task: dict[str, Any] = field(default_factory=dict)
    task_counts: dict[str, int] = field(default_factory=dict)
    imports: dict[str, Any] = field(default_factory=dict)
    heldout: dict[str, Any] = field(default_factory=dict)
    example_ids: list[str] = field(default_factory=list)  # official test rows sent to M8
    settings_patch: dict[str, Any] = field(default_factory=dict)
    settings_store: dict[str, Any] = field(default_factory=dict)  # GET /settings, masked
    requests: dict[str, Any] = field(default_factory=dict)
    dataset: dict[str, Any] = field(default_factory=dict)
    training: dict[str, Any] = field(default_factory=dict)
    adapter: dict[str, Any] = field(default_factory=dict)
    evaluation: dict[str, Any] = field(default_factory=dict)
    evaluation_rows: dict[str, dict[str, Any]] = field(default_factory=dict)
    timings_s: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _detail(response: Response) -> str:
    """The error body of a failed call, short enough for one line."""
    try:
        body = response.json()
    except ValueError:
        return response.text[:500]
    if isinstance(body, dict) and "detail" in body and isinstance(body["detail"], list):
        return "; ".join(
            f"{'.'.join(str(p) for p in e.get('loc', []))}: {e.get('msg')}" for e in body["detail"]
        )
    return str(body)[:500]


class BenchRun:
    """One pass through the pipeline over the in-process HTTP API."""

    def __init__(
        self,
        client: AsyncClient,
        config: ExperimentConfig,
        pack: Pack,
        features: ApiFeatures,
        settings: Settings,
        poll_seconds: float,
        adapter_zip: AdapterZip | None = None,
    ) -> None:
        """Bind the client and what the run needs.

        Args:
            client: An httpx client on the app's ASGI transport (lifespan running).
            config: The experiment config.
            pack: The loaded pack.
            features: What the API supports.
            settings: The bench app's settings (for the cloud key).
            poll_seconds: How often to poll a job.
            adapter_zip: ``training.adapter_zip`` as read by ``prepare`` (imported instead of
                synthesising and training).
        """
        self.client = client
        self.config = config
        self.pack = pack
        self.features = features
        self.settings = settings
        self.poll_seconds = poll_seconds
        self.adapter_zip = adapter_zip
        self.out = Outcome()
        # The pack's data warnings were printed in the header; keep them with the results.
        self.out.warnings.extend(f"pack: {warning}" for warning in pack.warnings)
        self.t0 = time.perf_counter()

    # --- plumbing ------------------------------------------------------------------------

    async def call(
        self, method: str, url: str, *, json: Any = None, ok: tuple[int, ...] = ()
    ) -> Any:
        """One API call; any status outside ``ok`` stops the run.

        Args:
            method: The HTTP method.
            url: The path, e.g. ``/api/v1/health``.
            json: The JSON body, if any.
            ok: The accepted status codes (default: any 2xx).

        Returns:
            The decoded JSON body (``None`` when the body is empty).

        Raises:
            BenchError: The status is not accepted (exit code 1).
        """
        response = await self.client.request(method, url, json=json)
        good = response.status_code in ok if ok else 200 <= response.status_code < 300
        if not good:
            raise BenchError(
                f"{method} {url} returned {response.status_code}: {_detail(response)}",
                EXIT_RUN_FAILED,
            )
        return response.json() if response.content else None

    async def wait_job(
        self, job_id: str, limit_s: float, what: str, setting: str
    ) -> dict[str, Any]:
        """Poll ``/api/v1/jobs/{id}`` until the job ends.

        Args:
            job_id: The job to wait for.
            limit_s: Seconds to wait before the job is cancelled.
            what: The step's name for messages (``synthesis``, ``training``, ...).
            setting: The config key under ``timeouts`` that sets ``limit_s``.

        Returns:
            The finished job.

        Raises:
            BenchError: The job failed or was cancelled, or ran past ``limit_s`` (it is then
                cancelled, best effort); exit code 1.
        """
        deadline = time.monotonic() + limit_s
        last: tuple[str, str] | None = None
        while True:
            job = await self.call("GET", f"/api/v1/jobs/{job_id}")
            now = (job["status"], job["message"])
            if now != last:
                last = now
                say(
                    f"      · {job['status']:<9} {int(job['progress'] * 100):3d}%  {job['message']}"
                )
            if job["status"] in TERMINAL:
                if job["status"] != "succeeded":
                    raise BenchError(
                        f"{what} job {job_id} {job['status']}: {job.get('error')}",
                        EXIT_RUN_FAILED,
                    )
                return job
            if time.monotonic() >= deadline:
                await self.client.post(f"/api/v1/jobs/{job_id}/cancel")  # best effort
                raise BenchError(
                    f"{what} job {job_id} did not finish within {limit_s:.0f} s (raise "
                    f"timeouts.{setting} in the config); it was cancelled",
                    EXIT_RUN_FAILED,
                )
            await asyncio.sleep(self.poll_seconds)

    @contextmanager
    def step(self, name: str) -> Iterator[None]:
        """Time a step and print its start and end."""
        say(f"  > {name}")
        started = time.perf_counter()
        yield
        self.out.timings_s[name] = round(time.perf_counter() - started, 3)
        say(f"  ✓ {name:<11} [{time.perf_counter() - self.t0:6.1f}s]")

    def warn(self, message: str) -> None:
        """Record a warning in ``metrics.json`` and print it."""
        self.out.warnings.append(message)
        say(f"  WARNING: {message}")

    async def counts(self) -> dict[str, int]:
        """The task's live example counts per split."""
        task = await self.call("GET", f"/api/v1/tasks/{self.out.task['id']}")
        return task["counts"]

    # --- steps ---------------------------------------------------------------------------

    async def start(self) -> None:
        """Health and hardware profile; the base model must have loaded."""
        with self.step("start"):
            health = await self.call("GET", "/api/v1/health")
            if health["backend"] != self.config.backend:
                raise BenchError(
                    f"the app runs backend {health['backend']!r}, the config asks for "
                    f"{self.config.backend!r}",
                    EXIT_RUN_FAILED,
                )
            if not health.get("model_loaded"):
                raise BenchError(
                    f"the base model did not load: {health.get('startup_warnings')}",
                    EXIT_RUN_FAILED,
                )
            self.out.health = health
            self.out.profile = await self.call("GET", "/api/v1/hardware/profile")
            say(f"      {health['backend']} / {health['model_loaded']}")

    async def create_task(self) -> None:
        """M2 Blueprint: the task, its compiled spec, and the first pool rows."""
        with self.step("task"):
            body = self.pack.blueprint_body()
            created = await self.call("POST", "/api/v1/tasks/blueprint", json=body, ok=(201,))
            self.out.task = created["task"]
            self.out.imports["blueprint"] = created["import_result"]
            self.out.requests["blueprint"] = {**body, "examples": len(body["examples"])}
            say(f"      {created['task']['slug']}: {created['import_result']}")

    async def import_pool(self) -> None:
        """The rest of ``pool.jsonl``: all train with an explicit split, else M2's 20 % reserve.

        With an explicit split the official test split is the held-out set, so every pool row
        trains (``split: train``); only the Blueprint's worked examples went through M2's
        reservation, which takes no split.
        """
        with self.step("import"):
            rest = self.pack.rest_of_pool()
            rows = [ex.model_dump() for ex in rest]
            if self.features.explicit_split:
                rows = [{**row, "split": "train"} for row in rows]
            result = None
            if rows:
                result = await self.call(
                    "POST", f"/api/v1/tasks/{self.out.task['id']}/examples", json=rows
                )
            self.out.imports["pool"] = result
            self.out.imports["pool_split"] = "train" if self.features.explicit_split else None
            if self.features.explicit_split and result and result.get("held_out_reserved"):
                self.warn(
                    f"M2 reserved {result['held_out_reserved']} pool rows as held-out although "
                    "they were sent with split: train, so fewer pool rows train than the "
                    "pack's N"
                )
            say(f"      {len(rest)} more pool rows: {result['counts'] if result else 'none'}")

    async def import_heldout(self) -> None:
        """Import ``test.jsonl`` as held-out when the API keeps the split; check that it did.

        ``heldout_source`` is not decided here: ``measure_heldout`` works it out from the rows
        M8 actually scores.
        """
        with self.step("held_out"):
            before = await self.counts()
            reserved = before["held_out"]
            blueprint = (self.out.imports.get("blueprint") or {}).get("held_out_reserved")
            self.out.heldout = {
                "selection": dict(HELDOUT_SELECTION),
                "max_examples": self.config.evaluation.max_examples,
                "example_ids": None,
            }
            if not self.features.explicit_split:
                self.warn(heldout_warning(self.pack, reserved))
                self.out.imports["test"] = None
                self.out.task_counts = before
                self.out.heldout["test_imported"] = False
                self.out.heldout["imported"] = {
                    "official_test": 0,
                    "official_test_dropped": None,
                    "m2_reserved_from_pool": reserved,
                    "m2_reserved_from_blueprint": blueprint,
                    "total": reserved,
                }
                return
            rows = [{**ex.model_dump(), "split": "held_out"} for ex in self.pack.test]
            result = await self.call(
                "POST", f"/api/v1/tasks/{self.out.task['id']}/examples", json=rows
            )
            after = await self.counts()
            gained_held = after["held_out"] - before["held_out"]
            gained_other = (after["train"] - before["train"]) + (after["valid"] - before["valid"])
            if gained_other or gained_held != result["added"]:
                raise BenchError(
                    f"M2 accepted test.jsonl but did not keep split=held_out (held_out "
                    f"+{gained_held}, train/valid +{gained_other}); stopped, because test rows "
                    "would leak into training",
                    EXIT_RUN_FAILED,
                )
            self.out.imports["test"] = result
            self.out.task_counts = after
            self.out.heldout["test_imported"] = True
            dropped = len(self.pack.test) - result["added"]
            self.out.heldout["imported"] = {
                "official_test": gained_held,
                "official_test_dropped": dropped,
                # Only the Blueprint's worked examples: the rest of the pool went in as train.
                "m2_reserved_from_pool": reserved,
                "m2_reserved_from_blueprint": blueprint,
                "total": after["held_out"],
            }
            if dropped > 0:
                self.warn(
                    f"M2 imported {result['added']} of the {len(self.pack.test)} test.jsonl "
                    f"rows: {dropped} repeat an input it already had (ignoring case and "
                    "spacing), so the held-out set is smaller than the official test split "
                    "(heldout.imported.official_test_dropped)"
                )
            if self.features.eval_example_ids:
                await self.select_official()
            else:
                self.out.heldout["example_ids"] = {
                    "used": False,
                    "why": "this API's M8 cannot be given example_ids",
                }

    async def select_official(self) -> None:
        """Pick the held-out rows that came from ``test.jsonl``; M8 scores only those.

        M2 reserves 20 % of the Blueprint's worked examples (and, without an explicit split,
        of every pool batch) as held-out, and those rows are created before ``test.jsonl`` is
        imported, so without this the first ``max_examples`` rows by creation time could all
        be pool rows. When there are more official rows than ``max_examples``, a seeded
        sample stratified by label is sent (``pack.select_scored`` with
        ``evaluation.heldout_seed``, the same choice the header and the cost quote
        predicted), in ``test.jsonl`` order. The experiment ``seed`` does not change it.
        """
        rows = await self.call(
            "GET", f"/api/v1/tasks/{self.out.task['id']}/examples?split=held_out"
        )
        keys = self.pack.official_test_keys()
        position: dict[str, int] = {}
        for i, ex in enumerate(self.pack.test):
            position.setdefault(normalise(ex.input), i)
        # test.jsonl order, not M2's: rows of one batch can share a created_at.
        official = sorted(
            (r for r in rows if normalise(r["input"]) in keys),
            key=lambda r: position[normalise(r["input"])],
        )
        cap = self.config.evaluation.max_examples
        chosen, selection = select_scored(
            [ExampleIn(input=r["input"], output=r["output"]) for r in official],
            cap,
            self.config.evaluation.heldout_seed,
            self.pack.task_type,
        )
        self.out.example_ids = [official[i]["id"] for i in chosen]
        self.out.heldout["example_ids"] = {
            "used": bool(official),
            "official_test_rows": len(official),
            "sent": len(self.out.example_ids),
        }
        if official:
            self.out.heldout["selection"] = selection
        else:
            self.out.heldout["example_ids"]["why"] = "no held-out row is an official test row"
            self.warn(
                "no imported held-out row is an official test row (did M2 drop every "
                "test.jsonl row?), so M8 scores the rows M2 reserved from the pool"
            )

    def measure_heldout(self) -> None:
        """Set ``heldout_source`` from the rows M8 scored (its per-example files).

        M8 scores the first ``max_examples`` held-out rows by creation time, so what was
        imported does not say what was scored: the label comes from the scored inputs.
        """
        keys = self.pack.official_test_keys()
        found: dict[str, dict[str, Any]] = {}
        for candidate, row in self.out.evaluation_rows.items():
            source = row.get("per_example_path")
            inputs = scored_inputs(Path(source)) if source and Path(source).is_file() else None
            if inputs is not None:
                found[candidate] = heldout_composition(inputs, keys)
        self.out.heldout["evaluated_by_candidate"] = found
        if len({(c["official_test"], c["m2_reserved"]) for c in found.values()}) != 1:
            why = (
                "M8's candidates scored different held-out rows"
                if found
                else "M8 wrote no readable per-example file"
            )
            self.out.heldout["source"] = "unknown"
            self.warn(f"{why}, so the scores' held-out source cannot be checked")
            return
        evaluated = next(iter(found.values()))
        self.out.heldout["source"] = evaluated["source"]
        self.out.heldout["evaluated"] = {
            k: evaluated[k] for k in ("official_test", "m2_reserved", "total")
        }
        if evaluated["source"] == "none":
            self.warn("M8 scored no held-out rows (heldout_source=none)")
        elif self.out.heldout.get("test_imported") and evaluated["source"] != "official_test":
            self.warn(scored_message(evaluated, self.config.evaluation.max_examples))

    async def configure_settings(self) -> None:
        """Set what M8 reads from the settings store, then record what it will really use.

        The cloud candidate's client and prices (only when ``cloud`` is a candidate) and the
        ``energy`` tariff and wattage (when the config sets them) are PATCHed; the effective
        settings are read back with ``GET /api/v1/settings`` (secrets masked) for
        ``resolved_config.json``, so every cost figure names the tariff and prices behind it.
        """
        with self.step("settings"):
            patch: dict[str, Any] = {}
            if "cloud" in self.config.evaluation.candidates:
                cloud, prices = self.config.cloud, self.config.prices
                patch["cloud_provider"] = self.config.cloud_client
                if cloud and cloud.base_url:
                    patch["cloud_base_url"] = cloud.base_url
                if cloud and cloud.model:
                    patch["cloud_model"] = cloud.model
                if self.config.cloud_client == "openai_compatible" and self.settings.cloud_api_key:
                    patch["cloud_api_key"] = self.settings.cloud_api_key
                if prices:
                    patch["token_prices_usd_per_1k"] = {
                        "input": prices.input_usd_per_1m / 1000,
                        "output": prices.output_usd_per_1m / 1000,
                    }
            energy = self.config.energy
            if energy.electricity_usd_per_kwh is not None:
                patch["electricity_usd_per_kwh"] = energy.electricity_usd_per_kwh
            if energy.local_power_watts is not None:
                patch["local_power_watts"] = energy.local_power_watts
            if patch:
                await self.call("PATCH", "/api/v1/settings", json=patch)
            self.out.settings_patch = {
                k: (MASK if k.endswith("_key") and v else v) for k, v in patch.items()
            }
            store = await self.call("GET", "/api/v1/settings")
            self.out.settings_store = {
                k: (MASK if k.endswith("_key") and v else v) for k, v in store.items()
            }
            if energy.electricity_usd_per_kwh is None and any(
                c != "cloud" for c in self.config.evaluation.candidates
            ):
                self.warn(
                    "local electricity is priced at the settings default of USD "
                    f"{store.get('electricity_usd_per_kwh')}/kWh, not a stated tariff: set "
                    "energy.electricity_usd_per_kwh and energy.tariff_source (research plan 4.8)"
                )

    async def synthesise(self) -> None:
        """M3: expand the train rows into a curated dataset."""
        with self.step("synthesise"):
            synthesis = self.config.synthesis
            body = {
                "task_id": self.out.task["id"],
                "target_size": synthesis.target_size,
                "teacher": synthesis.teacher,
                "valid_fraction": synthesis.valid_fraction,
                "seed": self.config.seed,
                "name": f"bench {self.config.name}",
            }
            self.out.requests["generate"] = body
            job = await self.call("POST", "/api/v1/datasets/generate", json=body, ok=(202,))
            done = await self.wait_job(
                job["id"], self.config.timeouts.synthesis_s, "synthesis", "synthesis_s"
            )
            dataset = await self.call("GET", f"/api/v1/datasets/{done['result']['dataset_id']}")
            self.out.dataset = dataset
            say(f"      {dataset['n_train']} train / {dataset['n_valid']} valid")

    async def train(self) -> None:
        """M4: train an adapter (Sana's headless CLI can replace this step later)."""
        with self.step("train"):
            training = self.config.training
            body: dict[str, Any] = {
                "task_id": self.out.task["id"],
                "dataset_id": self.out.dataset["id"],
                "backend": self.config.backend,
                "preset": training.preset,
                "seed": self.config.seed,
                **training.model_dump(exclude={"preset", "adapter_zip"}, exclude_none=True),
            }
            if self.config.model:
                body["base_model"] = self.config.model
            self.out.requests["training"] = body
            run = await self.call("POST", "/api/v1/training/runs", json=body, ok=(202,))
            await self.wait_job(
                run["job_id"], self.config.timeouts.training_s, "training", "training_s"
            )
            run = await self.call("GET", f"/api/v1/training/runs/{run['id']}")
            if run["status"] != "succeeded" or not run.get("adapter_id"):
                raise BenchError(
                    f"training run {run['id']} ended {run['status']}: {run.get('error')}",
                    EXIT_RUN_FAILED,
                )
            self.out.training = run
            self.out.adapter = await self.call("GET", f"/api/v1/adapters/{run['adapter_id']}")
            say(f"      adapter {self.out.adapter['name']} v{self.out.adapter['version']}")

    async def import_adapter(self) -> None:
        """M5: register ``training.adapter_zip`` on this run's task instead of training one."""
        assert self.adapter_zip is not None
        with self.step("adapter"):
            zipped = self.adapter_zip
            response = await self.client.post(
                "/api/v1/adapters/import",
                files={"file": (zipped.path.name, zipped.data, "application/zip")},
                data={"task_id": self.out.task["id"]},
            )
            if response.status_code != 200:
                raise BenchError(
                    f"POST /api/v1/adapters/import returned {response.status_code}: "
                    f"{_detail(response)}",
                    EXIT_RUN_FAILED,
                )
            adapter = response.json()["adapter"]
            resident = self.out.health.get("model_loaded")
            if resident and adapter["base_model"] != resident:
                raise BenchError(
                    f"the adapter was trained on {adapter['base_model']!r} but this run's base "
                    f"model is {resident!r}; set model: {adapter['base_model']} in the config",
                    EXIT_RUN_FAILED,
                )
            self.out.adapter = adapter
            self.out.training = {
                "id": adapter.get("training_run_id"),
                "backend": adapter["backend"],
                "base_model": adapter["base_model"],
                "precision": None,
                "config": adapter.get("recipe"),
                "metrics": None,
            }
            self.out.requests["adapter_import"] = {"task_id": self.out.task["id"]}
            self.warn(
                "the adapter was trained outside this run (training.adapter_zip), so the "
                "runner cannot check that its training data left out test.jsonl; its recipe is "
                "in metrics.json training.config"
            )
            say(f"      adapter {adapter['name']} v{adapter['version']} ({adapter['base_model']})")

    async def evaluate(self) -> None:
        """M8: every candidate on the held-out rows (only the official test rows when known)."""
        with self.step("evaluate"):
            evaluation = self.config.evaluation
            body: dict[str, Any] = {
                "task_id": self.out.task["id"],
                "adapter_id": self.out.adapter["id"],
                "candidates": evaluation.candidates,
                "max_examples": evaluation.max_examples,
            }
            if self.out.example_ids:
                body["example_ids"] = self.out.example_ids
            # The ids name rows of this run's database only: record how many, not the list.
            self.out.requests["evaluation"] = {
                **body,
                "example_ids": len(self.out.example_ids) if self.out.example_ids else None,
            }
            job = await self.call("POST", "/api/v1/evaluations", json=body, ok=(202,))
            done = await self.wait_job(
                job["id"], self.config.timeouts.evaluation_s, "evaluation", "evaluation_s"
            )
            result = done["result"] or {}
            self.out.evaluation = result
            for candidate, evaluation_id in (result.get("evaluation_ids") or {}).items():
                self.out.evaluation_rows[candidate] = await self.call(
                    "GET", f"/api/v1/evaluations/{evaluation_id}"
                )
            self.measure_heldout()
            metric = result.get("metric")
            scores = {c: (m or {}).get(metric) for c, m in (result.get("summary") or {}).items()}
            say(f"      {metric}: {scores}; delta {result.get('delta')}")
            say(f"      heldout_source {self.out.heldout.get('source')}")

    async def execute(self) -> Outcome:
        """Run every step in order."""
        await self.start()
        await self.create_task()
        await self.import_pool()
        await self.import_heldout()
        await self.configure_settings()
        if self.adapter_zip is not None:
            await self.import_adapter()
        else:
            await self.synthesise()
            await self.train()
        await self.evaluate()
        return self.out


def energy_measured(metrics: Any) -> bool:
    """Whether M8 priced a local candidate from a real meter reading, not the estimate.

    M8's ``cost_basis`` is ``measured_energy_gross:<coverage>`` only when a meter read the
    energy; anything else (the watts x seconds estimate, a missing or unknown basis) counts as
    estimated, so a figure is never called measured by mistake.

    Args:
        metrics: One candidate's entry of M8's evaluation summary.

    Returns:
        True only for a measured cost basis.
    """
    basis = metrics.get("cost_basis") if isinstance(metrics, dict) else None
    return isinstance(basis, str) and basis.startswith("measured_energy")


def tariff_record(config: ExperimentConfig, store: dict[str, Any]) -> dict[str, Any]:
    """The tariff and wattage M8 priced local energy with, and where the tariff comes from.

    Args:
        config: The experiment config (``energy``).
        store: The effective settings (``GET /api/v1/settings``), empty if never read.

    Returns:
        ``electricity_usd_per_kwh``, ``local_power_watts`` (``None`` when unknown) and
        ``tariff_source`` (the config's, or a label saying it is the settings default).
    """
    energy = config.energy
    if energy.electricity_usd_per_kwh is not None:
        source = energy.tariff_source or "set in the config; no tariff_source given"
    else:
        source = DEFAULT_TARIFF
    return {
        "electricity_usd_per_kwh": store.get("electricity_usd_per_kwh"),
        "local_power_watts": store.get("local_power_watts"),
        "tariff_source": source,
    }


def electricity_record(metrics: dict[str, Any], tariff: dict[str, Any]) -> dict[str, Any]:
    """Local electricity for one candidate, labelled from how M8 got the energy figure.

    Args:
        metrics: One local candidate's entry of M8's evaluation summary (has ``n`` and
            ``cost_per_1k_usd``).
        tariff: ``tariff_record`` for this run.

    Returns:
        ``usd`` (``None`` when M8 gave no figure), ``estimated``, M8's ``cost_basis``, a
        plain-words ``basis`` naming the tariff (and wattage) used, and ``tariff_source``.
    """
    per_1k, n = metrics.get("cost_per_1k_usd"), metrics.get("n")
    usd = round(per_1k * n / 1000, 8) if per_1k is not None and n is not None else None
    measured = energy_measured(metrics)
    rate = f"electricity_usd_per_kwh {tariff.get('electricity_usd_per_kwh')}"
    if measured:
        basis = (
            f"M8: gross energy read by {metrics.get('energy_source')} "
            f"(coverage {metrics.get('energy_coverage')}, see energy_scope) x {rate}; parts "
            "of the machine the meter cannot see are not counted"
        )
    else:
        basis = (
            f"M8: settings local_power_watts {tariff.get('local_power_watts')} x the "
            f"candidate's wall time x {rate}"
        )
    return {
        "usd": usd,
        "estimated": not measured,
        "cost_basis": metrics.get("cost_basis"),
        "basis": basis,
        "tariff_source": tariff.get("tariff_source"),
    }


def teacher_tokens(health_report: dict[str, Any] | None) -> tuple[int, int] | None:
    """The endpoint teacher's token counts from M3's health report (``teacher_usage``).

    Args:
        health_report: The dataset's health report (``None`` when there is none).

    Returns:
        ``(tokens_in, tokens_out)``, or ``None`` when M3 reported no usage or no tokens (M3
        writes 0 when the server does not say, which must not be priced as free).
    """
    usage = (health_report or {}).get("teacher_usage")
    if not isinstance(usage, dict):
        return None
    tokens_in, tokens_out = usage.get("tokens_in"), usage.get("tokens_out")
    if not (isinstance(tokens_in, int) and isinstance(tokens_out, int)):
        return None
    if tokens_in + tokens_out <= 0:
        return None
    return tokens_in, tokens_out


def price_tokens(tokens_in: int, tokens_out: int, prices: PricesConfig) -> float:
    """USD for ``tokens_in`` / ``tokens_out`` at the config's per-1M prices."""
    return round(
        tokens_in / 1e6 * prices.input_usd_per_1m + tokens_out / 1e6 * prices.output_usd_per_1m,
        6,
    )


def _synthesis_spend(
    config: ExperimentConfig, out: Outcome
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """The synthesis line of ``spend.items``, and its ``as_if_paid`` entry for a local server.

    The endpoint teacher's tokens come from M3's ``teacher_usage`` (as its server reported
    them) and are priced with the config's prices. Off this machine that is spend; on it, it
    is what the calls would have cost, kept apart (research plan 4.8). Without token counts an
    off-machine teacher's spend is unknown, never a guess.

    Args:
        config: The experiment config (teacher URL and prices).
        out: What the run collected (the dataset's health report).

    Returns:
        ``(item, as_if_paid)``; ``as_if_paid`` is ``None`` unless the teacher is an endpoint
        on this machine.
    """
    synthesis, prices = config.synthesis, config.prices
    report = out.dataset.get("health_report") or {}
    tokens = teacher_tokens(report)
    counted = {"tokens_in": tokens[0], "tokens_out": tokens[1]} if tokens else None
    if synthesis.teacher == "local":
        return {"step": "synthesise", "usd": 0.0, "basis": "local teacher: nothing paid"}, None
    if synthesis.base_url and is_loopback(synthesis.base_url):
        item = {
            "step": "synthesise",
            "usd": 0.0,
            "basis": "teacher on this machine (loopback URL): nothing paid; see spend.as_if_paid",
        }
        if tokens is None:
            usd, basis = None, "unknown: M3 reported no teacher_usage tokens"
        elif prices is None:
            usd, basis = None, "unknown: the config has no prices (add prices with a source)"
        else:
            usd = price_tokens(*tokens, prices)
            basis = (
                "M3 teacher_usage tokens (as the server reported them) x config prices; not spent"
            )
        return item, {
            "usd": usd,
            "basis": basis,
            "tokens": counted,
            "prices": prices.model_dump() if prices else None,
        }
    if tokens is not None and prices is not None:
        return {
            "step": "synthesise",
            "usd": price_tokens(*tokens, prices),
            "basis": "M3 teacher_usage tokens (as the provider reported them) x config prices",
            "tokens": counted,
        }, None
    reported = report.get("teacher_cost_usd", report.get("cost_usd"))
    if reported is not None:
        return {"step": "synthesise", "usd": reported, "basis": "M3 health report cost"}, None
    return {
        "step": "synthesise",
        "usd": None,
        "basis": "unknown: M3 reported no teacher_usage tokens; see cost_estimate.json",
    }, None


def actual_spend(config: ExperimentConfig, out: Outcome) -> dict[str, Any]:
    """Money actually spent, step by step; unknown amounts stay ``None``, never a guess.

    A teacher or cloud stand-in on this machine (loopback URL) spent nothing: its ``usd`` is
    0.0, and what the same calls would cost at the config's prices goes to ``as_if_paid``
    (research plan 4.8), never into ``items`` or ``total_usd``.
    """
    items: list[dict[str, Any]] = []
    as_if_paid: dict[str, Any] = {}
    if config.training.adapter_zip:
        items.append(
            {
                "step": "adapter",
                "usd": 0.0,
                "basis": "imported adapter zip: no synthesis or training ran in this run",
            }
        )
    else:
        item, as_if = _synthesis_spend(config, out)
        items.append(item)
        if as_if is not None:
            as_if_paid["synthesise"] = as_if
    summary = out.evaluation.get("summary") or {}
    if "cloud" in summary:
        cloud = summary["cloud"] or {}
        per_1k, n = cloud.get("cost_per_1k_usd"), cloud.get("n")
        usd = round(per_1k * n / 1000, 6) if per_1k is not None and n is not None else None
        if config.cloud_client == "mock":
            items.append(
                {
                    "step": "evaluate:cloud",
                    "usd": 0.0,
                    "basis": "mock cloud: nothing paid (M8's cost figure for it is simulated)",
                }
            )
        elif config.cloud_on_this_machine:
            items.append(
                {
                    "step": "evaluate:cloud",
                    "usd": 0.0,
                    "basis": "cloud stand-in on this machine (loopback URL): nothing paid; "
                    "see spend.as_if_paid",
                }
            )
            prices = config.prices
            as_if_paid["evaluate:cloud"] = {
                "usd": usd if prices else None,
                "basis": (
                    "M8: tokens reported by the local server x config prices "
                    "(cost_per_1k_usd x n); not spent"
                    if prices
                    else "unknown: the config has no prices (add prices with a source)"
                ),
                "prices": prices.model_dump() if prices else None,
            }
        else:
            items.append(
                {
                    "step": "evaluate:cloud",
                    "usd": usd,
                    "basis": "M8: provider-reported tokens x config prices (cost_per_1k_usd x n)",
                }
            )
    known = [i["usd"] for i in items if i["usd"] is not None]
    tariff = tariff_record(config, out.settings_store)
    electricity = {
        c: electricity_record(m, tariff)
        for c, m in summary.items()
        if c != "cloud" and isinstance(m, dict) and "cost_per_1k_usd" in m and "n" in m
    }
    return {
        "currency": "USD",
        "total_usd": round(sum(known), 6),
        "total_complete": len(known) == len(items),
        "items": items,
        "as_if_paid": as_if_paid,
        "local_electricity": electricity,
        "electricity_tariff": tariff,
    }


def estimated_fields(config: ExperimentConfig, summary: dict[str, Any]) -> list[str]:
    """The ``metrics.json`` fields that hold estimates, worked out from M8's summary.

    Args:
        config: The experiment config (the cloud client decides whether its cost is simulated).
        summary: M8's evaluation summary per candidate.

    Returns:
        One line per estimated field, naming the field and how it was estimated.
    """
    estimated = ["cost_estimate.json (tokens = characters / 4)"]
    for candidate, metrics in summary.items():
        if candidate == "cloud" or energy_measured(metrics):
            continue
        estimated.append(
            f"evaluation.summary.{candidate}.energy_wh and cost_per_1k_usd (watts x seconds)"
        )
        estimated.append(f"spend.local_electricity.{candidate} (watts x seconds)")
    if "cloud" in summary and config.cloud_client == "mock":
        estimated.append("evaluation.summary.cloud.cost_per_1k_usd (mock cloud: simulated)")
    elif "cloud" in summary and config.cloud_on_this_machine:
        estimated.append(
            "evaluation.summary.cloud.cost_per_1k_usd and spend.as_if_paid (cloud stand-in on "
            "this machine: priced as if paid, nothing was spent)"
        )
    synthesis = config.synthesis
    if (
        not config.training.adapter_zip
        and synthesis.teacher == "endpoint"
        and synthesis.base_url
        and is_loopback(synthesis.base_url)
    ):
        estimated.append(
            "spend.as_if_paid.synthesise (teacher on this machine: priced as if paid, nothing "
            "was spent)"
        )
    return estimated


def copy_energy_files(
    results_dir: Path, summary: dict[str, Any], repo_root: Path
) -> tuple[dict[str, str], list[str]]:
    """Copy M8's ``<evaluation_id>.energy.json`` power samples into ``results/energy/``.

    The originals live in the bench data folder, which is deleted after a run, so without a
    copy a committed results folder would point at samples that no longer exist.

    Args:
        results_dir: The results folder being written.
        summary: M8's evaluation summary per candidate (``energy_samples_path`` per row).
        repo_root: Used to scrub absolute paths in the copy.

    Returns:
        ``{candidate: path inside results_dir}`` and a warning per file that could not be read.
    """
    copied: dict[str, str] = {}
    problems: list[str] = []
    for candidate, metrics in summary.items():
        source = metrics.get("energy_samples_path") if isinstance(metrics, dict) else None
        if not source:
            continue  # the cloud candidate has no local energy
        try:
            data = json.loads(Path(source).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append(f"M8's energy samples for {candidate} could not be copied: {exc}")
            continue
        target = results_dir / "energy" / f"{candidate}.json"
        target.parent.mkdir(exist_ok=True)
        write_json(target, data, repo_root)
        copied[candidate] = str(target.relative_to(results_dir))
    return copied, problems


@dataclass(slots=True)
class Prepared:
    """Everything known before the run starts (``config_bytes``: the config file as read)."""

    config: ExperimentConfig
    config_bytes: bytes
    pack: Pack
    settings: Settings
    features: ApiFeatures
    plan: CostPlan
    started_at: datetime
    adapter_zip: AdapterZip | None = None


def write_results(
    results_dir: Path,
    opts: RunOptions,
    prep: Prepared,
    out: Outcome,
    git: dict[str, Any],
) -> None:
    """Write every file of ``results/<date>-<name>/``.

    ``config.yaml`` and the pack hashes come from what was read when the run started, so
    editing the config or the pack during a long run cannot change what the folder records.

    Args:
        results_dir: The folder from ``claim_results_dir`` (it may exist and be empty).
        opts: The command-line options.
        prep: What ``prepare`` worked out.
        out: What the run collected.
        git: The ``git_info`` record taken before the run.
    """
    config, pack = prep.config, prep.pack
    results_dir.mkdir(parents=True, exist_ok=True)
    (results_dir / "config.yaml").write_bytes(prep.config_bytes)

    per_example = results_dir / "per_example"
    per_example.mkdir(exist_ok=True)
    copied: dict[str, str] = {}
    for candidate, row in out.evaluation_rows.items():
        source = row.get("per_example_path")
        if source and Path(source).is_file():
            target = per_example / f"{candidate}.jsonl"
            shutil.copyfile(source, target)
            copied[candidate] = str(target.relative_to(results_dir))
        else:
            out.warnings.append(f"M8 wrote no per-example file for {candidate}")

    def dump(name: str, data: Any) -> None:
        write_json(results_dir / name, data, opts.repo_root)

    dump(
        "resolved_config.json",
        {
            "config": config.model_dump(mode="json"),
            "config_path": show(opts.config_path, opts.repo_root),
            "pack": {
                "path": show(pack.path, opts.repo_root),
                "provenance": pack.provenance,
                "pool_rows": len(pack.pool),
                "pool_rows_in_file": pack.pool_rows_in_file,
                "pool_dropped_test_overlap": pack.pool_dropped_test_overlap,
                "test_rows": len(pack.test),
                "blueprint_examples": len(pack.blueprint_index),
                "sha256": pack.sha256,
                "warnings": list(pack.warnings),
                "notes": list(pack.notes),
            },
            "data_dir": show(prep.settings.data_dir, opts.repo_root),
            "results_dir": show(results_dir, opts.repo_root),
            "features": prep.features.to_dict(),
            "settings": settings_record(prep.settings),
            "settings_patch": out.settings_patch,
            # What M8 really read (GET /api/v1/settings after the PATCH; secrets masked):
            # the tariff, the estimate's wattage and the token prices behind every cost.
            "settings_store": out.settings_store,
            "adapter_zip": prep.adapter_zip.record(opts.repo_root) if prep.adapter_zip else None,
            "requests": out.requests,
            "cli": {"dry_run": opts.dry_run, "yes": opts.yes},
        },
    )
    summary = out.evaluation.get("summary") or {}
    energy_files, energy_problems = copy_energy_files(results_dir, summary, opts.repo_root)
    out.warnings.extend(energy_problems)
    estimated = estimated_fields(config, summary)
    dump(
        "metrics.json",
        {
            "schema_version": SCHEMA_VERSION,
            "experiment": config.name,
            "started_at": prep.started_at.isoformat(),
            "finished_at": datetime.now(UTC).isoformat(),
            "backend": out.health.get("backend"),
            "model": out.health.get("model_loaded"),
            "task": {
                "id": out.task.get("id"),
                "slug": out.task.get("slug"),
                "task_type": out.task.get("task_type"),
                "counts_before_synthesis": out.task_counts,
            },
            "imports": out.imports,
            "heldout_source": out.heldout.get("source"),
            "heldout": {
                **out.heldout,
                "n_by_candidate": {c: (m or {}).get("n") for c, m in summary.items()},
            },
            "dataset": {
                k: out.dataset.get(k)
                for k in ("id", "name", "teacher", "n_train", "n_valid", "n_held_out")
            }
            | {"health_report": out.dataset.get("health_report")},
            "training": {
                k: out.training.get(k)
                for k in ("id", "backend", "base_model", "precision", "config", "metrics")
            }
            | {
                "adapter_id": out.adapter.get("id"),
                "adapter_size_bytes": out.adapter.get("size_bytes"),
            },
            "evaluation": {
                "metric": out.evaluation.get("metric"),
                "summary": summary,
                "delta": out.evaluation.get("delta"),
                "evaluation_ids": out.evaluation.get("evaluation_ids"),
                "per_example_files": copied,
                "energy_files": energy_files,
            },
            "timings_s": out.timings_s,
            "spend": actual_spend(config, out),
            "estimated": estimated,
            "warnings": out.warnings,
        },
    )
    dump(
        "environment.json",
        {
            "backend": out.health.get("backend"),
            "model": out.health.get("model_loaded"),
            "health": out.health,
            "hardware_profile": out.profile,
            **environment_info(),
        },
    )
    dump("git.json", git)
    dump("cost_estimate.json", prep.plan.to_dict())


def prepare(opts: RunOptions) -> tuple[Prepared, FastAPI]:
    """Load, validate, detect features and plan; nothing is created on disk.

    Args:
        opts: The command-line options (config path, data folder, repo root).

    Returns:
        ``(prepared, app)``: the app is built but its lifespan has not started.

    Raises:
        BenchError: The config or the pack is invalid or missing.
    """
    started_at = datetime.now(UTC)
    config, config_bytes = read_config(opts.config_path)
    pack = load_pack(config.pack, opts.repo_root)
    if config.pool.max_rows is not None:
        pack = subsample_pool(pack, config.pool.max_rows, config.seed)
    elif config.pool.per_label is not None:
        pack = subsample_pool_per_label(pack, config.pool.per_label, config.seed)
    adapter_zip = read_adapter_zip(config, opts.repo_root)
    data_dir = opts.data_dir or (
        opts.repo_root / "data" / f"bench-{config.name}-{started_at:%Y%m%dT%H%M%SZ}"
    )
    settings = build_settings(config, data_dir.resolve())
    app = create_app(settings)
    features = detect(app.openapi())
    plan = build_plan(config, pack, features)
    prep = Prepared(config, config_bytes, pack, settings, features, plan, started_at, adapter_zip)
    return prep, app


async def run_pipeline(app: FastAPI, prep: Prepared, poll_seconds: float) -> Outcome:
    """Start the app's lifespan, run every step over its ASGI transport, then shut it down.

    Args:
        app: The app from ``prepare`` (lifespan not started yet).
        prep: What ``prepare`` worked out.
        poll_seconds: How often to poll a job.

    Returns:
        What the run collected.
    """
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url="http://testserver", timeout=600) as client,
    ):
        bench = BenchRun(
            client,
            prep.config,
            prep.pack,
            prep.features,
            prep.settings,
            poll_seconds,
            adapter_zip=prep.adapter_zip,
        )
        return await bench.execute()


def print_header(opts: RunOptions, prep: Prepared) -> None:
    """Print what will run, where, and on which held-out rows.

    Args:
        opts: The command-line options.
        prep: What ``prepare`` worked out.
    """
    config, pack, root = prep.config, prep.pack, opts.repo_root
    preview = preview_m2_import(pack, explicit_split=prep.features.explicit_split)
    max_examples = config.evaluation.max_examples
    heldout_seed = config.evaluation.heldout_seed
    official_only = prep.features.scores_official_only
    rows = expected_scored(
        pack,
        preview,
        official_only=official_only,
        max_examples=max_examples,
        heldout_seed=heldout_seed,
    )
    expected = heldout_composition([ex.input for ex in rows], pack.official_test_keys())
    labels = f", {len(pack.labels())} labels" if pack.task_type == "classify" else ""
    target = opts.out or next_results_dir(root / "results", config.name, prep.started_at)
    say(f"NEXUS bench: {config.name}" + (f" ({config.description})" if config.description else ""))
    say(f"  config:   {show(opts.config_path, root)}")
    sizes = f"{len(pack.pool)} pool rows, {len(pack.test)} test rows{labels}"
    say(f"  pack:     {show(pack.path, root)} ({sizes})")
    if pack.provenance:
        shown = ("source", "revision", "license")
        data = "; ".join(f"{k}: {pack.provenance[k]}" for k in shown if k in pack.provenance)
        say(f"  data:     {data or 'see resolved_config.json pack.provenance'}")
    say(f"  backend:  {config.backend}, model {config.model or 'chosen by M1'}, seed {config.seed}")
    if prep.features.explicit_split:
        say(
            f"  held-out: {preview.official_test} test.jsonl rows imported as held_out; the "
            f"other pool rows train (split: train), except {preview.reserved_from_pool} of the "
            "Blueprint's worked examples that M2 reserves"
        )
    else:
        say(
            f"  held-out: test.jsonl not imported; {preview.reserved_from_pool} rows M2 "
            "reserves from pool.jsonl"
        )
    if official_only and preview.official_test:
        official = [
            ex for ex in preview.held_out if normalise(ex.input) in pack.official_test_keys()
        ]
        _, selection = select_scored(official, max_examples, heldout_seed, pack.task_type)
        which = (
            f"all {expected['total']} official test rows (example_ids)"
            if selection["method"] == "all"
            else f"{expected['total']} official test rows (example_ids), a "
            f"{selection['method']} sample of {selection['from_rows']} with held-out seed "
            f"{heldout_seed}"
        )
    else:
        which = f"the first {expected['total']} held_out rows by creation time"
    say(
        f"  scored:   {which}: "
        f"{expected['official_test']} official test + {expected['m2_reserved']} M2-reserved "
        f"(expected heldout_source={expected['source']}; measured after the run)"
    )
    if not prep.features.explicit_split:
        say(f"  WARNING: {heldout_warning(pack, preview.reserved_from_pool)}")
    elif expected["source"] != "official_test":
        say(f"  WARNING: {scored_message(expected, max_examples)}")
    if prep.adapter_zip is not None:
        meta = prep.adapter_zip.meta
        say(
            f"  adapter:  {show(prep.adapter_zip.path, root)} ({meta.get('name')} "
            f"v{meta.get('version')}, {meta.get('base_model')}); synthesis and training skipped"
        )
    say(f"  data dir: {show(prep.settings.data_dir, root)} (fresh)")
    say(f"  results:  {show(target, root)}")
    for note in pack.notes:
        say(f"  note: {note}")
    for warning in pack.warnings:
        say(f"  WARNING: {warning}")
    say()
    say(prep.plan.render())
    say()


def run_experiment(opts: RunOptions) -> Path | None:
    """Quote and (unless it is a dry-run) run one experiment.

    Args:
        opts: The command-line options.

    Returns:
        The results folder, or ``None`` after a dry-run.

    Raises:
        BenchError: Anything that stops the run, with the exit code to end on.
    """
    opts.config_path = opts.config_path.resolve()
    prep, app = prepare(opts)
    print_header(opts, prep)
    refuse_without_prices(prep.plan)
    if opts.dry_run:
        say("dry run: nothing was started and no folder was created.")
        return None
    if prep.plan.is_paid and not opts.yes:
        commands = "\n".join(f"  {c}" for c in rerun_commands(opts))
        raise BenchError(
            "this run has paid steps (quote above). Nothing was started. To run it anyway, "
            f"re-run with YES=1:\n{commands}",
            EXIT_NEEDS_YES,
        )
    preflight(prep.config, prep.settings, prep.features, opts)

    git = git_info(opts.repo_root)  # before the results folder exists, so it is not counted
    claim = claim_results_dir(opts, prep)  # a clash fails here, before any job starts
    say(f"running {prep.config.name} on {prep.config.backend} ...")
    try:
        out = asyncio.run(run_pipeline(app, prep, opts.poll_seconds))
    except BenchError as exc:
        claim.release()
        raise BenchError(
            f"{exc}\nthe bench data folder is kept for inspection: {prep.settings.data_dir}",
            exc.exit_code,
        ) from exc
    except BaseException:
        claim.release()
        raise

    results_dir = claim.path
    write_results(results_dir, opts, prep, out, git)
    say()
    say(f"results written to {show(results_dir, opts.repo_root)}")
    say(f"bench data folder (safe to delete): {show(prep.settings.data_dir, opts.repo_root)}")
    return results_dir
