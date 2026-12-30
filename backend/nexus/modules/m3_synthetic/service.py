"""M3 Synthetic Data Engine: expand a task spec into a curated, frozen dataset.

What this file does: a synthesis job (1) collects the task's seed examples **excluding the
held-out split**, (2) asks the teacher for new examples (the resident backend's model, or the
mock's template generator), (3) curates them (``curation.py``), (4) stores them as
``task_examples`` rows with ``source=synthetic``, (5) splits train/valid deterministically,
writes ``train.jsonl`` / ``valid.jsonl`` in chat format, and (6) records a ``datasets`` row with
the health report. Progress streams through the job runner.
Proposal: M3 Synthetic Data Engine.
Connects: ``router.py`` starts jobs; ``m4_training`` reads the dataset directory; ``m8`` reads
the counts; ``m2_acquisition.service`` owns the examples table this writes to.
"""

from __future__ import annotations

import json
import re
import time
import zlib
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from nexus.core.errors import InvalidInputError, NotFoundError, UpstreamError
from nexus.core.jobs import JobContext, JobRunner
from nexus.db.engine import SessionFactory
from nexus.db.models.tasks import Dataset, Task, TaskExample
from nexus.ml.backends.base import ChatMessage
from nexus.ml.prompts import dumps_record, example_to_record, task_system_prompt
from nexus.modules.m3_synthetic.curation import Candidate, curate
from nexus.modules.m3_synthetic.schemas import GenerateIn
from nexus.modules.m5_registry.runtime import Runtime

if TYPE_CHECKING:
    from nexus.modules.m6_dispatcher.cloud import OpenAICompatibleClient

BATCH_PER_CALL = 8  # examples asked of a real teacher per generation call
MAX_CALLS_FACTOR = 3  # give up after target/BATCH * this calls, whatever survived
BLOCK_RE = re.compile(r"INPUT:\s*(.+?)\s*OUTPUT:\s*(.+?)\s*(?:---|$)", re.S)


def parse_teacher_blocks(text: str) -> list[tuple[str, str]]:
    """Parse ``INPUT: ... OUTPUT: ... ---`` blocks a real teacher produces."""
    return [(i.strip(), o.strip()) for i, o in BLOCK_RE.findall(text) if i.strip() and o.strip()]


MIN_VALID = 2  # mlx-lm evaluates in batches; fewer records than the batch size would fail


def stable_split(keys: list[str], valid_fraction: float, seed: int) -> list[str]:
    """Assign train / valid by ranking a hash of each input.

    The same data splits the same way on every machine, and the validation share is exact
    (never 0 or 1 by bad luck).

    Args:
        keys: The inputs, in order.
        valid_fraction: Share to hold for validation.
        seed: Mixed into the hash.

    Returns:
        One of ``"train"`` / ``"valid"`` per key, aligned with ``keys``.
    """
    n = len(keys)
    if n < 5 or valid_fraction <= 0:
        return ["train"] * n
    n_valid = max(MIN_VALID, round(valid_fraction * n))
    ranked = sorted(range(n), key=lambda i: zlib.crc32(f"{seed}:{keys[i]}".encode()))
    valid = set(ranked[:n_valid])
    return ["valid" if i in valid else "train" for i in range(n)]


