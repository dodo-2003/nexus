"""The cost dry-run: plan every step, mark the paid ones, and quote them before anything runs.

What this file does: ``build_plan`` lists the run's steps and marks a step **paid** when money
can leave the machine: synthesis with ``teacher: endpoint`` at a URL that is not loopback
(localhost, 127.0.0.1, ::1), and the ``cloud`` evaluation candidate with the
``openai_compatible`` client at a URL that is not loopback (the mock cloud, and a cloud
stand-in such as ``mlx_lm.server`` on this machine, are free). Tokens are **estimated** as
characters / 4 from the prompts M3 and M8 would really send (compiled by M2's Blueprint
compiler, with M3's batch size and call-cap factor imported from M3), over the held-out rows
M8 is expected to score (``pack.expected_scored``: the same seeded, stratified selection the
runner sends). The synthesis upper bound uses M3's call cap,
``max(2, ceil(wanted / BATCH_PER_CALL) * MAX_CALLS_FACTOR)``, and for an endpoint teacher
counts every retry M3 may send (``1 + TEACHER_RETRIES`` attempts per call), because a
provider may bill a request that timed out. With ``training.adapter_zip`` synthesis and
training are replaced by one free import step. Paid steps are priced from the config's
``prices``; a paid step without prices is refused. ``CostPlan.render`` prints the table.
Proposal: the costing section ("disclosed one-time cost"); M8 ("cost per thousand requests").
Connects: ``runner.py`` builds, prints and gates on the plan, and writes
``cost_estimate.json``; the constants marked "mirrors" must follow M3 and M8 if they change.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urlparse

from nexus.experiments.config import ExperimentConfig, PricesConfig
from nexus.experiments.errors import BenchError
from nexus.experiments.features import ApiFeatures
from nexus.experiments.pack import ImportPreview, Pack, expected_scored, preview_m2_import
from nexus.modules.m2_acquisition.schemas import ExampleIn
from nexus.modules.m2_acquisition.service import BlueprintCompiler
from nexus.modules.m3_synthetic.service import BATCH_PER_CALL, MAX_CALLS_FACTOR
from nexus.modules.m6_dispatcher.cloud import is_loopback_url

CHARS_PER_TOKEN = 4
SYNTHESIS_HEADROOM = 1.25  # mirrors SyntheticService: wanted = int(target_size * 1.25)
FEW_SHOTS = 8  # mirrors SyntheticService: 8 few-shot seeds in every call
M3_MAX_TOKENS_PER_CALL = min(1024, 120 * BATCH_PER_CALL)  # mirrors SyntheticService
# mirrors m3_synthetic.service.TEACHER_RETRIES (PR #3): an endpoint call is sent up to 1 + 3
# times. Kept here rather than imported so this branch runs without PR #3's M3.
TEACHER_RETRIES = 3
M8_MAX_TOKENS = 64  # mirrors EvaluationService.run: max_tokens per answer
METHOD = (
    "estimate: tokens = characters / 4 of the prompts M3 and M8 would send; output = the "
    "expected answer length. The upper bound uses max_tokens and M3's call cap "
    "max(2, ceil(wanted / BATCH_PER_CALL) * MAX_CALLS_FACTOR), and for an endpoint teacher "
    "(1 + TEACHER_RETRIES) = 4 attempts per call, since a timed-out request may still be billed"
)


def m3_call_cap(target_size: int) -> int:
    """M3's cap on teacher calls for ``target_size``: mirrors ``SyntheticService``.

    Args:
        target_size: ``synthesis.target_size``.

    Returns:
        ``max(2, ceil(wanted / BATCH_PER_CALL) * MAX_CALLS_FACTOR)`` with
        ``wanted = int(target_size * 1.25)``.
    """
    wanted = int(target_size * SYNTHESIS_HEADROOM)
    return max(2, math.ceil(wanted / BATCH_PER_CALL) * MAX_CALLS_FACTOR)


def is_loopback(url: str) -> bool:
    """True when ``url`` points at this machine (localhost, 127.0.0.0/8 or ::1).

    The same test M6's cloud client uses to let a server on this machine run without a key.

    Args:
        url: An http(s) URL.

    Returns:
        Whether calls to it stay on this machine.
    """
    return is_loopback_url(url)


def estimate_tokens(chars: int) -> int:
    """Characters / 4, rounded up: a rough count, labelled as an estimate wherever shown."""
    return math.ceil(chars / CHARS_PER_TOKEN)


@dataclass(slots=True)
class PlanStep:
    """One step of the run and what it may cost."""

    step: str
    what: str
    paid: bool
    why: str
    calls: int | None = None
    calls_max: int | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    tokens_in_max: int | None = None
    tokens_out_max: int | None = None
    usd: float | None = None
    usd_max: float | None = None


@dataclass(slots=True)
class CostPlan:
    """Every step of a run, priced where it is paid."""

    steps: list[PlanStep]
    prices: PricesConfig | None
    heldout_rows: int
    eval_rows: int
    notes: list[str] = field(default_factory=list)

    @property
    def paid_steps(self) -> list[PlanStep]:
        """The steps that can spend money."""
        return [s for s in self.steps if s.paid]

    @property
    def is_paid(self) -> bool:
        """True when any step can spend money."""
        return bool(self.paid_steps)

    @property
    def missing_prices(self) -> bool:
        """True when a paid step cannot be quoted because the config has no prices."""
        return self.is_paid and self.prices is None

    @property
    def total_usd(self) -> float | None:
        """Expected spend over the paid steps (``None`` without prices)."""
        if self.missing_prices:
            return None
        return round(sum(s.usd or 0.0 for s in self.paid_steps), 6)

    @property
    def total_usd_max(self) -> float | None:
        """Upper-bound spend over the paid steps (``None`` without prices)."""
        if self.missing_prices:
            return None
        return round(sum(s.usd_max or 0.0 for s in self.paid_steps), 6)

    def to_dict(self) -> dict[str, Any]:
        """The plan as written to ``cost_estimate.json``."""
        return {
            "estimated": True,
            "method": METHOD,
            "chars_per_token": CHARS_PER_TOKEN,
            "prices": self.prices.model_dump() if self.prices else None,
            "paid": self.is_paid,
            "total_usd": self.total_usd,
            "total_usd_max": self.total_usd_max,
            "heldout_rows": self.heldout_rows,
            "eval_rows": self.eval_rows,
            "steps": [asdict(s) for s in self.steps],
            "notes": self.notes,
        }

    def render(self) -> str:
        """A table for the terminal."""

        def tokens(value: int | None, upper: int | None) -> str:
            if value is None:
                return "-"
            return f"{value:,}" + (f" (max {upper:,})" if upper not in (None, value) else "")

        def usd(step: PlanStep) -> str:
            if not step.paid:
                return "free"
            if step.usd is None:
                return "? (no prices)"
            more = f" (max {step.usd_max:.4f})" if step.usd_max not in (None, step.usd) else ""
            return f"{step.usd:.4f}{more}"

        rows = [("step", "est. tokens in", "est. tokens out", "USD", "what")]
        for s in self.steps:
            rows.append(
                (
                    s.step,
                    tokens(s.tokens_in, s.tokens_in_max),
                    tokens(s.tokens_out, s.tokens_out_max),
                    usd(s),
                    s.what,
                )
            )
        widths = [max(len(r[i]) for r in rows) for i in range(4)]
        lines = ["Cost plan (token counts are estimates: characters / 4)"]
        for r in rows:
            lines.append("  " + "  ".join(r[i].ljust(widths[i]) for i in range(4)) + "  " + r[4])
        if not self.is_paid:
            lines.append("  No paid steps: this run spends no money.")
        elif self.missing_prices:
            names = ", ".join(s.step for s in self.paid_steps)
            lines.append(f"  Paid steps ({names}) cannot be quoted: the config has no prices.")
        else:
            assert self.prices is not None
            source = f"; source: {self.prices.source}" if self.prices.source else ""
            lines.append(
                f"  Quote (estimate): USD {self.total_usd:.4f} expected, "
                f"USD {self.total_usd_max:.4f} upper bound, at USD "
                f"{self.prices.input_usd_per_1m}/{self.prices.output_usd_per_1m} per 1M "
                f"input/output tokens{source}"
            )
        for note in self.notes:
            lines.append(f"  note: {note}")
        return "\n".join(lines)


def _price(step: PlanStep, prices: PricesConfig | None) -> None:
    """Fill ``usd`` / ``usd_max`` of a paid step in place."""
    if not step.paid or prices is None:
        return

    def dollars(tokens_in: int | None, tokens_out: int | None) -> float:
        return round(
            (tokens_in or 0) / 1e6 * prices.input_usd_per_1m
            + (tokens_out or 0) / 1e6 * prices.output_usd_per_1m,
            6,
        )

    step.usd = dollars(step.tokens_in, step.tokens_out)
    step.usd_max = dollars(step.tokens_in_max, step.tokens_out_max)


def _block(ex: ExampleIn) -> str:
    """One few-shot block exactly as M3 formats it."""
    return f"INPUT: {ex.input}\nOUTPUT: {ex.output}\n---"


def _synthesis_step(
    config: ExperimentConfig, pack: Pack, preview: ImportPreview, generation_prompt: str
) -> PlanStep:
    """M3's generation calls, tokens estimated from the prompt M3 builds."""
    synthesis = config.synthesis
    wanted = int(synthesis.target_size * SYNTHESIS_HEADROOM)
    if synthesis.teacher == "local" and config.backend == "mock":
        return PlanStep(
            "synthesise",
            f"M3 mock template teacher, {synthesis.target_size} wanted (no model calls)",
            paid=False,
            why="the mock backend generates from templates",
        )
    prompt = generation_prompt
    if pack.task_type == "classify":
        labels = sorted(set(pack.task.get("labels") or []) | set(pack.labels()))
        prompt += f"\nAllowed outputs: {', '.join(labels)}."
    seeds = preview.train[:FEW_SHOTS]
    shots = "\n".join(_block(ex) for ex in seeds)
    user = (
        f"Here are examples:\n{shots}\n\nNow write {BATCH_PER_CALL} NEW examples. "
        "Vary wording, length and situations. Batch 1."
    )
    call_cap = m3_call_cap(synthesis.target_size)
    calls = min(call_cap, math.ceil(wanted / BATCH_PER_CALL))
    per_call_in = estimate_tokens(len(prompt) + len(user))
    sample = preview.train or pack.pool
    avg_block = sum(len(_block(ex)) + 1 for ex in sample) / len(sample)
    per_call_out = min(M3_MAX_TOKENS_PER_CALL, estimate_tokens(round(BATCH_PER_CALL * avg_block)))
    if synthesis.teacher == "endpoint":
        assert synthesis.base_url is not None
        host = urlparse(synthesis.base_url).hostname or synthesis.base_url
        paid = not is_loopback(synthesis.base_url)
        what = (
            f"M3 endpoint teacher {synthesis.model} at {host}, {synthesis.target_size} wanted "
            f"(upper bound: {call_cap} calls x {1 + TEACHER_RETRIES} attempts)"
        )
        why = "the teacher is not on this machine" if paid else "the teacher runs on this machine"
        calls_max = call_cap * (1 + TEACHER_RETRIES)  # every attempt may be billed
    else:
        paid = False
        what = f"M3 local teacher (resident {config.backend} model), {synthesis.target_size} wanted"
        why = "the resident model on this machine"
        calls_max = call_cap  # no HTTP, so no retries
    return PlanStep(
        "synthesise",
        what,
        paid=paid,
        why=why,
        calls=calls,
        calls_max=calls_max,
        tokens_in=per_call_in * calls,
        tokens_out=per_call_out * calls,
        tokens_in_max=per_call_in * calls_max,
        tokens_out_max=M3_MAX_TOKENS_PER_CALL * calls_max,
    )


