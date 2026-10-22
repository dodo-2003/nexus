"""The task classifier: which specialist, if any, does a request belong to?

What this file does: a TF-IDF + logistic-regression classifier trained on every task's
non-held-out examples plus a small built-in background corpus labelled ``none`` (greetings,
general questions, code), so unrelated requests score low on every task. Refit whenever the
tasks or their examples change (a cheap fingerprint is compared per request).
Proposal: M6 Confidence Dispatcher ("selects between a specialist, the local generalist and
cloud escalation"); the classifier is the first half of that decision.
Connects: ``service.DispatcherService`` owns one instance; ``GET /api/v1/dispatch/precision``
scores it on held-out examples.
"""

from __future__ import annotations

from dataclasses import dataclass

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

NONE = "__none__"

# A small background corpus so "no task" is a real class, not an absence of signal.
BACKGROUND = [
    "hi there, how are you today",
    "what is the capital of france",
    "write a haiku about the sea",
    "explain how photosynthesis works",
    "tell me a joke about cats",
    "what time is it in tokyo",
    "translate good morning into spanish",
    "summarise the plot of hamlet in two sentences",
    "write a python function that reverses a string",
    "what is the difference between a list and a tuple",
    "give me three names for a coffee shop",
    "how many kilometres are in a mile",
    "who painted the mona lisa",
    "recommend a book about machine learning",
    "what should i cook for dinner tonight",
    "draft a birthday message for my sister",
    "how do i tie a tie",
    "what is 17 times 23",
    "describe the water cycle for a ten year old",
    "write a sql query that counts rows per day",
]

MIN_EXAMPLES_PER_TASK = 3


@dataclass(slots=True)
class Match:
    """The classifier's answer for one input."""

    task_id: str | None
    score: float  # probability of the winning task (0 when no task)
    probabilities: dict[str, float]


class TaskClassifier:
    """TF-IDF (word 1-2 grams + char 3-5 grams) + logistic regression over task examples."""

    def __init__(self) -> None:
        """Start unfitted."""
        self._pipeline: Pipeline | None = None
        self._classes: list[str] = []
        self.fingerprint: tuple[int, str] | None = None
        self.n_examples = 0

    @property
    def is_fitted(self) -> bool:
        """True after ``fit`` with at least one task."""
        return self._pipeline is not None

    def fit(self, examples_by_task: dict[str, list[str]], fingerprint: tuple[int, str]) -> int:
        """Train on ``{task_id: [inputs]}`` (tasks with too few examples are skipped).

        Args:
            examples_by_task: Non-held-out inputs per task.
            fingerprint: Something that changes when the examples change (count, latest id).

        Returns:
            How many tasks the classifier knows.
        """
        texts: list[str] = list(BACKGROUND)
        labels: list[str] = [NONE] * len(BACKGROUND)
        for task_id, inputs in examples_by_task.items():
            if len(inputs) < MIN_EXAMPLES_PER_TASK:
                continue
            texts.extend(inputs)
            labels.extend([task_id] * len(inputs))
        self.fingerprint = fingerprint
        self.n_examples = len(texts) - len(BACKGROUND)
        if len(set(labels)) < 2:
            self._pipeline = None
            self._classes = []
            return 0
        pipeline = Pipeline(
            [
                (
                    "tfidf",
                    TfidfVectorizer(
                        analyzer="char_wb",
                        ngram_range=(3, 5),
                        min_df=1,
                        sublinear_tf=True,
                        lowercase=True,
                    ),
                ),
                ("clf", LogisticRegression(max_iter=2000, C=4.0, class_weight="balanced")),
            ]
        )
        pipeline.fit(texts, labels)
        self._pipeline = pipeline
        self._classes = [str(c) for c in pipeline.named_steps["clf"].classes_]
        return len(self._classes) - 1

    def predict(self, text: str) -> Match:
        """Classify one input.

        Returns:
            A ``Match``; ``task_id`` is ``None`` when the background class wins.
        """
        if self._pipeline is None:
            return Match(task_id=None, score=0.0, probabilities={})
        probs = self._pipeline.predict_proba([text])[0]
        table = {cls: float(p) for cls, p in zip(self._classes, probs, strict=True)}
        best = max(table, key=lambda k: table[k])
        if best == NONE:
            return Match(task_id=None, score=0.0, probabilities=table)
        return Match(task_id=best, score=table[best], probabilities=table)
