"""Benchmark packs: load ``task.json``, ``pool.jsonl`` and ``test.jsonl``, and preview M2.

What this file does: ``load_pack`` reads a pack folder, checks every line, and fails fast with
a message that says how to get a missing pack (the pinned ``fetch.py`` command). ``task.json``
is the body of M2's ``POST /api/v1/tasks/blueprint`` without ``examples``, plus optional
provenance keys (``source``, ``license``, ``revision``, ``metric``, ``citation``,
``homepage``) that are kept as ``Pack.provenance``, recorded in ``results/`` and never sent to
M2. The Blueprint is the endpoint that compiles the spec (the specialist's system prompt and
the teacher's generation prompt) that M3 and M8 read, while ``POST /api/v1/tasks`` would leave
the spec empty. The Blueprint needs 5 to 20 worked examples, so the runner takes them from
``pool.jsonl`` (round-robin over labels for classify tasks) and imports the rest of the pool
afterwards. For classify tasks the label list must cover the pool: the Blueprint freezes the
system prompt (what M8 and the training data tell the model) from it, so a pack without
``labels`` gets the pool's labels and a pack whose ``labels`` miss some pool label is refused.
Pool rows whose input is also in ``test.jsonl`` are dropped at load (before any sampling), so
no test input is trained on and M2's dedup cannot drop a test row in favour of its pool copy.
Each file is read once; its SHA-256 is taken from the bytes that were parsed, so a result names
the data that actually ran. ``preview_m2_import`` mirrors M2's rules (dedup, 20 % held-out per
batch by a stable hash, or ``split: train`` for the rest of the pool once the API keeps a
per-row split) with M2's own functions, so the dry-run and the cost quote know the held-out
set in advance; ``expected_scored`` says which of those rows M8 will score, with the same
seeded stratified selection the runner applies (``select_scored``, seeded by
``evaluation.heldout_seed`` and not by the experiment seed). ``subsample_pool`` draws
the logged-data size N (``pool.max_rows``): a seeded sample, stratified by label for classify
tasks, in file order; the hashes still name the full files.
Proposal: M2 Dual-mode Data Acquisition (held-out reserved before generation); M8.
Connects: ``runner.py`` posts ``Pack.blueprint_body()`` and ``Pack.rest_of_pool()``;
``cost.py`` uses the preview; the format is the ``task.json`` contract in
``benchmarks/README.md`` and ``experiments/README.md`` (change both together).
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from nexus.experiments.errors import BenchError
from nexus.modules.m2_acquisition.schemas import BlueprintIn, ExampleIn
from nexus.modules.m2_acquisition.service import choose_held_out, held_out_count, normalise

PACK_FILES = ("task.json", "pool.jsonl", "test.jsonl")
# task.json may hold every Blueprint field except the worked examples (taken from the pool).
TASK_FIELDS = frozenset(BlueprintIn.model_fields) - {"examples"}
# Where the data comes from: recorded in results/, never sent to M2 (roadmap section 3).
PROVENANCE_FIELDS = ("source", "license", "revision", "metric", "citation", "homepage")
# Keys the first Banking77 fetch.py wrote (before the task.json contract): a pack with them
# was fetched by an older script, and the error says to fetch it again.
LEGACY_TASK_FIELDS = frozenset({"slug", "description", "output_schema"})
FETCH_COMMAND = 'uv run --no-project --with "datasets>=3,<5" python {rel}/fetch.py'


def _blueprint_example_bounds() -> tuple[int, int]:
    """Min and max worked examples M2's Blueprint accepts (read from its schema, not copied)."""
    prop = BlueprintIn.model_json_schema()["properties"]["examples"]
    return int(prop.get("minItems", 1)), int(prop.get("maxItems", 20))


