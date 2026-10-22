"""M5 registry: register, activate, list, export and import adapters; benchmark swaps.

What this file does: the registry is the catalogue of trained specialists. ``register`` moves
a training output into ``data/adapters/<task-slug>/v<n>/`` and records a row with the recipe;
``activate`` makes an adapter the one M6 routes to for its task and warms it in the runtime;
``export_zip`` / ``import_zip`` carry an adapter plus its recipe between machines (the
proposal's portability promise); ``benchmark_swap`` measures cold and warm swap latency.
Proposal: M5 Adapter Registry and Multi-Adapter Runtime.
Connects: ``m4_training.worker`` calls ``register`` when a run finishes; ``m6_dispatcher``
reads ``active_for_task``; ``router.py`` exposes everything; ``runtime.py`` does the swapping.
"""

from __future__ import annotations

import io
import json
import shutil
import statistics
import zipfile
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.core.errors import ConflictError, InvalidInputError, NotFoundError
from nexus.db.models.tasks import Task
from nexus.db.models.training import Adapter
from nexus.modules.m5_registry.runtime import Runtime

META_FILE = "nexus_adapter.json"  # written into every export so imports know what they hold
EXCLUDED_FROM_EXPORT = {"__pycache__"}


def dir_size(path: Path) -> int:
    """Total bytes of all files under ``path``."""
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


