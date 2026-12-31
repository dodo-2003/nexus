"""M9 executors with Popen mocked: docker flags, time limits, kill by name, OOM, errors, caps."""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import threading
import time
import tracemalloc
from collections.abc import Callable, Iterable, Iterator
from typing import Any

import pytest

from nexus.core.errors import SandboxUnavailableError
from nexus.modules.m9_sandbox import executor
from nexus.modules.m9_sandbox.executor import (
    CONTAINER_BOOTSTRAP,
    CONTAINER_IMAGE,
    OUTPUT_CAP,
    START_MARKER,
    STARTUP_GRACE_S,
    UNAVAILABLE_MESSAGES,
    _run_capped,
    container_image_present,
    docker_available,
    execute,
    execute_in_container,
    reset_docker_probes,
)

MARKER = START_MARKER.encode()


class FakePipe:
    """The read end of a pipe: one chunk per read, then end of file."""

    def __init__(self, chunks: Iterable[bytes]) -> None:
        self._chunks: Iterator[bytes] = iter(chunks)
        self.reads = 0
        self.closed = False

    def read(self, _size: int = -1) -> bytes:
        chunk = next(self._chunks, b"")
        self.reads += 1 if chunk else 0
        return chunk

    def close(self) -> None:
        self.closed = True


class FakeStdin:
    """The write end of the child's stdin."""

    def __init__(self) -> None:
        self.data = bytearray()
        self.closed = False

    def write(self, data: bytes | memoryview) -> int:
        self.data += data
        return len(data)

    def close(self) -> None:
        self.closed = True


class FakeProcess:
    """Stands in for ``subprocess.Popen``: a fixed exit code and output, or a hang until kill."""

    def __init__(
        self,
        cmd: list[str],
        popen_kwargs: dict[str, Any],
        *,
        returncode: int = 0,
        out: Iterable[bytes] = (),
        err: Iterable[bytes] = (),
        hang: bool = False,
        delay_s: float = 0.0,
    ) -> None:
        self.cmd = cmd
        self.popen_kwargs = popen_kwargs
        self.stdin = FakeStdin() if popen_kwargs.get("stdin") == subprocess.PIPE else None
        self.stdout = FakePipe(out)
        self.stderr = FakePipe(err)
        self.returncode: int | None = None
        self.killed = False
        self.wait_timeouts: list[float | None] = []
        self._exit, self._hang, self._delay_s = returncode, hang, delay_s

    def wait(self, timeout: float | None = None) -> int:
        self.wait_timeouts.append(timeout)
        if self._hang and not self.killed:
            raise subprocess.TimeoutExpired(self.cmd, timeout or 0)
        if self._delay_s:
            time.sleep(self._delay_s)
        self.returncode = -9 if self.killed else self._exit
        return self.returncode

    def kill(self) -> None:
        self.killed = True


@pytest.fixture(autouse=True)
def _fresh_probes() -> Iterator[None]:
    reset_docker_probes()
    yield
    reset_docker_probes()


@pytest.fixture
def fake_popen(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[FakeProcess]]:
    """Replace Popen; returns the processes started, for inspection."""

    def install(**behaviour: Any) -> list[FakeProcess]:
        procs: list[FakeProcess] = []

        def popen(cmd: list[str], **kwargs: Any) -> FakeProcess:
            proc = FakeProcess(list(cmd), kwargs, **behaviour)
            procs.append(proc)
            return proc

        monkeypatch.setattr(executor.subprocess, "Popen", popen)
        return procs

    return install


@pytest.fixture
def docker_run_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], dict[str, Any]]]:
    """Record ``subprocess.run`` calls (``docker kill``) instead of running them."""
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        calls.append((list(cmd), kwargs))
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(executor.subprocess, "run", run)
    return calls


def _name(proc: FakeProcess) -> str:
    return proc.cmd[proc.cmd.index("--name") + 1]