@dataclass(frozen=True, slots=True)
class Pack:
    """A loaded benchmark pack.

    ``task`` is the Blueprint body as sent (for classify, with the label list the runner
    resolved); ``provenance`` holds the ``task.json`` keys that say where the data comes from
    (never sent). ``sha256`` holds the hash of each file as it was read. ``warnings`` are data
    problems that do not stop the run; ``notes`` record what the runner filled in or changed.
    Both are printed and written to ``results/``. ``pool`` never holds a row whose input is in
    ``test.jsonl``: ``pool_dropped_test_overlap`` counts the rows dropped for that.
    """

    path: Path
    rel: str
    task: dict[str, Any]
    pool: list[ExampleIn]
    test: list[ExampleIn]
    blueprint_index: tuple[int, ...]
    warnings: tuple[str, ...]
    sha256: dict[str, str]
    notes: tuple[str, ...] = ()
    sampled_from: int | None = None  # pool rows (after the overlap drop) a sample came from
    provenance: dict[str, Any] = field(default_factory=dict)
    pool_dropped_test_overlap: int = 0

    @property
    def pool_rows_in_file(self) -> int:
        """Rows in ``pool.jsonl`` as read, before the overlap drop and any sample."""
        return (self.sampled_from or len(self.pool)) + self.pool_dropped_test_overlap

    @property
    def task_type(self) -> str:
        """The task type from ``task.json``: classify, extract, rewrite or generate."""
        return str(self.task["task_type"])

    def blueprint_examples(self) -> list[ExampleIn]:
        """The pool rows sent as the Blueprint's worked examples."""
        return [self.pool[i] for i in self.blueprint_index]

    def rest_of_pool(self) -> list[ExampleIn]:
        """The pool rows imported after the task exists (``POST /tasks/{id}/examples``)."""
        chosen = set(self.blueprint_index)
        return [ex for i, ex in enumerate(self.pool) if i not in chosen]

    def blueprint_body(self) -> dict[str, Any]:
        """The JSON body for ``POST /api/v1/tasks/blueprint``."""
        return {**self.task, "examples": [ex.model_dump() for ex in self.blueprint_examples()]}

    def blueprint(self) -> BlueprintIn:
        """The same body as M2's validated model (the cost quote compiles its prompts)."""
        return BlueprintIn.model_validate(self.blueprint_body())

    def labels(self) -> list[str]:
        """Labels in the pool (classify), sorted."""
        return sorted({ex.output for ex in self.pool})

    def official_test_keys(self) -> set[str]:
        """Normalised inputs that only ``test.jsonl`` has.

        ``load_pack`` already drops pool rows that repeat a test input, so this is every test
        input; the pool is still subtracted so a hand-built ``Pack`` cannot mislabel a row.

        Returns:
            The keys (``normalise(input)``) that mark a held-out row as an official test row.
        """
        pool = {normalise(ex.input) for ex in self.pool}
        return {normalise(ex.input) for ex in self.test} - pool


@dataclass(frozen=True, slots=True)
class ImportPreview:
    """What M2 will do with the pack: which rows end up held out and which seed M3."""

    held_out: list[ExampleIn]  # in creation order, which is the order M8 reads them in
    train: list[ExampleIn]  # in creation order (M3's few-shot seeds come first from here)
    reserved_from_pool: int  # M2's reservations (the Blueprint's only, with an explicit split)
    official_test: int  # test.jsonl rows imported as held_out (0 without an explicit split)
    duplicates_skipped: int


def _missing_message(path: Path, rel: str) -> str:
    """Say how to get the pack: the pinned ``fetch.py`` command, run from the repo root.

    ``fetch.py`` needs Hugging Face ``datasets``, which is not in the backend environment, so
    the command runs it in a throwaway ``uv`` environment (benchmarks/README.md).
    """
    rel = rel.rstrip("/")
    files = ", ".join(PACK_FILES)
    command = FETCH_COMMAND.format(rel=rel)
    if (path / "fetch.py").is_file():
        return f"pack not fetched yet: from the repo root run {command} (it writes {files})"
    if rel.startswith("benchmarks/"):
        return f"pack not found: from the repo root run {command} (it writes {files})"
    return f"pack not found: {path} needs {files} (see experiments/README.md)"


def _text(path: Path, raw: bytes) -> str:
    """Decode a pack file (UTF-8, an optional BOM is dropped).

    Args:
        path: The file, for the error message.
        raw: Its bytes as read.

    Returns:
        The text.

    Raises:
        BenchError: The file is not UTF-8.
    """
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BenchError(f"{path}: not UTF-8 text ({exc.reason} at byte {exc.start})") from exc


