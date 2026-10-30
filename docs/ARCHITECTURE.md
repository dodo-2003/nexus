# Architecture

How the pieces fit. Read `PROPOSAL.md` first for *why* each module exists; this page is about
*where* each one lives and *how* they talk to each other. The ADRs in `adr/` record the
reasoning behind the main choices.

## System diagram

```mermaid
flowchart TD
    subgraph Web["frontend/ (React + Vite)"]
        UI[Pages: Dashboard, Hardware, Tasks, Datasets,<br/>Training, Adapters, Playground, Understudy,<br/>Sandbox & Policy, Settings]
    end

    subgraph API["backend/ (FastAPI)"]
        R1["/api/v1/* REST routers (one per module)"]
        R2["/v1/chat/completions (OpenAI-compatible)"]
        R3["/proxy/v1/* (Understudy capture proxy)"]
        JOBS["core/jobs.py: job runner + SSE events"]
        M1[m1_autopilot]
        M2[m2_acquisition]
        M3[m3_synthetic]
        M4[m4_training]
        M5[m5_registry: adapter registry + runtime]
        M6[m6_dispatcher]
        M7[m7_privacy]
        M8[m8_evaluation]
        M9[m9_sandbox: policy + audit]
    end

    subgraph ML["backend/nexus/ml/backends"]
        MLX[mlx]
        TORCH[torch]
        MOCK[mock]
    end

    DB[(SQLite via SQLAlchemy<br/>data/nexus.db)]
    CLOUD[(Cloud model<br/>escalation only)]
    UP[(User's existing paid API)]

    UI -->|fetch, SSE| R1
    UI --> R2
    R1 --> M1 & M2 & M3 & M4 & M5 & M8 & M9
    R2 --> M6
    M6 -->|specialist / generalist| M5
    M6 -->|escalate| M7 --> CLOUD
    R3 -->|forward| UP
    R3 -->|record if capture on| M2
    M3 & M4 & M8 -->|long jobs| JOBS
    M4 & M5 & M3 --> ML
    M1 -->|selects| ML
    M1 & M2 & M3 & M4 & M5 & M6 & M7 & M8 & M9 --> DB
```

Data flows downward: acquisition (M2) feeds synthesis (M3), which feeds training (M4), which
produces adapters for the registry (M5). At serving time the dispatcher (M6) makes the three-way
decision and nothing reaches the cloud without passing the privacy firewall (M7). M1 runs first
on startup and picks the backend and model that fit the machine.

## Startup sequence

```mermaid
sequenceDiagram
    participant U as uvicorn
    participant A as main.create_app
    participant DB as db.engine
    participant M1 as m1_autopilot
    participant SEL as ml.backends.select
    participant RT as m5_registry.runtime
    U->>A: lifespan start
    A->>DB: init_db() (Alembic upgrade head)
    A->>M1: profile() -> HardwareProfile (tier, memory, GPU)
    A->>SEL: pick_backend(settings.backend, profile)
    SEL-->>A: mlx | torch | mock instance
    A->>RT: load_base(model_id from catalog or settings)
    RT-->>A: resident base loaded (or deferred if load_model_on_startup=false)
    A-->>U: ready; GET /api/v1/health reports all of it
```

## Request flow for `POST /v1/chat/completions` (M6 + M7)

```mermaid
sequenceDiagram
    participant C as Client
    participant O as api.openai_compat
    participant D as m6_dispatcher.service
    participant R as m5_registry.runtime
    participant P as m7_privacy.service
    participant X as cloud client
    C->>O: messages, model=auto
    O->>D: dispatch(request)
    D->>D: task classifier (TF-IDF + logistic regression) -> task, score
    alt task match above threshold
        D->>R: generate with that task's active adapter
        R-->>D: text + mean log-prob
        alt confidence above gate or hard_local
            D-->>O: route=specialist
        else low confidence and budget left
            D->>P: redact(prompt) -> placeholders
            P->>X: redacted prompt
            X-->>P: answer with placeholders
            P-->>D: rehydrate(answer)
            D-->>O: route=cloud, redaction_count
        end
    else no task match
        D->>R: generate with no adapter
        D-->>O: route=generalist
    end
    O->>O: write `requests` row
    O-->>C: OpenAI-shaped response + x-nexus extension
```