def test_container_command_has_every_isolation_flag(
    fake_popen: Callable[..., list[FakeProcess]],
) -> None:
    procs = fake_popen(out=[b"hi\n"], err=[MARKER])
    result = execute_in_container("print('hi')", timeout_s=7)
    (proc,) = procs
    name = _name(proc)
    assert re.fullmatch(r"nexus-sbx-[0-9a-f]{32}", name)
    assert proc.cmd == [
        "docker",
        "run",
        "--rm",
        "-i",
        "--name",
        name,
        "--pull",
        "never",
        "--log-driver",
        "none",
        "--network",
        "none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,mode=1777,size=64m",
        "--memory",
        "256m",
        "--memory-swap",
        "256m",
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
        CONTAINER_IMAGE,
        "timeout",
        "-s",
        "KILL",
        "7",
        "python",
        "-I",
        "-S",
        "-c",
        CONTAINER_BOOTSTRAP,
    ]
    assert CONTAINER_IMAGE.startswith("python:3.12-slim@sha256:")
    assert proc.stdin is not None and bytes(proc.stdin.data) == b"print('hi')"
    assert proc.stdin.closed
    assert proc.wait_timeouts == [7 + STARTUP_GRACE_S]  # the host backstop
    assert (result.isolation, result.exit_code, result.stdout, result.stderr) == (
        "container",
        0,
        "hi\n",
        "",
    )
    assert not result.timed_out and not result.truncated


def test_container_bootstrap_marks_the_start_then_runs_stdin_as_main() -> None:
    """The in-container bootstrap, run by the host's Python: marker first, then the code."""
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-c", CONTAINER_BOOTSTRAP],
        input=b"import sys\nprint(__name__, sys.argv)\nraise SystemExit('bye')\n",
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert proc.stdout == b"__main__ ['<sandbox>']\n"
    assert proc.stderr.startswith(MARKER) and proc.stderr.endswith(b"bye\n")
    assert proc.returncode == 1


def test_time_limit_runs_inside_the_container(
    fake_popen: Callable[..., list[FakeProcess]],
    docker_run_calls: list[tuple[list[str], dict[str, Any]]],
) -> None:
    # coreutils `timeout -s KILL` ended the code: exit 137 once the limit has passed.
    procs = fake_popen(returncode=137, err=[MARKER, b"partial\n"], delay_s=0.06)
    result = execute_in_container("while True: pass", timeout_s=0.05)
    cmd = procs[0].cmd
    assert cmd[cmd.index("timeout") : cmd.index("python")] == ["timeout", "-s", "KILL", "0.05"]
    assert result.timed_out and result.exit_code is None
    assert result.stderr == "partial\n\n[killed after 0.05s: the sandbox time limit]"
    assert docker_run_calls == []  # the container ended by itself; no docker kill needed


def test_time_limit_before_python_started_is_still_a_timeout(
    fake_popen: Callable[..., list[FakeProcess]],
) -> None:
    """A limit too short for Python to start is a timeout, not a broken Docker (no fallback)."""
    fake_popen(returncode=137, err=[], delay_s=0.02)
    result = execute_in_container("print(1)", timeout_s=0.01)
    assert result.isolation == "container" and result.timed_out and result.exit_code is None


def test_backstop_kills_the_container_by_name(
    fake_popen: Callable[..., list[FakeProcess]],
    docker_run_calls: list[tuple[list[str], dict[str, Any]]],
) -> None:
    procs = fake_popen(hang=True, out=[b"so far\n"], err=[MARKER])
    result = execute_in_container("import time\ntime.sleep(999)", timeout_s=1)
    (proc,) = procs
    assert proc.wait_timeouts[0] == 1 + STARTUP_GRACE_S
    assert docker_run_calls == [
        (["docker", "kill", _name(proc)], {"capture_output": True, "timeout": 5.0, "check": False})
    ]
    assert proc.killed  # then the docker CLI itself
    assert result.timed_out and result.exit_code is None and result.stdout == "so far\n"
    assert "[killed after 21s by the host backstop: the 1s time limit" in result.stderr


