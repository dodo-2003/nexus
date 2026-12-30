"""M8 label mapping, aggregates with invalid answers, and the latency percentile."""

import statistics

import pytest

from nexus.modules.m8_evaluation.metrics import (
    aggregate,
    macro_f1_mapped,
    map_label,
    metrics_version_of,
    missing_reference_labels,
    normalise_label,
    percentile,
    resolve_labels,
    score_example,
)

SUPPORT = ["billing", "bug", "account", "feature", "shipping", "refund", "howto", "feedback"]
BANKING = ["card_arrival", "exchange_rate", "wrong_exchange_rate_for_cash_withdrawal"]
# A slice of Banking77 (the roadmap's T1) with long labels that contain shorter ones.
BANKING77 = [
    "card_payment_wrong_exchange_rate",
    "wrong_exchange_rate_for_cash_withdrawal",
    "exchange_rate",
    "exchange_charge",
    "declined_card_payment",
    "card_payment_fee_charged",
    "card_payment_not_recognised",
    "cash_withdrawal_charge",
    "card_arrival",
    "pending_card_payment",
]
ECHO_INPUT = "I cannot log in to my account anymore"


@pytest.mark.parametrize(
    ("prediction", "labels", "label", "method"),
    [
        ("billing", SUPPORT, "billing", "exact"),
        ("  Billing. ", SUPPORT, "billing", "exact"),
        ('"**refund**"', SUPPORT, "refund", "exact"),
        ("Card arrival", BANKING, "card_arrival", "exact"),
        ("card-arrival", BANKING, "card_arrival", "exact"),
        ("The category is billing.", SUPPORT, "billing", "contained"),
        ("Label: card_arrival", BANKING, "card_arrival", "contained"),
        # A label inside a longer label's phrase does not count separately.
        ("Answer: wrong exchange rate for cash withdrawal", BANKING, BANKING[2], "contained"),
        ("exchange rate", BANKING, "exchange_rate", "exact"),
        ("biling", SUPPORT, "billing", "fuzzy"),
        ("shiping", SUPPORT, "shipping", "fuzzy"),
        ("how to", SUPPORT, "howto", "fuzzy"),
    ],
)
def test_map_label_finds_the_label(
    prediction: str, labels: list[str], label: str, method: str
) -> None:
    mapping = map_label(prediction, labels)
    assert (mapping.label, mapping.method, mapping.invalid) == (label, method, False)


def test_map_label_ambiguous_and_invalid() -> None:
    ambiguous = map_label("Either billing or refund", SUPPORT)
    assert ambiguous.invalid and ambiguous.method == "invalid"
    assert ambiguous.reason == "ambiguous: billing, refund"
    # Ambiguity is final: no fuzzy rescue even though each label is a perfect match.
    nothing = map_label("I am not sure what this is about", SUPPORT)
    assert nothing.invalid and nothing.reason == "no label matched"
    # Word boundaries: "debugging" does not contain the label "bug".
    assert map_label("debugging help", SUPPORT).invalid
    assert map_label("", SUPPORT).reason == "empty prediction"
    assert map_label("...", SUPPORT).reason == "empty prediction"
    assert map_label("billing", []).reason == "no labels to map onto"


def test_fuzzy_needs_a_clear_margin() -> None:
    labels = ["card_arrival", "card_arrivals"]
    close = map_label("card arival", labels)  # 95.7 vs 91.7: under the 5-point margin
    assert close.invalid and close.fuzzy_score is not None and close.fuzzy_score > 90
    assert map_label("crd", ["card"]).invalid  # 85.7 is under the threshold


def test_resolve_labels_prefers_the_schema_and_records_the_fallback() -> None:
    assert resolve_labels({"labels": ["b", " a "]}, ["x"]) == (["b", "a"], "output_schema")
    assert resolve_labels({}, ["refund", "billing", "refund"]) == (
        ["billing", "refund"],
        "references",
    )
    assert resolve_labels(None, ["a"]) == (["a"], "references")
    assert resolve_labels({"labels": []}, ["a"]) == (["a"], "references")


