"""M3 teacher helpers: the reply parser on real and common shapes, and the per-call shot plan."""

import json
import math
import re
from pathlib import Path

import pytest

from nexus.modules.m3_synthetic.curation import validate_format
from nexus.modules.m3_synthetic.service import (
    BATCH_PER_CALL,
    _teacher_system_prompt,
    max_calls,
    wanted_candidates,
)
from nexus.modules.m3_synthetic.teacher import (
    batch_prompt,
    classify_labels,
    parse_teacher_blocks,
    plan_shots,
)

FIXTURE = Path(__file__).parent / "fixtures" / "qwen7b_teacher_replies.json"
TWO = [("where is my card", "card_arrival"), ("link my card", "card_linking")]


def _banking_fixture() -> tuple[list[str], list[str]]:
    """The 77 Banking77 labels and the three raw Qwen2.5-7B replies."""
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    found = re.search(r"exactly one of: (.*?)\.\n", data["generation_prompt"])
    assert found is not None
    labels = [label.strip() for label in found.group(1).split(",")]
    return labels, [r["reply"] for r in data["replies"]]


def test_real_7b_replies_parse_eight_of_eight() -> None:
    labels, replies = _banking_fixture()
    assert len(labels) == 77 and len(replies) == 3
    valid = 0
    for reply in replies:
        pairs = parse_teacher_blocks(reply, multiline_output=False)
        assert len(pairs) == 8
        assert all(i and "OUTPUT" not in i.upper() for i, _ in pairs)
        assert all("\n" not in o and "INPUT" not in o.upper() for _, o in pairs)
        schema = {"labels": labels}
        valid += sum(validate_format(o, "classify", schema) is not None for _, o in pairs)
    # One block names a label that does not exist (declined_top_up); the other 23 are valid.
    assert valid == 23


@pytest.mark.parametrize(
    "text",
    [
        "INPUT: where is my card\nOUTPUT: card_arrival\n---\nINPUT: link my card\n"
        "OUTPUT: card_linking\n---",
        "INPUT: where is my card\nOUTPUT: card_arrival\n\nINPUT: link my card\n"
        "OUTPUT: card_linking",
        "INPUT: where is my card\nOUTPUT: card_arrival\nINPUT: link my card\nOUTPUT: card_linking",
        "**INPUT:** where is my card\n**OUTPUT:** card_arrival\n---\n**INPUT:** link my card\n"
        "**OUTPUT:** card_linking\n---",
        "**Input**: where is my card\n**Output**: card_arrival\n\n**Input**: link my card\n"
        "**Output**: card_linking",
        "Input: where is my card\nOutput: card_arrival\n\ninput: link my card\n"
        "output: card_linking",
        "Here are 2 examples:\n1. INPUT: where is my card\n   OUTPUT: card_arrival\n"
        "2. INPUT: link my card\n   OUTPUT: card_linking\nHope this helps!",
        "1) **INPUT:** where is my card\n**OUTPUT:** card_arrival\n\n2) **INPUT:** link my card\n"
        "**OUTPUT:** card_linking",
        "- INPUT: where is my card\n  OUTPUT: card_arrival\n* INPUT: link my card\n"
        "  OUTPUT: card_linking",
        "INPUT: where is my card OUTPUT: card_arrival\nINPUT: link my card | OUTPUT: card_linking",
        "INPUT:\nwhere is my card\nOUTPUT:\ncard_arrival\n***\nINPUT:\nlink my card\nOUTPUT:\n"
        "`card_linking`",
        'INPUT: "where is my card"\nOUTPUT: "card_arrival"\n\nINPUT: \u201clink my card\u201d\n'
        "OUTPUT: 'card_linking'",
        "INPUT: where is my card\nOUTPUT: card_arrival.\n\nINPUT: link my card\n"
        'OUTPUT: "card_linking".',
        "**Example 1**\nINPUT: where is my card\nOUTPUT: card_arrival\n\n### Example 2\n"
        "INPUT: link my card\nOUTPUT: **card_linking**.",
        "**INPUT: where is my card**\n**OUTPUT: card_arrival**\n\n**INPUT: link my card**\n"
        "**OUTPUT: card_linking**",
        "> INPUT: where is my card\n> OUTPUT: card_arrival\n>\n> INPUT: link my card\n"
        "> OUTPUT: card_linking",
    ],
    ids=[
        "dashes",
        "blank-lines",
        "back-to-back",
        "bold",
        "bold-title-case",
        "title-and-lower-case",
        "numbered-with-preamble",
        "numbered-bold",
        "bullets",
        "one-line",
        "value-on-next-line",
        "quoted",
        "full-stop",
        "example-headings",
        "bold-whole-line",
        "blockquote",
    ],
)
def test_parser_reads_common_shapes(text: str) -> None:
    assert parse_teacher_blocks(text, multiline_output=False) == TWO


