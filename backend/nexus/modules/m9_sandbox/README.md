# M9 Sandbox, Policy Layer and Audit

**Owner:** Hussain Gillani (secondary: Tajammul Iqbal)
**Status:** v0 (Phase 6). Subprocess executor (Python only, no sockets, stripped environment,
temp directory, timeout, CPU cap, output cap), Study / Lab policies with one active, and a
SHA-256 hash-chained audit log with verification. **Missing for v1 (P9):** real isolation (a
VM or container with no network namespace; the subprocess can be escaped by importing
`_socket` or spawning `curl`), per-user actors and instructor access, the over-refusal
evaluation on coursework queries, and safety-drift measurement after fine-tuning.
**Proposal section:** "M9 - Sandbox, Policy Layer and Audit"

## What this module does

- **Policies** (`PolicyService`): `Study Mode` (active by default; `allow_code_execution:
  false`) and `Lab Mode` (execution on, Python only, 30 s cap, `network: none`). Activating,
  creating or editing a policy writes an audit row.
- **Sandbox** (`SandboxService.execute` → `executor.execute`): in Study Mode the request is
  refused with a clear message *and audited*; in Lab Mode the code runs in a child Python
  started with `-I -S` after a bootstrap that replaces `socket.*` with a function that raises,
  empties the environment and sets CPU / memory limits. stdout and stderr are capped at 64 KB.
- **Host switch** (`NEXUS_SANDBOX_EXECUTION`): when false, every run is refused and audited
  whatever the policy says, and `/api/v1/health` reports it so the page greys out Run. The
  public Mac demo sets it, because the v0 sandbox runs code on the host machine.
- **Audit** (`AuditService`): `hash = sha256(seq, actor, action, payload, created_at,
  prev_hash)`; `verify` recomputes every hash from the first row and reports the first bad
  `seq`. A test edits a row directly in SQL and checks that verification catches it.

## Files

| File | Role |
|---|---|
| `executor.py` | `execute(code, language, timeout_s)` → `ExecutionResult` |
| `service.py` | `PolicyService`, `AuditService` (`append`, `verify`), `SandboxService` |
| `schemas.py` | `ExecuteIn/Out`, `PolicyIn/Patch/Out`, `AuditRowOut`, `AuditVerifyOut` |
| `router.py` | `POST /api/v1/sandbox/execute`, `GET/POST/PATCH /api/v1/policies`, `POST .../{id}/activate`, `GET /api/v1/audit`, `GET /api/v1/audit/verify` |
| `tests/` | Refusal in Study Mode, execution and timeout in Lab Mode, no network, tamper detection |

## Learning notes

- **What a hash chain proves.** Each row's hash depends on the previous row's hash. Change or
  delete any row and every later hash stops matching, so an instructor can check that the log
  they see is the log that was written. It does not stop an attacker with write access from
  rewriting *everything*; anchoring the head hash elsewhere (a printout, a signed message)
  closes that gap.
- **Why Study Mode is the default.** The proposal's policy layer exists so an institution
  configures capability explicitly. Defaulting to the restrictive mode means nothing runs until
  someone decides it should.
