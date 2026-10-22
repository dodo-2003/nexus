"""Seed the demo so the dashboard looks alive on first open.

A sample task, a dataset, a trained adapter, an evaluation, the default policies, and a
fortnight of labelled request-log rows.

What this file does: runs the golden path in-process (task via the Blueprint compiler,
synthesis with the mock template teacher, a real training run on the server's backend
through the worker, an evaluation), then inserts 200 request rows spread over 14 days with
``backend="seed"`` so the dashboard can label them as demo data, plus the default policies
and a few audit rows.
Proposal: plan section 6 ("seeded data so the dashboard looks alive") and the honesty rule.
Connects: ``nexus.main`` starts it as a job when ``NEXUS_SEED_ON_EMPTY=true`` and the
database has no tasks; ``scripts/seed_demo.py`` runs it from the command line.
"""

from __future__ import annotations

import random
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from nexus.config import Settings
from nexus.core.jobs import JobContext, JobRunner
from nexus.db.engine import SessionFactory
from nexus.db.models.serving import RequestLog
from nexus.db.models.tasks import Task
from nexus.db.models.training import TrainingRun
from nexus.ml.backends.mock_backend import MockBackend
from nexus.modules.m2_acquisition.schemas import BlueprintIn, ExampleIn
from nexus.modules.m2_acquisition.service import BlueprintCompiler, TaskService
from nexus.modules.m3_synthetic.schemas import GenerateIn
from nexus.modules.m3_synthetic.service import SyntheticService
from nexus.modules.m4_training.schemas import TrainingRunIn
from nexus.modules.m4_training.service import TrainingService
from nexus.modules.m5_registry.runtime import Runtime
from nexus.modules.m8_evaluation.schemas import EvaluateIn
from nexus.modules.m8_evaluation.service import EvaluationService
from nexus.modules.m9_sandbox.service import AuditService, PolicyService

SUPPORT_EXAMPLES = [
    ("My invoice shows a double charge this month", "billing"),
    ("The app crashes every time I open settings", "bug"),
    ("I cannot log in to my account anymore", "account"),
    ("Could you add a dark mode to the dashboard", "feature"),
    ("My order has not arrived after two weeks", "shipping"),
    ("I want my money back for the broken headphones", "refund"),
    ("How do I export my data to CSV", "howto"),
    ("Your support agent was very helpful, thanks", "feedback"),
]
SEED_BACKEND = "seed"
PREVIEWS = {
    "specialist": [
        "Charged twice for one order",
        "App freezes on the settings page",
        "Reset my password please",
        "Where is my parcel",
        "Refund for a damaged item",
    ],
    "generalist": [
        "Write a haiku about rain",
        "Explain recursion simply",
        "Three names for a bakery",
        "What is a LoRA rank",
    ],
    "cloud": [
        "Draft a formal complaint about a double charge to the vendor",
        "Summarise this long ticket thread about a lost shipment",
    ],
}


def has_tasks(session_factory: SessionFactory) -> bool:
    """True when the database already holds a task (seeding is skipped then)."""
    with session_factory() as session:
        return bool(session.scalar(select(func.count()).select_from(Task)))


