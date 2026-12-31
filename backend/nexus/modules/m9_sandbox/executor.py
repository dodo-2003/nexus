"""The M9 code executors: a host subprocess (weak isolation) and a locked-down Docker container.

What this file does: ``execute`` runs Python in a child interpreter started with ``-I -S``
after a bootstrap that disables ``socket.*``, strips the environment and caps CPU time and (on
Linux) memory. It stops accidents and casual misuse, not a determined adversary: importing
``_socket`` or spawning another program gets past it. ``execute_in_container`` runs the same
code with ``docker run``: no network, a read-only root with a small ``/tmp``, a memory cap with no
swap, a process cap, no Linux capabilities, user ``nobody``, a pinned image that is never pulled
at run time, and a time limit enforced inside the container. A start marker on the container's
stderr tells Docker's own failures (``SandboxUnavailableError``: the code never ran) apart from
the code's result, so code cannot fake a broken Docker; the error has a fixed message per
cause, and Docker's own stderr (which can name host paths) only goes to the log. Both
executors read output through ``_run_capped``, which keeps at most ``OUTPUT_CAP`` bytes per
stream in host memory however much the code prints. ``docker_available`` and
``container_image_present`` are cached probes; ``SandboxService`` uses them to pick an
executor from ``NEXUS_SANDBOX_ISOLATION``.
Proposal: M9 Sandbox ("an isolated virtualized environment for executing model-generated
code ... with no network egress by default, an ephemeral filesystem and enforced resource
caps"); the container is the P9 isolation, the subprocess is the v0 fallback.
Connects: ``service.SandboxService.execute`` after the policy check (every run is audited with
its ``isolation``); ``SandboxUnavailableError`` in ``nexus.core.errors``; ``make sandbox-image``
pulls ``CONTAINER_IMAGE``; ``tests/test_executor.py`` (mocked) and
``tests/test_container_escape.py`` (real Docker, opt-in with ``make test-docker``).
"""

from __future__ import annotations

import contextlib
import functools
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Literal

from nexus.core.errors import SandboxUnavailableError

log = logging.getLogger(__name__)

OUTPUT_CAP = 64 * 1024  # bytes of stdout / stderr kept
READ_CHUNK = 64 * 1024  # bytes read from a pipe per call
READER_JOIN_S = 2.0  # how long to wait for a pipe to close once the process has ended
SUPPORTED_LANGUAGES = ("python",)
Isolation = Literal["container", "subprocess"]

# Runs inside the child before the user's code. Sockets raise, the environment is emptied,
# CPU time and address space are limited where the platform honours the limits.
BOOTSTRAP = r"""
import os, socket, sys
def _blocked(*args, **kwargs):
    raise OSError("network access is disabled in the NEXUS sandbox")
for _name in ("socket", "create_connection", "getaddrinfo", "gethostbyname", "create_server"):
    setattr(socket, _name, _blocked)
for _key in list(os.environ):
    if _key not in ("PATH", "LANG", "LC_ALL", "PYTHONIOENCODING", "NEXUS_SANDBOX", "TMPDIR"):
        del os.environ[_key]
try:
    import resource
    _cpu = int(sys.argv[2])
    resource.setrlimit(resource.RLIMIT_CPU, (_cpu, _cpu))
    _mem = int(sys.argv[3])
    if _mem > 0 and sys.platform != "darwin":  # macOS ignores RLIMIT_AS for Python
        resource.setrlimit(resource.RLIMIT_AS, (_mem, _mem))
except Exception:
    pass
_code = open(sys.argv[1], encoding="utf-8").read()
sys.argv = ["<sandbox>"]
exec(compile(_code, "<sandbox>", "exec"), {"__name__": "__main__"})
"""

# --- container settings ----------------------------------------------------------------------
# python:3.12-slim pinned to its OCI index digest (multi-arch), so every run and every escape
# test uses the same bytes. `make sandbox-image` pulls it; runs pass --pull never, so a missing
# image is a clear SandboxUnavailableError instead of a download inside the user's time limit.
# NEXUS_SANDBOX_IMAGE overrides it (Settings.sandbox_image).
CONTAINER_IMAGE = (
    "python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76"
)
STARTUP_GRACE_S = 20.0  # host backstop = timeout_s + this; covers container start-up
DOCKER_PROBE_TIMEOUT_S = 2.0  # `docker version` / `docker image inspect`
DOCKER_KILL_TIMEOUT_S = 5.0
OOM_EXIT_CODE = 137  # 128 + SIGKILL: the in-container timeout or the kernel's OOM killer

