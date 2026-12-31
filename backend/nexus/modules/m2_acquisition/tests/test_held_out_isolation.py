"""Explicit splits on import; held-out rows never reach M3's seeds, train.jsonl or valid.jsonl."""

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from nexus.core.errors import InvalidInputError
from nexus.core.jobs import JobRunner
from nexus.db.engine import init_db
from nexus.modules.m2_acquisition.schemas import ExampleImportIn, ExampleIn, TaskIn
from nexus.modules.m2_acquisition.service import TaskService, held_out_count
from nexus.modules.m3_synthetic.service import SyntheticService

LABELS = ["billing", "bug", "account"]


@pytest.fixture
def sessions():
    """An in-memory database built straight from the models; yields the session factory."""
    engine, factory = init_db("sqlite://", create_all=True)
    try:
        yield factory
    finally:
        engine.dispose()


def _classify_task(svc: TaskService) -> str:
    task, _ = svc.create(
        TaskIn(
            name="Intents",
            task_type="classify",
            output_schema={"labels": ["a", "b"]},
            examples=[],
        )
    )
    return task.id


async def _http_task(client: AsyncClient, name: str = "Explicit split") -> str:
    created = await client.post(
        "/api/v1/tasks",
        json={"name": name, "task_type": "classify", "output_schema": {"labels": LABELS}},
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


async def _inputs(client: AsyncClient, task_id: str, split: str) -> set[str]:
    listed = await client.get(f"/api/v1/tasks/{task_id}/examples", params={"split": split})
    return {e["input"] for e in listed.json()}


# --- the service -----------------------------------------------------------------------------


def test_explicit_held_out_split_reserves_every_row(sessions):
    with sessions() as session:
        svc = TaskService(session)
        task_id = _classify_task(svc)
        rows = [ExampleIn(input=f"q{i}", output="a") for i in range(10)]
        result = svc.add_examples(task_id, rows, split="held_out")
        assert result["added"] == 10
        assert result["held_out_reserved"] == 10
        assert svc.counts(task_id) == {"train": 0, "valid": 0, "held_out": 10}


def test_add_examples_refuses_valid_unknown_and_synthetic_held_out(sessions):
    with sessions() as session:
        svc = TaskService(session)
        task_id = _classify_task(svc)
        rows = [ExampleIn(input=f"q{i}", output="a") for i in range(3)]
        with pytest.raises(InvalidInputError, match="M3 picks the validation set"):
            svc.add_examples(task_id, rows, split="valid")  # type: ignore[arg-type]
        with pytest.raises(InvalidInputError, match="use train or held_out"):
            svc.add_examples(task_id, rows, split="test")  # type: ignore[arg-type]
        with pytest.raises(InvalidInputError, match="synthetic rows are never held out"):
            svc.add_examples(task_id, rows, source="synthetic", split="held_out")
        assert svc.counts(task_id) == {"train": 0, "valid": 0, "held_out": 0}
        # Synthetic rows forced into train are fine (and never reserve anything).
        result = svc.add_examples(task_id, rows, source="synthetic", split="train")
        assert result["held_out_reserved"] == 0 and svc.counts(task_id)["train"] == 3


def test_add_examples_by_split_groups_in_first_seen_order(sessions):
    with sessions() as session:
        svc = TaskService(session)
        task_id = _classify_task(svc)
        # First seen: held_out, then no split, then train. That is the import order, and it
        # decides which copy of a repeated input is kept: the one in the group imported first.
        rows = [
            ExampleImportIn(input="exam 0", output="a", split="held_out"),
            # Repeats exam 0 with no split. The held_out group goes first, so this copy is
            # skipped. Run the no-split group first instead and this copy would be kept (and
            # counted towards the auto-reserved share) while the held_out row was dropped.
            ExampleImportIn(input="EXAM 0", output="a"),
            ExampleImportIn(input="plain 0", output="a"),
            ExampleImportIn(input="train 0", output="b", split="train"),
            ExampleImportIn(input="plain 1", output="b"),
            ExampleImportIn(input="plain 2", output="a"),
            # Repeats exam 0 again, in the train group, which goes last: skipped too.
            ExampleImportIn(input="Exam  0", output="a", split="train"),
        ]
        result = svc.add_examples_by_split(task_id, rows)
        assert result == {
            "added": 5,
            "held_out_reserved": 1 + held_out_count(3),
            "skipped_duplicates": 2,
            "counts": {"train": 2, "valid": 0, "held_out": 3},
        }
        held = {e.input for e in svc.examples(task_id, "held_out")}
        stored = {e.input for e in svc.examples(task_id)}
        assert "exam 0" in held and "train 0" not in held
        assert "EXAM 0" not in stored and "Exam  0" not in stored
        empty = svc.add_examples_by_split(task_id, [])
        assert empty["added"] == 0 and empty["counts"] == result["counts"]


def test_held_out_never_enters_m3_seeds(sessions, tmp_path):
    with sessions() as session:
        svc = TaskService(session)
        task_id = _classify_task(svc)
        train_rows = [ExampleIn(input=f"train {i}", output="a") for i in range(6)]
        held_rows = [ExampleIn(input=f"secret exam {i}", output="b") for i in range(4)]
        svc.add_examples(task_id, train_rows, split="train")
        svc.add_examples(task_id, held_rows, split="held_out")

        m3 = SyntheticService(sessions, runtime=None, datasets_dir=tmp_path)
        seed_inputs = {e.input for e in m3._seed_examples(session, task_id)}
        held_inputs = {e.input for e in held_rows}

        assert held_inputs.isdisjoint(seed_inputs)
        assert seed_inputs == {e.input for e in train_rows}


# --- the HTTP API ----------------------------------------------------------------------------


async def test_http_import_with_split_held_out_holds_out_every_row(client: AsyncClient) -> None:
    task_id = await _http_task(client)
    rows = [{"input": "official test question 0", "output": "bug", "split": "held_out"}]
    rows += [
        {"input": f"official test question {i}", "output": "billing", "split": "held_out"}
        for i in range(1, 10)
    ]
    response = await client.post(f"/api/v1/tasks/{task_id}/examples", json=rows)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "added": 10,
        "held_out_reserved": 10,
        "skipped_duplicates": 0,
        "counts": {"train": 0, "valid": 0, "held_out": 10},
    }
    assert await _inputs(client, task_id, "held_out") == {r["input"] for r in rows}