def test_backstop_before_the_code_started_is_unavailable(
    fake_popen: Callable[..., list[FakeProcess]],
    docker_run_calls: list[tuple[list[str], dict[str, Any]]],
) -> None:
    procs = fake_popen(hang=True)
    with pytest.raises(SandboxUnavailableError) as info:
        execute_in_container("print(1)", timeout_s=1)
    assert info.value.detail["reason"] == "container_start_timeout"
    assert docker_run_calls[0][0] == ["docker", "kill", _name(procs[0])]


def test_exit_137_before_the_limit_is_the_memory_cap(
    fake_popen: Callable[..., list[FakeProcess]],
) -> None:
    fake_popen(returncode=137, err=[MARKER])
    result = execute_in_container("x = b'x' * 2**34", timeout_s=10, memory_mb=128)
    assert not result.timed_out and result.exit_code == 137
    assert "128 MB memory limit" in result.stderr and "exit 137" in result.stderr


# A Mac's daemon socket lives under the user's home directory; it must never reach a client.
HOST_SOCKET = "unix:///Users/someone/.docker/run/docker.sock"


@pytest.mark.parametrize(
    ("exit_code", "stderr", "reason"),
    [
        # Docker 29.x CLI with the daemon stopped: exit 1 and no "docker:" prefix.
        (
            1,
            f"Cannot connect to the Docker daemon at {HOST_SOCKET}. "
            "Is the docker daemon running?\n".encode(),
            "daemon_unreachable",
        ),
        # Older CLIs: exit 125 and a "docker:" prefix.
        (
            125,
            b"docker: Cannot connect to the Docker daemon at unix:///var/run/docker.sock. "
            b"Is the docker daemon running?\nSee 'docker run --help'.\n",
            "daemon_unreachable",
        ),
        (
            125,
            b"Unable to find image 'python:3.12-slim@sha256:df5f' locally\n"
            b"docker: Error response from daemon: No such image: python:3.12-slim@sha256:df5f.\n"
            b"See 'docker run --help'.\n",
            "image_missing",
        ),
        # Linux, the API's user is not in the docker group.
        (
            1,
            b"permission denied while trying to connect to the Docker daemon socket at "
            b"unix:///var/run/docker.sock: dial unix /var/run/docker.sock: connect: "
            b"permission denied\n",
            "daemon_unreachable",
        ),
        # Docker older than 20.10 does not know --pull.
        (125, b"unknown flag: --pull\nSee 'docker run --help'.\n", "docker_error"),
        (
            126,
            b"docker: Error response from daemon: failed to create task: permission denied.\n",
            "docker_error",
        ),
        (
            127,
            b'docker: Error response from daemon: failed to create task: exec: "timeout": '
            b"executable file not found in $PATH: unknown.\n",
            "docker_error",
        ),
    ],
)
def test_docker_failures_raise_unavailable_not_a_user_exit_code(
    fake_popen: Callable[..., list[FakeProcess]],
    caplog: pytest.LogCaptureFixture,
    exit_code: int,
    stderr: bytes,
    reason: str,
) -> None:
    """Anything that ends the run before the start marker is Docker's failure, whatever the exit."""
    fake_popen(returncode=exit_code, err=[stderr])
    with (
        caplog.at_level(logging.WARNING, logger=executor.__name__),
        pytest.raises(SandboxUnavailableError) as info,
    ):
        execute_in_container("print(1)")
    error = info.value
    assert error.status_code == 503 and error.code == "sandbox_unavailable"
    assert error.detail == {"reason": reason, "exit_code": exit_code, "image": CONTAINER_IMAGE}
    assert error.message == UNAVAILABLE_MESSAGES[reason].format(exit_code=exit_code)
    if reason == "image_missing":
        assert "make sandbox-image" in error.message
    # The client gets the fixed message; Docker's own words (host paths) only reach the log.
    body = json.dumps(error.to_dict())
    docker_line = stderr.decode().splitlines()[0]
    assert docker_line not in body and "unix://" not in body and "/Users/" not in body
    assert docker_line in caplog.text and f"exit {exit_code}, {reason}" in caplog.text
    assert not error.message.endswith((".?", "?.", ".."))