def _read_task(path: Path, raw: bytes) -> tuple[dict[str, Any], dict[str, Any]]:
    """Parse ``task.json``: Blueprint fields plus optional provenance, and no ``examples``.

    Args:
        path: The file, for error messages.
        raw: Its bytes as read.

    Returns:
        ``(blueprint, provenance)``: the Blueprint fields as given, and the provenance keys
        (``PROVENANCE_FIELDS``) that were present, in that order.

    Raises:
        BenchError: Not JSON, not an object, carries ``examples``, or has unknown fields.
    """
    try:
        data = json.loads(_text(path, raw))
    except json.JSONDecodeError as exc:
        raise BenchError(f"{path}: not valid JSON ({exc.msg}, line {exc.lineno})") from exc
    if not isinstance(data, dict):
        raise BenchError(f"{path}: must be a JSON object")
    if "examples" in data:
        raise BenchError(
            f"{path}: must not carry examples; the runner takes the Blueprint's worked "
            "examples from pool.jsonl"
        )
    unknown = sorted(set(data) - TASK_FIELDS - set(PROVENANCE_FIELDS))
    if unknown:
        legacy = (
            "; this looks like a task.json from an older fetch.py: run the pack's fetch.py "
            "again (benchmarks/README.md has the command)"
            if set(unknown) & LEGACY_TASK_FIELDS
            else ""
        )
        raise BenchError(
            f"{path}: unknown field(s) {unknown}; allowed: {sorted(TASK_FIELDS)} (the body of "
            f"POST /api/v1/tasks/blueprint without examples) and the provenance keys "
            f"{list(PROVENANCE_FIELDS)}{legacy}"
        )
    provenance = {key: data[key] for key in PROVENANCE_FIELDS if key in data}
    blueprint = {key: value for key, value in data.items() if key not in provenance}
    return blueprint, provenance


