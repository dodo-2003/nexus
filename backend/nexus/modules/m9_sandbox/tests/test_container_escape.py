"""M9 container sandbox: prove the Docker isolation blocks real escapes (the P9 upgrade).

These run only where Docker is available; elsewhere they skip. The subprocess sandbox cannot
block ``_socket`` or a spawned ``curl`` -- the container's ``--network none`` does, which is the
whole reason the container exists.
"""

import subprocess

import pytest

from nexus.modules.m9_sandbox.executor import (
    CONTAINER_IMAGE,
    docker_available,
    execute_in_container,
)

pytestmark = pytest.mark.skipif(not docker_available(), reason="Docker is not available")


@pytest.fixture(scope="module", autouse=True)
def _ensure_image():
    """Pull the sandbox base image once so a per-run timeout never includes the download."""
    subprocess.run(
        ["docker", "pull", CONTAINER_IMAGE], capture_output=True, timeout=300, check=False
    )


def test_container_runs_basic_python():
    result = execute_in_container("print('hello from the box')")
    assert result.isolation == "container"
    assert result.exit_code == 0
    assert "hello from the box" in result.stdout


def test_container_blocks_network():
    result = execute_in_container(
        "import socket\nsocket.create_connection(('1.1.1.1', 80), timeout=3)"
    )
    assert result.exit_code != 0  # --network none: there is no route out


def test_container_blocks_low_level_socket():
    # The subprocess sandbox cannot block _socket; the container's --network none does.
    result = execute_in_container(
        "import _socket\ns = _socket.socket()\ns.connect(('1.1.1.1', 80))"
    )
    assert result.exit_code != 0


def test_container_blocks_spawned_curl():
    result = execute_in_container(
        "import subprocess\nsubprocess.run(['curl', 'http://1.1.1.1'], check=True)"
    )
    assert result.exit_code != 0  # curl is absent and there is no network anyway


def test_container_contains_fork_bomb():
    result = execute_in_container("import os\nwhile True:\n    os.fork()", timeout_s=15)
    assert result.timed_out or result.exit_code != 0  # --pids-limit caps it; the host is untouched


def test_container_blocks_write_outside_tmp():
    result = execute_in_container("open('/escape.txt', 'w').write('x')")
    assert result.exit_code != 0  # --read-only root filesystem


def test_container_allows_tmp_write():
    result = execute_in_container("open('/tmp/ok.txt', 'w').write('x')\nprint('wrote tmp')")
    assert result.exit_code == 0 and "wrote tmp" in result.stdout