def test_score_example_classify_fields() -> None:
    hit = score_example("classify", "It is about billing", "billing", labels=SUPPORT)
    assert hit == {
        "correct": True,
        "exact_match": False,
        "mapped_label": "billing",
        "invalid": False,
        "map_method": "contained",
    }
    # The mock adapter's deliberate miss is a valid label, just the wrong one: still a loss.
    miss = score_example("classify", "refund", "billing", labels=SUPPORT)
    assert (
        miss["correct"] is False and miss["invalid"] is False and miss["mapped_label"] == "refund"
    )
    invalid = score_example("classify", "no idea", "billing", labels=SUPPORT)
    assert invalid["correct"] is False and invalid["invalid"] is True
    assert invalid["map_reason"] == "no label matched" and "fuzzy_score" in invalid
    # Without a label list only the reference itself can be recognised.
    assert score_example("classify", "Billing.", "billing")["correct"] is True
    assert score_example("classify", "bug", "billing")["invalid"] is True


def test_aggregate_counts_invalid_answers_as_wrong() -> None:
    refs = ["a", "a", "b", "b"]
    preds = ["a", "no idea", "b", "a"]
    per_example = [
        score_example("classify", p, r, labels=["a", "b"]) for p, r in zip(preds, refs, strict=True)
    ]
    metrics = aggregate("classify", preds, refs, per_example)
    assert metrics["accuracy"] == 0.5 and metrics["invalid_rate"] == 0.25
    # a: tp 1, fp 1, fn 1 (the invalid row) -> F1 0.5. b: tp 1, fp 0, fn 1 -> F1 0.6667.
    # The invalid row is a miss for "a" and a false positive for no label.
    assert metrics["macro_f1"] == 0.5833
    assert metrics["map_methods"] == {"exact": 3, "contained": 0, "fuzzy": 0, "invalid": 1}
    assert metrics["accuracy_exact"] == 0.5
    assert macro_f1_mapped([None, None], ["a", "b"]) == 0.0


def test_aggregate_other_task_types_unchanged() -> None:
    per_example = [score_example("generate", "hello world", "hello there")]
    metrics = aggregate("generate", ["hello world"], ["hello there"], per_example)
    assert metrics == {"n": 1.0, "accuracy": 0.0, "rouge_l": 0.5, "distinct_predictions": 1.0}


def test_percentile_linear_interpolation() -> None:
    values = [float(v) for v in range(1, 21)]  # 1..20
    assert percentile(values, 95) == pytest.approx(19.05)  # rank 18.05 between 19 and 20
    assert percentile(values, 50) == statistics.median(values)
    assert percentile(values, 100) == 20.0 and percentile(values, 0) == 1.0
    assert percentile([7.0], 95) == 7.0 and percentile([], 95) == 0.0
    assert percentile([30.0, 10.0, 20.0], 95) == pytest.approx(29.0)  # order does not matter


def test_a_label_inside_a_copy_of_the_input_is_not_an_answer() -> None:
    # What the mock generalist (and many base models) does: repeat the input.
    echo = f"Mock generalist reply. You said: '{ECHO_INPUT}'. Install the mlx backend."
    mapping = map_label(echo, SUPPORT, source=ECHO_INPUT)
    assert mapping.invalid and mapping.ignored == ("account (copy of the input)",)
    assert mapping.reason == "no label matched; ignored: account (copy of the input)"
    scores = score_example("classify", echo, "account", labels=SUPPORT, source=ECHO_INPUT)
    assert scores["correct"] is False and scores["map_ignored"] == ["account (copy of the input)"]
    # A partial echo is still a copy; without the input the old (crediting) behaviour returns.
    assert map_label("log in to my account", SUPPORT, source=ECHO_INPUT).invalid
    assert map_label(echo, SUPPORT).label == "account"
    # Naming the label is still an answer, even when the input contains the same word.
    assert map_label("account", SUPPORT, source=ECHO_INPUT).label == "account"
    assert map_label("Category: account", SUPPORT, source=ECHO_INPUT).method == "contained"
    # A short overlap ("my account", one word past the label) is not treated as a copy.
    assert map_label("This is about my account", SUPPORT, source=ECHO_INPUT).label == "account"
    # An echo followed by a real answer: the answer counts, the echo does not.
    both = f"You wrote: {ECHO_INPUT}. Category: account"
    assert map_label(both, SUPPORT, source=ECHO_INPUT).label == "account"