def _read_jsonl(path: Path, raw: bytes) -> list[ExampleIn]:
    """Parse ``{"input", "output"}`` lines; other keys are allowed and ignored.

    Args:
        path: The file, for error messages.
        raw: Its bytes as read.

    Returns:
        One example per non-empty line, with input and output stripped.

    Raises:
        BenchError: A line that is not a JSON object with non-empty ``input`` and ``output``.
    """
    rows: list[ExampleIn] = []
    for n, line in enumerate(_text(path, raw).splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise BenchError(f"{path}:{n}: not valid JSON ({exc.msg})") from exc
        if not isinstance(obj, dict):
            raise BenchError(f"{path}:{n}: each line must be a JSON object")
        inp, out = obj.get("input"), obj.get("output")
        if not (isinstance(inp, str) and inp.strip() and isinstance(out, str) and out.strip()):
            raise BenchError(f'{path}:{n}: needs non-empty string fields "input" and "output"')
        try:
            rows.append(ExampleIn(input=inp.strip(), output=out.strip()))
        except ValidationError as exc:
            raise BenchError(f"{path}:{n}: {exc.errors()[0]['msg']}") from exc
    return rows


def _pick_blueprint(pool: list[ExampleIn], task_type: str, k: int) -> tuple[int, ...]:
    """Choose up to ``k`` pool rows: round-robin over labels (classify), else the first ``k``."""
    if task_type != "classify":
        return tuple(range(min(k, len(pool))))
    by_label: dict[str, list[int]] = {}
    for i, ex in enumerate(pool):
        by_label.setdefault(ex.output, []).append(i)
    picked: list[int] = []
    depth = 0
    while len(picked) < min(k, len(pool)):
        for indices in by_label.values():
            if depth < len(indices) and len(picked) < k:
                picked.append(indices[depth])
        depth += 1
    return tuple(sorted(picked))


def _short(items: list[str], limit: int = 10) -> str:
    """At most ``limit`` items of a list for a message, with how many were left out."""
    more = f" and {len(items) - limit} more" if len(items) > limit else ""
    return f"{items[:limit]}{more}"


def _resolve_labels(
    path: Path, task: dict[str, Any], pool: list[ExampleIn]
) -> tuple[dict[str, Any], list[str]]:
    """Classify tasks: make the Blueprint's label list cover every label in the pool.

    M2's Blueprint freezes the specialist's system prompt (which M8 sends to base, adapter and
    cloud, and which M3 writes into the training data) and the teacher prompt from
    ``labels``. Without ``labels`` M2 takes them from the at most 20 worked examples, so on
    BANKING77 the models would be told only 20 of 77 classes exist: lower base and cloud
    scores and an inflated delta.

    Args:
        path: The pack folder, for messages.
        task: ``task.json`` as parsed.
        pool: The pool rows.

    Returns:
        ``(task, notes)``: the task with ``labels`` filled from the pool when it had none,
        and a note saying so (empty when nothing was filled in).

    Raises:
        BenchError: ``labels`` is given but misses labels the pool uses.
    """
    if task.get("task_type") != "classify":
        return task, []
    pool_labels = sorted({ex.output for ex in pool})
    declared = task.get("labels")
    if not declared:
        note = (
            f"task.json has no labels: the runner sends the {len(pool_labels)} labels found in "
            "pool.jsonl, so the compiled system and teacher prompts name every class"
        )
        return {**task, "labels": pool_labels}, [note]
    if not (isinstance(declared, list) and all(isinstance(x, str) for x in declared)):
        return task, []  # M2's Blueprint validation reports the wrong type
    missing = sorted(set(pool_labels) - set(declared))
    if missing:
        raise BenchError(
            f"{path / 'task.json'}: pool.jsonl uses {len(missing)} label(s) missing from "
            f"labels: {_short(missing)}. M2 freezes the system prompt from these labels, so the "
            "models would never be told those classes exist. Add them to labels, or leave "
            "labels out to use the pool's"
        )
    return task, []


def _drop_test_overlap(pool: list[ExampleIn], test: list[ExampleIn]) -> tuple[list[ExampleIn], int]:
    """Drop pool rows whose input is also a ``test.jsonl`` input (``normalise``: case, spacing).

    M2 skips an input it already has, and the pool is imported before ``test.jsonl``, so
    without this the pool copy would be trained on and the test row never imported or scored.

    Args:
        pool: The pool rows as read.
        test: The test rows.

    Returns:
        ``(kept, dropped)``: the pool rows left, in file order, and how many were dropped.
    """
    test_keys = {normalise(ex.input) for ex in test}
    kept = [ex for ex in pool if normalise(ex.input) not in test_keys]
    return kept, len(pool) - len(kept)


def _warnings(
    task: dict[str, Any],
    pool: list[ExampleIn],
    test: list[ExampleIn],
    dropped: int = 0,
) -> list[str]:
    """Data problems that do not stop the run (printed and written to ``results/``).

    Args:
        task: The Blueprint body as it will be sent (labels resolved).
        pool: The pool rows (after the test-overlap drop).
        test: The test rows.
        dropped: Pool rows dropped because their input is in ``test.jsonl``.

    Returns:
        One message per problem.
    """
    out: list[str] = []
    if dropped:
        out.append(
            f"{dropped} pool.jsonl row(s) repeat a test.jsonl input (ignoring case and "
            "spacing): the runner drops them from the pool before sampling and import "
            "(pool_dropped_test_overlap), so no test input is trained on (and, when "
            "test.jsonl is imported as held-out, those test rows are in it)"
        )
    duplicates = len(test) - len({normalise(ex.input) for ex in test})
    if duplicates:
        out.append(
            f"{duplicates} test.jsonl row(s) repeat an earlier test.jsonl input (ignoring case "
            "and spacing): when test.jsonl is imported as held-out, M2's dedup keeps only the "
            "first, so those rows are never scored (heldout.imported.official_test_dropped)"
        )
    if task.get("task_type") == "classify":
        pool_labels = {ex.output for ex in pool}
        unseen = sum(1 for ex in test if ex.output not in pool_labels)
        if unseen:
            out.append(f"{unseen} test.jsonl row(s) have a label that never appears in pool.jsonl")
        labels = task.get("labels")
        declared = set(labels) if isinstance(labels, list) else set()
        unlisted = sorted({ex.output for ex in test} - declared)
        if unlisted:
            out.append(
                f"test.jsonl uses {len(unlisted)} label(s) the task does not list: "
                f"{_short(unlisted)}; the models are never told these classes exist, so those "
                "rows cannot be answered correctly"
            )
    return out


def load_pack(pack: str, repo_root: Path) -> Pack:
    """Load and check a benchmark pack.

    Args:
        pack: The folder as written in the config (relative to the repo root, or absolute).
        repo_root: The repository root.

    Returns:
        The loaded pack.

    Raises:
        BenchError: Missing pack or file, a bad line, a classify label list that misses pool
            labels, or a ``task.json`` M2 would reject.
    """
    given = Path(pack)
    path = given if given.is_absolute() else repo_root / given
    if not (path / "task.json").is_file():
        raise BenchError(_missing_message(path, pack))
    missing = [name for name in PACK_FILES if not (path / name).is_file()]
    if missing:
        raise BenchError(f"pack {pack} is incomplete: missing {', '.join(missing)}")

    raw = {name: (path / name).read_bytes() for name in PACK_FILES}  # read once, hash these
    task, provenance = _read_task(path / "task.json", raw["task.json"])
    read_pool = _read_jsonl(path / "pool.jsonl", raw["pool.jsonl"])
    test = _read_jsonl(path / "test.jsonl", raw["test.jsonl"])
    if not test:
        raise BenchError(f"{path / 'test.jsonl'} is empty; the pack needs its held-out test split")
    # The labels come from the pool as read: a class whose pool rows all repeat test inputs
    # still exists, and the prompts must still name it.
    task, notes = _resolve_labels(path, task, read_pool)
    pool, dropped = _drop_test_overlap(read_pool, test)
    if dropped:
        notes.append(
            f"pool_dropped_test_overlap: {dropped} of {len(read_pool)} pool.jsonl rows dropped "
            "because their input is also in test.jsonl (the pack hashes name the full files)"
        )
    lo, hi = _blueprint_example_bounds()
    if len(pool) < lo:
        left = f" ({dropped} dropped as test overlap)" if dropped else ""
        raise BenchError(
            f"{path / 'pool.jsonl'} has {len(pool)} usable rows{left}; M2's Blueprint needs {lo}"
        )

    index = _pick_blueprint(pool, str(task.get("task_type", "")), hi)
    loaded = Pack(
        path=path,
        rel=pack,
        task=task,
        pool=pool,
        test=test,
        blueprint_index=index,
        warnings=tuple(_warnings(task, pool, test, dropped)),
        sha256={name: hashlib.sha256(data).hexdigest() for name, data in raw.items()},
        notes=tuple(notes),
        provenance=provenance,
        pool_dropped_test_overlap=dropped,
    )
    try:
        loaded.blueprint()
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'task'}: {e['msg']}" for e in exc.errors()
        )
        raise BenchError(
            f"{path / 'task.json'} does not fit M2's Blueprint (POST /api/v1/tasks/blueprint): "
            f"{problems}"
        ) from exc
    return loaded


