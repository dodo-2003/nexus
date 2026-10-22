# M2 Dual-mode Data Acquisition

**Owner:** Hussain Gillani (secondary: Sana Usman Wain)
**Status:** stub (package exists, implementation lands in Phase 3 (Blueprint) and Phase 6 (Understudy))
**Proposal section:** "M2 Dual-mode Data Acquisition" under *Project development methodology / architecture*

## What this module does

Two ways to get training data: Understudy Mode records traffic to the user's existing paid API through a local proxy; Blueprint Mode compiles a questionnaire into a task specification.

## Files

| File | Role |
|---|---|
| `schemas.py` | Pydantic models named `<Thing>In` / `<Thing>Out` (request and response shapes) |
| `service.py` | The logic, as a plain class that takes its dependencies in `__init__` |
| `router.py` | FastAPI routes; only translates HTTP to service calls |
| `tests/` | pytest tests; the mock backend is the default fixture |

## What exists today, and what is missing

This package is a documented placeholder created in Phase 0. The implementation arrives in
Phase 3 (Blueprint) and Phase 6 (Understudy) of the build plan (`NEXUS-SANDBOX-PLAN.md`, section 7). Until then the module
has no routes and no service.

## Learning notes

(Filled in with the implementation: the concepts a student meets here for the first time.)
