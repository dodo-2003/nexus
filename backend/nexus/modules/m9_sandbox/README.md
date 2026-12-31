# M9 Sandbox, Policy Layer and Audit

**Owner:** Hussain Gillani (secondary: Tajammul Iqbal)
**Status:** v0 (Phase 6) plus the P9 container executor. Two executors: a Docker container
(no network, read-only root, memory cap without swap, process cap, no capabilities, `nobody`,
pinned image, time limit inside the container) and the v0 subprocess (Python only, no
`socket.*`, stripped environment, temp directory, timeout, CPU cap). `NEXUS_SANDBOX_ISOLATION`
picks one, and every result and audit row says which ran. Output is capped at 64 KB per stream
without buffering the rest. Study / Lab policies with one active, and a SHA-256 hash-chained
audit log with verification. **Missing for v1 (P9):** the escape tests have not yet been run
against a real Docker daemon (see below), an ADR on how a deployed API reaches Docker (the
API's own image, `backend/Dockerfile`, has no docker CLI and compose mounts no Docker socket, so
a containerised API uses the subprocess), per-user actors and instructor access, the over-refusal evaluation on coursework queries, and safety-drift
measurement after fine-tuning.
**Proposal section:** "M9 - Sandbox, Policy Layer and Audit"

## What this module does

- **Policies** (`PolicyService`): `Study Mode` (active by default; `allow_code_execution:
  false`) and `Lab Mode` (execution on, Python only, 30 s cap, `network: none`). Activating,
  creating or editing a policy writes an audit row.
- **Sandbox** (`SandboxService.execute`): in Study Mode the request is refused with a clear
  message *and audited*; in Lab Mode the code runs in the executor that
  `NEXUS_SANDBOX_ISOLATION` picks (below), the response carries `isolation`, and the
  `sandbox.execute` audit row records it. stdout and stderr are capped at 64 KB each: two
  reader threads keep the first 64 KB and throw the rest away, so printing gigabytes cannot
  fill the API's memory.
- **Host switch** (`NEXUS_SANDBOX_EXECUTION`): when false, every run is refused and audited
  whatever the policy says, and `/api/v1/health` reports it so the page greys out Run. The
  public Mac demo sets it, because the v0 sandbox runs code on the host machine.
- **Audit** (`AuditService`): `hash = sha256(seq, actor, action, payload, created_at,
  prev_hash)`; `verify` recomputes every hash from the first row and reports the first bad
  `seq`. A test edits a row directly in SQL and checks that verification catches it.

## Isolation levels

| `NEXUS_SANDBOX_ISOLATION` | What runs the code |
|---|---|
| `auto` (default) | The container when `docker version` answers within 2 s and the image is in the local store (`docker image inspect`); otherwise the subprocess. Both checks are cached for the life of the process. If a container run fails because of Docker itself (`SandboxUnavailableError`), the run falls back to the subprocess, a warning is logged and the cache is reset. |
| `container` | Always the container. If Docker cannot run it, the API answers 503 `sandbox_unavailable` and audits `sandbox.unavailable`; it never falls back. |
| `subprocess` | Always the subprocess (the test suite pins this, so CI and Macs with Docker running behave the same). |

**Container** (`execute_in_container`): `docker run --rm -i --name nexus-sbx-<uuid> --pull never
--log-driver none --network none --read-only --tmpfs /tmp:rw,mode=1777,size=64m --memory 256m
--memory-swap 256m --cpus 0.5 --pids-limit 64 --cap-drop ALL --security-opt no-new-privileges
--user nobody <image> timeout -s KILL <timeout_s> python -I -S -c <bootstrap>`. The code goes
over stdin, so nothing on the host is mounted.

- **Image:** `python:3.12-slim` pinned by its OCI index digest (`CONTAINER_IMAGE`). Runs never
  pull, so run `make sandbox-image` once; `NEXUS_SANDBOX_IMAGE` overrides the image.
- **Time limit:** coreutils `timeout` enforces `timeout_s` inside the container, so it ends even
  if the API dies. The host waits `timeout_s + 20 s` (start-up grace) and then runs
  `docker kill <name>`; `--rm` removes it. Exit 137 after the limit is reported as `timed_out`;
  exit 137 before it means the memory cap, and stderr says so.
