"""M2 tasks: held-out reservation, uploads, the Blueprint compiler, and the API."""

import json

import pytest
from httpx import AsyncClient

from nexus.modules.m2_acquisition.schemas import BlueprintIn, ExampleIn
from nexus.modules.m2_acquisition.service import (
    BlueprintCompiler,
    choose_held_out,
    held_out_count,
    parse_upload,
    slugify,
)


@pytest.mark.parametrize(
    ("n", "k"), [(0, 0), (2, 0), (3, 2), (5, 2), (8, 2), (10, 2), (12, 3), (20, 4), (100, 20)]
)
def test_held_out_count(n: int, k: int) -> None:
    assert held_out_count(n) == k


def test_choose_held_out_is_stable_and_order_independent() -> None:
    examples = [ExampleIn(input=f"message {i}", output="x") for i in range(10)]
    chosen = choose_held_out(examples, 2)
    reversed_choice = choose_held_out(list(reversed(examples)), 2)
    assert {examples[i].input for i in chosen} == {
        list(reversed(examples))[i].input for i in reversed_choice
    }


def test_parse_upload_formats() -> None:
    rows = [{"input": "a", "output": "x"}, {"prompt": "b", "completion": "y"}]
    assert [e.input for e in parse_upload(json.dumps(rows).encode(), "f.json")] == ["a", "b"]
    jsonl = b'{"text": "c", "label": "z"}\n{"question": "d", "answer": "w"}\n'
    assert [e.output for e in parse_upload(jsonl, "f.jsonl")] == ["z", "w"]
    csv_bytes = b'input,output\nhello,world\n"quoted, text",label\n'
    parsed = parse_upload(csv_bytes, "f.csv")
    assert parsed[1].input == "quoted, text"
    with pytest.raises(Exception, match="unsupported file type"):
        parse_upload(b"", "f.txt")
    with pytest.raises(Exception, match="needs 'input' and 'output'"):
        parse_upload(b'[{"foo": 1}]', "f.json")


def test_blueprint_compiler_builds_prompts() -> None:
    q = BlueprintIn(
        name="Invoice extractor",
        objective="Extract the total and the due date from an invoice text.",
        task_type="extract",
        fields=["total", "due_date"],
        tone="terse",
        edge_cases=["missing due date"],
        examples=[
            ExampleIn(input=f"Invoice {i} total {i}0 due 2026-01-0{i}", output='{"total": 1}')
            for i in range(1, 6)
        ],
    )
    spec = BlueprintCompiler.compile(q)
    assert "total, due_date" in spec["system_prompt"]
    assert "missing due date" in spec["generation_prompt"]
    assert spec["output_schema"] == {"fields": ["total", "due_date"]}
    assert slugify(q.name) == "invoice-extractor"


def test_blueprint_rejects_label_mismatch() -> None:
    with pytest.raises(ValueError, match="not in labels"):
        BlueprintIn(
            name="Bucket sorter",
            objective="Classify things into buckets.",
            task_type="classify",
            labels=["a"],
            examples=[ExampleIn(input=f"i{i}", output="b") for i in range(5)],
        )


async def test_task_api_round_trip(client: AsyncClient) -> None:
    examples = [
        {"input": f"ticket number {i} about billing", "output": "billing"} for i in range(8)
    ]
    created = await client.post(
        "/api/v1/tasks",
        json={"name": "Support Ticket Classifier", "task_type": "classify", "examples": examples},
    )
    assert created.status_code == 201, created.text
    task = created.json()
    assert task["slug"] == "support-ticket-classifier"
    assert task["counts"] == {"train": 6, "valid": 0, "held_out": 2}
    assert task["output_schema"]["labels"] == ["billing"]
    assert task["status"] == "ready"

    dup = await client.post(
        "/api/v1/tasks",
        json={
            "name": "support ticket classifier",
            "task_type": "classify",
            "examples": examples[:3],
        },
    )
    assert dup.status_code == 409

    by_slug = await client.get("/api/v1/tasks/support-ticket-classifier")
    assert by_slug.json()["id"] == task["id"]

    added = await client.post(
        f"/api/v1/tasks/{task['id']}/examples",
        json=[
            {"input": "the app crashes", "output": "bug"},
            {"input": "ticket number 1 about billing", "output": "billing"},  # duplicate
            {"input": "app freezes on start", "output": "bug"},
            {"input": "cannot open the app", "output": "bug"},
        ],
    )
    assert added.json()["added"] == 3 and added.json()["skipped_duplicates"] == 1
    assert added.json()["held_out_reserved"] == 2
    patched = await client.get(f"/api/v1/tasks/{task['id']}")
    assert patched.json()["output_schema"]["labels"] == ["billing", "bug"]

    upload = await client.post(
        f"/api/v1/tasks/{task['id']}/examples/upload",
        files={"file": ("more.csv", b"input,output\nrefund my order,billing\n", "text/csv")},
    )
    assert upload.status_code == 200 and upload.json()["added"] == 1

    listed = (await client.get(f"/api/v1/tasks/{task['id']}/examples")).json()
    assert len(listed) == 12
    victim = listed[0]["id"]
    assert (await client.delete(f"/api/v1/tasks/{task['id']}/examples/{victim}")).status_code == 204
    assert len((await client.get(f"/api/v1/tasks/{task['id']}/examples")).json()) == 11

    renamed = await client.patch(
        f"/api/v1/tasks/{task['id']}", json={"description": "Eight categories"}
    )
    assert renamed.json()["description"] == "Eight categories"
    assert (await client.delete(f"/api/v1/tasks/{task['id']}")).status_code == 204
    assert (await client.get(f"/api/v1/tasks/{task['id']}")).status_code == 404