def _eval_step(
    candidate: str, config: ExperimentConfig, rows: list[ExampleIn], system_prompt: str
) -> PlanStep:
    """One M8 candidate over the held-out rows."""
    if candidate != "cloud":
        return PlanStep(
            f"evaluate:{candidate}",
            f"M8 {candidate} on {len(rows)} held-out rows",
            paid=False,
            why="this machine (M8 reads its energy meter, or estimates watts x wall time)",
        )
    client = config.cloud_client
    on_machine = config.cloud_on_this_machine
    paid = client == "openai_compatible" and not on_machine
    model = f" {config.cloud.model}" if config.cloud and config.cloud.model else ""
    tokens_in = sum(estimate_tokens(len(system_prompt) + len(r.input)) for r in rows)
    tokens_out = M8_MAX_TOKENS * len(rows)
    if paid:
        why = "calls the provider"
    elif on_machine:
        why = "a cloud stand-in on this machine (loopback URL): nothing is paid"
    else:
        why = "the mock cloud answers on this machine"
    return PlanStep(
        "evaluate:cloud",
        f"M8 cloud candidate ({client}{model}) on {len(rows)} held-out rows, M7-redacted",
        paid=paid,
        why=why,
        calls=len(rows),
        calls_max=len(rows),
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        tokens_in_max=tokens_in,
        tokens_out_max=tokens_out,
    )


