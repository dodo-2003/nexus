"""M3 Synthetic Data Engine: expand a task spec into a curated, frozen dataset.

What this file does: a synthesis job (1) collects the task's seed examples **excluding the
held-out split**, (2) asks the teacher for new examples, (3) curates them (``curation.py``),
(4) stores them as ``task_examples`` rows with ``source=synthetic``, (5) splits train/valid
deterministically, writes ``train.jsonl`` / ``valid.jsonl`` in chat format, and (6) records a
``datasets`` row with the health report. Progress streams through the job runner.
The teacher is the mock's template generator, the resident backend's model (``local``), or an
external OpenAI-compatible server (``endpoint``, settings ``NEXUS_TEACHER_*``, e.g.
``mlx_lm.server`` on a bigger Mac). The local and endpoint teachers share one generation
loop: each call rotates the few-shot seeds across labels, parses the reply and counts only
format-valid examples. The endpoint path retries transient failures with backoff, refuses an
off-machine URL without a key or while ``hard_local`` is on, scrubs the shots with M7 before
they leave this machine, and records usage and provenance in the health report and
``meta.json``.
Proposal: M3 Synthetic Data Engine (teacher "local where hardware permits, remote as a
disclosed one-time cost").
Connects: ``router.py`` starts jobs; ``teacher.py`` plans the shots and parses replies;
``m6_dispatcher.cloud.OpenAICompatibleClient`` calls the endpoint teacher;
``m7_privacy.detectors.scrub`` redacts shots sent off this machine; ``core.settings_store``
(``hard_local``); ``m4_training`` reads the dataset directory; ``m8`` reads the counts;
``m2_acquisition.service`` owns the examples table this writes to.
"""

from __future__ import annotations

import ipaddress
import json
import math
import re
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from sqlalchemy import select

from nexus.core.errors import ForbiddenError, InvalidInputError, NotFoundError, UpstreamError
from nexus.core.jobs import JobContext, JobRunner
from nexus.core.settings_store import SettingsStore
from nexus.db.engine import SessionFactory
from nexus.db.models.tasks import Dataset, Task, TaskExample
from nexus.ml.backends.base import ChatMessage
from nexus.ml.prompts import dumps_record, example_to_record, task_system_prompt
from nexus.modules.m3_synthetic.curation import Candidate, curate, validate_format
from nexus.modules.m3_synthetic.schemas import GenerateIn
from nexus.modules.m3_synthetic.teacher import (
    batch_prompt,
    classify_labels,
    parse_teacher_blocks,
    plan_shots,
)
from nexus.modules.m5_registry.runtime import Runtime
from nexus.modules.m7_privacy.detectors import scrub

if TYPE_CHECKING:
    from nexus.modules.m6_dispatcher.cloud import CloudResult, OpenAICompatibleClient

__all__ = [
    "BATCH_PER_CALL",
    "MAX_CALLS_FACTOR",
    "TEACHER_RETRIES",
    "USAGE_LOG_PREFIX",
    "SyntheticService",
    "max_calls",
    "parse_teacher_blocks",
    "stable_split",
    "wanted_candidates",
]

# The bench runner's cost bound (experiments/cost.py) mirrors these four numbers.
BATCH_PER_CALL = 8  # examples asked of a real teacher per generation call
MAX_CALLS_FACTOR = 3  # give up after ceil(wanted / BATCH) * this calls, whatever survived
HEADROOM = 1.25  # ask for 25 % more than target_size; curation removes some
TEACHER_RETRIES = 3  # extra attempts per endpoint call after a transient failure (1, 2, 4 s)
RETRY_BASE_DELAY_S = 1.0
RETRY_STATUSES = frozenset({408, 409, 429})  # plus every 5xx
_STATUS_HINTS = {
    401: "; check NEXUS_TEACHER_API_KEY",
    403: "; check NEXUS_TEACHER_API_KEY",
    404: "; check NEXUS_TEACHER_BASE_URL (it usually ends in /v1) and NEXUS_TEACHER_MODEL",
}
TEACHER_MAX_TOKENS = min(1024, 120 * BATCH_PER_CALL)
TEACHER_TEMPERATURE = 0.8
# main's OpenAICompatibleClient refuses to call without a key, and PR #2 relaxes that only for
# loopback URLs. Sending this placeholder lets a keyless mlx_lm.server on this machine work
# whatever the merge order; the server ignores it. It is not a secret and is never reported.
LOOPBACK_PLACEHOLDER_KEY = "not-needed-on-loopback"
# The job log's last teacher line: this prefix and the ``teacher_usage`` JSON. It is written
# when the loop ends for any reason, so a failed or cancelled job still records its spend.
USAGE_LOG_PREFIX = "teacher usage: "
COST_NOTE = (
    "not priced in M3: no teacher token prices are configured; teacher_usage has the token "
    "counts and the bench runner prices them"
)