def _stratified(pool: list[ExampleIn], k: int, rng: random.Random) -> list[int]:
    """``k`` pool indices that keep each label's share (largest remainder, one row at least).

    Args:
        pool: The pool rows (``output`` is the label).
        k: How many to draw (fewer than ``len(pool)``).
        rng: The seeded generator.

    Returns:
        The chosen indices.
    """
    by_label: dict[str, list[int]] = {}
    for i, ex in enumerate(pool):
        by_label.setdefault(ex.output, []).append(i)
    labels = sorted(by_label)
    if k < len(labels):  # fewer rows than classes: one row each for k random labels
        return [rng.choice(by_label[label]) for label in rng.sample(labels, k)]
    exact = {label: k * len(by_label[label]) / len(pool) for label in labels}
    quota = {label: min(len(by_label[label]), max(1, int(exact[label]))) for label in labels}
    while sum(quota.values()) > k:  # the one-row floor overshot: take from the most over
        over = max(
            (label for label in labels if quota[label] > 1),
            key=lambda label: (quota[label] - exact[label], quota[label]),
        )
        quota[over] -= 1
    order = sorted(
        labels, key=lambda label: (exact[label] - int(exact[label]), rng.random()), reverse=True
    )
    while sum(quota.values()) < k:  # the largest remainders first
        grew = False
        for label in order:
            if sum(quota.values()) < k and quota[label] < len(by_label[label]):
                quota[label] += 1
                grew = True
        if not grew:
            break
    return [i for label in labels for i in rng.sample(by_label[label], quota[label])]