def build_plan(config: ExperimentConfig, pack: Pack, features: ApiFeatures) -> CostPlan:
    """Plan the run's steps and price the paid ones.

    Args:
        config: The experiment config.
        pack: The loaded pack.
        features: What the API supports (decides whether ``test.jsonl`` is imported).

    Returns:
        The plan; check ``missing_prices`` and ``is_paid`` before running.
    """
    preview = preview_m2_import(pack, explicit_split=features.explicit_split)
    spec = BlueprintCompiler.compile(pack.blueprint())
    test_note = (
        f"the rest as train; + {preview.official_test} test.jsonl rows as held_out"
        if features.explicit_split
        else "test.jsonl not imported (this API has no per-row split on example import)"
    )
    training = config.training
    iters = training.iters if training.iters is not None else "preset"
    steps = [
        PlanStep(
            "import",
            f"M2: {len(pack.pool)} pool rows, {preview.reserved_from_pool} reserved held-out; "
            f"{test_note}",
            paid=False,
            why="this run's own database",
        ),
    ]
    if training.adapter_zip:
        steps.append(
            PlanStep(
                "adapter",
                f"M5 import of {training.adapter_zip} (synthesis and training skipped)",
                paid=False,
                why="a file on this machine",
            )
        )
    else:
        steps += [
            _synthesis_step(config, pack, preview, str(spec["generation_prompt"])),
            PlanStep(
                "train",
                f"M4 on {config.backend}: preset {training.preset}, iters {iters}",
                paid=False,
                why="this machine",
            ),
        ]
    rows = expected_scored(
        pack,
        preview,
        official_only=features.scores_official_only,
        max_examples=config.evaluation.max_examples,
        heldout_seed=config.evaluation.heldout_seed,
    )
    steps += [
        _eval_step(c, config, rows, str(spec["system_prompt"]))
        for c in config.evaluation.candidates
    ]
    for step in steps:
        _price(step, config.prices)
    notes = []
    if any(s.step == "evaluate:cloud" for s in steps):
        notes.append(
            "cloud output tokens use M8's max_tokens (an upper bound); redaction changes the "
            "input length slightly"
        )
    if "cloud" in config.evaluation.candidates and config.cloud_on_this_machine:
        notes.append(
            "the cloud candidate runs on this machine, so it is free; metrics.json records "
            "what it would have cost at the config's prices under spend.as_if_paid, not as spend"
        )
    return CostPlan(
        steps=steps,
        prices=config.prices,
        heldout_rows=len(preview.held_out),
        eval_rows=len(rows),
        notes=notes,
    )


def refuse_without_prices(plan: CostPlan) -> None:
    """Stop a paid run that cannot be quoted.

    Args:
        plan: The plan from ``build_plan``.

    Raises:
        BenchError: A step is paid and the config has no ``prices``.
    """
    if plan.missing_prices:
        names = ", ".join(f"{s.step} ({s.why})" for s in plan.paid_steps)
        raise BenchError(
            f"paid step(s) without prices: {names}. Add prices to get a quote:\n"
            "  prices:\n    input_usd_per_1m: <USD>\n    output_usd_per_1m: <USD>\n"
            "    source: <pricing page and date>"
        )
