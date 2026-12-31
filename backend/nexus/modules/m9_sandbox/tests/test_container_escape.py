"""M9 container escapes against real Docker; opt in with NEXUS_TEST_DOCKER=1 (make test-docker)."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from typing import Any

import pytest

from nexus.modules.m9_sandbox import executor
from nexus.modules.m9_sandbox.executor import (
    CONTAINER_IMAGE,
    ExecutionResult,
    container_image_present,
    docker_available,
    execute_in_container,
    reset_docker_probes,
)

# Read at import, but only the environment: Docker itself is probed in the fixture below, so
# collection never waits on a docker CLI and ordinary `make check` runs never start containers.
pytestmark = pytest.mark.skipif(
    os.environ.get("NEXUS_TEST_DOCKER") != "1",
    reason="real-Docker escape tests are opt-in: NEXUS_TEST_DOCKER=1 (make test-docker)",
)

NETWORK_UNREACHABLE = "Network is unreachable"  # ENETUNREACH: --network none has no route
# `docker run`'s own failure codes (125: docker failed, 126: cannot run, 127: not found). The
# executor raises SandboxUnavailableError for those (no start marker), so none of these tests
# should ever see them as the code's exit code.
DOCKER_RUN_ERROR_CODES = frozenset({125, 126, 127})


@pytest.fixture(scope="module", autouse=True)
def _pinned_image() -> None:
    """Skip unless Docker answers and the pinned image is there or can be pulled (--pull never)."""
    if not docker_available():
        pytest.skip("Docker is not available (no CLI, or the daemon did not answer in 2 s)")
    if container_image_present(CONTAINER_IMAGE):
        return  # already pulled (make sandbox-image): no network needed
    try:
        pull = subprocess.run(
            ["docker", "pull", CONTAINER_IMAGE],
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        pytest.skip(f"could not pull {CONTAINER_IMAGE}: {exc}")
    if pull.returncode != 0:
        pytest.skip(f"could not pull {CONTAINER_IMAGE}: {pull.stderr.strip()[-300:]}")
    reset_docker_probes()  # the cached "image missing" answer is stale now


def assert_ran_in_container(result: ExecutionResult) -> None:
    """Docker itself did not fail: the user's code started inside the container."""
    assert result.isolation == "container"
    assert not result.stderr.startswith("docker:"), result.stderr
    assert result.exit_code not in DOCKER_RUN_ERROR_CODES, result.stderr


def test_container_runs_basic_python() -> None:
    result = execute_in_container("import os\nprint('hello from the box', os.getuid())")
    assert_ran_in_container(result)
    assert result.exit_code == 0
    assert result.stdout.startswith("hello from the box 65534")  # nobody


def test_container_blocks_network() -> None:
    result = execute_in_container(
        "import socket\nsocket.create_connection(('1.1.1.1', 80), timeout=3)"
    )
    assert_ran_in_container(result)
    assert result.exit_code != 0 and NETWORK_UNREACHABLE in result.stderr


def test_container_blocks_low_level_socket() -> None:
    # The subprocess sandbox cannot block _socket; the container's --network none does.
    result = execute_in_container(
        "import _socket\ns = _socket.socket()\ns.connect(('1.1.1.1', 80))"
    )
    assert_ran_in_container(result)
    assert result.exit_code != 0 and NETWORK_UNREACHABLE in result.stderr


def test_container_blocks_a_spawned_process() -> None:
    # The image has no curl, so spawn a program it does have: the network is gone for children
    # too, not only for this interpreter.
    result = execute_in_container(
        "import subprocess, sys\n"
        "subprocess.run([sys.executable, '-c', 'import socket; "
        'socket.create_connection(("1.1.1.1", 80), timeout=3)\'], check=True)'
    )
    assert_ran_in_container(result)
    assert result.exit_code != 0
    assert NETWORK_UNREACHABLE in result.stderr and "CalledProcessError" in result.stderr


def test_container_contains_fork_bomb() -> None:
    result = execute_in_container("import os\nwhile True:\n    os.fork()", timeout_s=15)
    assert_ran_in_container(result)
    # --pids-limit makes fork fail fast; the run ends on its own, well before the time limit.
    assert not result.timed_out
    assert result.exit_code != 0 and "BlockingIOError" in result.stderr


def test_container_root_filesystem_is_read_only() -> None:
    # /var/tmp is world-writable in the image, so only --read-only can stop this write.
    result = execute_in_container("open('/var/tmp/x', 'w').write('x')")
    assert_ran_in_container(result)
    assert result.exit_code != 0 and "Read-only file system" in result.stderr


def test_container_allows_tmp_write() -> None:
    result = execute_in_container("open('/tmp/ok.txt', 'w').write('x')\nprint('wrote tmp')")
    assert_ran_in_container(result)
    assert result.exit_code == 0 and "wrote tmp" in result.stdout


def test_container_memory_cap() -> None:
    # Touch every byte (bytes * n fills memory) so the pages really count against the cap.
    result = execute_in_container("x = b'x' * (256 * 1024 * 1024)\nprint(len(x))", memory_mb=128)
    assert_ran_in_container(result)
    assert not result.timed_out
    assert result.exit_code == 137 or "MemoryError" in result.stderr, result.stderr


def test_container_time_limit_ends_the_container(monkeypatch: pytest.MonkeyPatch) -> None:
    names: list[str] = []
    real_run_capped: Callable[..., Any] = executor._run_capped

    def spy(cmd: list[str], **kwargs: Any) -> Any:
        names.append(cmd[cmd.index("--name") + 1])
        return real_run_capped(cmd, **kwargs)

    monkeypatch.setattr(executor, "_run_capped", spy)
    result = execute_in_container("while True:\n    pass", timeout_s=2)
    assert_ran_in_container(result)
    assert result.timed_out and result.exit_code is None
    assert result.duration_ms < (2 + executor.STARTUP_GRACE_S) * 1000  # not the host backstop
    leftover = subprocess.run(
        ["docker", "ps", "-aq", "--filter", f"name={names[0]}"],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    assert leftover.stdout.strip() == ""  # ended and removed (--rm), nothing left running