def subsample_pool(pack: Pack, max_rows: int, seed: int) -> Pack:
    """The pack with a seeded sample of ``max_rows`` pool rows (``pool.max_rows``, E1's N).

    Classify pools are sampled per label in proportion (every label keeps at least one row
    when ``max_rows`` allows); other pools uniformly. The rows keep their file order, the
    Blueprint examples and warnings are worked out again on the sample, and the label list
    stays the one resolved from the whole pool, so the prompts still name every class.

    Args:
        pack: The loaded pack.
        max_rows: How many pool rows to keep.
        seed: The experiment seed (the same seed gives the same sample).

    Returns:
        The sampled pack (``sampled_from`` set), or ``pack`` with a note when the pool already
        has at most ``max_rows`` rows.
    """
    total = len(pack.pool)
    if max_rows >= total:
        note = f"pool.max_rows {max_rows} >= the pool's {total} rows: the whole pool is used"
        return replace(pack, notes=(*pack.notes, note))
    rng = random.Random(f"nexus-pool:{seed}")
    if pack.task_type == "classify":
        chosen = sorted(_stratified(pack.pool, max_rows, rng))
        how = "stratified by label"
    else:
        chosen = sorted(rng.sample(range(total), max_rows))
        how = "uniform"
    pool = [pack.pool[i] for i in chosen]
    _, hi = _blueprint_example_bounds()
    note = (
        f"pool.max_rows: {max_rows} of {total} pool rows, {how}, seed {seed} (the pack "
        "hashes name the full files)"
    )
    return replace(
        pack,
        pool=pool,
        blueprint_index=_pick_blueprint(pool, pack.task_type, hi),
        warnings=tuple(_warnings(pack.task, pool, pack.test, pack.pool_dropped_test_overlap)),
        notes=(*pack.notes, note),
        sampled_from=total,
    )


def subsample_pool_per_label(pack: Pack, per_label: int, seed: int) -> Pack:
    """The pack with a seeded sample of ``per_label`` pool rows of every label (``pool.per_label``).

    For checks phrased per class, such as M3's "3 seeds per label": a proportional sample
    (``subsample_pool``) of an imbalanced pool gives some labels fewer. A label with fewer
    rows keeps all of them, and the note says how many labels were short. Rows keep their
    file order; the Blueprint examples and warnings are worked out again on the sample.

    Args:
        pack: The loaded pack (classify only).
        per_label: Rows to keep per label.
        seed: The experiment seed (the same seed gives the same sample).

    Returns:
        The sampled pack (``sampled_from`` set).

    Raises:
        BenchError: The pack is not a classify task.
    """
    if pack.task_type != "classify":
        raise BenchError(f"pool.per_label needs a classify pack; this one is {pack.task_type}")
    rng = random.Random(f"nexus-pool:{seed}")
    by_label: dict[str, list[int]] = {}
    for i, ex in enumerate(pack.pool):
        by_label.setdefault(ex.output, []).append(i)
    chosen: list[int] = []
    short = 0
    for label in sorted(by_label):
        rows = by_label[label]
        if len(rows) <= per_label:
            short += len(rows) < per_label
            chosen.extend(rows)
        else:
            chosen.extend(rng.sample(rows, per_label))
    chosen.sort()
    total = len(pack.pool)
    pool = [pack.pool[i] for i in chosen]
    _, hi = _blueprint_example_bounds()
    note = (
        f"pool.per_label: {per_label} rows of each of {len(by_label)} labels ({len(pool)} of "
        f"{total} pool rows), seed {seed}"
        + (f"; {short} label(s) had fewer and kept all their rows" if short else "")
    )
    return replace(
        pack,
        pool=pool,
        blueprint_index=_pick_blueprint(pool, pack.task_type, hi),
        warnings=tuple(_warnings(pack.task, pool, pack.test, pack.pool_dropped_test_overlap)),
        notes=(*pack.notes, note),
        sampled_from=total,
    )