# The container's first stderr bytes. Docker's own errors and warnings ("docker: Error response
# from daemon ...", "Unable to find image ...", "Cannot connect to the Docker daemon ...") are
# printed before the container starts, so they come before this marker; anything after it was
# written by the user's code. So "no marker" means Docker failed, whatever the exit code: older
# CLIs exit 125/126/127, current ones (29.x) exit 1 when the daemon is down. Without the marker,
# code could print "docker: ..." and exit 125 to look like a broken Docker and push `auto` mode
# onto the weaker subprocess executor.
START_MARKER = "--nexus-sandbox-start--\n"

# Why Docker failed (``SandboxUnavailableError.detail["reason"]``) and the fixed message the API
# sends for it. Docker's own stderr goes to the API log only: it can name host paths (on a Mac
# the daemon socket lives under the user's home directory).
_DAEMON_DOWN = (
    "Cannot connect to the Docker daemon",  # not running (every CLI version)
    "Is the docker daemon running",
    "while trying to connect to the Docker daemon",  # Linux: the user may not use the socket
)
_IMAGE_MISSING = ("No such image", "Unable to find image")
UNAVAILABLE_MESSAGES = {
    "docker_cli_missing": "Docker could not start the sandbox container: the docker CLI is "
    "not installed or could not be started. Install Docker, or set "
    "NEXUS_SANDBOX_ISOLATION=subprocess.",
    "daemon_unreachable": "Docker could not start the sandbox container: the Docker daemon is "
    "not reachable (it is not running, or the API's user may not use its socket). Start "
    "Docker, or set NEXUS_SANDBOX_ISOLATION=subprocess.",
    "image_missing": "Docker could not start the sandbox container: the sandbox image is not "
    "in the local image store. Run `make sandbox-image` to pull it.",
    "docker_error": "Docker could not start the sandbox container (exit {exit_code}). "
    "Docker's own message is in the API log.",
    "container_start_timeout": "The sandbox container did not start within {backstop}s.",
}
CONTAINER_BOOTSTRAP = (
    "import sys\n"
    f"sys.stderr.write({START_MARKER!r})\n"
    "sys.stderr.flush()\n"
    "_code = sys.stdin.buffer.read().decode('utf-8')\n"
    "sys.argv = ['<sandbox>']\n"
    "exec(compile(_code, '<sandbox>', 'exec'), {'__name__': '__main__'})\n"
)


@dataclass(slots=True)
class ExecutionResult:
    """What a run produced."""

    language: str
    exit_code: int | None
    stdout: str
    stderr: str
    duration_ms: float
    timed_out: bool
    truncated: bool
    isolation: Isolation = "subprocess"


def _secs(seconds: float) -> str:
    """A duration without trailing zeros (``10``, ``0.5``), for notes and ``timeout``."""
    return f"{seconds:g}"


def _check_language(language: str) -> None:
    if language not in SUPPORTED_LANGUAGES:
        raise ValueError(f"language {language!r} is not supported in v0 (python only)")


class _CappedReader(threading.Thread):
    """Reads a pipe to its end, keeping only the first ``OUTPUT_CAP + 1`` bytes.

    The rest is read and thrown away, so the child never blocks on a full pipe and the host
    never holds more than one chunk beyond the cap, however much the code prints.
    """

    def __init__(self, stream: IO[bytes]) -> None:
        """Start nothing yet; ``start()`` begins reading ``stream``."""
        super().__init__(daemon=True)
        self._stream = stream
        self.kept = bytearray()

    def run(self) -> None:
        """Read until end of file (or until the pipe is closed under us)."""
        keep = OUTPUT_CAP + 1
        try:
            while chunk := self._stream.read(READ_CHUNK):
                room = keep - len(self.kept)
                if room > 0:
                    self.kept += chunk[:room]
        except (OSError, ValueError):
            pass  # keep what arrived before the pipe broke
        finally:
            with contextlib.suppress(OSError):
                self._stream.close()

    def text(self) -> tuple[str, bool]:
        """The kept output as text, and whether anything was cut off."""
        truncated = len(self.kept) > OUTPUT_CAP
        return bytes(self.kept[:OUTPUT_CAP]).decode("utf-8", errors="replace"), truncated


