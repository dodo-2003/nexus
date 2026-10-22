"""HTTP routes for M5: ``/api/v1/adapters/*`` and ``/api/v1/runtime``.

What this file does: translates HTTP to ``RegistryService`` and ``Runtime`` calls.
Proposal: M5 Adapter Registry and Multi-Adapter Runtime. Connects: mounted by
``nexus.api.router``; the Adapters page uses ``frontend/src/api/hooks/useAdapters.ts``.
"""

from __future__ import annotations

import asyncio
from typing import Annotated

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import Response

from nexus.db.engine import SessionDep
from nexus.modules.m5_registry.schemas import (
    AdapterOut,
    ImportOut,
    LoadModelIn,
    RuntimeOut,
    SwapBenchmarkOut,
)
from nexus.modules.m5_registry.service import RegistryService

router = APIRouter(prefix="/api/v1", tags=["m5-adapters"])


def _service(request: Request, session: SessionDep) -> RegistryService:
    settings = request.app.state.settings
    return RegistryService(session, settings.data_dir / "adapters", request.app.state.runtime)


@router.get("/adapters", response_model=list[AdapterOut])
def list_adapters(
    request: Request, session: SessionDep, task_id: str | None = None
) -> list[AdapterOut]:
    """All registered adapters, newest first."""
    return [
        AdapterOut.model_validate(a, from_attributes=True)
        for a in _service(request, session).list(task_id)
    ]


@router.get("/adapters/{adapter_id}", response_model=AdapterOut)
def get_adapter(adapter_id: str, request: Request, session: SessionDep) -> AdapterOut:
    """One adapter with its recipe and evaluation summary."""
    return AdapterOut.model_validate(
        _service(request, session).get(adapter_id), from_attributes=True
    )


@router.post("/adapters/{adapter_id}/activate", response_model=AdapterOut)
def activate_adapter(adapter_id: str, request: Request, session: SessionDep) -> AdapterOut:
    """Make this the active specialist for its task (and warm it in the runtime)."""
    return AdapterOut.model_validate(
        _service(request, session).activate(adapter_id), from_attributes=True
    )


@router.delete("/adapters/{adapter_id}", status_code=204)
def delete_adapter(adapter_id: str, request: Request, session: SessionDep) -> Response:
    """Delete an adapter and its files."""
    _service(request, session).delete(adapter_id)
    return Response(status_code=204)


@router.get("/adapters/{adapter_id}/export")
def export_adapter(adapter_id: str, request: Request, session: SessionDep) -> Response:
    """Download the adapter as a zip (weights + recipe + metadata)."""
    filename, data = _service(request, session).export_zip(adapter_id)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/adapters/import", response_model=ImportOut)
async def import_adapter(
    request: Request,
    session: SessionDep,
    file: Annotated[UploadFile, File(description="A zip from /export")],
    task_id: Annotated[str | None, Form()] = None,
) -> ImportOut:
    """Register an adapter from an exported zip."""
    data = await file.read()
    adapter, created = _service(request, session).import_zip(data, task_id)
    return ImportOut(
        adapter=AdapterOut.model_validate(adapter, from_attributes=True), created_task=created
    )


@router.post("/adapters/{adapter_id}/benchmark-swap", response_model=SwapBenchmarkOut)
async def benchmark_swap(
    adapter_id: str, request: Request, session: SessionDep, rounds: int = 5
) -> SwapBenchmarkOut:
    """Swap the adapter in and out ``rounds`` times and report cold / warm latency."""
    service = _service(request, session)
    result = await asyncio.to_thread(service.benchmark_swap, adapter_id, max(1, min(rounds, 50)))
    return SwapBenchmarkOut(**result)


@router.get("/runtime", response_model=RuntimeOut)
def runtime_status(request: Request) -> RuntimeOut:
    """Resident base model, attached adapter, swap latency and the warm-adapter cache."""
    return RuntimeOut(**request.app.state.runtime.status())


@router.post("/runtime/load", response_model=RuntimeOut)
async def runtime_load(body: LoadModelIn, request: Request) -> RuntimeOut:
    """Switch the resident base model (downloads it first if needed)."""
    runtime = request.app.state.runtime
    await asyncio.to_thread(runtime.load_base, body.model_id)
    return RuntimeOut(**runtime.status())
