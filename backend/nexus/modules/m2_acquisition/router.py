"""HTTP routes for tasks, examples and the Blueprint questionnaire (``/api/v1/tasks``).

What this file does: translates HTTP to ``TaskService`` and ``BlueprintCompiler`` calls.
Understudy routes are added in ``understudy_router.py`` (Phase 6).
Proposal: M2 Dual-mode Data Acquisition. Connects: mounted by ``nexus.api.router``; the Tasks
pages use ``frontend/src/api/hooks/useTasks.ts``.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response

from nexus.core.errors import InvalidInputError
from nexus.db.engine import SessionDep
from nexus.db.models.tasks import Task
from nexus.modules.m2_acquisition.schemas import (
    BlueprintIn,
    BlueprintOut,
    ExampleImportIn,
    ExampleOut,
    ExamplesImportOut,
    ImportSplit,
    SplitCounts,
    TaskIn,
    TaskOut,
    TaskPatch,
)
from nexus.modules.m2_acquisition.service import BlueprintCompiler, TaskService, parse_upload

router = APIRouter(prefix="/api/v1/tasks", tags=["m2-tasks"])


def refuse_split_query(request: Request) -> None:
    """Refuse ``?split=`` on the two import routes, where it would otherwise be ignored.

    ``GET .../examples`` filters with ``?split=``, so a caller may try the same spelling on an
    import. Ignored, it would put an official test split through the 20 % rule and train on
    the rest. The split goes on each row (JSON) or in the ``split`` form field (upload).

    Raises:
        InvalidInputError: The query string has a ``split`` key, in any letter case.
    """
    if any(key.strip().lower() == "split" for key in request.query_params):
        raise InvalidInputError(
            "split is not a query parameter on import: set it on each row (JSON body) "
            "or send it as the 'split' form field (upload)",
            detail={"query": "split"},
        )


def task_out(service: TaskService, task: Task) -> TaskOut:
    """Build the response model with counts."""
    return TaskOut(
        id=task.id,
        name=task.name,
        slug=task.slug,
        description=task.description,
        task_type=task.task_type,  # type: ignore[arg-type]
        input_schema=task.input_schema,
        output_schema=task.output_schema,
        intake_mode=task.intake_mode,  # type: ignore[arg-type]
        spec=task.spec,
        status=task.status,
        counts=SplitCounts(**service.counts(task.id)),
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


@router.get("", response_model=list[TaskOut])
def list_tasks(session: SessionDep) -> list[TaskOut]:
    """All tasks with example counts."""
    service = TaskService(session)
    return [task_out(service, t) for t in service.list()]


@router.post("", response_model=TaskOut, status_code=201)
def create_task(body: TaskIn, session: SessionDep) -> TaskOut:
    """Create a task; examples given here get their held-out share reserved at once."""
    service = TaskService(session)
    task, _ = service.create(body)
    return task_out(service, task)


@router.post("/blueprint", response_model=BlueprintOut, status_code=201)
def create_from_blueprint(body: BlueprintIn, session: SessionDep) -> BlueprintOut:
    """Blueprint Mode: compile the questionnaire into a spec and create the task from it."""
    service = TaskService(session)
    task, result = service.create(BlueprintCompiler.to_task_in(body))
    return BlueprintOut(
        task=task_out(service, task), spec=task.spec, import_result=ExamplesImportOut(**result)
    )


@router.get("/{task_id}", response_model=TaskOut)
def get_task(task_id: str, session: SessionDep) -> TaskOut:
    """One task (by id or slug)."""
    service = TaskService(session)
    return task_out(service, service.get(task_id))


@router.patch("/{task_id}", response_model=TaskOut)
def patch_task(task_id: str, body: TaskPatch, session: SessionDep) -> TaskOut:
    """Edit name, description, schemas, spec or status."""
    service = TaskService(session)
    return task_out(service, service.patch(task_id, body))


@router.delete("/{task_id}", status_code=204)
def delete_task(task_id: str, session: SessionDep) -> Response:
    """Delete a task and everything attached to it."""
    TaskService(session).delete(task_id)
    return Response(status_code=204)


@router.post("/{task_id}/blueprint", response_model=BlueprintOut)
def recompile_blueprint(task_id: str, body: BlueprintIn, session: SessionDep) -> BlueprintOut:
    """Re-run the questionnaire on an existing task: updates the spec and adds new examples."""
    service = TaskService(session)
    task = service.get(task_id)
    task_in = BlueprintCompiler.to_task_in(body)
    task.description = task_in.description
    task.output_schema = task_in.output_schema
    task.input_schema = task_in.input_schema
    task.spec = task_in.spec
    result = service.add_examples(task.id, body.examples, source="user")
    return BlueprintOut(
        task=task_out(service, task), spec=task.spec, import_result=ExamplesImportOut(**result)
    )


@router.get("/{task_id}/examples", response_model=list[ExampleOut])
def list_examples(task_id: str, session: SessionDep, split: str | None = None) -> list[ExampleOut]:
    """Live examples of a task, optionally filtered by split."""
    service = TaskService(session)
    task = service.get(task_id)
    return [
        ExampleOut.model_validate(e, from_attributes=True) for e in service.examples(task.id, split)
    ]


@router.post(
    "/{task_id}/examples",
    response_model=ExamplesImportOut,
    dependencies=[Depends(refuse_split_query)],
)
def add_examples(
    task_id: str, body: list[ExampleImportIn], session: SessionDep
) -> ExamplesImportOut:
    """Add examples as JSON; each row may set ``split`` to ``train`` or ``held_out``.

    Rows with no split get the held-out rule (20 %, at least 2, reserved by a stable hash).
    The rows are imported one split group at a time; ``added``, ``held_out_reserved`` and
    ``skipped_duplicates`` are summed over the groups. ``?split=`` is refused (422).
    """
    service = TaskService(session)
    task = service.get(task_id)
    return ExamplesImportOut(**service.add_examples_by_split(task.id, body, source="user"))


@router.post(
    "/{task_id}/examples/upload",
    response_model=ExamplesImportOut,
    dependencies=[Depends(refuse_split_query)],
)
async def upload_examples(
    task_id: str,
    session: SessionDep,
    file: Annotated[UploadFile, File(description=".json, .jsonl or .csv with input/output")],
    split: Annotated[
        ImportSplit | None,
        Form(description="train | held_out for every row; omitted or empty: about 20 % held out"),
    ] = None,
) -> ExamplesImportOut:
    """Add examples from a file (JSON array, JSONL, or CSV with input,output columns).

    ``split`` (form field) applies to every row; a ``split`` column inside the file is not
    read. ``?split=`` is refused (422).
    """
    service = TaskService(session)
    task = service.get(task_id)
    examples = parse_upload(await file.read(), file.filename or "upload.json")
    return ExamplesImportOut(**service.add_examples(task.id, examples, source="user", split=split))


@router.delete("/{task_id}/examples/{example_id}", status_code=204)
def delete_example(task_id: str, example_id: str, session: SessionDep) -> Response:
    """Soft-delete one example."""
    service = TaskService(session)
    task = service.get(task_id)
    service.delete_example(task.id, example_id)
    return Response(status_code=204)