- **Docker's own failures** raise `SandboxUnavailableError` instead of being shown as the
  code's exit code. The bootstrap writes a start marker to stderr before the code runs, so any
  run that ends before the marker counts as Docker's failure, whatever the exit code: older
  CLIs exit 125/126/127, while current ones (29.x) exit 1 with no `docker:` prefix when the
  daemon is down. Code that prints `docker: ...` and exits 125 is still treated as its own
  result, so it cannot push `auto` onto the weaker subprocess. `detail.reason` is one of
  `docker_cli_missing`, `daemon_unreachable`, `image_missing`, `container_start_timeout`
  (the host backstop fired before the marker) or `docker_error` (anything else, such as a
  rejected flag). The API answers with a fixed message for each reason. Docker's own stderr
  only goes to the API log, because it can name host paths (on a Mac the daemon socket is
  under the user's home directory).
- **`/dev/shm`** is still writable: Docker gives every container its own small tmpfs there. It
  lives inside the container, counts against the memory cap and disappears with the container,
  so it is not a way out; only `/tmp` and `/dev/shm` are writable.

**Subprocess** (`execute`), the honest limits: it stops accidents and casual misuse, not a
determined adversary. It runs on the API's own machine as the API's user. Only the high-level
`socket` functions are replaced, so `import _socket` or spawning `curl` reaches the network.
The filesystem is not read-only (the code can read and write wherever the API user can). The
memory cap (`RLIMIT_AS`) only works on Linux, and on timeout only the direct child is killed.
Keep `NEXUS_SANDBOX_EXECUTION=false` on anything public.

## Escape tests (real Docker)

`tests/test_container_escape.py` starts real containers and checks each limit by its specific
error: `Network is unreachable` for `socket`, `_socket` and a spawned `python -c`; `Read-only file
system` for a write to `/var/tmp`; `BlockingIOError` (and no timeout) for a fork bomb; exit 137
or `MemoryError` for allocating twice the memory cap; and a `while True` loop that times out
after 2 s and leaves no container behind. A helper checks Docker itself did not fail, so a
broken Docker can never look like a blocked escape. The suite is opt-in, so plain `make test`
never starts containers:

```bash
make sandbox-image   # once: pull the pinned image
make test-docker     # NEXUS_TEST_DOCKER=1 pytest .../test_container_escape.py
```

They use the pinned image if it is already there (so an offline machine works after
`make sandbox-image`), pull it otherwise, and skip when Docker is not available or the pull
fails. **These tests have not been run yet.** They were written and checked by reading them on
a Mac with the Docker daemon stopped; run `make test-docker` on a machine with Docker before
relying on the results. The rest of the executor (every flag, the time limits, the kill by
name, the OOM note, Docker failures and what the client sees of them, the output cap on both
executors and the executor choice) is covered by mocked tests that run everywhere
(`tests/test_executor.py`, `tests/test_isolation.py`).

## Files

| File | Role |
|---|---|
| `executor.py` | `execute` and `execute_in_container(code, language, timeout_s)` → `ExecutionResult` (with `isolation`); `_run_capped`; `docker_available`, `container_image_present` |
| `service.py` | `PolicyService`, `AuditService` (`append`, `verify`), `SandboxService` (picks the executor) |
| `schemas.py` | `ExecuteIn/Out`, `PolicyIn/Patch/Out`, `AuditRowOut`, `AuditVerifyOut` |
| `router.py` | `POST /api/v1/sandbox/execute`, `GET/POST/PATCH /api/v1/policies`, `POST .../{id}/activate`, `GET /api/v1/audit`, `GET /api/v1/audit/verify` |
| `tests/test_sandbox.py` | Refusal in Study Mode, execution and timeout in Lab Mode, no network, tamper detection |
| `tests/test_executor.py` | Mocked executors: container flags, time limits, kill by name, OOM, Docker failures (fixed messages, no Docker text), the output cap on both executors |
| `tests/test_isolation.py` | Executor choice per `NEXUS_SANDBOX_ISOLATION`, fallback, `isolation` in the response and audit, the 503 body |
| `tests/test_container_escape.py` | Real-Docker escape tests (opt-in: `make test-docker`) |

## Learning notes

- **What a hash chain proves.** Each row's hash depends on the previous row's hash. Change or
  delete any row and every later hash stops matching, so an instructor can check that the log
  they see is the log that was written. It does not stop an attacker with write access from
  rewriting *everything*; anchoring the head hash elsewhere (a printout, a signed message)
  closes that gap.
- **Why Study Mode is the default.** The proposal's policy layer exists so an institution
  configures capability explicitly. Defaulting to the restrictive mode means nothing runs until
  someone decides it should.
