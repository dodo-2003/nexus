"""HTTP routes for M3: ``/api/v1/datasets``.

What this file does: starts synthesis jobs and reads datasets, health reports and previews.
Proposal: M3 Synthetic Data Engine. Connects: mounted by ``nexus.api.router``; the Datasets
page uses ``frontend/src/api/hooks/useDatasets.ts`` and follows the job over SSE.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from nexus.api.events import JobOut
from nexus.modules.m3_synthetic.schemas import DatasetOut, DatasetRecordOut, GenerateIn
from nexus.modules.m3_synthetic.service import SyntheticService

router = APIRouter(prefix="/api/v1/datasets", tags=["m3-datasets"])


def _service(request: Request) -> SyntheticService:
    state = request.app.state
    settings = state.settings
    return SyntheticService(
        state.session_factory,
        state.runtime,
        settings.data_dir / "datasets",
        teacher_base_url=settings.teacher_base_url,
        teacher_model=settings.teacher_model,
        teacher_api_key=settings.teacher_api_key,
        teacher_timeout_s=settings.teacher_timeout_s,
    )


@router.post("/generate", response_model=JobOut, status_code=202)
def generate(body: GenerateIn, request: Request) -> JobOut:
    """Start a synthesis job.

    Follow it on ``/api/v1/jobs/{id}/events``; the job result carries ``dataset_id``.
    """
    runner = request.app.state.job_runner
    job_id = _service(request).start(runner, body)
    return JobOut.from_row(runner.get(job_id))


@router.get("", response_model=list[DatasetOut])
def list_datasets(request: Request, task_id: str | None = None) -> list[DatasetOut]:
    """Datasets, newest first."""
    return [
        DatasetOut.model_validate(d, from_attributes=True) for d in _service(request).list(task_id)
    ]


@router.get("/{dataset_id}", response_model=DatasetOut)
def get_dataset(dataset_id: str, request: Request) -> DatasetOut:
    """One dataset with its health report."""
    return DatasetOut.model_validate(_service(request).get(dataset_id), from_attributes=True)


@router.get("/{dataset_id}/records", response_model=list[DatasetRecordOut])
def dataset_records(
    dataset_id: str,
    request: Request,
    split: str = Query(default="train", pattern="^(train|valid)$"),
    limit: int = Query(default=50, ge=1, le=500),
) -> list[DatasetRecordOut]:
    """Preview the first records of a split."""
    return [DatasetRecordOut(**r) for r in _service(request).records(dataset_id, split, limit)]