def _feed(stdin: IO[bytes], data: bytes) -> None:
    """Write ``data`` to the child's stdin and close it; a child that stops reading is fine."""
    view = memoryview(data)
    try:
        while view:
            written = stdin.write(view)  # a raw pipe may take only part of it
            if not written:
                break
            view = view[written:]
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        with contextlib.suppress(OSError):
            stdin.close()


def _run_capped(
    cmd: Sequence[str],
    *,
    stdin_bytes: bytes | None,
    timeout_s: float,
    cwd: str | Path | None = None,
    env: dict[str, str] | None = None,
    on_timeout: Callable[[], None] | None = None,
) -> tuple[int, str, str, bool, bool]:
    """Run ``cmd`` with a wall-clock limit and bounded output, shared by both executors.

    Two reader threads drain stdout and stderr while the process runs; each keeps at most
    ``OUTPUT_CAP + 1`` bytes. ``subprocess.run(capture_output=True)`` would instead hold every
    byte in memory until the process ends.

    Args:
        cmd: Program and arguments.
        stdin_bytes: Written to the child's stdin, which is then closed. ``None``: no stdin.
        timeout_s: Wall-clock limit; when it passes ``on_timeout`` runs, then the child is
            killed.
        cwd: Working directory for the child.
        env: Environment for the child (``None`` inherits ours).
        on_timeout: Called once the limit passes, before the kill (the container executor
            stops the container by name here).

    Returns:
        ``(returncode, stdout, stderr, timed_out, truncated)``. The output is decoded and cut to
        ``OUTPUT_CAP`` bytes; ``truncated`` is True when either stream was cut.

    Raises:
        OSError: The program could not be started (for example it is not installed).
    """
    proc = subprocess.Popen(
        list(cmd),
        stdin=subprocess.PIPE if stdin_bytes is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=env,
        bufsize=0,  # raw pipes: a read returns what is there, not a full chunk
    )
    if proc.stdout is None or proc.stderr is None:  # pragma: no cover - PIPE always sets them
        raise OSError("could not open the child's output pipes")
    out_reader, err_reader = _CappedReader(proc.stdout), _CappedReader(proc.stderr)
    threads: list[threading.Thread] = [out_reader, err_reader]
    if stdin_bytes is not None and proc.stdin is not None:
        # A thread, so a child that never reads its stdin cannot block us past the limit.
        threads.append(threading.Thread(target=_feed, args=(proc.stdin, stdin_bytes), daemon=True))
    for thread in threads:
        thread.start()
    timed_out = False
    try:
        returncode = proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        if on_timeout is not None:
            on_timeout()
        proc.kill()
        returncode = proc.wait()
    # The pipes close when the process ends, unless a grandchild inherited them; never wait on
    # such a straggler for long (the threads are daemons and end when it does).
    join_deadline = time.monotonic() + READER_JOIN_S
    for thread in threads:
        thread.join(timeout=max(0.0, join_deadline - time.monotonic()))
    stdout, cut_out = out_reader.text()
    stderr, cut_err = err_reader.text()
    return returncode, stdout, stderr, timed_out, cut_out or cut_err


def execute(
    code: str, language: str = "python", *, timeout_s: float = 10.0, memory_mb: int = 512
) -> ExecutionResult:
    """Run ``code`` in the sandboxed child process on this machine (weak isolation).

    Args:
        code: Source code.
        language: Only ``python`` in v0.
        timeout_s: Wall-clock limit; the child is killed when it passes.
        memory_mb: Address-space cap (Linux); best effort elsewhere.

    Returns:
        An ``ExecutionResult`` with ``isolation="subprocess"``.

    Raises:
        ValueError: Unsupported language.
    """
    _check_language(language)
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="nexus-sandbox-") as tmp:
        workdir = Path(tmp)
        (workdir / "main.py").write_text(code, encoding="utf-8")
        (workdir / "_bootstrap.py").write_text(BOOTSTRAP, encoding="utf-8")
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "LANG": "C.UTF-8",
            "PYTHONIOENCODING": "utf-8",
            "NEXUS_SANDBOX": "1",
            "TMPDIR": tmp,
        }
        cpu_seconds = max(1, int(timeout_s) + 1)
        returncode, stdout, stderr, timed_out, truncated = _run_capped(
            [
                sys.executable,
                "-I",
                "-S",
                "_bootstrap.py",
                "main.py",
                str(cpu_seconds),
                str(memory_mb * 1024 * 1024),
            ],
            stdin_bytes=None,
            timeout_s=timeout_s,
            cwd=workdir,
            env=env,
        )
        duration_ms = (time.perf_counter() - started) * 1000
    if timed_out:
        stderr += f"\n[killed after {_secs(timeout_s)}s: the sandbox time limit]"
    return ExecutionResult(
        language=language,
        exit_code=None if timed_out else returncode,
        stdout=stdout,
        stderr=stderr,
        duration_ms=duration_ms,
        timed_out=timed_out,
        truncated=truncated,
        isolation="subprocess",
    )


