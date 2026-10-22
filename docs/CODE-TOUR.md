# Code tour: the golden path, file by file

The golden path (plan section 5) is the one end-to-end slice that must always work: profile the
machine, create a task, synthesise data, train an adapter, register it, serve a request through
the dispatcher with redaction, evaluate, and govern. This page follows it through the code with
links. `backend/scripts/golden_path.py` automates the same steps against a live API.

*Phase 0: the shell exists; the steps below are filled in as each phase lands. Links to files
that do not exist yet are marked (Phase N).*

## 0. The shell

- [`backend/nexus/main.py`](../backend/nexus/main.py): `create_app()` builds the FastAPI app and
  runs the startup sequence in `lifespan`.
- [`backend/nexus/config.py`](../backend/nexus/config.py): every `NEXUS_*` setting, documented.
- [`backend/nexus/api/router.py`](../backend/nexus/api/router.py): where every router is mounted;
  the health endpoint lives here.
- [`frontend/src/main.tsx`](../frontend/src/main.tsx) → [`routes.tsx`](../frontend/src/routes.tsx)
  → [`App.tsx`](../frontend/src/App.tsx): React root, one entry per page, the sidebar shell.
- [`frontend/src/api/client.ts`](../frontend/src/api/client.ts): the typed client; the types in
  `schema.d.ts` are generated from the backend by `make types`.

### Under the shell (Phase 1)

- [`backend/nexus/db/base.py`](../backend/nexus/db/base.py) and
  [`db/models/`](../backend/nexus/db/models/): every table, one file per group;
  [`db/engine.py`](../backend/nexus/db/engine.py) runs the Alembic migrations at startup.
- [`backend/nexus/core/jobs.py`](../backend/nexus/core/jobs.py): the job runner (threads for
  short jobs, a subprocess for training); [`core/events.py`](../backend/nexus/core/events.py)
  fans progress out to [`api/events.py`](../backend/nexus/api/events.py), the SSE endpoint.
- [`backend/nexus/core/errors.py`](../backend/nexus/core/errors.py): every error has a stable
  `code`; [`core/security.py`](../backend/nexus/core/security.py): the demo API-key gate.
- [`backend/nexus/ml/backends/base.py`](../backend/nexus/ml/backends/base.py): the two
  Protocols; [`mock_backend.py`](../backend/nexus/ml/backends/mock_backend.py): the test double
  (read its docstring for the deliberate "loses sometimes" rule);
  [`select.py`](../backend/nexus/ml/backends/select.py): picks mlx / torch / mock.
- [`backend/nexus/ml/catalog.py`](../backend/nexus/ml/catalog.py): the base-model catalogue
  with licences and memory estimates.
- [`backend/nexus/modules/m5_registry/runtime.py`](../backend/nexus/modules/m5_registry/runtime.py):
  the resident base model and adapter swaps (with timing).
- [`backend/nexus/api/openai_compat.py`](../backend/nexus/api/openai_compat.py): the
  OpenAI-shaped endpoint; in Phase 1 it passes straight to the runtime's generalist.

## 1. Start (M1 + M5) — Phase 2
## 2. Create a task (M2 Blueprint) — Phase 3
## 3. Synthesise (M3) — Phase 3
## 4. Train (M4) — Phase 4
## 5. Register (M5) — Phase 4
## 6. Serve (M6 + M7) — Phase 5
## 7. Evaluate (M8) — Phase 6
## 8. Govern (M9) — Phase 6