async def test_http_mixed_batch_sums_the_split_groups(client: AsyncClient) -> None:
    task_id = await _http_task(client)
    auto: list[dict[str, str | None]] = [
        {"input": f"no split row {i}", "output": "account"} for i in range(5)
    ]
    auto.append({"input": "explicit null row", "output": "account", "split": None})
    train = [{"input": f"pool row {i}", "output": "billing", "split": "train"} for i in range(3)]
    held = [{"input": f"exam row {i}", "output": "bug", "split": "held_out"} for i in range(4)]
    repeat = {"input": "No split  ROW 0", "output": "account", "split": "held_out"}
    # Interleave the groups. They are imported in the order each split first appears (here
    # no split, then held_out, then train); where the later rows sit does not matter. Because
    # the no-split group goes first, auto[0] is kept and its held_out `repeat` is skipped.
    body = [auto[0], held[0], train[0], auto[1], held[1], repeat, auto[2], train[1], held[2]]
    body += [auto[3], auto[4], auto[5], train[2], held[3]]

    response = await client.post(f"/api/v1/tasks/{task_id}/examples", json=body)
    assert response.status_code == 200, response.text
    reserved = held_out_count(len(auto))
    assert response.json() == {
        "added": len(auto) + len(train) + len(held),
        "held_out_reserved": reserved + len(held),
        "skipped_duplicates": 1,
        "counts": {
            "train": len(auto) - reserved + len(train),
            "valid": 0,
            "held_out": reserved + len(held),
        },
    }
    held_inputs = await _inputs(client, task_id, "held_out")
    train_inputs = await _inputs(client, task_id, "train")
    assert {r["input"] for r in held} <= held_inputs
    assert {r["input"] for r in train} <= train_inputs
    assert len(held_inputs & {r["input"] for r in auto}) == reserved
    assert "No split  ROW 0" not in held_inputs | train_inputs


