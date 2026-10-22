"""M8 Evaluation Harness: score base vs adapter (vs cloud) on the held-out set, honestly.

What this file does: an evaluation job reads the task's **held-out** examples (the split M3
never touched), asks each candidate to answer them (base model without an adapter, the
adapter, optionally the cloud through M7 redaction), scores them with task-appropriate
metrics, measures latency, estimates cost per thousand requests, writes a per-example JSONL,
stores one ``evaluations`` row per candidate, and records the adapter's summary (including a
negative delta when the adapter loses).
Proposal: M8 Evaluation Harness and Dashboard.
Connects: ``router.py`` starts jobs; ``dashboard.py`` aggregates the rows; ``m5_registry``
shows ``eval_summary``; ``m7_privacy`` redacts cloud-bound inputs.
"""

from __future__ import annotations

import json
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from nexus.core.errors import InvalidInputError, NotFoundError
from nexus.core.jobs import JobContext, JobRunner
from nexus.core.settings_store import SettingsStore
from nexus.db.engine import SessionFactory
from nexus.db.models.serving import Evaluation
from nexus.db.models.tasks import Task, TaskExample
from nexus.db.models.training import Adapter
from nexus.ml.backends.base import ChatMessage
from nexus.ml.prompts import task_system_prompt
from nexus.modules.m5_registry.runtime import Runtime
from nexus.modules.m6_dispatcher.service import default_cloud_factory
from nexus.modules.m7_privacy.service import redact, rehydrate
from nexus.modules.m8_evaluation.cost import CostModel
from nexus.modules.m8_evaluation.metrics import aggregate, primary_metric, score_example
from nexus.modules.m8_evaluation.schemas import EvaluateIn