def seed_demo(
    ctx: JobContext | None,
    *,
    session_factory: SessionFactory,
    runtime: Runtime,
    runner: JobRunner,
    settings: Settings,
    train_iters: int | None = None,
    request_rows: int = 200,
) -> dict[str, Any]:
    """Run the whole seed. Safe to call from a job thread or a script.

    Args:
        ctx: Job context for progress (``None`` from the CLI).
        session_factory: Opens sessions.
        runtime: The server's runtime (training uses its backend; the teacher is the mock).
        runner: Starts the training worker.
        settings: App settings (data dir, caps).
        train_iters: Override the training iterations (default: the preset, capped).
        request_rows: How many demo request rows to insert.

    Returns:
        A summary dict (task, dataset, run, adapter, evaluation ids and counts).
    """
    job_ctx: Any = _NoopContext() if ctx is None else ctx  # both expose progress/log/cancel

    def progress(fraction: float, message: str) -> None:
        job_ctx.progress(fraction, message)

    # 1. Task (Blueprint) with eight examples; two are held out before anything else.
    with session_factory() as session:
        tasks = TaskService(session)
        task, _ = tasks.create(
            BlueprintCompiler.to_task_in(
                BlueprintIn(
                    name="support-ticket-classifier",
                    objective=(
                        "Classify a customer support message into exactly one of eight categories."
                    ),
                    task_type="classify",
                    input_shape="One to three sentences written by a customer.",
                    output_shape="The category name only, lower-case.",
                    tone="terse",
                    edge_cases=["messages that mention two problems", "very short messages"],
                    examples=[ExampleIn(input=i, output=o) for i, o in SUPPORT_EXAMPLES],
                )
            )
        )
        session.commit()
        task_id, slug = task.id, task.slug
    progress(0.1, "task created")

    # 2. Dataset with the mock template teacher (fast and offline on every backend).
    teacher_runtime = Runtime(MockBackend(step_seconds=0), "mock", "mock-tiny")
    teacher_runtime.ensure_loaded()
    synth = SyntheticService(session_factory, teacher_runtime, settings.data_dir / "datasets")
    body = GenerateIn(task_id=task_id, target_size=60, teacher="local", seed=7)
    job = runner.create("synthesize", body.model_dump())
    result = synth.run(job_ctx, body, job.id)
    runner.finish_inline(job.id, result)  # the job ran here, not on the runner's loop
    dataset_id = result["dataset_id"]
    progress(0.3, "dataset generated")

    # 3. Train on the server's backend via the worker, then wait for it.
    training = TrainingService(
        session_factory,
        settings,
        runtime.backend_name,
        runtime.model_id or runtime.default_model_id,
    )
    run = training.start(
        runner, TrainingRunIn(task_id=task_id, dataset_id=dataset_id, iters=train_iters)
    )
    deadline = time.time() + 1800
    while time.time() < deadline:
        with session_factory() as session:
            row = session.get(TrainingRun, run.id)
            assert row is not None
            if row.status in ("succeeded", "failed", "cancelled"):
                break
        job_ctx.check_cancelled()
        time.sleep(2.0)
    with session_factory() as session:
        row = session.get(TrainingRun, run.id)
        assert row is not None
        if row.status != "succeeded":
            raise RuntimeError(f"seed training {row.status}: {row.error}")
        adapter_id = row.adapter_id
    progress(0.7, "adapter trained and registered")

    # 4. Evaluate base vs adapter on the held-out examples.
    evaluation = EvaluationService(session_factory, runtime, settings.data_dir / "evaluations")
    eval_job = runner.create("evaluate", {"task_id": task_id})
    eval_result = evaluation.run(
        job_ctx,
        EvaluateIn(task_id=task_id, adapter_id=adapter_id),
        eval_job.id,
    )
    runner.finish_inline(eval_job.id, eval_result)
    progress(0.85, "evaluation done")

    # 5. Demo request rows over 14 days, clearly labelled, plus policies and audit rows.
    rng = random.Random(42)
    now = datetime.now(UTC)
    with session_factory() as session:
        for i in range(request_rows):
            route = rng.choices(["specialist", "generalist", "cloud"], weights=[0.68, 0.22, 0.10])[
                0
            ]
            created = now - timedelta(days=rng.uniform(0, 14))
            tokens_in, tokens_out = rng.randint(40, 220), rng.randint(2, 60)
            session.add(
                RequestLog(
                    input_preview=rng.choice(PREVIEWS[route]) + f" #{i + 1}",
                    route=route,
                    task_id=task_id if route == "specialist" else None,
                    adapter_id=adapter_id if route == "specialist" else None,
                    task_match_score=round(rng.uniform(0.6, 0.98), 3)
                    if route == "specialist"
                    else round(rng.uniform(0.0, 0.3), 3),
                    confidence=round(rng.uniform(-0.6, -0.05), 3)
                    if route != "cloud"
                    else round(rng.uniform(-2.5, -1.1), 3),
                    escalated=route == "cloud",
                    escalation_refused=False,
                    redaction_count=rng.choice([0, 0, 1, 2]) if route == "cloud" else 0,
                    leak_count=0,
                    latency_ms=round(rng.uniform(80, 900), 1)
                    if route != "cloud"
                    else round(rng.uniform(600, 2400), 1),
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    cost_usd=round(tokens_in / 1000 * 0.0025 + tokens_out / 1000 * 0.01, 6)
                    if route == "cloud"
                    else 0.0,
                    backend=SEED_BACKEND,
                    model="demo",
                    created_at=created,
                    updated_at=created,
                )
            )
        policies = PolicyService(session)
        policies.ensure_defaults()
        audit = AuditService(session)
        audit.append(
            "seed.demo",
            {
                "task": slug,
                "request_rows": request_rows,
                "note": "demo data inserted by scripts/seed_demo.py",
            },
            actor="seed",
        )
        session.commit()
    progress(1.0, "seed complete")
    return {
        "task_id": task_id,
        "task": slug,
        "dataset_id": dataset_id,
        "run_id": run.id,
        "adapter_id": adapter_id,
        "evaluation": eval_result,
        "request_rows": request_rows,
    }


class _NoopContext:
    """Stands in for a JobContext when seeding from the CLI."""

    def progress(self, fraction: float, message: str = "") -> None:
        """Print instead of publishing."""
        print(f"  {int(fraction * 100):3d}%  {message}")

    def log(self, line: str) -> None:
        """Print."""
        print(f"  {line}")

    def check_cancelled(self) -> None:
        """Never cancelled."""
        return None

    @property
    def cancelled(self) -> bool:
        """Never cancelled."""
        return False
