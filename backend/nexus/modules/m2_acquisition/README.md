# M2 Dual-mode Data Acquisition

**Owner:** Hussain Gillani (secondary: Sana Usman Wain)
**Status:** v0 for tasks, Blueprint Mode (Phase 3) and Understudy Mode (Phase 6).
**Missing for v1:** a richer questionnaire UI with per-step validation, example quality hints
while typing, CSV column mapping, and for Understudy: the "parity proof" that compares the
local specialist against the captured provider answers before suggesting the switch (P6).
**Proposal section:** "M2 - Dual-mode data acquisition"

## What this module does

- **Tasks** (`TaskService`): create / list / get / patch / delete, plus example intake from
  JSON, JSONL or CSV (`parse_upload` accepts `input,output`, `prompt,completion`,
  `text,label` and `question,answer` column names).
- **The held-out rule**: every batch of real examples (`source` user or captured) reserves
  20 % (at least 2, never all) as `held_out` **at import time**, chosen by a stable hash of
  the input so the choice is reproducible and ignores labels (`held_out_count`,
  `choose_held_out`). M3 never reads that split; M8 only reads that split.
- **Blueprint Mode** (`BlueprintCompiler`): the questionnaire (objective, input and output
  shape, labels or fields, tone, format rules, edge cases, 5 to 20 examples) is compiled into
  `Task.spec` with a `system_prompt` for the specialist and a `generation_prompt` for the M3
  teacher. `POST /api/v1/tasks/blueprint` does the whole thing in one call.

- **Understudy Mode** (`nexus/api/proxy.py` + `understudy.py`): point an app at
  `http://localhost:8000/proxy/v1`; requests go to `understudy_upstream_base_url` with the
  caller's `Authorization` header (or the stored key); responses stream back. When
  `understudy_capture_enabled` is on, each chat completion is stored in `captured_traffic`
  (request, response, tokens, cost). The UI shows a red "recording" badge while it is on.
  Captures can be inspected, redacted (M7 placeholders, in place), deleted, and promoted to a
  task's examples with `source=captured` (the held-out rule applies).

## Files

| File | Role |
|---|---|
| `schemas.py` | `TaskIn`, `TaskPatch`, `TaskOut`, `ExampleIn/Out`, `ExamplesImportOut`, `BlueprintIn/Out` |
| `service.py` | `TaskService`, `BlueprintCompiler`, `parse_upload`, `held_out_count`, `choose_held_out` |
| `router.py` | `/api/v1/tasks` CRUD, `/examples` (JSON and upload), `/blueprint` |
| `understudy.py`, `understudy_schemas.py`, `understudy_router.py` | Captures: record, list, get, redact, delete, promote; `/api/v1/understudy/*` |
| `../../api/proxy.py` | `/proxy/v1/*` pass-through with streaming and capture |
| `tests/` | Held-out reservation, upload parsing, compiler, API round trips |

## Learning notes

- **Why 20 % held out, chosen by hash.** A random choice would differ per machine and run; the
  last-N rule would hold out one label if the upload is sorted. A hash of the input text is
  deterministic and label-blind.
- **Why a slug.** `support-ticket-classifier` is the adapter name, the directory name under
  `data/adapters/` and the `model` you send to `/v1/chat/completions`. Slugs are unique.
- **Why examples are soft-deleted.** Provenance matters for the thesis: a dataset's health
  report should still be explainable after someone cleans up examples.
