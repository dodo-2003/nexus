# M9 Sandbox, Policy Layer and Audit

**Owner:** Hussain Gillani (secondary: Tajammul Iqbal)
**Status:** stub (package exists, implementation lands in Phase 6)
**Proposal section:** "M9 Sandbox, Policy Layer and Audit" under *Project development methodology / architecture*

## What this module does

Executes model-generated code in a constrained subprocess, applies an institutional policy (Study / Lab), and writes a hash-chained audit log that can be verified.

## Files

| File | Role |
|---|---|
| `schemas.py` | Pydantic models named `<Thing>In` / `<Thing>Out` (request and response shapes) |
| `service.py` | The logic, as a plain class that takes its dependencies in `__init__` |
| `router.py` | FastAPI routes; only translates HTTP to service calls |
| `tests/` | pytest tests; the mock backend is the default fixture |

## What exists today, and what is missing

This package is a documented placeholder created in Phase 0. The implementation arrives in
Phase 6 of the build plan (`NEXUS-SANDBOX-PLAN.md`, section 7). Until then the module
has no routes and no service.

## Learning notes

(Filled in with the implementation: the concepts a student meets here for the first time.)