## Three ML backends behind two Protocols

`ml/backends/base.py` defines `InferenceBackend` (load base, load/unload adapter, generate with
per-token log-probabilities) and `TrainingBackend` (train from JSONL to an adapter directory with
a progress callback). The three implementations:

| Backend | Where | Training | Precision | Used for |
|---|---|---|---|---|
| `mlx` | Apple Silicon | `mlx_lm.lora` on a `-4bit` base: real QLoRA | 4-bit base, fp16 adapters | Real runs on Macs; the thesis numbers |
| `torch` | any OS, CPU or CUDA | PEFT LoRA on a bf16/fp32 base: plain LoRA | bf16 where supported, else fp32 | Teammates on Windows/Linux; Linux CI; the cloud demo |
| `mock` | anywhere | sleeps and emits fake loss; writes a stub adapter | n/a | Tests, CI, and a fallback when nothing is installed |

**Honest note on QLoRA vs LoRA.** QLoRA proper means LoRA on a 4-bit quantised base. That is what
`mlx-lm` does. On CPU, 4-bit training needs `bitsandbytes`, which is CUDA-only in practice, so
the `torch` backend does plain LoRA on a bf16/fp32 base. Every training run records its backend
and precision, and the dashboard labels runs with both. The QLoRA claim is tested on the Mac path.

**Hot-swapping on MLX.** `mlx_lm.tuner.utils.load_adapters(model, path)` wraps the base's linear
layers with LoRA layers; `remove_lora_layers(model)` unwraps them. A swap is unwrap + wrap and
touches only the adapter matrices. If the installed `mlx-lm` lacks `remove_lora_layers`, the
runtime reloads with `adapter_path` and records the slower latency. Either way it is measured.

**Confidence v0.** Mean token log-probability of the local answer, thresholded. It is the "naive"
signal the literature says can fail; it exists so P7 has a baseline to beat.

## Long-running jobs without Redis (ADR 0004)

`core/jobs.py` keeps a `jobs` table and an in-process `JobRunner`. Synthesis (M3) and
evaluation (M8) run as `asyncio` tasks in a thread; training (M4) runs in a **subprocess**
(`python -m nexus.modules.m4_training.worker --run-id ...`) so the API process stays clean and
the run can be killed. Progress goes to the `jobs` row; `core/events.py` turns row updates into
Server-Sent Events on `/api/v1/jobs/{id}/events`.

## Repository layout

See the tree in `NEXUS-SANDBOX-PLAN.md` section 4.2 (the plan this repo was built from) and
`CODE-TOUR.md` for a guided walk. Short version:

```
backend/nexus/{main,config}.py      app factory, settings
backend/nexus/db/                   engine, base, models/, migrations/
backend/nexus/core/                 jobs, events, errors, security
backend/nexus/ml/                   backends/{base,mlx,torch,mock,select}.py, catalog.py, prompts.py
backend/nexus/api/                  router.py, openai_compat.py, proxy.py, events.py
backend/nexus/modules/m{1..9}_*/    README, schemas, service, router, tests
frontend/src/                       main, App, routes, api/, pages/, components/, lib/, test/
docs/                               this folder
```

## Deployment shapes

- **Developer laptop:** `make dev`; API on :8000, Vite on :5173 proxying `/api`, `/v1`, `/proxy`.
- **docker-compose:** `api` (torch backend) + `web` (nginx serving the build and proxying).
- **Public demo (free, always on):** an Oracle Cloud Always Free ARM server runs one container
  (`deploy/server/`: API and React build on `127.0.0.1:8100`, `torch` backend on SmolLM2-135M,
  persistent `/opt/nexus/data`, code execution off, demo key), published by Tailscale Funnel at
  a fixed HTTPS address (ADR 0009). `make oracle-deploy` copies the code from a team Mac.
- **Presentations:** a team Mac runs `make demo-mac` with the real MLX backend, published the
  same way while it is on (ADR 0008). Paid always-on alternatives: a Hugging Face Docker Space
  (needs PRO, ADR 0007) or Fly.io plus Cloudflare Pages (ADR 0006).
- **Codespaces:** `.devcontainer/` gives friends the full dev setup in a browser tab.
