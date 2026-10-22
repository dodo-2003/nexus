"""The ``mock`` backend: deterministic, instant, no downloads.

Used by tests, CI and as the fallback when neither mlx nor torch is installed.

What this file does: implements both Protocols honestly-for-a-mock. "Training" learns a tiny
keyword table from ``train.jsonl`` (so an adapter really is better than the base on the task),
emits a decreasing fake loss, and writes ``adapter.json``. "Generation" answers from that table
when an adapter is loaded and with a canned reply otherwise. Confidence (mean log-prob) is high
when the table recognises the input and low when it does not, so the dispatcher's three routes
can all be exercised without a real model.

Deliberate flaw, by design: with an adapter loaded, inputs whose CRC32 is divisible by
``MISS_MODULUS`` get the runner-up label, so the evaluation harness and the dashboard see a
specialist that sometimes loses (plan section 5, step 7: the honest-dashboard path).

Proposal: M4, M5, M6, M8 (test double for all of them). This is the only file allowed to fake.
Connects: ``select.pick_backend("mock")``; every test's default fixture.
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import time
import zlib
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from nexus.ml.backends.base import (
    ChatMessage,
    GenerationResult,
    ProgressCallback,
    StopCheck,
    StreamChunk,
    TrainConfig,
    TrainingCancelled,
    TrainProgress,
    TrainResult,
)
from nexus.ml.prompts import render_chatml

MISS_MODULUS = 7
STOPWORDS = frozenset(
    [
        "the",
        "a",
        "an",
        "and",
        "or",
        "but",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "this",
        "that",
        "it",
        "its",
        "my",
        "our",
        "your",
        "their",
        "i",
        "we",
        "you",
        "they",
        "me",
        "us",
        "them",
        "he",
        "she",
        "him",
        "her",
        "his",
        "hers",
        "not",
        "no",
        "yes",
        "as",
        "at",
        "by",
        "from",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "can",
        "could",
        "would",
        "should",
        "will",
        "just",
        "please",
        "thanks",
        "hi",
        "hello",
    ]
)
_WORD_RE = re.compile(r"[a-z0-9']+")


def tokenize(text: str) -> list[str]:
    """Lower-case word tokens without stop-words (the mock's whole notion of language)."""
    return [w for w in _WORD_RE.findall(text.lower()) if len(w) > 2 and w not in STOPWORDS]


class MockAdapter:
    """What ``adapter.json`` deserialises to: a keyword table or a nearest-example memory."""

    def __init__(self, data: dict[str, Any]) -> None:
        """Build from the JSON written by ``MockBackend.train``."""
        self.task_type: str = data.get("task_type", "classify")
        self.labels: list[str] = list(data.get("labels", []))
        self.table: dict[str, dict[str, int]] = data.get("table", {})
        self.examples: list[dict[str, str]] = data.get("examples", [])
        self.name: str = data.get("name", "mock-adapter")

    def classify(self, text: str) -> tuple[str, str | None, float]:
        """Return (best label, runner-up, margin in 0..1) for ``text``."""
        words = tokenize(text)
        scores: dict[str, float] = {}
        for label in self.labels:
            counts = self.table.get(label, {})
            scores[label] = sum(math.log1p(counts.get(w, 0)) for w in words)
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        if not ranked:
            return "unknown", None, 0.0
        best, best_score = ranked[0]
        runner_up = ranked[1][0] if len(ranked) > 1 else None
        second = ranked[1][1] if len(ranked) > 1 else 0.0
        margin = 0.0 if best_score <= 0 else (best_score - second) / best_score
        return best, runner_up, margin

    def nearest(self, text: str) -> tuple[str, float]:
        """Return (output of the most similar training example, Jaccard similarity)."""
        words = set(tokenize(text))
        best_out, best_sim = "", 0.0
        for ex in self.examples:
            ex_words = set(tokenize(ex["input"]))
            union = words | ex_words
            sim = len(words & ex_words) / len(union) if union else 0.0
            if sim > best_sim:
                best_out, best_sim = ex["output"], sim
        return best_out, best_sim


class MockBackend:
    """Deterministic stand-in for a real model. See the module docstring."""

    name = "mock"

    def __init__(self, step_seconds: float | None = None) -> None:
        """Create the backend.

        Args:
            step_seconds: Sleep per training step. Default 0.1 s (100 iters ~ 10 s, as the plan
                describes); tests set ``NEXUS_MOCK_STEP_SECONDS=0`` or pass 0.
        """
        env = os.environ.get("NEXUS_MOCK_STEP_SECONDS")
        self.step_seconds = step_seconds if step_seconds is not None else float(env or 0.1)
        self._model_id: str | None = None
        self._adapter: MockAdapter | None = None
        self._adapter_dir: Path | None = None
        self._cache: dict[str, MockAdapter] = {}  # adapter dir -> parsed table (warm swaps)

    # --- InferenceBackend ------------------------------------------------------------------

    def load_base(self, model_id: str) -> None:
        """Pretend to load; the mock has no weights, so this is instant."""
        self._model_id = model_id

    def is_loaded(self) -> bool:
        """True after ``load_base``."""
        return self._model_id is not None

    def load_adapter(self, adapter_dir: Path) -> float:
        """Attach the adapter; a cold swap reads ``adapter.json``, a warm one reuses the cache.

        The time taken is the (honest) swap latency the runtime records.
        """
        started = time.perf_counter()
        key = str(Path(adapter_dir))
        adapter = self._cache.get(key)
        if adapter is None:
            data = json.loads((Path(adapter_dir) / "adapter.json").read_text(encoding="utf-8"))
            adapter = MockAdapter(data)
            self._cache[key] = adapter
        self._adapter = adapter
        self._adapter_dir = Path(adapter_dir)
        return (time.perf_counter() - started) * 1000

    def evict_adapter(self, adapter_dir: Path) -> None:
        """Forget the cached table for ``adapter_dir``."""
        self._cache.pop(str(Path(adapter_dir)), None)

    def cached_adapters(self) -> list[str]:
        """Adapter directories currently cached."""
        return list(self._cache)

    def unload_adapter(self) -> float:
        """Drop the adapter."""
        started = time.perf_counter()
        self._adapter = None
        self._adapter_dir = None
        return (time.perf_counter() - started) * 1000

    def generate(
        self,
        messages: list[ChatMessage],
        *,
        max_tokens: int = 256,
        temperature: float = 0.0,
        stop: list[str] | None = None,
    ) -> GenerationResult:
        """Answer deterministically; see the module docstring for the rules."""
        started = time.perf_counter()
        user_text = next((m.content for m in reversed(messages) if m.role == "user"), "")
        text, mean_lp = self._answer(user_text)
        words = text.split()[:max_tokens]
        text = " ".join(words)
        # Spread the mean over tokens with a tiny deterministic jitter so the list looks real.
        rng = random.Random(zlib.crc32(text.encode()))
        logprobs = [mean_lp + rng.uniform(-0.05, 0.05) for _ in words] or [mean_lp]
        prompt_tokens = len(render_chatml(messages).split())
        return GenerationResult(
            text=text,
            logprobs=logprobs,
            prompt_tokens=prompt_tokens,
            completion_tokens=len(words),
            latency_ms=(time.perf_counter() - started) * 1000,
            finish_reason="length" if len(words) >= max_tokens else "stop",
            model=self._model_id or "mock-tiny",
            adapter=self._adapter.name if self._adapter else None,
        )

    def stream_generate(
        self,
        messages: list[ChatMessage],
        *,
        max_tokens: int = 256,
        temperature: float = 0.0,
        stop: list[str] | None = None,
    ) -> Iterator[StreamChunk]:
        """Yield the answer word by word, then the full result."""
        result = self.generate(messages, max_tokens=max_tokens, temperature=temperature, stop=stop)
        words = result.text.split(" ")
        for i, word in enumerate(words):
            yield StreamChunk(text=word if i == 0 else " " + word)
        yield StreamChunk(text="", done=True, result=result)

    def memory_usage_mb(self) -> float:
        """The mock occupies nothing worth reporting."""
        return 0.0

    def _answer(self, user_text: str) -> tuple[str, float]:
        """Return (answer text, mean log-prob) for the last user message."""
        adapter = self._adapter
        if adapter is None:
            preview = user_text.strip().replace("\n", " ")[:80]
            return (
                f"Mock generalist reply. You said: '{preview}'. Install the mlx or torch "
                "backend for a real model.",
                -0.8,
            )
        if adapter.task_type == "classify":
            best, runner_up, margin = adapter.classify(user_text)
            # The deliberate loss: see the module docstring.
            if runner_up and zlib.crc32(user_text.encode()) % MISS_MODULUS == 0:
                best = runner_up
            return best, -0.1 - (1.0 - margin) * 2.0
        output, sim = adapter.nearest(user_text)
        if not output:
            return "unknown", -2.5
        return output, -0.1 - (1.0 - sim) * 2.0

    # --- the mock "teacher" (M3) -----------------------------------------------------------

    def synthesize_examples(
        self, seeds: list[tuple[str, str]], n: int, seed: int = 0
    ) -> list[tuple[str, str]]:
        """Template generator standing in for a teacher model.

        Produces ``n`` variations of the seed inputs with their outputs unchanged: prefixes,
        suffixes, synonym swaps and number changes. On purpose it also emits a few exact
        duplicates and a few inputs containing an email address, so M3's de-duplication and
        PII scrub have something to do in tests.

        Args:
            seeds: ``(input, output)`` pairs to vary (never the held-out ones; M3 ensures that).
            n: How many to produce.
            seed: RNG seed for determinism.

        Returns:
            ``(input, output)`` pairs.
        """
        if not seeds:
            return []
        rng = random.Random(seed)
        prefixes = ["", "Hi, ", "Hello team, ", "Quick one: ", "Urgent: ", "Hey, ", "FYI "]
        suffixes = ["", " Thanks.", " Please advise.", " Regards, Sam", " Any update?", "!"]
        # Filler phrases add new tokens so variations are not just reorderings of the seed
        # (a token-set comparison would otherwise flag every variation as a duplicate).
        fillers = [
            "since yesterday",
            "on my phone",
            "for the third time",
            "after the latest update",
            "via the website",
            "this morning",
            "with the premium plan",
            "from the office network",
            "despite restarting",
            "using the desktop version",
        ]
        synonyms = {
            "invoice": ["bill", "receipt", "statement"],
            "charged": ["billed", "debited"],
            "crashes": ["freezes", "hangs", "dies"],
            "crash": ["freeze", "hang"],
            "password": ["passcode", "login details"],
            "order": ["purchase", "parcel"],
            "refund": ["money back", "repayment"],
            "slow": ["sluggish", "laggy"],
            "app": ["application", "software"],
            "email": ["mail", "message"],
        }
        out: list[tuple[str, str]] = []
        for i in range(n):
            inp, label = seeds[i % len(seeds)]
            if i % 7 == 6 and out:
                out.append(out[-1])  # exact duplicate, on purpose
                continue
            words = inp.split()
            for j, w in enumerate(words):
                key = w.lower().strip(".,!?")
                if key in synonyms and rng.random() < 0.6:
                    words[j] = w.replace(key, rng.choice(synonyms[key]))
                elif key.isdigit() and rng.random() < 0.5:
                    words[j] = str(int(key) + rng.randint(1, 40))
            if rng.random() < 0.85:
                extra = rng.sample(fillers, k=rng.randint(1, 2))
                words.insert(rng.randint(0, len(words)), " ".join(extra))
            text = rng.choice(prefixes) + " ".join(words) + rng.choice(suffixes)
            if i % 9 == 4:
                text += " Contact me at sam@example.com."
            out.append((text, label))
        return out

    # --- TrainingBackend -------------------------------------------------------------------

    def train(
        self, config: TrainConfig, on_progress: ProgressCallback, should_stop: StopCheck
    ) -> TrainResult:
        """Learn a keyword table from ``train.jsonl`` while emitting a decreasing loss.

        Args:
            config: Data and output locations; ``iters`` controls how long it takes.
            on_progress: Called every step.
            should_stop: Polled every step; raises ``TrainingCancelled`` when true.

        Returns:
            A ``TrainResult`` with ``precision="mock"``.
        """
        started = time.perf_counter()
        train_records = _read_jsonl(config.data_dir / "train.jsonl")
        valid_records = _read_jsonl(config.data_dir / "valid.jsonl")
        table: dict[str, Counter[str]] = defaultdict(Counter)
        examples: list[dict[str, str]] = []
        for rec in train_records:
            user, assistant = _user_and_assistant(rec)
            if config.task_type == "classify":
                table[assistant.strip()].update(tokenize(user))
            examples.append({"input": user, "output": assistant})

        rng = random.Random(config.seed)
        train_losses: list[tuple[int, float]] = []
        valid_losses: list[tuple[int, float]] = []
        total = max(1, config.iters)
        for step in range(1, total + 1):
            if should_stop():
                raise TrainingCancelled(config.run_id)
            if self.step_seconds:
                time.sleep(self.step_seconds)
            # A loss curve that looks like a real one: exponential decay plus small noise.
            loss = 2.2 * math.exp(-3.0 * step / total) + 0.35 + rng.uniform(-0.03, 0.03)
            train_losses.append((step, round(loss, 4)))
            valid: float | None = None
            if step % max(1, config.eval_every) == 0 or step == total:
                valid = round(loss + 0.08 + rng.uniform(-0.02, 0.02), 4)
                valid_losses.append((step, valid))
            on_progress(
                TrainProgress(
                    step=step,
                    total=total,
                    train_loss=round(loss, 4),
                    valid_loss=valid,
                    elapsed_s=time.perf_counter() - started,
                    peak_memory_mb=64.0,
                    message=f"step {step}/{total} loss {loss:.3f}",
                )
            )

        config.adapter_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "kind": "mock-keyword-table",
            "name": config.adapter_dir.name,
            "task_type": config.task_type,
            "labels": sorted(table),
            "table": {label: dict(counter) for label, counter in table.items()},
            "examples": examples,
            "n_train": len(train_records),
            "n_valid": len(valid_records),
        }
        (config.adapter_dir / "adapter.json").write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return TrainResult(
            adapter_dir=config.adapter_dir,
            precision="mock",
            steps=total,
            duration_s=time.perf_counter() - started,
            train_losses=train_losses,
            valid_losses=valid_losses,
            peak_memory_mb=64.0,
            extra={"labels": sorted(table)},
        )


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _user_and_assistant(record: dict[str, Any]) -> tuple[str, str]:
    user = assistant = ""
    for m in record.get("messages", []):
        if m["role"] == "user":
            user = m["content"]
        elif m["role"] == "assistant":
            assistant = m["content"]
    return user, assistant