# --- the P9 isolation: a Docker container ------------------------------------------------------
@functools.lru_cache(maxsize=1)
def docker_available() -> bool:
    """True when the docker CLI is installed and its daemon answers within 2 s (cached).

    The answer is cached for the life of the process; ``reset_docker_probes`` clears it (the
    service does after a container failure), otherwise restart the API after starting Docker.
    """
    try:
        proc = subprocess.run(
            ["docker", "version", "--format", "{{.Server.Version}}"],
            capture_output=True,
            timeout=DOCKER_PROBE_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


@functools.lru_cache(maxsize=8)
def container_image_present(image: str = CONTAINER_IMAGE) -> bool:
    """True when ``image`` is already in the local Docker image store (cached per image).

    Runs use ``--pull never``, so without the image every run would fail; ``make sandbox-image``
    pulls it.
    """
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", image],
            capture_output=True,
            timeout=DOCKER_PROBE_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def reset_docker_probes() -> None:
    """Forget the cached ``docker_available`` / ``container_image_present`` answers."""
    docker_available.cache_clear()
    container_image_present.cache_clear()


def container_command(
    name: str, *, timeout_s: float, memory_mb: int, image: str = CONTAINER_IMAGE
) -> list[str]:
    """The ``docker run`` command line for one sandboxed run.

    Args:
        name: Container name, so the host can ``docker kill`` it if the backstop fires.
        timeout_s: Enforced inside the container by coreutils ``timeout -s KILL``, so the
            container ends on time even if the API process dies.
        memory_mb: Memory cap; ``--memory-swap`` equal to it means no swap on top.
        image: An image with ``python`` and coreutils ``timeout`` (Debian slim has both).

    Returns:
        The argument list for ``subprocess``; the code itself goes over stdin.
    """
    return [
        "docker",
        "run",
        "--rm",
        "-i",
        "--name",
        name,
        "--pull",
        "never",
        "--log-driver",
        "none",  # dockerd keeps no copy of the output; attach still streams it to us
        "--network",
        "none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,mode=1777,size=64m",
        "--memory",
        f"{memory_mb}m",
        "--memory-swap",
        f"{memory_mb}m",
        "--cpus",
        "0.5",
        "--pids-limit",
        "64",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--user",
        "nobody",
        "-e",
        "NEXUS_SANDBOX=1",
        "-e",
        "HOME=/tmp",
        image,
        "timeout",
        "-s",
        "KILL",
        _secs(max(timeout_s, 0.01)),  # never 0: `timeout 0` means no limit at all
        "python",
        "-I",
        "-S",
        "-c",
        CONTAINER_BOOTSTRAP,
    ]


def _failure_reason(docker_said: str) -> str:
    """Why Docker did not start the container, from what it printed before the start marker."""
    if any(text in docker_said for text in _DAEMON_DOWN):
        return "daemon_unreachable"
    if any(text in docker_said for text in _IMAGE_MISSING):
        return "image_missing"
    return "docker_error"  # a rejected flag, a permission problem, a broken image, ...


def _docker_kill(name: str) -> None:
    """Stop a container by name; ``--rm`` then removes it. Failures are logged, not raised."""
    try:
        subprocess.run(
            ["docker", "kill", name],
            capture_output=True,
            timeout=DOCKER_KILL_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("docker kill %s failed: %s", name, exc)


def execute_in_container(
    code: str,
    language: str = "python",
    *,
    timeout_s: float = 10.0,
    memory_mb: int = 256,
    image: str = CONTAINER_IMAGE,
) -> ExecutionResult:
    """Run ``code`` inside a locked-down Docker container: real isolation (the P9 upgrade).

    The container has no network, a read-only root with a small writable ``/tmp``, a memory cap
    with no swap, a process cap, every Linux capability dropped, no privilege escalation, and
    runs as ``nobody``. Code is piped over stdin, so there is no bind mount and nothing to reach
    on the host filesystem. ``timeout_s`` is enforced inside the container; the host kills the
    container by name only if it is still running ``STARTUP_GRACE_S`` seconds after that.

    Args:
        code: Python source.
        language: Only ``python`` in v0 (same check as ``execute``).
        timeout_s: Wall-clock limit for the code.
        memory_mb: Memory cap for the container (swap is not allowed on top).
        image: Base image (must provide ``python`` and coreutils ``timeout``).

    Returns:
        An ``ExecutionResult`` with ``isolation="container"``. ``timed_out`` is True when the
        time limit or the host backstop killed the run; an exit code of 137 before the limit
        means the memory cap, and stderr says so.

    Raises:
        ValueError: Unsupported language.
        SandboxUnavailableError: Docker itself failed: anything that ends the run before the
            start marker, whatever the exit code. ``detail["reason"]`` is
            ``docker_cli_missing``, ``daemon_unreachable``, ``image_missing``,
            ``container_start_timeout`` or ``docker_error`` (anything else, such as a
            rejected flag). The message is fixed per reason; Docker's own stderr is logged,
            not returned. The user's code did not run, so there is no result to return.
    """
    _check_language(language)
    name = f"nexus-sbx-{uuid.uuid4().hex}"
    backstop_s = timeout_s + STARTUP_GRACE_S
    started = time.perf_counter()
    try:
        returncode, stdout, raw_stderr, backstop_fired, truncated = _run_capped(
            container_command(name, timeout_s=timeout_s, memory_mb=memory_mb, image=image),
            stdin_bytes=code.encode("utf-8"),
            timeout_s=backstop_s,
            on_timeout=lambda: _docker_kill(name),
        )
    except OSError as exc:
        log.warning("the docker CLI could not be started: %s", exc)
        raise SandboxUnavailableError(
            UNAVAILABLE_MESSAGES["docker_cli_missing"], detail={"reason": "docker_cli_missing"}
        ) from exc
    elapsed = time.perf_counter() - started
    docker_said, marker, stderr = raw_stderr.partition(START_MARKER)
    # Exit 137 once the limit has passed is the in-container timeout, even with no marker (a
    # limit too short for Python to start); calling that "unavailable" would let a tiny
    # timeout_s push `auto` mode onto the subprocess.
    hit_time_limit = not backstop_fired and returncode == OOM_EXIT_CODE and elapsed >= timeout_s
    if not marker and not hit_time_limit:
        # The user's code never started: this is Docker's failure, not the code's result.
        if backstop_fired:
            raise SandboxUnavailableError(
                UNAVAILABLE_MESSAGES["container_start_timeout"].format(backstop=_secs(backstop_s)),
                detail={"reason": "container_start_timeout", "container": name},
            )
        reason = _failure_reason(docker_said)
        log.warning(
            "docker could not run sandbox container %s (exit %s, %s): %s",
            name,
            returncode,
            reason,
            " ".join(docker_said.split())[:500] or "no output",
        )
        raise SandboxUnavailableError(
            UNAVAILABLE_MESSAGES[reason].format(exit_code=returncode),
            detail={"reason": reason, "exit_code": returncode, "image": image},
        )
    if docker_said.strip():
        # Warnings printed before the container started (for example no swap accounting).
        log.warning("docker: %s", docker_said.strip()[:500])
    timed_out = False
    exit_code = returncode
    if backstop_fired:
        timed_out, exit_code = True, None
        stderr += (
            f"\n[killed after {_secs(backstop_s)}s by the host backstop: the {_secs(timeout_s)}s "
            f"time limit plus {_secs(STARTUP_GRACE_S)}s for container start-up]"
        )
    elif hit_time_limit:
        timed_out, exit_code = True, None
        stderr += f"\n[killed after {_secs(timeout_s)}s: the sandbox time limit]"
    elif returncode == OOM_EXIT_CODE:
        stderr += (
            f"\n[killed before the {_secs(timeout_s)}s time limit: most likely the "
            f"{memory_mb} MB memory limit (exit 137, out of memory)]"
        )
    return ExecutionResult(
        language=language,
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        duration_ms=elapsed * 1000,
        timed_out=timed_out,
        truncated=truncated,
        isolation="container",
    )