# What a teacher call returns to the shared loop: (text, served model, tokens in, tokens out).
CompleteFn = Callable[[list[ChatMessage]], tuple[str, str | None, int, int]]


def wanted_candidates(target_size: int) -> int:
    """Format-valid candidates to collect for ``target_size`` (25 % headroom for curation)."""
    return int(target_size * HEADROOM)


def max_calls(wanted: int) -> int:
    """The cap on teacher calls for ``wanted`` candidates: ``ceil(wanted / 8) * 3``, at least 2."""
    return max(2, math.ceil(wanted / BATCH_PER_CALL) * MAX_CALLS_FACTOR)


def _is_loopback_url(url: str) -> bool:
    """True when ``url`` points at this machine (``localhost``, 127.0.0.0/8 or ::1).

    A private copy of PR #2's ``m6_dispatcher.cloud.is_loopback_url`` (main does not have it
    yet). Fold the two into one after PR #2 merges.
    """
    host = urlsplit(url).hostname
    if host is None:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _url_host(url: str) -> str | None:
    """``scheme://host[:port]`` of ``url``: never credentials, a path or a query."""
    parts = urlsplit(url)
    host = parts.hostname
    if not parts.scheme or not host:
        return None
    if ":" in host:  # IPv6
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        port = None
    return f"{parts.scheme}://{host}" + (f":{port}" if port else "")


def _retryable(exc: UpstreamError) -> bool:
    """Transport errors, HTTP 408/409/429/5xx and malformed 200s are worth another attempt."""
    if exc.detail.get("transport") or exc.detail.get("malformed"):
        return True
    status = exc.detail.get("status")
    return isinstance(status, int) and (status in RETRY_STATUSES or 500 <= status <= 599)


@dataclass(slots=True)
class TeacherUsage:
    """What the teacher was asked and answered during one job (``teacher_usage``)."""

    calls: int = 0  # generation calls (batches)
    attempts: int = 0  # requests sent, retries included
    requested_blocks: int = 0  # examples asked for
    parsed_blocks: int = 0  # INPUT/OUTPUT blocks parsed from the replies
    tokens_in: int = 0  # 0 when the teacher does not report tokens
    tokens_out: int = 0
    served_model: str | None = None  # the model name the server reported
    shot_indices: set[int] = field(default_factory=set)  # seeds shown at least once

    def to_dict(self) -> dict[str, int]:
        """The ``teacher_usage`` object of the health report."""
        return {
            "calls": self.calls,
            "attempts": self.attempts,
            "requested_blocks": self.requested_blocks,
            "parsed_blocks": self.parsed_blocks,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
        }


def _non_endpoint_fields(usage: TeacherUsage, backend: str | None) -> dict[str, Any]:
    """Teacher fields for local and mock runs: usage only, the endpoint fields null."""
    return {
        "backend": backend,
        "teacher_model": None,
        "teacher_model_served": None,
        "teacher_host": None,
        "teacher_off_machine": None,
        "teacher_usage": usage.to_dict(),
        "teacher_seeded": None,
        "teacher_privacy": None,
        "teacher_cost_usd": None,
        "teacher_cost_note": None,
    }


def _teacher_system_prompt(spec: dict[str, Any], output_schema: dict[str, Any]) -> str:
    """The spec's generation prompt (or a default), plus the allowed labels when it lacks them.

    A blueprint task's prompt already says "Every output must be exactly one of: ..." (M2's
    ``BlueprintCompiler``), so the list is not appended a second time: for Banking77 that
    would repeat about 1.7k characters on every call. A hand-written prompt that does not name
    every label gets the ``Allowed outputs`` line.
    """
    prompt = spec.get("generation_prompt") or (
        "Write new, varied examples for this task in the format INPUT: ...\nOUTPUT: ...\n---"
    )
    labels = [str(label) for label in output_schema.get("labels") or []]
    if labels and not all(_names(prompt, label) for label in labels):
        prompt += f"\nAllowed outputs: {', '.join(labels)}."
    return prompt