def select_scored(
    rows: list[ExampleIn], cap: int, seed: int, task_type: str
) -> tuple[list[int], dict[str, Any]]:
    """Which official test rows M8 scores: all of them, or a seeded sample of ``cap``.

    A public test split can be sorted by label (BANKING77's is 77 runs of 40), so cutting it
    at ``cap`` rows would score a few classes only. Over ``cap``, classify rows are drawn per
    label in proportion (``_stratified``: every label keeps at least one row when ``cap``
    allows) and other rows uniformly, with ``random.Random(f"nexus-heldout:{seed}")``. The
    seed is ``evaluation.heldout_seed``, not the experiment seed, so runs that differ only in
    ``seed`` score the same items (paired tests across seeds). The runner
    (``runner.BenchRun.select_official``) and the preview (``expected_scored``, which the
    header and the cost quote use) call this on the same rows in the same order, so they pick
    the same rows. ``test_heldout_selection_is_pinned`` locks the derivation.

    Args:
        rows: The official test rows, in ``test.jsonl`` order (``output`` is the label).
        cap: ``evaluation.max_examples``.
        seed: ``evaluation.heldout_seed``.
        task_type: The pack's task type (classify rows are stratified by label).

    Returns:
        ``(indices, selection)``: the chosen indices into ``rows`` in ascending order (so
        ``test.jsonl`` order is kept), and the record for ``metrics.json``
        (``heldout.selection``): ``method`` (``all``, ``stratified`` or ``uniform``),
        ``seed``, ``from_rows``, ``rows`` and a ``description``.
    """
    if len(rows) <= cap:
        return list(range(len(rows))), {
            "method": "all",
            "seed": None,
            "from_rows": len(rows),
            "rows": len(rows),
            "description": (
                "M8 scores only the official test rows, passed as example_ids: all of them "
                f"({len(rows)} <= evaluation.max_examples {cap})"
            ),
        }
    rng = random.Random(f"nexus-heldout:{seed}")
    if task_type == "classify":
        chosen = sorted(_stratified(rows, cap, rng))
        method, how = "stratified", "stratified by label"
    else:
        chosen = sorted(rng.sample(range(len(rows)), cap))
        method, how = "uniform", "uniform"
    return chosen, {
        "method": method,
        "seed": seed,
        "from_rows": len(rows),
        "rows": len(chosen),
        "description": (
            f"M8 scores only the official test rows, passed as example_ids: a seeded sample "
            f"of evaluation.max_examples {cap} of the {len(rows)}, {how} "
            f"(evaluation.heldout_seed {seed}), in test.jsonl order"
        ),
    }


def expected_scored(
    pack: Pack,
    preview: ImportPreview,
    *,
    official_only: bool,
    max_examples: int,
    heldout_seed: int,
) -> list[ExampleIn]:
    """The held-out rows M8 is expected to score, in the order it reads them.

    Args:
        pack: The loaded pack.
        preview: ``preview_m2_import`` for this run.
        official_only: True when the runner passes M8 the official test rows as
            ``example_ids`` (``ApiFeatures.scores_official_only``).
        max_examples: ``evaluation.max_examples``.
        heldout_seed: ``evaluation.heldout_seed`` (``select_scored``).

    Returns:
        The official test rows ``select_scored`` picks (all of them when they fit
        ``max_examples``), or the first ``max_examples`` held-out rows of any kind when M8
        cannot be told which rows to score.
    """
    if official_only and preview.official_test:
        keys = pack.official_test_keys()
        official = [ex for ex in preview.held_out if normalise(ex.input) in keys]
        chosen, _ = select_scored(official, max_examples, heldout_seed, pack.task_type)
        return [official[i] for i in chosen]
    return preview.held_out[:max_examples]


def preview_m2_import(pack: Pack, *, explicit_split: bool) -> ImportPreview:
    """Predict M2's import with M2's own rules: which rows are held out, which are train.

    The Blueprint's worked examples always go through M2's 20 % reservation (the Blueprint
    route takes no split). With an explicit split the rest of the pool is sent with
    ``split: train`` and ``test.jsonl`` with ``split: held_out``; without one the rest of the
    pool is reserved like the Blueprint batch and ``test.jsonl`` is not imported at all.

    Args:
        pack: The loaded pack.
        explicit_split: True when the API keeps a per-row ``split`` on imported rows
            (``ApiFeatures.explicit_split``).

    Returns:
        The preview.
    """
    seen: set[str] = set()
    held: list[ExampleIn] = []
    train: list[ExampleIn] = []
    skipped = 0
    for batch, reserve in (
        (pack.blueprint_examples(), True),
        (pack.rest_of_pool(), not explicit_split),
    ):
        fresh: list[ExampleIn] = []
        for ex in batch:
            key = normalise(ex.input)
            if key in seen:
                skipped += 1
                continue
            seen.add(key)
            fresh.append(ex)
        chosen = choose_held_out(fresh, held_out_count(len(fresh))) if reserve else set()
        for i, ex in enumerate(fresh):
            (held if i in chosen else train).append(ex)
    reserved = len(held)
    official = 0
    if explicit_split:
        for ex in pack.test:
            key = normalise(ex.input)
            if key in seen:
                skipped += 1
                continue
            seen.add(key)
            held.append(ex)
            official += 1
    return ImportPreview(
        held_out=held,
        train=train,
        reserved_from_pool=reserved,
        official_test=official,
        duplicates_skipped=skipped,
    )