def test_a_negated_label_does_not_count() -> None:
    negated = map_label("not billing", SUPPORT)
    assert negated.invalid and negated.ignored == ("billing (negated)",)
    other = map_label("It's not billing, it's a refund", SUPPORT)
    assert (other.label, other.method) == ("refund", "contained")
    assert map_label("This isn't a bug", SUPPORT).invalid
    assert map_label("non-billing question", SUPPORT).invalid
    assert map_label("No, billing.", SUPPORT).label == "billing"  # "no" as an interjection


@pytest.mark.parametrize(
    ("prediction", "label"),
    [
        # Near-misses of a long label: the whole answer fuzzy-matches it, so the shorter
        # label contained in it (exchange_rate) does not win.
        ("card payments wrong exchange rate", "card_payment_wrong_exchange_rate"),
        ("wrong exchange rate for cash withdrawals", "wrong_exchange_rate_for_cash_withdrawal"),
        ("card payment wrong exchange rates", "card_payment_wrong_exchange_rate"),
        ("declined card payments", "declined_card_payment"),
        # The short label itself, or a sentence around it, still maps to it.
        ("exchange rate", "exchange_rate"),
        ("The exchange rate", "exchange_rate"),
        ("Answer: card payment wrong exchange rate", "card_payment_wrong_exchange_rate"),
    ],
)
def test_banking77_long_labels_win_over_labels_inside_them(prediction: str, label: str) -> None:
    assert map_label(prediction, BANKING77).label == label


def test_labels_that_differ_only_in_symbols_stay_distinct() -> None:
    languages = ["C", "C++", "C#", "Python"]
    assert [normalise_label(x) for x in languages] == ["c", "c++", "c#", "python"]
    for label in languages:
        scores = score_example("classify", label, label, labels=languages)
        assert scores["correct"] is True and scores["map_method"] == "exact"
    assert map_label("I would say C++.", languages).label == "C++"
    assert map_label(" c# ", languages).label == "C#"
    signs = ["+1", "-1"]
    assert map_label("+1", signs).label == "+1" and map_label("-1", signs).label == "-1"
    assert score_example("classify", "-1", "+1", labels=signs)["correct"] is False
    # Separators still join words inside a label, and wrapping punctuation still goes.
    assert normalise_label("Card-Arrival") == "card arrival"
    assert normalise_label("**`refund`**.") == "refund"


def test_references_outside_the_label_set_are_found() -> None:
    assert missing_reference_labels(["yes", "no"], ["maybe", "yes", " maybe ", "No"]) == ["maybe"]
    assert missing_reference_labels(SUPPORT, ["billing", "Billing", "card_arrival"]) == [
        "card_arrival"
    ]
    assert missing_reference_labels(SUPPORT, []) == []
    # Before the service adds it, an exactly right answer for such a class scores wrong.
    assert score_example("classify", "maybe", "maybe", labels=["yes", "no"])["correct"] is False
    added = score_example("classify", "maybe", "maybe", labels=["yes", "no", "maybe"])
    assert added["correct"] is True


def test_aggregate_counts_answers_with_ignored_mentions() -> None:
    refs = ["account", "billing"]
    preds = [f"You said: {ECHO_INPUT}", "not billing"]
    sources = [ECHO_INPUT, "My invoice is wrong"]
    per_example = [
        score_example("classify", p, r, labels=SUPPORT, source=src)
        for p, r, src in zip(preds, refs, sources, strict=True)
    ]
    metrics = aggregate("classify", preds, refs, per_example)
    assert metrics["accuracy"] == 0.0 and metrics["invalid_rate"] == 1.0
    assert metrics["label_mentions_ignored"] == 2


def test_metrics_version_of_unmarked_rows_is_one() -> None:
    assert metrics_version_of({"accuracy": 1.0}) == 1
    assert metrics_version_of(None) == 1
    assert metrics_version_of({"metrics_version": 2}) == 2
    assert metrics_version_of({"metrics_version": True}) == 1
