# M5 Adapter Registry and Multi-Adapter Runtime

**Owner:** Sana Usman Wain (secondary: Tajammul Iqbal)
**Status:** stub (package exists, implementation lands in Phase 2)
**Proposal section:** "M5 Adapter Registry and Multi-Adapter Runtime" under *Project development methodology / architecture*

## What this module does

Keeps one quantised base model resident, hot-swaps adapters per request, measures swap latency, and stores adapter metadata with import and export.

## Files

| File | Role |
|---|---|
| `schemas.py` | Pydantic models named `<Thing>In` / `<Thing>Out` (request and response shapes) |
| `service.py` | The logic, as a plain class that takes its dependencies in `__init__` |
| `router.py` | FastAPI routes; only translates HTTP to service calls |
| `tests/` | pytest tests; the mock backend is the default fixture |

## What exists today, and what is missing

This package is a documented placeholder created in Phase 0. The implementation arrives in
Phase 2 of the build plan (`NEXUS-SANDBOX-PLAN.md`, section 7). Until then the module
has no routes and no service.

## Learning notes

(Filled in with the implementation: the concepts a student meets here for the first time.)
