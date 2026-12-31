"""M8 Evaluation Harness: score base vs adapter (vs cloud) on the held-out set, honestly.

What this file does: an evaluation job reads the task's **held-out** examples (the split M3
never touched; either the first ``max_examples`` by creation time or exactly the held-out rows
listed in ``example_ids``, such as a public test split, and never a row of another split),
asks each candidate to answer them (base model without an adapter, the
adapter, optionally the cloud through M7 redaction), scores them with task-appropriate
metrics (classification answers are mapped to the nearest allowed label; invalid answers
count as wrong, and a label the answer only repeats from the input is not credited),
measures latency (p50 / p95 / mean), peak memory and energy for the local candidates, prices
a thousand requests from the same energy reading (measured when a real meter ran, else the
watts x wall-seconds estimate), writes a per-example JSONL and an ``<id>.energy.json`` with
the power samples, stores one ``evaluations`` row per candidate (``metrics_version`` says
what the numbers mean), and records the adapter's summary (including a negative delta when
the adapter loses).
Proposal: M8 Evaluation Harness and Dashboard; roadmap Week 2 ("M8 for real", "Energy meter").
Connects: ``router.py`` starts jobs; ``metrics.py`` scores; ``energy.py`` and ``memory.py``
measure; ``cost.py`` prices; ``dashboard.py`` aggregates the rows; ``m5_registry`` shows
``eval_summary``; ``m7_privacy`` redacts cloud-bound inputs.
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
from nexus.modules.m8_evaluation.energy import EnergyReading, GuardedMeter, select_meter
from nexus.modules.m8_evaluation.memory import PeakMemory
from nexus.modules.m8_evaluation.metrics import (
    METRICS_VERSION,
    aggregate,
    missing_reference_labels,
    percentile,
    primary_metric,
    resolve_labels,
    score_example,
)
from nexus.modules.m8_evaluation.schemas import EvaluateIn


class EvaluationService:
    """Runs evaluation jobs and reads results."""

    def __init__(
        self,
        session_factory: SessionFactory,
        runtime: Runtime,
        evaluations_dir: Path,
        *,
        app_env: str | None = None,
    ) -> None:
        """Bind to the session factory, the runtime (local candidates) and the output dir.

        Args:
            session_factory: Opens database sessions.
            runtime: The multi-adapter runtime that answers for the local candidates.
            evaluations_dir: Where the per-example JSONL and energy files go.
            app_env: ``Settings.env``; with ``test`` the energy meter ignores
                ``NEXUS_ENERGY_METER`` (see ``energy.select_meter``).
        """
        self._sessions = session_factory
        self._runtime = runtime
        self._dir = evaluations_dir
        self._app_env = app_env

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
            if body.example_ids:
                found = set(
                    session.scalars(
                        select(TaskExample.id).where(
                            TaskExample.id.in_(body.example_ids),
                            TaskExample.task_id == task.id,
                            TaskExample.split == "held_out",
                            TaskExample.is_deleted.is_(False),
                        )
                    )
                )
                missing = [i for i in body.example_ids if i not in found]
                if missing:
                    raise InvalidInputError(
                        f"{len(missing)} of example_ids are not live held-out rows of this task "
                        f"(only held-out rows are ever scored): {missing[:5]}"
                    )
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
        """The job body: answer every held-out example per candidate, score, store.

        Each local candidate (base, adapter) is warmed up first (base model loaded, adapter
        attached or detached), so one-off load and swap costs stay out of its latency, energy
        and memory figures; it then gets its own peak-memory tracker and a run of the energy
        meter, which is chosen once per evaluation so every candidate is measured the same
        way. Before each generation the attached adapter is checked: if another request (a
        chat served by M6) swapped it meanwhile, the generation swaps back inside the measured
        window, and ``swaps_during_run`` counts that (a lower bound: a swap in the instant
        between the check and the generation is not seen). The cloud candidate gets no local
        energy or memory figures (``null``): that energy is not spent here.
        """
        with self._sessions() as session:
            task = session.get(Task, body.task_id)
            assert task is not None
            stmt = select(TaskExample).where(
                TaskExample.task_id == task.id,
                TaskExample.split == "held_out",
                TaskExample.is_deleted.is_(False),
            )
            if body.example_ids:
                stmt = stmt.where(TaskExample.id.in_(body.example_ids))
            examples = list(
                session.scalars(stmt.order_by(TaskExample.created_at).limit(body.max_examples))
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
        refs = [e for _, e in pairs]
        labels: list[str] = []
        label_source: str | None = None
        labels_added: list[str] = []
        if task_type == "classify":
            labels, label_source = resolve_labels(output_schema, refs)
            labels_added = missing_reference_labels(labels, refs)
            if labels_added:
                # Otherwise an exactly right answer for these classes maps to nothing and
                # scores wrong; the model was not told about them, which the metrics record.
                labels = [*labels, *labels_added]
                ctx.log(
                    f"warning: {len(labels_added)} reference label(s) missing from "
                    f"output_schema['labels'] were added to the label set: {labels_added}"
                )
        device = getattr(self._runtime.backend, "device", None)
        device = device if isinstance(device, str) else None
        total = len(pairs) * len(body.candidates)
        done = 0
        self._dir.mkdir(parents=True, exist_ok=True)
        summary: dict[str, dict[str, Any]] = {}
        evaluation_ids: dict[str, str] = {}
        shared_meter: GuardedMeter | None = None  # one meter per evaluation, made on first use

        for candidate in body.candidates:
            local = candidate != "cloud"
            use_adapter = candidate == "adapter"
            expected_adapter = adapter_id if use_adapter else None
            memory: PeakMemory | None = None
            meter: GuardedMeter | None = None
            if local:
                self._runtime.ensure_loaded()
                self._runtime.use_adapter(expected_adapter, adapter_path if use_adapter else None)
                memory = PeakMemory(self._runtime.backend_name, device)
                if shared_meter is None:
                    shared_meter = select_meter(
                        settings,
                        backend_name=self._runtime.backend_name,
                        device=device,
                        app_env=self._app_env,
                    )
                    ctx.log(f"energy meter {shared_meter.source} ({shared_meter.note})")
                meter = shared_meter
                memory.start()
                meter.start()
            preds: list[str] = []
            per_example: list[dict[str, Any]] = []
            latencies: list[float] = []
            cloud_usd = 0.0
            tokens_in = tokens_out = swaps_during_run = 0
            reading: EnergyReading | None = None
            try:
                for inp, expected in pairs:
                    ctx.check_cancelled()
                    messages = [ChatMessage("system", system), ChatMessage("user", inp)]
                    reattached = local and self._runtime.loaded_adapter_id != expected_adapter
                    swaps_during_run += int(reattached)
                    started = time.perf_counter()
                    if not local:
                        redaction = redact([m.content for m in messages])
                        outbound = [
                            ChatMessage(m.role, t)
                            for m, t in zip(messages, redaction.texts, strict=True)
                        ]
                        result = default_cloud_factory(settings).complete(
                            outbound, max_tokens=64, temperature=0.0
                        )
                        text = rehydrate(result.text, redaction.placeholders)
                        cloud_usd += result.cost_usd
                        tokens_in += result.tokens_in
                        tokens_out += result.tokens_out
                    else:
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
                    if memory is not None:
                        memory.sample()
                    latencies.append(latency_ms)
                    scores = score_example(task_type, text, expected, labels=labels, source=inp)
                    preds.append(text)
                    row_out: dict[str, Any] = {
                        "input": inp,
                        "expected": expected,
                        "prediction": text,  # the raw answer, never the mapped label
                        "correct": bool(scores["correct"]),
                        "latency_ms": round(latency_ms, 2),
                        "scores": scores,
                    }
                    if reattached:
                        row_out["adapter_reattached"] = True  # this latency includes a swap
                    if task_type == "classify":
                        row_out["mapped_label"] = scores["mapped_label"]
                        row_out["invalid"] = scores["invalid"]
                        row_out["map_method"] = scores["map_method"]
                    per_example.append(row_out)
                    done += 1
                    ctx.progress(
                        done / max(1, total), f"{candidate}: {len(preds)}/{len(pairs)} examples"
                    )
            finally:
                if meter is not None:
                    reading = meter.stop()  # never raises; also stops sampling threads
            peak_mb, peak_source = memory.stop() if memory is not None else (None, None)

            metrics = aggregate(task_type, preds, refs, [p["scores"] for p in per_example])
            metrics["metrics_version"] = METRICS_VERSION
            if label_source is not None:
                metrics["label_source"] = label_source
                metrics["n_labels"] = len(labels)
                metrics["labels_added_from_references"] = labels_added
            # Local cost comes from the same reading as energy_wh, so the two always agree:
            # measured Wh when a real meter ran (the basis names what it covered, e.g. only
            # the GPU board), else local_power_watts x the run's wall time.
            if reading is not None and not reading.estimated:
                spent = cost.energy_usd(reading.energy_wh)
                cost_basis = f"measured_energy_gross:{reading.coverage}"
            elif reading is not None:
                spent, cost_basis = cost.energy_usd(reading.energy_wh), "estimated_watts_x_seconds"
            else:
                spent, cost_basis = cloud_usd, "cloud_token_prices"
            net_wh = reading.energy_wh_net if reading is not None else None
            metrics.update(
                {
                    # Which held-out rows were scored: an explicit id list (a public test
                    # split) or the first max_examples by creation time.
                    "example_selection": "example_ids" if body.example_ids else "first_by_creation",
                    "swaps_during_run": swaps_during_run if local else None,
                    "latency_p50_ms": round(statistics.median(latencies), 2) if latencies else 0.0,
                    "latency_p95_ms": round(percentile(latencies, 95), 2),
                    "latency_mean_ms": round(sum(latencies) / len(latencies), 2)
                    if latencies
                    else 0.0,
                    "peak_memory_mb": peak_mb,
                    "peak_memory_source": peak_source,
                    "cost_per_1k_usd": round(cost.per_1k(spent, len(pairs)), 6),
                    "cost_basis": cost_basis,
                    "tokens_in": float(tokens_in),
                    "tokens_out": float(tokens_out),
                    "energy_wh": round(reading.energy_wh, 6) if reading is not None else None,
                    "energy_wh_net": round(net_wh, 6) if net_wh is not None else None,
                    "avg_watts": round(reading.avg_watts, 3) if reading is not None else None,
                    "energy_duration_s": round(reading.duration_s, 3)
                    if reading is not None
                    else None,
                    "energy_baseline_watts": round(reading.baseline_watts, 3)
                    if reading is not None and reading.baseline_watts is not None
                    else None,
                    "energy_source": reading.source if reading is not None else None,
                    "energy_estimated": reading.estimated if reading is not None else None,
                    "energy_scope": reading.scope if reading is not None else None,
                    "energy_coverage": reading.coverage if reading is not None else None,
                    "energy_note": reading.note if reading is not None else None,
                    "energy_samples_path": None,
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
                if reading is not None:
                    energy_path = self._dir / f"{row.id}.energy.json"
                    energy_path.write_text(
                        json.dumps(
                            {
                                "evaluation_id": row.id,
                                "candidate": candidate,
                                "backend": self._runtime.backend_name,
                                "model_id": self._runtime.model_id,
                                **reading.to_json(),
                            },
                            indent=2,
                        )
                        + "\n",
                        encoding="utf-8",
                    )
                    metrics = {**metrics, "energy_samples_path": str(energy_path)}
                    row.metrics = metrics  # a new dict, so the JSON column is marked dirty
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
                        "latency_p95_ms": summary["adapter"]["latency_p95_ms"],
                        "peak_memory_mb": summary["adapter"]["peak_memory_mb"],
                        "cost_per_1k_usd": summary["adapter"]["cost_per_1k_usd"],
                        "energy_wh": summary["adapter"]["energy_wh"],
                        "energy_estimated": summary["adapter"]["energy_estimated"],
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