def test_missing_docker_cli_raises_unavailable(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def no_docker(cmd: list[str], **_kwargs: Any) -> None:
        raise FileNotFoundError(2, "No such file or directory", cmd[0])

    monkeypatch.setattr(executor.subprocess, "Popen", no_docker)
    with (
        caplog.at_level(logging.WARNING, logger=executor.__name__),
        pytest.raises(SandboxUnavailableError) as info,
    ):
        execute_in_container("print(1)")
    assert info.value.detail == {"reason": "docker_cli_missing"}
    assert info.value.message == UNAVAILABLE_MESSAGES["docker_cli_missing"]
    assert "No such file or directory" in caplog.text


def test_code_that_prints_a_docker_error_is_still_its_own_result(
    fake_popen: Callable[..., list[FakeProcess]],
) -> None:
    """User code cannot fake a broken Docker to push auto mode onto the subprocess."""
    fake_popen(returncode=125, err=[MARKER, b"docker: Error response from daemon: fake\n"])
    result = execute_in_container("import sys\nprint('docker: ...', file=sys.stderr)\nexit(125)")
    assert result.isolation == "container" and result.exit_code == 125
    assert result.stderr == "docker: Error response from daemon: fake\n"


def test_docker_warnings_before_the_start_are_logged_not_returned(
    fake_popen: Callable[..., list[FakeProcess]], caplog: pytest.LogCaptureFixture
) -> None:
    fake_popen(err=[b"WARNING: Your kernel does not support swap limit capabilities.\n", MARKER])
    with caplog.at_level(logging.WARNING, logger=executor.__name__):
        result = execute_in_container("print(1)")
    assert result.stderr == "" and result.exit_code == 0
    assert "swap limit" in caplog.text


def test_container_rejects_other_languages_like_execute(
    fake_popen: Callable[..., list[FakeProcess]],
) -> None:
    procs = fake_popen()
    with pytest.raises(ValueError, match="not supported"):
        execute_in_container("echo hi", "bash")
    assert procs == []


def test_run_capped_keeps_the_cap_with_bounded_host_memory(
    fake_popen: Callable[..., list[FakeProcess]],
) -> None:
    chunks = 100  # 100 x 64 KB = 6.4 MB on each stream, 100 times OUTPUT_CAP
    procs = fake_popen(
        out=(b"o" * 65536 for _ in range(chunks)), err=(b"e" * 65536 for _ in range(chunks))
    )
    tracemalloc.start()
    try:
        returncode, out, err, timed_out, truncated = _run_capped(
            ["prog"], stdin_bytes=None, timeout_s=5
        )
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert returncode == 0 and not timed_out and truncated
    assert out == "o" * OUTPUT_CAP and err == "e" * OUTPUT_CAP
    # Drained to the end (the child never blocks on a full pipe), but only the cap was kept.
    assert procs[0].stdout.reads == chunks and procs[0].stderr.reads == chunks
    assert peak < 2 * 1024 * 1024, f"peak {peak} bytes for 12.8 MB of output"
    assert procs[0].popen_kwargs["stdin"] == subprocess.DEVNULL


@pytest.mark.parametrize(
    ("out", "err"),
    [
        ([b"ok\n"], (b"e" * 65536 for _ in range(3))),
        ((b"o" * 65536 for _ in range(3)), [b"ok\n"]),
    ],
    ids=["stderr-only", "stdout-only"],
)
def test_run_capped_reports_truncation_when_one_stream_is_cut(
    fake_popen: Callable[..., list[FakeProcess]], out: Iterable[bytes], err: Iterable[bytes]
) -> None:
    fake_popen(out=out, err=err)
    _, stdout, stderr, _, truncated = _run_capped(["prog"], stdin_bytes=None, timeout_s=5)
    assert truncated
    assert sorted((len(stdout), len(stderr))) == [len("ok\n"), OUTPUT_CAP]


def test_execute_reads_through_the_cap_with_bounded_host_memory(
    fake_popen: Callable[..., list[FakeProcess]],
) -> None:
    """The subprocess executor uses the same bounded reader as the container one."""
    chunks = 100  # 6.4 MB on stdout
    procs = fake_popen(out=(b"o" * 65536 for _ in range(chunks)), err=[b"warn\n"])
    tracemalloc.start()
    try:
        result = execute("print(1)")
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    (proc,) = procs
    assert proc.cmd[:4] == [sys.executable, "-I", "-S", "_bootstrap.py"]
    assert proc.popen_kwargs["stdin"] == subprocess.DEVNULL  # not the API's own stdin
    assert proc.stdout.reads == chunks  # drained to the end
    assert result.isolation == "subprocess" and result.exit_code == 0 and not result.timed_out
    assert result.truncated and result.stdout == "o" * OUTPUT_CAP and result.stderr == "warn\n"
    assert peak < 2 * 1024 * 1024, f"peak {peak} bytes for 6.4 MB of output"


def test_execute_real_process_keeps_host_memory_bounded() -> None:
    """A real child printing 8 MB: only the cap is held in this process, never the whole output."""
    tracemalloc.start()
    try:
        result = execute("import sys\nsys.stdout.write('o' * (8 * 1024 * 1024))", timeout_s=30)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert result.exit_code == 0 and result.truncated and len(result.stdout) == OUTPUT_CAP
    assert peak < 2 * 1024 * 1024, f"peak {peak} bytes for 8 MB of output"


def test_run_capped_timeout_calls_on_timeout_then_kills(
    fake_popen: Callable[..., list[FakeProcess]],
) -> None:
    procs = fake_popen(hang=True, out=[b"so far"])
    killed_when_called: list[bool] = []
    _, out, _, timed_out, _ = _run_capped(
        ["prog"],
        stdin_bytes=b"data",
        timeout_s=0.5,
        on_timeout=lambda: killed_when_called.append(procs[0].killed),
    )
    assert timed_out and out == "so far"
    assert killed_when_called == [False] and procs[0].killed
    assert procs[0].wait_timeouts[0] == 0.5


def test_run_capped_does_not_hang_on_pipes_a_straggler_keeps_open(
    fake_popen: Callable[..., list[FakeProcess]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A grandchild that inherited stdout/stderr must not keep the API waiting."""
    release = threading.Event()

    def held_open() -> Iterator[bytes]:
        yield b"before exit\n"
        release.wait(30)  # the read blocks like a pipe whose writer is still alive

    monkeypatch.setattr(executor, "READER_JOIN_S", 0.5)
    fake_popen(out=held_open(), err=held_open())
    started = time.perf_counter()
    try:
        returncode, out, _, timed_out, _ = _run_capped(["prog"], stdin_bytes=None, timeout_s=5)
    finally:
        release.set()
    assert time.perf_counter() - started < 0.9  # one shared 0.5 s wait, not 0.5 s per pipe
    assert returncode == 0 and not timed_out and out == "before exit\n"


def test_docker_probes_use_a_short_timeout_and_are_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[list[str], float]] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        calls.append((list(cmd), kwargs["timeout"]))
        return subprocess.CompletedProcess(cmd, 0, b"27.0.0\n", b"")

    monkeypatch.setattr(executor.subprocess, "run", run)
    assert docker_available() and docker_available()
    assert container_image_present() and container_image_present()
    assert calls == [
        (["docker", "version", "--format", "{{.Server.Version}}"], 2.0),
        (["docker", "image", "inspect", "--format", "{{.Id}}", CONTAINER_IMAGE], 2.0),
    ]


def test_docker_probes_say_no_without_a_cli_or_image(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(cmd: list[str], **_kwargs: Any) -> None:
        raise FileNotFoundError(2, "No such file or directory", cmd[0])

    monkeypatch.setattr(executor.subprocess, "run", missing)
    assert not docker_available() and not container_image_present()
    reset_docker_probes()

    def no_image(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(cmd, 0 if cmd[1] == "version" else 1, b"", b"")

    monkeypatch.setattr(executor.subprocess, "run", no_image)
    assert docker_available() and not container_image_present()