def test_labels_keep_their_own_underscores_and_inner_dots() -> None:
    text = (
        "INPUT: a\nOUTPUT: _internal\n\nINPUT: b\nOUTPUT: card_\n\n"
        "INPUT: c\nOUTPUT: `v1.2`\n\nINPUT: d\nOUTPUT: *starred"
    )
    assert [o for _, o in parse_teacher_blocks(text, multiline_output=False)] == [
        "_internal",
        "card_",
        "v1.2",
        "*starred",
    ]


def test_output_word_inside_an_input_is_not_a_block_split() -> None:
    text = (
        "INPUT: what does the output: field mean on my statement\nOUTPUT: card_arrival\n\n"
        "INPUT: link my card OUTPUT: card_linking"
    )
    assert parse_teacher_blocks(text, multiline_output=False) == [
        ("what does the output: field mean on my statement", "card_arrival"),
        TWO[1],
    ]


def test_headings_and_closing_remarks_stay_out_of_free_text_outputs() -> None:
    headed = (
        "### Example 1\nINPUT: send it now\nOUTPUT: Could you send it now, please?\n\n"
        "### Example 2\nINPUT: fix this\nOUTPUT: Would you mind fixing this?\n\n"
        "**Example 3:**\nINPUT: call me\nOUTPUT: Please call me when you can.\n"
    )
    assert parse_teacher_blocks(headed) == [
        ("send it now", "Could you send it now, please?"),
        ("fix this", "Would you mind fixing this?"),
        ("call me", "Please call me when you can."),
    ]
    remark = (
        "INPUT: send it now\nOUTPUT: Could you send it now?\n---\n"
        "INPUT: fix this\nOUTPUT: Would you mind fixing this?\n\nI hope these examples help!"
    )
    assert parse_teacher_blocks(remark)[-1] == ("fix this", "Would you mind fixing this?")
    blank_separated = remark.replace("\n---\n", "\n\n")
    assert parse_teacher_blocks(blank_separated)[-1] == ("fix this", "Would you mind fixing this?")


def test_multi_paragraph_outputs_and_inner_headings_are_kept() -> None:
    # Earlier outputs span paragraphs, so the last one may too: nothing is cut.
    text = (
        "INPUT: write a note\nOUTPUT: Dear team,\n\nThanks for today.\n---\n"
        "INPUT: write another\nOUTPUT: Hello all,\n\nSee you Monday."
    )
    assert parse_teacher_blocks(text)[-1] == ("write another", "Hello all,\n\nSee you Monday.")
    # A heading inside an answer (followed by its text) is content, not a block title.
    doc = "INPUT: draft a readme\nOUTPUT: # Tool\n\n## Usage\nRun it.\n---\nINPUT: x\nOUTPUT: y"
    assert parse_teacher_blocks(doc)[0] == ("draft a readme", "# Tool\n\n## Usage\nRun it.")
    # A blank line inside a fenced answer is not a paragraph break.
    fenced = 'INPUT: a\nOUTPUT: b\n---\nINPUT: c\nOUTPUT: ```json\n{"x": 1,\n\n"y": 2}\n```'
    assert parse_teacher_blocks(fenced)[-1] == ("c", '{"x": 1,\n\n"y": 2}')
    # A code answer may end with a comment; only a title right before the next INPUT goes.
    code = "INPUT: loop\nOUTPUT: for x in xs:\n    use(x)\n# done\n---\nINPUT: y\nOUTPUT: z"
    assert parse_teacher_blocks(code)[0] == ("loop", "for x in xs:\n    use(x)\n# done")


def test_multiline_output_kept_for_free_text_but_not_for_labels() -> None:
    text = (
        "INPUT: Rewrite politely: send it now\nOUTPUT: Could you send it now?\nThank you.\n---\n"
        'INPUT: Total 5 USD on 2 May\nOUTPUT: ```json\n{"total": 5}\n```\n---\n'
        "INPUT: where is my card\nOUTPUT: card_arrival\n(the customer waits for delivery)"
    )
    assert parse_teacher_blocks(text) == [
        ("Rewrite politely: send it now", "Could you send it now?\nThank you."),
        ("Total 5 USD on 2 May", '{"total": 5}'),
        ("where is my card", "card_arrival\n(the customer waits for delivery)"),
    ]
    assert parse_teacher_blocks(text, multiline_output=False)[2] == TWO[0]


def test_parser_drops_incomplete_blocks() -> None:
    text = "OUTPUT: orphan\nINPUT: no output here\n---\nINPUT: \nOUTPUT: empty input\n" + (
        "INPUT: where is my card\nOUTPUT: card_arrival\nOUTPUT: a second answer"
    )
    assert parse_teacher_blocks(text, multiline_output=False) == [TWO[0]]


