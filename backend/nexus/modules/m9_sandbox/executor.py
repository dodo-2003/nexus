"""The v0 code executor: a subprocess with no network, a temp directory, a timeout, caps.

What this file does: runs Python code in a child interpreter started with ``-I`` (isolated:
no user site, no cwd on the path), after a bootstrap that disables sockets, strips the
environment, caps CPU time and (where supported) memory. Output is truncated. This is the
"simplest real thing": it stops accidents and casual misuse, not a determined adversary; a VM
or container sandbox is the P9 upgrade and the README says so.
Proposal: M9 Sandbox ("an isolated virtualized environment for executing model-generated
code ... with no network egress by default, an ephemeral filesystem and enforced resource
caps"); v0 is a subprocess, not a VM.
Connects: ``service.SandboxService.execute`` after the policy check; every run is audited.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

OUTPUT_CAP = 64 * 1024  # bytes of stdout / stderr kept
SUPPORTED_LANGUAGES = ("python",)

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
    isolation: str = "subprocess"


def _cap(data: bytes) -> tuple[str, bool]:
    truncated = len(data) > OUTPUT_CAP
    return data[:OUTPUT_CAP].decode("utf-8", errors="replace"), truncated


def execute(
    code: str, language: str = "python", *, timeout_s: float = 10.0, memory_mb: int = 512
) -> ExecutionResult:
    """Run ``code`` in the sandboxed child and return its output.

    Args:
        code: Source code.
        language: Only ``python`` in v0.
        timeout_s: Wall-clock limit; the child is killed when it passes.
        memory_mb: Address-space cap (Linux); best effort elsewhere.

    Returns:
        An ``ExecutionResult``.

    Raises:
        ValueError: Unsupported language.
    """
    if language not in SUPPORTED_LANGUAGES:
        raise ValueError(f"language {language!r} is not supported in v0 (python only)")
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
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "_bootstrap.py",
                    "main.py",
                    str(cpu_seconds),
                    str(memory_mb * 1024 * 1024),
                ],
                cwd=workdir,
                env=env,
                capture_output=True,
                timeout=timeout_s,
                check=False,
            )
            stdout, t1 = _cap(proc.stdout)
            stderr, t2 = _cap(proc.stderr)
            return ExecutionResult(
                language=language,
                exit_code=proc.returncode,
                stdout=stdout,
                stderr=stderr,
                duration_ms=(time.perf_counter() - started) * 1000,
                timed_out=False,
                truncated=t1 or t2,
            )
        except subprocess.TimeoutExpired as exc:
            stdout, t1 = _cap(exc.stdout or b"")
            stderr, t2 = _cap(exc.stderr or b"")
            return ExecutionResult(
                language=language,
                exit_code=None,
                stdout=stdout,
                stderr=stderr + f"\n[killed after {timeout_s}s]",
                duration_ms=(time.perf_counter() - started) * 1000,
                timed_out=True,
                truncated=t1 or t2,
            )


# --- the P9 upgrade: real isolation in a Docker container -----------------------------------
CONTAINER_IMAGE = "python:3.12-slim"


def docker_available() -> bool:
    """True when a Docker daemon is reachable, so the container sandbox can be used."""
    try:
        proc = subprocess.run(
            ["docker", "version", "--format", "{{.Server.Version}}"],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def execute_in_container(
    code: str, *, timeout_s: float = 10.0, memory_mb: int = 256, image: str = CONTAINER_IMAGE
) -> ExecutionResult:
    """Run ``code`` inside a locked-down Docker container: real isolation (the P9 upgrade).

    The container has no network, a read-only root with a small writable ``/tmp``, a process
    cap, every Linux capability dropped, no privilege escalation, and runs as ``nobody``. Code
    is piped over stdin, so there is no bind mount and nothing to reach on the host filesystem.

    Args:
        code: Python source.
        timeout_s: Wall-clock limit before the container is killed.
        memory_mb: Memory cap for the container.
        image: Base image (must provide Python).

    Returns:
        An ``ExecutionResult`` with ``isolation="container"``.
    """
    started = time.perf_counter()
    cmd = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--network",
        "none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,mode=1777,size=64m",
        "--memory",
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
        "python",
        "-I",
        "-S",
        "-",
    ]
    try:
        proc = subprocess.run(
            cmd,
            input=code.encode("utf-8"),
            capture_output=True,
            timeout=timeout_s + 10,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        stdout, t1 = _cap(exc.stdout or b"")
        stderr, t2 = _cap(exc.stderr or b"")
        return ExecutionResult(
            language="python",
            exit_code=None,
            stdout=stdout,
            stderr=stderr + f"\n[killed after {timeout_s}s]",
            duration_ms=(time.perf_counter() - started) * 1000,
            timed_out=True,
            truncated=t1 or t2,
            isolation="container",
        )
    stdout, t1 = _cap(proc.stdout)
    stderr, t2 = _cap(proc.stderr)
    return ExecutionResult(
        language="python",
        exit_code=proc.returncode,
        stdout=stdout,
        stderr=stderr,
        duration_ms=(time.perf_counter() - started) * 1000,
        timed_out=False,
        truncated=t1 or t2,
        isolation="container",
    )
