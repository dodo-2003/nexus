"""Prove the held-out seal: held-out rows never reach M3's seeds, and so never train.jsonl."""

import pytest

from nexus.db.engine import init_db
from nexus.modules.m2_acquisition.schemas import ExampleIn, TaskIn
from nexus.modules.m2_acquisition.service import TaskService
from nexus.modules.m3_synthetic.service import SyntheticService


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


def test_explicit_held_out_split_reserves_every_row(sessions):
    with sessions() as session:
        svc = TaskService(session)
        task_id = _classify_task(svc)
        rows = [ExampleIn(input=f"q{i}", output="a") for i in range(10)]
        result = svc.add_examples(task_id, rows, split="held_out")
        assert result["added"] == 10
        assert result["held_out_reserved"] == 10
        assert svc.counts(task_id) == {"train": 0, "valid": 0, "held_out": 10}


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
