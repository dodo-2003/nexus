"""M5: register, activate, export/import round-trip, LRU, swap benchmark, API."""

import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy.orm import Session

from nexus.db.models.tasks import Task
from nexus.ml.backends.mock_backend import MockBackend
from nexus.modules.m5_registry.runtime import Runtime
from nexus.modules.m5_registry.service import RegistryService


def _mock_adapter_dir(root: Path, name: str = "support") -> Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "adapter.json").write_text(
        json.dumps(
            {
                "kind": "mock-keyword-table",
                "name": name,
                "task_type": "classify",
                "labels": ["billing", "bug"],
                "table": {"billing": {"invoice": 3}, "bug": {"crash": 3}},
                "examples": [],
            }
        )
    )
    return d


@pytest.fixture
def session(app: FastAPI, client: AsyncClient) -> Session:
    return app.state.session_factory()


@pytest.fixture
def task(session: Session) -> Task:
    t = Task(
        name="Support tickets",
        slug="support-tickets",
        task_type="classify",
        output_schema={"labels": ["billing", "bug"]},
        status="ready",
    )
    session.add(t)
    session.commit()
    return t


def test_register_versions_and_activates(
    app: FastAPI, session: Session, task: Task, tmp_path: Path
) -> None:
    runtime: Runtime = app.state.runtime
    service = RegistryService(session, app.state.settings.data_dir / "adapters", runtime)
    a1 = service.register(
        task=task,
        source_dir=_mock_adapter_dir(tmp_path, "a1"),
        base_model="mock-tiny",
        backend="mock",
        recipe={"rank": 8},
    )
    a2 = service.register(
        task=task,
        source_dir=_mock_adapter_dir(tmp_path, "a2"),
        base_model="mock-tiny",
        backend="mock",
        recipe={"rank": 8},
    )
    session.commit()
    assert (a1.version, a2.version) == (1, 2)
    a1_again = session.get(type(a1), a1.id)
    assert a1_again is not None
    assert a2.is_active and not a1_again.is_active
    assert Path(a2.path).name == "v2" and (Path(a2.path) / "recipe.json").exists()
    active = service.active_for_task(task.id)
    assert active is not None and active.id == a2.id
    assert runtime.loaded_adapter_id == a2.id
    assert runtime.last_swap_ms is not None and runtime.last_swap_ms >= 0


def test_export_import_round_trip(
    app: FastAPI, session: Session, task: Task, tmp_path: Path
) -> None:
    service = RegistryService(session, app.state.settings.data_dir / "adapters", app.state.runtime)
    original = service.register(
        task=task,
        source_dir=_mock_adapter_dir(tmp_path),
        base_model="mock-tiny",
        backend="mock",
        recipe={"rank": 8, "iters": 20},
    )
    original.eval_summary = {"accuracy": 0.9}
    session.commit()
    filename, data = service.export_zip(original.id)
    assert filename == "support-tickets-v1.zip"
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert {"nexus_adapter.json", "adapter.json", "recipe.json"} <= set(names)

    imported, created = service.import_zip(data)
    session.commit()
    assert created is False and imported.task_id == task.id
    assert imported.version == 2 and imported.recipe["rank"] == 8
    assert imported.recipe["imported_from"] == {"name": "support-tickets", "version": 1}
    assert imported.eval_summary == {"accuracy": 0.9}
    assert json.loads((Path(imported.path) / "adapter.json").read_text())["labels"] == [
        "billing",
        "bug",
    ]


def test_import_creates_draft_task_when_missing(
    app: FastAPI, session: Session, task: Task, tmp_path: Path
) -> None:
    service = RegistryService(session, app.state.settings.data_dir / "adapters", app.state.runtime)
    adapter = service.register(
        task=task,
        source_dir=_mock_adapter_dir(tmp_path),
        base_model="mock-tiny",
        backend="mock",
        recipe={},
    )
    session.commit()
    _, data = service.export_zip(adapter.id)
    session.delete(task)
    session.commit()
    imported, created = service.import_zip(data)
    session.commit()
    new_task = session.get(Task, imported.task_id)
    assert created is True and new_task is not None and new_task.slug == "support-tickets"
    assert new_task.task_type == "classify" and new_task.output_schema == {
        "labels": ["billing", "bug"]
    }


def test_runtime_lru_evicts_oldest(tmp_path: Path) -> None:
    backend = MockBackend(step_seconds=0)
    runtime = Runtime(backend, "mock", "mock-tiny", cache_size=2)
    dirs = [_mock_adapter_dir(tmp_path, f"ad{i}") for i in range(3)]
    runtime.ensure_loaded()
    for i, d in enumerate(dirs):
        runtime.use_adapter(f"id{i}", d)
    assert runtime.warm_adapters() == ["id1", "id2"]
    assert set(backend.cached_adapters()) == {str(dirs[1]), str(dirs[2])}
    runtime.use_adapter("id1", dirs[1])  # touch: id1 becomes most recent
    runtime.use_adapter("id0", dirs[0])  # evicts id2
    assert runtime.warm_adapters() == ["id1", "id0"]
    assert runtime.status()["swap_count"] == 5


async def test_api_round_trip_and_runtime_panel(
    client: AsyncClient, app: FastAPI, tmp_path: Path
) -> None:
    with app.state.session_factory() as session:
        task = Task(name="T", slug="t", task_type="classify", output_schema={"labels": ["a", "b"]})
        session.add(task)
        session.commit()
        service = RegistryService(
            session, app.state.settings.data_dir / "adapters", app.state.runtime
        )
        adapter = service.register(
            task=task,
            source_dir=_mock_adapter_dir(tmp_path),
            base_model="mock-tiny",
            backend="mock",
            recipe={"rank": 4},
            activate=False,
        )
        session.commit()
        adapter_id = adapter.id

    listed = (await client.get("/api/v1/adapters")).json()
    assert [a["id"] for a in listed] == [adapter_id] and listed[0]["is_active"] is False

    activated = (await client.post(f"/api/v1/adapters/{adapter_id}/activate")).json()
    assert activated["is_active"] is True
    runtime = (await client.get("/api/v1/runtime")).json()
    assert runtime["loaded_adapter_id"] == adapter_id
    assert runtime["last_swap_ms"] is not None and runtime["swap_count"] >= 1
    assert runtime["warm_adapters"] == [adapter_id]

    bench = (
        await client.post(f"/api/v1/adapters/{adapter_id}/benchmark-swap", params={"rounds": 3})
    ).json()
    assert bench["rounds"] == 3 and bench["cold_ms"] >= 0 and bench["warm_ms_p50"] >= 0

    exported = await client.get(f"/api/v1/adapters/{adapter_id}/export")
    assert exported.status_code == 200 and exported.headers["content-type"] == "application/zip"
    imported = await client.post(
        "/api/v1/adapters/import", files={"file": ("t-v1.zip", exported.content, "application/zip")}
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["adapter"]["version"] == 2 and imported.json()["created_task"] is False

    assert (await client.delete(f"/api/v1/adapters/{adapter_id}")).status_code == 204
    assert (await client.get(f"/api/v1/adapters/{adapter_id}")).status_code == 404
    loaded = (await client.post("/api/v1/runtime/load", json={"model_id": "mock-tiny"})).json()
    assert loaded["model_id"] == "mock-tiny" and loaded["model_loaded"] is True