def _names(text: str, label: str) -> bool:
    """True when ``label`` appears in ``text`` as a whole term (not inside a longer word)."""
    return re.search(rf"(?<![\w-]){re.escape(label)}(?![\w-])", text) is not None


def _scrub_seeds(
    seeds: list[tuple[str, str]], task_type: str, output_schema: dict[str, Any]
) -> tuple[list[tuple[str, str]], list[int]]:
    """M7-scrub every seed for an off-machine teacher; returns the seeds and entities per seed.

    A classification output that is one of the task's labels is left alone: the label list
    is in the system prompt already, and M7's name heuristic would break a label such as
    "Pay with Apple Pay" (it becomes "Pay with <NAME>", which is no label at all).
    """
    labels = {str(label).lower() for label in output_schema.get("labels") or []}
    cleaned: list[tuple[str, str]] = []
    counts: list[int] = []
    for inp, out in seeds:
        new_in, n_in = scrub(inp)
        if task_type == "classify" and out.strip().lower() in labels:
            new_out, n_out = out, 0
        else:
            new_out, n_out = scrub(out)
        cleaned.append((new_in, new_out))
        counts.append(n_in + n_out)
    return cleaned, counts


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
        teacher_timeout_s: float = 300.0,
        sleep: Callable[[float], None] = time.sleep,
    ):
        """Bind to the session factory (jobs open their own sessions), the runtime and disk.

        Args:
            session_factory: For the worker thread and the request thread alike.
            runtime: Where the local teacher runs (``None`` disables the local teacher).
            datasets_dir: ``data/datasets``.
            teacher_base_url: OpenAI-compatible URL for the ``endpoint`` teacher.
            teacher_model: Model name the teacher endpoint serves.
            teacher_api_key: Bearer key for the teacher endpoint (required off this machine).
            teacher_timeout_s: Seconds to wait for one teacher reply.
            sleep: Waits between retries (tests inject a recorder).
        """
        self._sessions = session_factory
        self._runtime = runtime
        self._dir = datasets_dir
        self._teacher_base_url = teacher_base_url
        self._teacher_model = teacher_model
        self._teacher_api_key = teacher_api_key
        self._teacher_timeout_s = teacher_timeout_s
        self._sleep = sleep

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
            if body.teacher == "endpoint":
                self._check_endpoint(session)
        if body.teacher == "cloud":
            raise InvalidInputError(
                "the cloud teacher is wired up with the M6 cloud client in Phase 5; "
                "use 'local' or 'endpoint'"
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

    # --- the endpoint teacher's preconditions --------------------------------------------

    def _endpoint_target(self) -> tuple[str, str]:
        """The configured teacher URL and model, or an error naming the missing setting."""
        url, model = self._teacher_base_url, self._teacher_model
        if not url or not model:
            raise InvalidInputError(
                "the endpoint teacher needs NEXUS_TEACHER_BASE_URL and NEXUS_TEACHER_MODEL"
            )
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise InvalidInputError(
                "NEXUS_TEACHER_BASE_URL must be an http(s) URL such as http://127.0.0.1:8080/v1"
            )
        if parts.username or parts.password:
            # httpx would send them as Basic auth instead of the key, and log them.
            raise InvalidInputError(
                "NEXUS_TEACHER_BASE_URL must not contain a user or password; put the key in "
                "NEXUS_TEACHER_API_KEY"
            )
        return url, model

    def _teacher_key(self, url: str) -> str:
        """The Bearer key to send: the configured one, or the placeholder on loopback."""
        if self._teacher_api_key:
            return self._teacher_api_key
        if _is_loopback_url(url):
            return LOOPBACK_PLACEHOLDER_KEY
        raise InvalidInputError(
            f"the endpoint teacher at {_url_host(url)} is not on this machine, so it needs "
            "NEXUS_TEACHER_API_KEY. For a keyless mlx_lm.server reached over Tailscale or a "
            "LAN, any placeholder value works (the server ignores it).",
            detail={"setting": "NEXUS_TEACHER_API_KEY", "teacher_host": _url_host(url)},
        )

    def _check_endpoint(self, session: Any) -> None:
        """Refuse, before any request, an endpoint run that cannot or may not happen.

        Raises:
            InvalidInputError: The URL or model is not set, or an off-machine URL has no key.
            ForbiddenError: ``hard_local`` is on and the teacher is not on this machine.
        """
        url, _ = self._endpoint_target()
        self._teacher_key(url)
        if not _is_loopback_url(url) and bool(SettingsStore(session).get("hard_local")):
            raise ForbiddenError(
                f"hard_local is on, so the task's examples may not go to the endpoint teacher "
                f"at {_url_host(url)}, which is not on this machine. Turn hard_local off in "
                "Settings, or run the teacher on this machine.",
                detail={"setting": "hard_local", "teacher_host": _url_host(url)},
            )

    def _teacher_client(self) -> OpenAICompatibleClient:
        """Build the OpenAI-compatible client for the ``endpoint`` teacher."""
        url, model = self._endpoint_target()
        key = self._teacher_key(url)
        from nexus.modules.m6_dispatcher.cloud import OpenAICompatibleClient

        return OpenAICompatibleClient(
            base_url=url,
            api_key=key,
            model=model,
            prices={},
            name="teacher",
            timeout=self._teacher_timeout_s,
        )

    def run(self, ctx: JobContext, body: GenerateIn, job_id: str) -> dict[str, Any]:
        """The job body (runs in a worker thread). Returns ``{"dataset_id": ...}``."""
        started = time.perf_counter()
        with self._sessions() as session:
            task = session.get(Task, body.task_id)
            assert task is not None
            if body.teacher == "endpoint":
                self._check_endpoint(session)  # settings may have changed since start()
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
        candidates, teacher_fields = self._generate(
            ctx,
            spec=spec,
            seeds=seed_pairs,
            body=body,
            task_type=task_type,
            output_schema=output_schema,
        )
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
            teacher_fields=teacher_fields,
            duration_s=time.perf_counter() - started,
        )
        ctx.progress(1.0, "done")
        return {"dataset_id": dataset_id, "kept": len(kept), "generated": len(candidates)}

    def _generate(
        self,
        ctx: JobContext,
        *,
        spec: dict[str, Any],
        seeds: list[tuple[str, str]],
        body: GenerateIn,
        task_type: str,
        output_schema: dict[str, Any],
    ) -> tuple[list[Candidate], dict[str, Any]]:
        """Ask the teacher for ``target_size`` new examples (plus 25 % headroom for curation).

        Returns:
            ``(candidates, teacher fields)``: every parsed candidate, format-invalid ones
            included so curation counts them, and the ``backend`` / ``teacher_*`` fields for
            the health report and ``meta.json``.
        """
        wanted = wanted_candidates(body.target_size)
        if body.teacher == "endpoint":
            return self._generate_via_endpoint(
                ctx,
                spec=spec,
                seeds=seeds,
                body=body,
                task_type=task_type,
                output_schema=output_schema,
                wanted=wanted,
            )
        if self._runtime is None:
            raise InvalidInputError("no runtime available for the local teacher")
        runtime = self._runtime
        backend = runtime.backend
        if hasattr(backend, "synthesize_examples"):
            # The mock's template generator: instant and deterministic.
            pairs = backend.synthesize_examples(seeds, wanted, seed=body.seed)
            ctx.progress(0.6, f"generated {len(pairs)} candidates (template teacher)")
            usage = TeacherUsage(
                calls=1, attempts=1, requested_blocks=wanted, parsed_blocks=len(pairs)
            )
            candidates = [Candidate(i, o) for i, o in pairs]
            return candidates, _non_endpoint_fields(usage, runtime.backend_name)

        usage = TeacherUsage()

        def complete(messages: list[ChatMessage]) -> tuple[str, str | None, int, int]:
            usage.attempts += 1
            result = runtime.generate(
                messages, max_tokens=TEACHER_MAX_TOKENS, temperature=TEACHER_TEMPERATURE
            )
            return result.text, result.model or None, result.prompt_tokens, result.completion_tokens

        candidates = self._teacher_loop(
            ctx,
            complete,
            system_prompt=_teacher_system_prompt(spec, output_schema),
            seeds=seeds,
            body=body,
            task_type=task_type,
            output_schema=output_schema,
            wanted=wanted,
            usage=usage,
        )
        return candidates, _non_endpoint_fields(usage, runtime.backend_name)

    def _teacher_loop(
        self,
        ctx: JobContext,
        complete: CompleteFn,
        *,
        system_prompt: str,
        seeds: list[tuple[str, str]],
        body: GenerateIn,
        task_type: str,
        output_schema: dict[str, Any],
        wanted: int,
        usage: TeacherUsage,
    ) -> list[Candidate]:
        """The generation loop both real teachers share.

        Each call shows ``BATCH_PER_CALL`` seeds picked by ``teacher.plan_shots`` (for
        classification, eight different labels, rotating) and asks for that many new examples.
        Only candidates that pass ``curation.validate_format`` count toward ``wanted``; the
        others are kept in the result so curation reports them as ``format_invalid``. The loop
        stops at ``wanted`` format-valid candidates or after ``max_calls(wanted)`` calls. Each
        call's log line has its token counts, and the loop's last log line is the
        ``teacher_usage`` JSON (``USAGE_LOG_PREFIX``), written even when a call fails or the
        job is cancelled.

        Args:
            ctx: The job context (progress, logs, cancellation).
            complete: Sends one conversation; returns text, served model and token counts.
            system_prompt: The teacher's system message.
            seeds: The shots to choose from (already scrubbed when they leave this machine).
            body: The request (its ``seed`` drives the shot choice).
            task_type: For format validation and the parser's multi-line rule.
            output_schema: Labels or fields.
            wanted: Format-valid candidates to collect.
            usage: Filled in as the loop runs.

        Returns:
            Every parsed candidate.
        """
        labels = classify_labels(output_schema, seeds) if task_type == "classify" else []
        cap = max_calls(wanted)
        candidates: list[Candidate] = []
        valid = 0
        try:
            while valid < wanted and usage.calls < cap:
                ctx.check_cancelled()
                usage.calls += 1
                call = usage.calls
                plan = plan_shots(seeds, call=call, seed=body.seed, labels=labels, k=BATCH_PER_CALL)
                usage.shot_indices.update(plan.indices)
                usage.requested_blocks += BATCH_PER_CALL
                messages = [
                    ChatMessage("system", system_prompt),
                    ChatMessage("user", batch_prompt(plan, call=call, k=BATCH_PER_CALL)),
                ]
                text, served, tokens_in, tokens_out = complete(messages)
                usage.tokens_in += tokens_in
                usage.tokens_out += tokens_out
                usage.served_model = served or usage.served_model
                batch = parse_teacher_blocks(text, multiline_output=task_type != "classify")
                ok = sum(validate_format(o, task_type, output_schema) is not None for _, o in batch)
                usage.parsed_blocks += len(batch)
                valid += ok
                candidates.extend(Candidate(i, o) for i, o in batch)
                ctx.log(
                    f"teacher call {call}: {len(batch)} parsed of {BATCH_PER_CALL} asked, "
                    f"{ok} format-valid; {valid}/{wanted} so far; "
                    f"{tokens_in} tokens in, {tokens_out} out"
                )
                ctx.progress(0.05 + 0.6 * min(1.0, valid / wanted), f"{valid}/{wanted} generated")
            if valid < wanted:
                ctx.log(f"stopped at the cap of {cap} calls with {valid}/{wanted} format-valid")
        finally:
            # Also when a call fails for good or the job is cancelled: what was spent on a paid
            # teacher stays on record in the job log, even with no dataset to report it in.
            ctx.log(f"{USAGE_LOG_PREFIX}{json.dumps(usage.to_dict())}")
        return candidates

    def _complete_with_retry(
        self,
        ctx: JobContext,
        client: OpenAICompatibleClient,
        messages: list[ChatMessage],
        usage: TeacherUsage,
    ) -> CloudResult:
        """One teacher call, retried with 1, 2, 4 s backoff when the failure is transient.

        Retries transport errors, HTTP 408, 409, 429 and 5xx, and malformed 200 replies.
        Anything else (a bad key, a wrong path or model, a configuration error) fails at once.
        Cancellation is checked before every attempt and after every wait.

        Raises:
            UpstreamError: The last failure, naming the teacher host and the attempts made;
                its detail carries the job's ``teacher_usage`` so far.
        """
        host = _url_host(client.base_url)
        for attempt in range(1, TEACHER_RETRIES + 2):
            ctx.check_cancelled()
            usage.attempts += 1
            try:
                return client.complete(
                    messages, max_tokens=TEACHER_MAX_TOKENS, temperature=TEACHER_TEMPERATURE
                )
            except UpstreamError as exc:
                retryable = _retryable(exc)
                if not retryable or attempt > TEACHER_RETRIES:
                    status = exc.detail.get("status")
                    hint = _STATUS_HINTS.get(status, "") if isinstance(status, int) else ""
                    raise UpstreamError(
                        f"teacher endpoint {host} failed after {attempt} attempt(s): "
                        f"{exc.message}{hint}",
                        detail={
                            **exc.detail,
                            "teacher_host": host,
                            "attempts": attempt,
                            "teacher_usage": usage.to_dict(),  # the job's spend until now
                        },
                    ) from exc
                delay = RETRY_BASE_DELAY_S * 2 ** (attempt - 1)
                ctx.log(f"teacher attempt {attempt} failed ({exc.message}); retry in {delay:g} s")
                self._sleep(delay)
                ctx.check_cancelled()
        raise AssertionError("unreachable: the last attempt returns or raises")

    def _generate_via_endpoint(
        self,
        ctx: JobContext,
        *,
        spec: dict[str, Any],
        seeds: list[tuple[str, str]],
        body: GenerateIn,
        task_type: str,
        output_schema: dict[str, Any],
        wanted: int,
    ) -> tuple[list[Candidate], dict[str, Any]]:
        """Generate through an OpenAI-compatible teacher; see ``_generate`` for the result."""
        client = self._teacher_client()
        host = _url_host(client.base_url)
        off_machine = not _is_loopback_url(client.base_url)
        if off_machine:  # the data leaves this machine: M7 scrubs every shot first
            sent, entities = _scrub_seeds(seeds, task_type, output_schema)
        else:  # loopback: the data stays on this machine
            sent, entities = seeds, [0] * len(seeds)
        ctx.log(
            f"teacher: {client.model} at {host} "
            f"({'off this machine, shots scrubbed by M7' if off_machine else 'this machine'})"
        )
        usage = TeacherUsage()

        def complete(messages: list[ChatMessage]) -> tuple[str, str | None, int, int]:
            result = self._complete_with_retry(ctx, client, messages, usage)
            return result.text, result.model, result.tokens_in, result.tokens_out

        candidates = self._teacher_loop(
            ctx,
            complete,
            system_prompt=_teacher_system_prompt(spec, output_schema),
            seeds=sent,
            body=body,
            task_type=task_type,
            output_schema=output_schema,
            wanted=wanted,
            usage=usage,
        )
        privacy = {
            "seed_entities_redacted": sum(entities[i] for i in usage.shot_indices),
            "seeds_sent": len(usage.shot_indices),
        }
        if off_machine:
            ctx.log(
                f"{privacy['seeds_sent']} seed examples sent with "
                f"{privacy['seed_entities_redacted']} entities redacted"
            )
        fields = {
            "backend": "endpoint",
            "teacher_model": client.model,
            "teacher_model_served": usage.served_model,
            "teacher_host": host,
            "teacher_off_machine": off_machine,
            "teacher_usage": usage.to_dict(),
            "teacher_seeded": False,  # GenerateIn.seed picks the shots, but is not sent
            "teacher_privacy": privacy,
            "teacher_cost_usd": None,
            "teacher_cost_note": COST_NOTE,
        }
        return candidates, fields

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
        teacher_fields: dict[str, Any],
        duration_s: float,
    ) -> str:
        """Store synthetic rows, split, write JSONL files, create the ``datasets`` row.

        ``teacher_fields`` (``backend`` and the ``teacher_*`` provenance and usage) go into
        both ``meta.json`` and the health report.
        """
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
                **teacher_fields,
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
                **teacher_fields,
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