class RegistryService:
    """Adapter CRUD plus the runtime-facing operations."""

    def __init__(self, session: Session, adapters_dir: Path, runtime: Runtime | None) -> None:
        """Bind to a session (the caller commits), the adapters directory and the runtime.

        Args:
            session: Open SQLAlchemy session.
            adapters_dir: ``data/adapters``.
            runtime: The M5 runtime, or ``None`` inside the training worker (no swapping).
        """
        self._session = session
        self._dir = adapters_dir
        self._runtime = runtime

    # --- queries -------------------------------------------------------------------------

    def list(self, task_id: str | None = None) -> list[Adapter]:
        """All adapters, newest first, optionally for one task."""
        stmt = select(Adapter).order_by(Adapter.created_at.desc())
        if task_id:
            stmt = stmt.where(Adapter.task_id == task_id)
        return list(self._session.scalars(stmt))

    def get(self, adapter_id: str) -> Adapter:
        """One adapter or ``NotFoundError``."""
        adapter = self._session.get(Adapter, adapter_id)
        if adapter is None:
            raise NotFoundError(
                f"adapter {adapter_id} not found", detail={"adapter_id": adapter_id}
            )
        return adapter

    def get_by_name(self, name: str) -> Adapter | None:
        """The active adapter with this name (what ``model: <name>`` in chat means)."""
        return self._session.scalar(
            select(Adapter)
            .where(Adapter.name == name)
            .order_by(Adapter.is_active.desc(), Adapter.version.desc())
            .limit(1)
        )

    def active_for_task(self, task_id: str) -> Adapter | None:
        """The adapter M6 should use for ``task_id`` (``None`` = no specialist yet)."""
        return self._session.scalar(
            select(Adapter).where(Adapter.task_id == task_id, Adapter.is_active.is_(True))
        )

    def active(self) -> list[Adapter]:
        """Every active adapter (one per task)."""
        return list(self._session.scalars(select(Adapter).where(Adapter.is_active.is_(True))))

    # --- registration --------------------------------------------------------------------

    def register(
        self,
        *,
        task: Task,
        source_dir: Path,
        base_model: str,
        backend: str,
        recipe: dict[str, Any],
        training_run_id: str | None = None,
        activate: bool = True,
        move: bool = True,
    ) -> Adapter:
        """Store a trained adapter under the task's directory as the next version.

        Args:
            task: The task it specialises.
            source_dir: Where the backend wrote the adapter.
            base_model: Catalogue id it was trained on.
            backend: Backend it was trained with (adapters are not portable across backends).
            recipe: The reproducible recipe (also written to ``recipe.json`` in the directory).
            training_run_id: Provenance.
            activate: Make it the active adapter for the task.
            move: Move the directory (default) instead of copying it.

        Returns:
            The new ``Adapter`` row (flushed, not committed).
        """
        source_dir = Path(source_dir)
        if not source_dir.is_dir():
            raise InvalidInputError(f"adapter directory {source_dir} does not exist")
        latest = self._session.scalar(
            select(Adapter)
            .where(Adapter.task_id == task.id)
            .order_by(Adapter.version.desc())
            .limit(1)
        )
        version = (latest.version + 1) if latest else 1
        target = self._dir / task.slug / f"v{version}"
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            shutil.rmtree(target)
        if move:
            shutil.move(str(source_dir), str(target))
        else:
            shutil.copytree(source_dir, target)
        (target / "recipe.json").write_text(json.dumps(recipe, indent=2), encoding="utf-8")
        adapter = Adapter(
            task_id=task.id,
            name=task.slug,
            version=version,
            base_model=base_model,
            backend=backend,
            path=str(target),
            size_bytes=dir_size(target),
            recipe=recipe,
            eval_summary={},
            is_active=False,
            training_run_id=training_run_id,
        )
        self._session.add(adapter)
        self._session.flush()
        if activate:
            self.activate(adapter.id)
        return adapter

    def activate(self, adapter_id: str) -> Adapter:
        """Make ``adapter_id`` the active specialist for its task and warm it in the runtime.

        Returns:
            The adapter row, now active.
        """
        adapter = self.get(adapter_id)
        for other in self.list(adapter.task_id):
            other.is_active = other.id == adapter.id
        self._session.flush()
        if self._runtime is not None and adapter.backend == self._runtime.backend_name:
            self._runtime.ensure_loaded()
            self._runtime.use_adapter(adapter.id, Path(adapter.path))
        return adapter

    def delete(self, adapter_id: str) -> None:
        """Remove an adapter row and its files."""
        adapter = self.get(adapter_id)
        if self._runtime is not None:
            self._runtime.forget_adapter(adapter.id)
        path = Path(adapter.path)
        if path.exists():
            shutil.rmtree(path)
        self._session.delete(adapter)
        self._session.flush()

    # --- portability ---------------------------------------------------------------------

    def export_zip(self, adapter_id: str) -> tuple[str, bytes]:
        """Zip the adapter directory plus a metadata file.

        Returns:
            ``(filename, bytes)``.
        """
        adapter = self.get(adapter_id)
        task = self._session.get(Task, adapter.task_id)
        root = Path(adapter.path)
        meta = {
            "format": "nexus-adapter/1",
            "name": adapter.name,
            "version": adapter.version,
            "base_model": adapter.base_model,
            "backend": adapter.backend,
            "recipe": adapter.recipe,
            "eval_summary": adapter.eval_summary,
            "task": {
                "slug": task.slug if task else adapter.name,
                "name": task.name if task else adapter.name,
                "task_type": task.task_type if task else "generate",
                "description": task.description if task else "",
                "output_schema": task.output_schema if task else {},
            },
        }
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(META_FILE, json.dumps(meta, indent=2))
            for file in root.rglob("*"):
                if file.is_file() and not EXCLUDED_FROM_EXPORT & set(file.parts):
                    zf.write(file, arcname=str(file.relative_to(root)))
        return f"{adapter.name}-v{adapter.version}.zip", buffer.getvalue()

    def import_zip(self, data: bytes, task_id: str | None = None) -> tuple[Adapter, bool]:
        """Register an adapter from a zip produced by ``export_zip``.

        Args:
            data: The zip bytes.
            task_id: Attach to this task; otherwise match the exported slug or create a draft.

        Returns:
            ``(adapter, created_task)``.
        """
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise InvalidInputError("not a zip file") from exc
        with zf:
            if META_FILE not in zf.namelist():
                raise InvalidInputError(f"zip has no {META_FILE}; not a NEXUS adapter export")
            meta = json.loads(zf.read(META_FILE))
            if meta.get("format") != "nexus-adapter/1":
                raise InvalidInputError(f"unknown export format {meta.get('format')!r}")
            staging = self._dir / "_import" / meta["name"]
            if staging.exists():
                shutil.rmtree(staging)
            staging.mkdir(parents=True)
            for member in zf.namelist():
                if member == META_FILE:
                    continue
                dest = (staging / member).resolve()
                if not str(dest).startswith(str(staging.resolve())):
                    raise InvalidInputError("zip contains an unsafe path")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member) as src, dest.open("wb") as dst:
                    shutil.copyfileobj(src, dst)

        created = False
        task: Task | None
        if task_id:
            task = self._session.get(Task, task_id)
            if task is None:
                raise NotFoundError(f"task {task_id} not found")
        else:
            slug = meta["task"]["slug"]
            task = self._session.scalar(select(Task).where(Task.slug == slug))
            if task is None:
                task = Task(
                    name=meta["task"]["name"],
                    slug=slug,
                    description=meta["task"].get("description", ""),
                    task_type=meta["task"].get("task_type", "generate"),
                    output_schema=meta["task"].get("output_schema", {}),
                    intake_mode="blueprint",
                    spec={"imported": True},
                    status="ready",
                )
                self._session.add(task)
                self._session.flush()
                created = True
        recipe = dict(meta.get("recipe", {}))
        recipe["imported_from"] = {"name": meta["name"], "version": meta["version"]}
        adapter = self.register(
            task=task,
            source_dir=staging,
            base_model=meta["base_model"],
            backend=meta["backend"],
            recipe=recipe,
            activate=False,
        )
        adapter.eval_summary = dict(meta.get("eval_summary", {}))
        self._session.flush()
        return adapter, created

    # --- measurement ---------------------------------------------------------------------

    def benchmark_swap(self, adapter_id: str, rounds: int = 5) -> dict[str, Any]:
        """Measure cold and warm swap latency for an adapter (the proposal's headline number).

        Args:
            adapter_id: Which adapter.
            rounds: Warm re-swaps to time.

        Returns:
            ``{"adapter_id", "rounds", "cold_ms", "warm_ms_p50", "warm_ms_max", "unload_ms_p50"}``.
        """
        if self._runtime is None:
            raise ConflictError("no runtime available for benchmarking")
        adapter = self.get(adapter_id)
        if adapter.backend != self._runtime.backend_name:
            raise ConflictError(
                f"adapter was trained for {adapter.backend}; "
                f"runtime is {self._runtime.backend_name}"
            )
        runtime = self._runtime
        path = Path(adapter.path)
        runtime.ensure_loaded()
        runtime.forget_adapter(adapter.id)
        runtime.use_adapter(None, None)
        cold = runtime.use_adapter(adapter.id, path)
        warm: list[float] = []
        unload: list[float] = []
        for _ in range(max(1, rounds)):
            unload.append(runtime.use_adapter(None, None))
            warm.append(runtime.use_adapter(adapter.id, path))
        return {
            "adapter_id": adapter.id,
            "rounds": rounds,
            "cold_ms": round(cold, 3),
            "warm_ms_p50": round(statistics.median(warm), 3),
            "warm_ms_max": round(max(warm), 3),
            "unload_ms_p50": round(statistics.median(unload), 3),
        }
