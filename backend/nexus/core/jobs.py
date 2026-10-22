"""The job runner: creates job rows, runs work in a thread or a subprocess, reports progress.

What this file does: a ``JobRunner`` owns the ``jobs`` table. Short jobs (synthesis,
evaluation) run as a function in a worker thread with a ``JobContext`` for progress. Training
runs as a **subprocess** whose stdout carries ``@@nexus {...}`` progress lines; the runner
parses them, updates the row and publishes events. Cancel sets a flag (threads) or sends
SIGTERM then SIGKILL (subprocesses).
Proposal: M3, M4, M8 long jobs; ADR 0004 (no Redis, no Celery).
Connects: services call ``create`` + ``start_thread`` / ``start_subprocess``; ``api.events``
exposes list / get / cancel / SSE; ``core.events.EventBus`` carries the progress.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from nexus.core.errors import ConflictError, NotFoundError
from nexus.core.events import EventBus
from nexus.db.base import new_id
from nexus.db.engine import SessionFactory
from nexus.db.models.jobs import Job

log = logging.getLogger(__name__)

PROGRESS_PREFIX = "@@nexus "  # a stdout line starting with this is a JSON progress message
TERMINAL_STATUSES: frozenset[str] = frozenset({"succeeded", "failed", "cancelled"})
CANCEL_GRACE_SECONDS = 2.0  # SIGTERM, then SIGKILL after this (plan: "within two seconds")


class JobCancelled(Exception):  # noqa: N818 (the name reads better as a signal than an error)
    """Raised inside a thread job when the user asked for cancellation."""


class JobContext:
    """What an in-thread job function receives: progress reporting and the cancel flag."""

    def __init__(self, runner: JobRunner, job_id: str) -> None:
        """Bind the context to a runner and a job id."""
        self._runner = runner
        self.job_id = job_id

    def progress(self, fraction: float, message: str = "") -> None:
        """Report progress (0..1) and an optional one-line message.

        Args:
            fraction: How far along the job is, clamped to 0..1.
            message: Short human-readable status ("step 30/100, loss 1.21").
        """
        fraction = max(0.0, min(1.0, fraction))
        self._runner._update(self.job_id, progress=fraction, message=message[:500])
        self._runner.bus.publish(
            self.job_id, "progress", {"progress": fraction, "message": message}
        )
        self.check_cancelled()

    def log(self, line: str) -> None:
        """Emit a log line to subscribers (and to the job's log file when it has one)."""
        self._runner.bus.publish(self.job_id, "log", {"line": line})
        self._runner._append_log(self.job_id, line)

    @property
    def cancelled(self) -> bool:
        """True once ``JobRunner.cancel`` was called for this job."""
        return self._runner._cancel_flag(self.job_id).is_set()

    def check_cancelled(self) -> None:
        """Raise ``JobCancelled`` if cancellation was requested."""
        if self.cancelled:
            raise JobCancelled(self.job_id)


class JobRunner:
    """Creates, runs, tracks and cancels jobs. One instance per API process."""

    def __init__(self, session_factory: SessionFactory, bus: EventBus, logs_dir: Path) -> None:
        """Wire the runner to the database, the event bus and a directory for log files.

        Args:
            session_factory: Opens sessions for job-row updates (one per update, any thread).
            bus: Where progress events go.
            logs_dir: Directory for per-job log files (``<logs_dir>/<job_id>.log``).
        """
        self._sessions = session_factory
        self.bus = bus
        self.logs_dir = logs_dir
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._procs: dict[str, asyncio.subprocess.Process] = {}
        self._flags: dict[str, threading.Event] = {}
        self._log_lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: int | None = None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """Remember the event loop jobs run on (sync endpoints call us from other threads).

        Args:
            loop: The running loop (called from the FastAPI lifespan).
        """
        self._loop = loop
        self._loop_thread = threading.get_ident()

    def _schedule(self, job_id: str, coro: Coroutine[Any, Any, None]) -> None:
        """Run ``coro`` as a task on the bound loop, from the loop thread or any other."""
        if self._loop is None:
            raise RuntimeError("JobRunner.bind(loop) must be called before starting jobs")

        async def _tracked() -> None:
            task = asyncio.current_task()
            if task is not None:
                self._tasks[job_id] = task
            try:
                await coro
            finally:
                self._tasks.pop(job_id, None)

        if threading.get_ident() == self._loop_thread:
            self._loop.create_task(_tracked())
        else:
            asyncio.run_coroutine_threadsafe(_tracked(), self._loop)

    # --- rows ----------------------------------------------------------------------------

    def create(self, kind: str, payload: dict[str, Any] | None = None) -> Job:
        """Insert a queued job row.

        Args:
            kind: synthesize / train / evaluate / mock.
            payload: What the job was asked to do (stored for the UI and for reruns).

        Returns:
            The new ``Job`` (detached from the session; safe to read).
        """
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        with self._sessions() as session:
            # Assign the id now: the column default only fires at flush, and the log path
            # below needs it.
            job = Job(id=new_id(), kind=kind, payload=payload or {}, status="queued")
            job.log_path = str(self.logs_dir / f"{job.id}.log")
            session.add(job)
            session.commit()
            session.refresh(job)
            return job

    def get(self, job_id: str) -> Job:
        """Fetch one job or raise ``NotFoundError``."""
        with self._sessions() as session:
            job = session.get(Job, job_id)
            if job is None:
                raise NotFoundError(f"job {job_id} not found", detail={"job_id": job_id})
            return job

    def list(self, kind: str | None = None, limit: int = 50) -> list[Job]:
        """Return the most recent jobs, optionally filtered by kind."""
        with self._sessions() as session:
            stmt = select(Job).order_by(Job.created_at.desc()).limit(limit)
            if kind:
                stmt = stmt.where(Job.kind == kind)
            return list(session.scalars(stmt))

    def _update(self, job_id: str, **fields: Any) -> None:
        """Write fields to a job row from any thread (fresh session per call)."""
        with self._sessions() as session:
            job = session.get(Job, job_id)
            if job is None:
                return
            for key, value in fields.items():
                setattr(job, key, value)
            session.commit()

    def _append_log(self, job_id: str, line: str) -> None:
        """Append one line to the job's log file."""
        path = self.logs_dir / f"{job_id}.log"
        with self._log_lock, path.open("a", encoding="utf-8") as fh:
            fh.write(line.rstrip("\n") + "\n")

    def _cancel_flag(self, job_id: str) -> threading.Event:
        return self._flags.setdefault(job_id, threading.Event())

    def mark_stale_jobs_failed(self) -> int:
        """On startup, fail every job the previous process left running or queued.

        Returns:
            How many rows were changed.
        """
        with self._sessions() as session:
            stale = list(session.scalars(select(Job).where(Job.status.in_(("queued", "running")))))
            for job in stale:
                job.status = "failed"
                job.error = "API restarted while the job was running"
                job.finished_at = datetime.now(UTC)
            session.commit()
            return len(stale)

    # --- thread jobs ---------------------------------------------------------------------

    def start_thread(self, job_id: str, fn: Callable[[JobContext], dict[str, Any]]) -> None:
        """Run ``fn(ctx)`` in a worker thread and track it as ``job_id``.

        ``fn`` returns the job result (a JSON-serialisable dict). It may raise ``JobCancelled``
        (via ``ctx.check_cancelled``) or any exception, which marks the job failed.

        Args:
            job_id: A queued job created with ``create``.
            fn: The work to do.
        """
        self._schedule(job_id, self._run_thread(job_id, fn))

    async def _run_thread(self, job_id: str, fn: Callable[[JobContext], dict[str, Any]]) -> None:
        self._update(job_id, status="running", started_at=datetime.now(UTC))
        self.bus.publish(job_id, "progress", {"progress": 0.0, "message": "started"})
        ctx = JobContext(self, job_id)
        try:
            result = await asyncio.to_thread(fn, ctx)
        except JobCancelled:
            self._finish(job_id, "cancelled")
        except Exception as exc:
            log.exception("job %s failed", job_id)
            self._finish(job_id, "failed", error=f"{type(exc).__name__}: {exc}")
        else:
            self._finish(job_id, "succeeded", result=result)
        finally:
            self._flags.pop(job_id, None)

    # --- subprocess jobs -----------------------------------------------------------------

    def start_subprocess(
        self,
        job_id: str,
        argv: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        """Spawn ``argv`` as the worker for ``job_id`` and follow its stdout.

        Lines starting with ``@@nexus `` are JSON progress messages
        (``{"progress": 0.3, "message": "...", "result": {...}}``); everything else is log.

        Args:
            job_id: A queued job created with ``create``.
            argv: The command, e.g. ``[sys.executable, "-m", "<worker module>", ...]``.
            cwd: Working directory for the worker.
            env: Environment for the worker (defaults to the API's).
        """
        self._schedule(job_id, self._run_subprocess(job_id, argv, cwd, env))

    async def _run_subprocess(
        self, job_id: str, argv: list[str], cwd: Path | None, env: dict[str, str] | None
    ) -> None:
        self._update(job_id, status="running", started_at=datetime.now(UTC))
        self.bus.publish(job_id, "progress", {"progress": 0.0, "message": "worker starting"})
        result: dict[str, Any] | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(cwd) if cwd else None,
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            self._procs[job_id] = proc
            self._update(job_id, pid=proc.pid)
            assert proc.stdout is not None
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").rstrip("\n")
                if line.startswith(PROGRESS_PREFIX):
                    message = self._parse_progress(line)
                    if message is None:
                        continue
                    if "result" in message:
                        result = message["result"]
                    if "progress" in message:
                        self._update(
                            job_id,
                            progress=float(message["progress"]),
                            message=str(message.get("message", ""))[:500],
                        )
                        self.bus.publish(
                            job_id,
                            "progress",
                            {k: v for k, v in message.items() if k != "result"},
                        )
                else:
                    self._append_log(job_id, line)
                    self.bus.publish(job_id, "log", {"line": line})
            code = await proc.wait()
        except Exception as exc:
            log.exception("job %s worker crashed", job_id)
            self._finish(job_id, "failed", error=f"{type(exc).__name__}: {exc}")
            return
        finally:
            self._procs.pop(job_id, None)

        if self._cancel_flag(job_id).is_set():
            self._finish(job_id, "cancelled")
        elif code == 0:
            self._finish(job_id, "succeeded", result=result or {})
        else:
            tail = self._log_tail(job_id)
            self._finish(job_id, "failed", error=f"worker exited with code {code}\n{tail}")
        self._flags.pop(job_id, None)

    @staticmethod
    def _parse_progress(line: str) -> dict[str, Any] | None:
        try:
            parsed = json.loads(line[len(PROGRESS_PREFIX) :])
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None

    def _log_tail(self, job_id: str, lines: int = 20) -> str:
        path = self.logs_dir / f"{job_id}.log"
        if not path.exists():
            return ""
        return "\n".join(path.read_text(encoding="utf-8").splitlines()[-lines:])

    # --- finishing and cancelling --------------------------------------------------------

    def _finish(
        self,
        job_id: str,
        status: str,
        *,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        """Mark a job terminal exactly once and publish the matching event."""
        with self._sessions() as session:
            job = session.get(Job, job_id)
            if job is None or job.status in TERMINAL_STATUSES:
                return
            job.status = status
            job.finished_at = datetime.now(UTC)
            if status == "succeeded":
                job.progress = 1.0
                job.result = result
            if error:
                job.error = error
            session.commit()
        event_type = {"succeeded": "done", "failed": "error", "cancelled": "cancelled"}[status]
        payload: dict[str, Any] = {"status": status}
        if result is not None:
            payload["result"] = result
        if error:
            payload["error"] = error
        self.bus.publish(job_id, event_type, payload)  # type: ignore[arg-type]

    def finish_inline(self, job_id: str, result: dict[str, Any] | None = None) -> None:
        """Mark a job that was executed synchronously by the caller (the seed) as succeeded."""
        self._update(job_id, status="running", started_at=datetime.now(UTC))
        self._finish(job_id, "succeeded", result=result)

    async def cancel(self, job_id: str) -> Job:
        """Ask a running job to stop; kill a subprocess worker if it ignores SIGTERM.

        Args:
            job_id: The job to cancel.

        Returns:
            The job row after cancellation was requested.

        Raises:
            NotFoundError: Unknown job.
            ConflictError: The job already finished.
        """
        job = self.get(job_id)
        if job.status in TERMINAL_STATUSES:
            raise ConflictError(f"job {job_id} is already {job.status}")
        self._cancel_flag(job_id).set()
        self._update(job_id, cancel_requested=True)
        proc = self._procs.get(job_id)
        if proc is not None and proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), CANCEL_GRACE_SECONDS)
            except TimeoutError:
                proc.kill()
                await proc.wait()
        elif job.status == "queued":
            self._finish(job_id, "cancelled")
        return self.get(job_id)

    async def wait(self, job_id: str, max_wait: float = 60.0) -> Job:
        """Block until the job is terminal (tests and the golden-path script use this).

        Args:
            job_id: The job to wait for.
            max_wait: Seconds before giving up with ``TimeoutError``.

        Returns:
            The finished job row.
        """
        deadline = asyncio.get_running_loop().time() + max_wait
        while True:
            task = self._tasks.get(job_id)
            if task is not None:
                remaining = max(0.0, deadline - asyncio.get_running_loop().time())
                await asyncio.wait_for(asyncio.shield(task), remaining)
            job = self.get(job_id)
            if job.status in TERMINAL_STATUSES:
                return job
            if asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError(f"job {job_id} still {job.status} after {max_wait}s")
            await asyncio.sleep(0.05)

    async def shutdown(self) -> None:
        """Cancel every running job on API shutdown so no worker outlives the process."""
        for job_id in list(self._tasks):
            try:
                await self.cancel(job_id)
            except (NotFoundError, ConflictError):
                continue