class EvaluationService:
    """Runs evaluation jobs and reads results."""

    def __init__(
        self, session_factory: SessionFactory, runtime: Runtime, evaluations_dir: Path
    ) -> None:
        """Bind to the session factory, the runtime (local candidates) and the output dir."""
        self._sessions = session_factory
        self._runtime = runtime
        self._dir = evaluations_dir

    def list(self, task_id: str | None = None, adapter_id: str | None = None) -> list[Evaluation]:
        """Evaluations, newest first."""
        with self._sessions() as session:
            stmt = select(Evaluation).order_by(Evaluation.created_at.desc())
            if task_id:
                stmt = stmt.where(Evaluation.task_id == task_id)
            if adapter_id:
                stmt = stmt.where(Evaluation.adapter_id == adapter_id)
            return list(session.scalars(stmt))

    def get(self, evaluation_id: str) -> Evaluation:
        """One evaluation."""
        with self._sessions() as session:
            row = session.get(Evaluation, evaluation_id)
            if row is None:
                raise NotFoundError(f"evaluation {evaluation_id} not found")
            return row

    def examples(self, evaluation_id: str) -> list[dict[str, Any]]:
        """Per-example results from the JSONL file."""
        row = self.get(evaluation_id)
        if not row.per_example_path or not Path(row.per_example_path).exists():
            return []
        return [
            json.loads(line)
            for line in Path(row.per_example_path).read_text(encoding="utf-8").splitlines()
            if line
        ]

    def start(self, runner: JobRunner, body: EvaluateIn) -> str:
        """Validate and start the job; returns the job id."""
        with self._sessions() as session:
            task = session.get(Task, body.task_id)
            if task is None:
                raise NotFoundError(f"task {body.task_id} not found")
            held_out = session.scalar(
                select(TaskExample).where(
                    TaskExample.task_id == task.id,
                    TaskExample.split == "held_out",
                    TaskExample.is_deleted.is_(False),
                )
            )
            if held_out is None:
                raise InvalidInputError("the task has no held-out examples to evaluate on")
            if "adapter" in body.candidates:
                adapter = (
                    session.get(Adapter, body.adapter_id)
                    if body.adapter_id
                    else session.scalar(
                        select(Adapter).where(
                            Adapter.task_id == task.id, Adapter.is_active.is_(True)
                        )
                    )
                )
                if adapter is None:
                    raise InvalidInputError(
                        "no adapter to evaluate; train one or drop 'adapter' from candidates"
                    )
                if adapter.backend != self._runtime.backend_name:
                    raise InvalidInputError(
                        f"adapter was trained for {adapter.backend}; "
                        f"the runtime is {self._runtime.backend_name}"
                    )
                body.adapter_id = adapter.id
        job = runner.create("evaluate", body.model_dump())
        runner.start_thread(job.id, lambda ctx: self.run(ctx, body, job.id))
        return job.id

    def run(self, ctx: JobContext, body: EvaluateIn, job_id: str) -> dict[str, Any]:
        """The job body: answer every held-out example per candidate, score, store."""
        with self._sessions() as session:
            task = session.get(Task, body.task_id)
            assert task is not None
            examples = list(
                session.scalars(
                    select(TaskExample)
                    .where(
                        TaskExample.task_id == task.id,
                        TaskExample.split == "held_out",
                        TaskExample.is_deleted.is_(False),
                    )
                    .order_by(TaskExample.created_at)
                    .limit(body.max_examples)
                )
            )
            adapter = session.get(Adapter, body.adapter_id) if body.adapter_id else None
            settings = SettingsStore(session).all(mask_secrets=False)
            task_type, slug, spec, output_schema, description = (
                task.task_type,
                task.slug,
                task.spec,
                task.output_schema,
                task.description,
            )
            dataset_id = adapter.recipe.get("dataset_id") if adapter else None
            pairs = [(e.input, e.output) for e in examples]
            adapter_path = Path(adapter.path) if adapter else None
            adapter_id = adapter.id if adapter else None
            adapter_name = adapter.name if adapter else None

        cost = CostModel.from_settings(settings)
        system = (spec or {}).get("system_prompt") or task_system_prompt(
            slug, task_type, description, output_schema, spec
        )
        total = len(pairs) * len(body.candidates)
        done = 0
        self._dir.mkdir(parents=True, exist_ok=True)
        summary: dict[str, dict[str, Any]] = {}
        evaluation_ids: dict[str, str] = {}

        for candidate in body.candidates:
            preds: list[str] = []
            per_example: list[dict[str, Any]] = []
            latencies: list[float] = []
            spent = 0.0
            tokens_in = tokens_out = 0
            for inp, expected in pairs:
                ctx.check_cancelled()
                messages = [ChatMessage("system", system), ChatMessage("user", inp)]
                started = time.perf_counter()
                if candidate == "cloud":
                    redaction = redact([m.content for m in messages])
                    outbound = [
                        ChatMessage(m.role, t)
                        for m, t in zip(messages, redaction.texts, strict=True)
                    ]
                    result = default_cloud_factory(settings).complete(
                        outbound, max_tokens=64, temperature=0.0
                    )
                    text = rehydrate(result.text, redaction.placeholders)
                    spent += result.cost_usd
                    tokens_in += result.tokens_in
                    tokens_out += result.tokens_out
                else:
                    use_adapter = candidate == "adapter"
                    gen = self._runtime.generate(
                        messages,
                        adapter_id=adapter_id if use_adapter else None,
                        adapter_path=adapter_path if use_adapter else None,
                        max_tokens=64,
                        temperature=0.0,
                    )
                    text = gen.text
                    tokens_in += gen.prompt_tokens
                    tokens_out += gen.completion_tokens
                latency_ms = (time.perf_counter() - started) * 1000
                if candidate != "cloud":
                    spent += cost.local_usd(latency_ms / 1000)
                latencies.append(latency_ms)
                scores = score_example(task_type, text, expected)
                preds.append(text)
                per_example.append(
                    {
                        "input": inp,
                        "expected": expected,
                        "prediction": text,
                        "correct": bool(scores["correct"]),
                        "latency_ms": round(latency_ms, 2),
                        "scores": scores,
                    }
                )
                done += 1
                ctx.progress(
                    done / max(1, total), f"{candidate}: {len(preds)}/{len(pairs)} examples"
                )

            metrics = aggregate(
                task_type, preds, [e for _, e in pairs], [p["scores"] for p in per_example]
            )
            metrics.update(
                {
                    "latency_p50_ms": round(statistics.median(latencies), 2) if latencies else 0.0,
                    "latency_mean_ms": round(sum(latencies) / len(latencies), 2)
                    if latencies
                    else 0.0,
                    "cost_per_1k_usd": round(cost.per_1k(spent, len(pairs)), 6),
                    "tokens_in": float(tokens_in),
                    "tokens_out": float(tokens_out),
                }
            )
            with self._sessions() as session:
                row = Evaluation(
                    task_id=body.task_id,
                    adapter_id=adapter_id if candidate == "adapter" else None,
                    dataset_id=dataset_id,
                    candidate=candidate,
                    metrics=metrics,
                    job_id=job_id,
                    notes=f"backend {self._runtime.backend_name}; adapter {adapter_name}"
                    if candidate == "adapter"
                    else f"backend {self._runtime.backend_name}",
                )
                session.add(row)
                session.flush()
                path = self._dir / f"{row.id}.jsonl"
                path.write_text(
                    "\n".join(json.dumps(p, ensure_ascii=False) for p in per_example) + "\n",
                    encoding="utf-8",
                )
                row.per_example_path = str(path)
                session.commit()
                evaluation_ids[candidate] = row.id
            summary[candidate] = metrics

        metric = primary_metric(task_type)
        base = summary.get("base", {}).get(metric)
        adapted = summary.get("adapter", {}).get(metric)
        delta = round(adapted - base, 4) if base is not None and adapted is not None else None
        if adapter_id is not None and "adapter" in summary:
            with self._sessions() as session:
                adapter_row = session.get(Adapter, adapter_id)
                if adapter_row is not None:
                    adapter_row.eval_summary = {
                        "metric": metric,
                        "adapter": adapted,
                        "base": base,
                        "delta": delta,
                        "n": int(summary["adapter"]["n"]),
                        "latency_p50_ms": summary["adapter"]["latency_p50_ms"],
                        "cost_per_1k_usd": summary["adapter"]["cost_per_1k_usd"],
                        "evaluated_at": datetime.now(UTC).isoformat(),
                        "evaluation_id": evaluation_ids.get("adapter"),
                    }
                    session.commit()
        return {
            "evaluation_ids": evaluation_ids,
            "metric": metric,
            "summary": summary,
            "delta": delta,
        }