async def test_http_upload_with_split(client: AsyncClient) -> None:
    task_id = await _http_task(client)
    csv_rows = "".join(f"official upload row {i},billing\n" for i in range(4))
    held = await client.post(
        f"/api/v1/tasks/{task_id}/examples/upload",
        files={"file": ("test.csv", f"input,output\n{csv_rows}".encode(), "text/csv")},
        data={"split": "held_out"},
    )
    assert held.status_code == 200, held.text
    assert held.json()["held_out_reserved"] == 4
    assert held.json()["counts"] == {"train": 0, "valid": 0, "held_out": 4}

    jsonl = "".join(
        json.dumps({"input": f"pool upload {i}", "output": "bug"}) + "\n" for i in range(5)
    )
    train = await client.post(
        f"/api/v1/tasks/{task_id}/examples/upload",
        files={"file": ("pool.jsonl", jsonl.encode(), "application/jsonl")},
        data={"split": "train"},
    )
    assert train.status_code == 200, train.text
    assert train.json()["held_out_reserved"] == 0
    assert train.json()["counts"] == {"train": 5, "valid": 0, "held_out": 4}


async def test_http_refuses_valid_and_unknown_splits(client: AsyncClient) -> None:
    task_id = await _http_task(client)
    for split in ("valid", "test"):
        rows = [
            {"input": "a fine row", "output": "bug"},
            {"input": "a pinned row", "output": "bug", "split": split},
        ]
        response = await client.post(f"/api/v1/tasks/{task_id}/examples", json=rows)
        assert response.status_code == 422, response.text
        upload = await client.post(
            f"/api/v1/tasks/{task_id}/examples/upload",
            files={"file": ("f.csv", b"input,output\nsome row,bug\n", "text/csv")},
            data={"split": split},
        )
        assert upload.status_code == 422, upload.text
    # Nothing was imported by the refused requests.
    task = (await client.get(f"/api/v1/tasks/{task_id}")).json()
    assert task["counts"] == {"train": 0, "valid": 0, "held_out": 0}


async def test_http_refuses_split_as_a_query_parameter(client: AsyncClient) -> None:
    task_id = await _http_task(client)
    rows = [{"input": f"official test question {i}", "output": "bug"} for i in range(10)]
    for key in ("split", "Split"):
        response = await client.post(
            f"/api/v1/tasks/{task_id}/examples", params={key: "held_out"}, json=rows
        )
        assert response.status_code == 422, response.text
        assert "not a query parameter" in response.text
    upload = await client.post(
        f"/api/v1/tasks/{task_id}/examples/upload",
        params={"split": "held_out"},
        files={"file": ("test.csv", b"input,output\nsome row,bug\n", "text/csv")},
    )
    assert upload.status_code == 422, upload.text
    assert "not a query parameter" in upload.text
    task = (await client.get(f"/api/v1/tasks/{task_id}")).json()
    assert task["counts"] == {"train": 0, "valid": 0, "held_out": 0}


async def test_http_refuses_a_misspelt_split_key(client: AsyncClient) -> None:
    task_id = await _http_task(client)
    for key in ("Split", "SPLIT", "split "):
        rows = [
            {"input": "a fine row", "output": "bug", "split": "held_out"},
            {"input": "a pinned row", "output": "bug", key: "held_out"},
        ]
        response = await client.post(f"/api/v1/tasks/{task_id}/examples", json=rows)
        assert response.status_code == 422, response.text
        assert "the per-row key is 'split'" in response.text
    task = (await client.get(f"/api/v1/tasks/{task_id}")).json()
    assert task["counts"] == {"train": 0, "valid": 0, "held_out": 0}