class SyntheticService:
    """Runs synthesis jobs and reads datasets."""

    def __init__(
        self,
        session_factory: SessionFactory,
        runtime: Runtime | None,
        datasets_dir: Path,
        *,
        teacher_base_url: str | None = None,
        teacher_model: str | None = None,
        teacher_api_key: str | None = None,
    ):
        """Bind to the session factory (jobs open their own sessions), the runtime and disk.

        Args:
            session_factory: For the worker thread and the request thread alike.
            runtime: Where the local teacher runs (``None`` disables the local teacher).
            datasets_dir: ``data/datasets``.
            teacher_base_url: OpenAI-compatible URL for the ``endpoint`` teacher.
            teacher_model: Model name the teacher endpoint serves.
            teacher_api_key: Bearer key for the teacher endpoint.
        """
        self._sessions = session_factory
        self._runtime = runtime
        self._dir = datasets_dir
        self._teacher_base_url = teacher_base_url
        self._teacher_model = teacher_model
        self._teacher_api_key = teacher_api_key

    # --- reads ---------------------------------------------------------------------------

    def list(self, task_id: str | None = None) -> list[Dataset]:
        """Datasets, newest first."""
        with self._sessions() as session:
            stmt = select(Dataset).order_by(Dataset.created_at.desc())
            if task_id:
                stmt = stmt.where(Dataset.task_id == task_id)
            return list(session.scalars(stmt))

    def get(self, dataset_id: str) -> Dataset:
        """One dataset."""
        with self._sessions() as session:
            dataset = session.get(Dataset, dataset_id)
            if dataset is None:
                raise NotFoundError(
                    f"dataset {dataset_id} not found", detail={"dataset_id": dataset_id}
                )
            return dataset

    def records(
        self, dataset_id: str, split: str = "train", limit: int = 50
    ) -> list[dict[str, str]]:
        """Preview records of a split as ``{"input", "output"}``."""
        dataset = self.get(dataset_id)
        path = Path(dataset.path) / f"{split}.jsonl"
        if not path.exists():
            return []
        out = []
        for line in path.read_text(encoding="utf-8").splitlines()[:limit]:
            rec = json.loads(line)
            msgs = {m["role"]: m["content"] for m in rec["messages"]}
            out.append({"input": msgs.get("user", ""), "output": msgs.get("assistant", "")})
        return out

    # --- the job -------------------------------------------------------------------------

    def start(self, runner: JobRunner, body: GenerateIn) -> str:
        """Validate and start a synthesis job; returns the job id."""
        with self._sessions() as session:
            task = session.get(Task, body.task_id)
            if task is None:
                raise NotFoundError(f"task {body.task_id} not found")
            seeds = self._seed_examples(session, task.id)
            if not seeds:
                raise InvalidInputError(
                    "the task has no train examples to learn from; add at least 3 examples first"
                )
        if body.teacher == "cloud":
            raise InvalidInputError(
                "the cloud teacher is wired up with the M6 cloud client in Phase 5; "
                "use 'local' or 'endpoint'"
            )
        if body.teacher == "endpoint" and not (self._teacher_base_url and self._teacher_model):
            raise InvalidInputError(
                "the endpoint teacher needs NEXUS_TEACHER_BASE_URL and NEXUS_TEACHER_MODEL"
            )
        job = runner.create("synthesize", body.model_dump())
        runner.start_thread(job.id, lambda ctx: self.run(ctx, body, job.id))
        return job.id

    def _seed_examples(self, session: Any, task_id: str) -> list[TaskExample]:
        """Live examples that are NOT held out. This query is the held-out rule in action."""
        return list(
            session.scalars(
                select(TaskExample).where(
                    TaskExample.task_id == task_id,
                    TaskExample.is_deleted.is_(False),
                    TaskExample.split != "held_out",
                )
            )
        )

    def run(self, ctx: JobContext, body: GenerateIn, job_id: str) -> dict[str, Any]:
        """The job body (runs in a worker thread). Returns ``{"dataset_id": ...}``."""
        started = time.perf_counter()
        with self._sessions() as session:
            task = session.get(Task, body.task_id)
            assert task is not None
            seeds = self._seed_examples(session, task.id)
            held_out = list(
                session.scalars(
                    select(TaskExample).where(
                        TaskExample.task_id == task.id,
                        TaskExample.is_deleted.is_(False),
                        TaskExample.split == "held_out",
                    )
                )
            )
            task_type, output_schema, spec, slug = (
                task.task_type,
                task.output_schema,
                task.spec,
                task.slug,
            )
            task_name, description = task.name, task.description
            seed_pairs = [(e.input, e.output) for e in seeds if e.source != "synthetic"] or [
                (e.input, e.output) for e in seeds
            ]
            existing_inputs = [e.input for e in seeds]
            held_inputs = [e.input for e in held_out]

        ctx.log(f"{len(seed_pairs)} seed examples ({len(held_inputs)} held out and excluded)")
        ctx.progress(0.05, "asking the teacher")
        system_prompt = spec.get("system_prompt") or task_system_prompt(
            slug, task_type, description, output_schema, spec
        )
        candidates = self._generate(ctx, spec, seed_pairs, body, output_schema)
        ctx.progress(0.7, f"curating {len(candidates)} candidates")
        kept, report = curate(
            candidates,
            task_type=task_type,
            output_schema=output_schema,
            existing_inputs=existing_inputs,
            held_out_inputs=held_inputs,
            target_size=body.target_size,
        )
        ctx.log(f"kept {len(kept)} of {len(candidates)} candidates")

        # Persist synthetic rows and freeze the dataset.
        ctx.progress(0.85, "writing dataset files")
        dataset_id = self._freeze(
            body=body,
            job_id=job_id,
            task_id=body.task_id,
            slug=slug,
            task_name=task_name,
            system_prompt=system_prompt,
            seeds=seeds,
            kept=kept,
            n_held_out=len(held_inputs),
            report=report.to_dict(),
            duration_s=time.perf_counter() - started,
        )
        ctx.progress(1.0, "done")
        return {"dataset_id": dataset_id, "kept": len(kept), "generated": len(candidates)}

    def _generate(
        self,
        ctx: JobContext,
        spec: dict[str, Any],
        seeds: list[tuple[str, str]],
        body: GenerateIn,
        output_schema: dict[str, Any],
    ) -> list[Candidate]:
        """Ask the teacher for ``target_size`` new examples (plus 25 % headroom for curation)."""
        wanted = int(body.target_size * 1.25)
        if body.teacher == "endpoint":
            return self._generate_via_endpoint(ctx, spec, seeds, output_schema, wanted)
        if self._runtime is None:
            raise InvalidInputError("no runtime available for the local teacher")
        backend = self._runtime.backend
        if hasattr(backend, "synthesize_examples"):
            # The mock's template generator: instant and deterministic.
            pairs = backend.synthesize_examples(seeds, wanted, seed=body.seed)
            ctx.progress(0.6, f"generated {len(pairs)} candidates (template teacher)")
            return [Candidate(i, o) for i, o in pairs]

        prompt = spec.get("generation_prompt") or (
            "Write new, varied examples for this task in the format INPUT: ...\nOUTPUT: ...\n---"
        )
        if output_schema.get("labels"):
            prompt += f"\nAllowed outputs: {', '.join(map(str, output_schema['labels']))}."
        shots = "\n".join(f"INPUT: {i}\nOUTPUT: {o}\n---" for i, o in seeds[:8])
        pairs: list[tuple[str, str]] = []
        calls = 0
        max_calls = max(1, wanted // BATCH_PER_CALL * MAX_CALLS_FACTOR)
        while len(pairs) < wanted and calls < max_calls:
            ctx.check_cancelled()
            calls += 1
            user = (
                f"Here are examples:\n{shots}\n\nNow write {BATCH_PER_CALL} NEW examples. "
                f"Vary wording, length and situations. Batch {calls}."
            )
            result = self._runtime.generate(
                [ChatMessage("system", prompt), ChatMessage("user", user)],
                max_tokens=min(1024, 120 * BATCH_PER_CALL),
                temperature=0.8,
            )
            batch = parse_teacher_blocks(result.text)
            pairs.extend(batch)
            ctx.log(f"teacher call {calls}: {len(batch)} parsed, {len(pairs)} so far")
            ctx.progress(
                0.05 + 0.6 * min(1.0, len(pairs) / wanted), f"{len(pairs)}/{wanted} generated"
            )
        return [Candidate(i, o) for i, o in pairs]

    def _teacher_client(self) -> OpenAICompatibleClient:
        """Build the OpenAI-compatible client for the ``endpoint`` teacher."""
        if not self._teacher_base_url or not self._teacher_model:
            raise InvalidInputError(
                "the endpoint teacher needs NEXUS_TEACHER_BASE_URL and NEXUS_TEACHER_MODEL"
            )
        from nexus.modules.m6_dispatcher.cloud import OpenAICompatibleClient

        return OpenAICompatibleClient(
            base_url=self._teacher_base_url,
            api_key=self._teacher_api_key,
            model=self._teacher_model,
            prices={},
            name="teacher",
        )

    def _complete_with_retry(
        self,
        client: OpenAICompatibleClient,
        messages: list[ChatMessage],
        *,
        max_tokens: int,
        temperature: float,
        retries: int = 3,
    ) -> Any:
        """Call the teacher, retrying with exponential backoff on upstream errors."""
        delay = 1.0
        for attempt in range(retries + 1):
            try:
                return client.complete(messages, max_tokens=max_tokens, temperature=temperature)
            except UpstreamError:
                if attempt == retries:
                    raise
                time.sleep(delay)
                delay *= 2
        raise UpstreamError("teacher endpoint exhausted its retries")

    def _generate_via_endpoint(
        self,
        ctx: JobContext,
        spec: dict[str, Any],
        seeds: list[tuple[str, str]],
        output_schema: dict[str, Any],
        wanted: int,
    ) -> list[Candidate]:
        """Generate examples from an OpenAI-compatible teacher endpoint, with retry/backoff."""
        client = self._teacher_client()
        prompt = spec.get("generation_prompt") or (
            "Write new, varied examples for this task in the format INPUT: ...\nOUTPUT: ...\n---"
        )
        if output_schema.get("labels"):
            prompt += f"\nAllowed outputs: {', '.join(map(str, output_schema['labels']))}."
        shots = "\n".join(f"INPUT: {i}\nOUTPUT: {o}\n---" for i, o in seeds[:8])
        pairs: list[tuple[str, str]] = []
        calls = 0
        max_calls = max(1, wanted // BATCH_PER_CALL * MAX_CALLS_FACTOR)
        while len(pairs) < wanted and calls < max_calls:
            ctx.check_cancelled()
            calls += 1
            user = (
                f"Here are examples:\n{shots}\n\nNow write {BATCH_PER_CALL} NEW examples. "
                f"Vary wording, length and situations. Batch {calls}."
            )
            result = self._complete_with_retry(
                client,
                [ChatMessage("system", prompt), ChatMessage("user", user)],
                max_tokens=min(1024, 120 * BATCH_PER_CALL),
                temperature=0.8,
            )
            pairs.extend(parse_teacher_blocks(result.text))
            ctx.log(f"teacher call {calls}: {len(pairs)}/{wanted} generated")
            ctx.progress(
                0.05 + 0.6 * min(1.0, len(pairs) / wanted), f"{len(pairs)}/{wanted} generated"
            )
        return [Candidate(i, o) for i, o in pairs]

    def _freeze(
        self,
        *,
        body: GenerateIn,
        job_id: str,
        task_id: str,
        slug: str,
        task_name: str,
        system_prompt: str,
        seeds: list[TaskExample],
        kept: list[Candidate],
        n_held_out: int,
        report: dict[str, Any],
        duration_s: float,
    ) -> str:
        """Store synthetic rows, split, write JSONL files, create the ``datasets`` row."""
        with self._sessions() as session:
            dataset = Dataset(
                task_id=task_id,
                name=body.name or f"{slug} {datetime.now(UTC):%Y-%m-%d %H:%M}",
                teacher=body.teacher,
                job_id=job_id,
                path="",
            )
            session.add(dataset)
            session.flush()
            target_dir = self._dir / dataset.id
            target_dir.mkdir(parents=True, exist_ok=True)
            dataset.path = str(target_dir)

            # Split synthetic and real seed rows together so the validation share is exact.
            pairs: list[tuple[str, str, bool]] = [(c.input, c.output, True) for c in kept]
            pairs += [(e.input, e.output, False) for e in seeds if e.source != "synthetic"]
            splits = stable_split([i for i, _, _ in pairs], body.valid_fraction, body.seed)
            rows: list[tuple[str, str, str]] = []  # (input, output, split)
            for (inp, out, synthetic), split in zip(pairs, splits, strict=True):
                rows.append((inp, out, split))
                if synthetic:
                    session.add(
                        TaskExample(
                            task_id=task_id,
                            input=inp,
                            output=out,
                            source="synthetic",
                            split=split,
                        )
                    )

            train = [example_to_record(system_prompt, i, o) for i, o, s in rows if s == "train"]
            valid = [example_to_record(system_prompt, i, o) for i, o, s in rows if s == "valid"]
            (target_dir / "train.jsonl").write_text(
                "\n".join(map(dumps_record, train)) + "\n", encoding="utf-8"
            )
            (target_dir / "valid.jsonl").write_text(
                "\n".join(map(dumps_record, valid)) + "\n", encoding="utf-8"
            )
            meta = {
                "dataset_id": dataset.id,
                "task_id": task_id,
                "task": task_name,
                "system_prompt": system_prompt,
                "teacher": body.teacher,
                "backend": self._runtime.backend_name if self._runtime else None,
                "seed": body.seed,
                "created_at": datetime.now(UTC).isoformat(),
            }
            (target_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

            report = {
                **report,
                "seeds_used": sum(1 for e in seeds if e.source != "synthetic"),
                "held_out_excluded": n_held_out,
                "split": {"train": len(train), "valid": len(valid), "held_out": n_held_out},
                "teacher": body.teacher,
                "teacher_model": self._teacher_model if body.teacher == "endpoint" else None,
                "backend": meta["backend"],
                "duration_s": round(duration_s, 2),
            }
            dataset.n_train, dataset.n_valid, dataset.n_held_out = (
                len(train),
                len(valid),
                n_held_out,
            )
            dataset.health_report = report
            session.commit()
            return dataset.id