def test_label_list_is_sent_once() -> None:
    labels, _ = _banking_fixture()
    blueprint = {"generation_prompt": json.loads(FIXTURE.read_text())["generation_prompt"]}
    prompt = _teacher_system_prompt(blueprint, {"labels": labels})
    assert prompt == blueprint["generation_prompt"]  # M2 already wrote "exactly one of: ..."
    assert prompt.count("card_arrival") == 1
    # A label M2's prompt does not name (added with later examples) brings the list back.
    grown = _teacher_system_prompt(blueprint, {"labels": [*labels, "card_swallowed_v2"]})
    assert grown.endswith(f"Allowed outputs: {', '.join(labels)}, card_swallowed_v2.")
    # A hand-written prompt, or one that names a label only inside a longer word, gets it too.
    hand = _teacher_system_prompt(
        {"generation_prompt": "Write debug tickets."}, {"labels": ["bug"]}
    )
    assert hand == "Write debug tickets.\nAllowed outputs: bug."
    assert "Allowed outputs: bug, howto." in _teacher_system_prompt(
        {}, {"labels": ["bug", "howto"]}
    )


def test_call_cap_rounds_up() -> None:
    assert wanted_candidates(5) == 6 and max_calls(6) == 3  # was 1 call with floor division
    assert max_calls(1) == 3 and max_calls(15) == 6 and max_calls(200) == 75
    assert all(max_calls(w) >= 2 for w in range(1, 50))


def _banking_seeds(labels: list[str], per_label: int = 3) -> list[tuple[str, str]]:
    """Seeds in label order, the way a label-sorted pool arrives (3 per label)."""
    return [(f"question {j} about {label}", label) for label in labels for j in range(per_label)]


def test_shot_rotation_covers_all_77_labels_within_10_calls() -> None:
    labels, _ = _banking_fixture()
    seeds = _banking_seeds(labels)
    assert classify_labels({"labels": labels}, seeds) == labels
    calls = math.ceil(len(labels) / BATCH_PER_CALL)
    assert calls == 10
    shown: set[str] = set()
    for call in range(1, calls + 1):
        plan = plan_shots(seeds, call=call, seed=42, labels=labels, k=BATCH_PER_CALL)
        shot_labels = [o for _, o in plan.shots]
        assert len(plan.shots) == BATCH_PER_CALL
        assert len(set(shot_labels)) == BATCH_PER_CALL  # 8 different labels
        assert sorted(shot_labels) == sorted(plan.targets)  # one new example per shown label
        assert [seeds[i] for i in plan.indices] == plan.shots
        prompt = batch_prompt(plan, call=call, k=BATCH_PER_CALL)
        assert f"in this order: {', '.join(plan.targets)}." in prompt
        assert f"Batch {call}." in prompt
        shown |= set(shot_labels)
    assert shown == set(labels)


def test_shot_plan_is_seeded_and_varies_with_the_seed() -> None:
    labels, _ = _banking_fixture()
    seeds = _banking_seeds(labels)

    def plan(seed: int, call: int) -> list[int]:
        return plan_shots(seeds, call=call, seed=seed, labels=labels, k=8).indices

    assert plan(42, 3) == plan(42, 3)
    assert any(plan(42, c) != plan(7, c) for c in range(1, 11))


def test_free_text_tasks_get_eight_random_seeds_per_call() -> None:
    seeds = [(f"text number {i}", f"rewritten {i}") for i in range(40)]
    first = plan_shots(seeds, call=1, seed=42, labels=[], k=8)
    second = plan_shots(seeds, call=2, seed=42, labels=[], k=8)
    assert len(set(first.indices)) == 8 and first.targets == []
    assert first.indices != second.indices
    assert "one for each of these labels" not in batch_prompt(first, call=1, k=8)
    few = plan_shots(seeds[:3], call=1, seed=42, labels=None, k=8)
    assert sorted(few.indices) == [0, 1, 2]


def test_few_labels_and_labels_without_seeds() -> None:
    seeds = [(f"bill {i}", "billing") for i in range(5)] + [(f"bug {i}", "bug") for i in range(5)]
    labels = ["billing", "bug", "account"]  # no seed for "account"
    plan = plan_shots(seeds, call=1, seed=1, labels=labels, k=8)
    assert plan.targets == ["billing", "bug", "account"] * 2 + ["billing", "bug"]
    assert len(plan.shots) == 8 and len(set(plan.indices)) == 8  # topped up, no repeats
    assert {o for _, o in plan.shots} == {"billing", "bug"}