def test_openapi_publishes_the_import_split_contract(app: FastAPI) -> None:
    # The shapes PR #2's bench runner reads to detect per-row split support (contract A1).
    spec = app.openapi()
    schemas = spec["components"]["schemas"]
    split_any_of = [{"enum": ["train", "held_out"], "type": "string"}, {"type": "null"}]

    route = spec["paths"]["/api/v1/tasks/{task_id}/examples"]["post"]
    body = route["requestBody"]["content"]["application/json"]["schema"]
    assert body["type"] == "array"
    assert body["items"] == {"$ref": "#/components/schemas/ExampleImportIn"}
    row = schemas["ExampleImportIn"]
    assert set(row["properties"]) == {"input", "output", "split"}
    assert row["properties"]["split"]["anyOf"] == split_any_of
    assert row["required"] == ["input", "output"]

    upload = spec["paths"]["/api/v1/tasks/{task_id}/examples/upload"]["post"]
    ref = upload["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"]
    form = schemas[ref.removeprefix("#/components/schemas/")]
    assert form["properties"]["split"]["anyOf"] == split_any_of
    assert form["required"] == ["file"]
    # Neither import route advertises a split query parameter.
    for operation in (route, upload):
        assert [p["name"] for p in operation["parameters"]] == ["task_id"]


async def test_explicit_held_out_import_never_reaches_the_dataset_files(
    client: AsyncClient, app: FastAPI
) -> None:
    task_id = await _http_task(client, "Sealed exam")
    train = [
        {"input": "My invoice shows a double charge this month", "output": "billing"},
        {"input": "I was billed twice for one order", "output": "billing"},
        {"input": "Why is there a fee on my statement", "output": "billing"},
        {"input": "The app crashes every time I open settings", "output": "bug"},
        {"input": "Error 500 when I try to save a document", "output": "bug"},
        {"input": "The export button does nothing", "output": "bug"},
        {"input": "I cannot log in to my account anymore", "output": "account"},
        {"input": "Please reset my password, I lost it", "output": "account"},
        {"input": "How do I change the email on my profile", "output": "account"},
    ]
    held = [
        {"input": "Sealed exam: refund for the duplicate payment on 3 May", "output": "billing"},
        {"input": "Sealed exam: the editor freezes when I paste a table", "output": "bug"},
        {"input": "Sealed exam: two-factor codes never arrive on my phone", "output": "account"},
        {
            "input": "Sealed exam: my annual plan was charged at the monthly rate",
            "output": "billing",
        },
        {"input": "Sealed exam: search returns nothing for any query", "output": "bug"},
    ]
    imported = await client.post(
        f"/api/v1/tasks/{task_id}/examples",
        json=[{**r, "split": "train"} for r in train] + [{**r, "split": "held_out"} for r in held],
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["counts"] == {"train": len(train), "valid": 0, "held_out": len(held)}

    started = await client.post(
        "/api/v1/datasets/generate", json={"task_id": task_id, "target_size": 40}
    )
    assert started.status_code == 202, started.text
    runner: JobRunner = app.state.job_runner
    job = await runner.wait(started.json()["id"])
    assert job.status == "succeeded", job.error
    assert job.result is not None
    dataset = (await client.get(f"/api/v1/datasets/{job.result['dataset_id']}")).json()
    report = dataset["health_report"]
    assert report["held_out_excluded"] == len(held)
    assert report["seeds_used"] == len(train)
    assert dataset["n_held_out"] == len(held)

    path = Path(dataset["path"])
    raw = (path / "train.jsonl").read_text() + (path / "valid.jsonl").read_text()
    on_disk = set()
    for line in raw.splitlines():
        messages = json.loads(line)["messages"]
        on_disk |= {m["content"] for m in messages if m["role"] == "user"}
    held_inputs = {r["input"] for r in held}
    assert held_inputs.isdisjoint(on_disk)
    assert not any(text in raw for text in held_inputs)
    assert "Sealed exam" not in raw
    # Every explicit train row was used, and the held-out rows are still held out.
    assert {r["input"] for r in train} <= on_disk
    assert await _inputs(client, task_id, "held_out") == held_inputs
