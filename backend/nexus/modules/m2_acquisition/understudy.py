"""Understudy Mode service: store, list, redact, delete and promote captured traffic.

What this file does: the data side of the capture proxy. ``record`` writes a
``captured_traffic`` row from an upstream chat completion; ``redact`` applies M7 to a stored
pair in place; ``delete`` is a soft delete; ``promote`` turns captures into task examples with
``source="captured"`` (the held-out rule applies, so some become evaluation data).
Proposal: M2 Understudy Mode ("the user can inspect, redact or delete anything that has
been recorded at any time").
Connects: ``api.proxy`` calls ``record``; ``understudy_router.py`` exposes the rest;
``service.TaskService.add_examples`` receives promoted examples.
"""

from __future__ import annotations

from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus.core.errors import InvalidInputError, NotFoundError
from nexus.db.models.serving import CapturedTraffic
from nexus.db.models.tasks import Task
from nexus.modules.m2_acquisition.schemas import ExampleIn, TaskIn, TaskType
from nexus.modules.m2_acquisition.service import TaskService
from nexus.modules.m7_privacy.service import redact


def _messages(request: dict[str, Any]) -> list[dict[str, Any]]:
    msgs = request.get("messages")
    return msgs if isinstance(msgs, list) else []


def last_user_text(request: dict[str, Any]) -> str:
    """The last user message of a captured request."""
    for m in reversed(_messages(request)):
        if m.get("role") == "user" and isinstance(m.get("content"), str):
            return m["content"]
    return ""


def assistant_text(response: dict[str, Any]) -> str:
    """The assistant's reply from a captured (OpenAI-shaped) response."""
    try:
        return str(response["choices"][0]["message"]["content"] or "")
    except (KeyError, IndexError, TypeError):
        return ""


class UnderstudyService:
    """Captured traffic CRUD."""

    def __init__(self, session: Session) -> None:
        """Bind to a session (the caller commits)."""
        self._session = session

    def record(
        self,
        provider: str,
        request: dict[str, Any],
        response: dict[str, Any],
        prices: dict[str, Any],
    ) -> CapturedTraffic:
        """Store one pair; tokens from ``usage`` or a whitespace estimate; cost from prices."""
        usage = response.get("usage") or {}
        tokens_in = int(
            usage.get("prompt_tokens")
            or sum(len(str(m.get("content", "")).split()) for m in _messages(request))
        )
        tokens_out = int(usage.get("completion_tokens") or len(assistant_text(response).split()))
        cost = tokens_in / 1000 * float(prices.get("input", 0)) + tokens_out / 1000 * float(
            prices.get("output", 0)
        )
        row = CapturedTraffic(
            provider=provider,
            model=str(response.get("model") or request.get("model") or ""),
            request=request,
            response=response,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=round(cost, 6),
        )
        self._session.add(row)
        self._session.flush()
        return row

    def count(self) -> int:
        """Live captures."""
        return int(
            self._session.scalar(select(func.count()).where(CapturedTraffic.is_deleted.is_(False)))
            or 0
        )

    def list(self, limit: int = 100, offset: int = 0) -> list[CapturedTraffic]:
        """Live captures, newest first."""
        return list(
            self._session.scalars(
                select(CapturedTraffic)
                .where(CapturedTraffic.is_deleted.is_(False))
                .order_by(CapturedTraffic.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
        )

    def get(self, capture_id: str) -> CapturedTraffic:
        """One live capture."""
        row = self._session.get(CapturedTraffic, capture_id)
        if row is None or row.is_deleted:
            raise NotFoundError(f"capture {capture_id} not found")
        return row

    def redact(self, capture_id: str) -> CapturedTraffic:
        """Replace sensitive entities in the stored request and response with placeholders."""
        row = self.get(capture_id)
        request = dict(row.request)
        texts = [str(m.get("content", "")) for m in _messages(request)]
        reply = assistant_text(row.response)
        redaction = redact([*texts, reply])
        new_messages = [
            {**m, "content": t}
            for m, t in zip(_messages(request), redaction.texts[:-1], strict=True)
        ]
        request["messages"] = new_messages
        response = dict(row.response)
        if response.get("choices"):
            choices = [dict(c) for c in response["choices"]]
            if choices and isinstance(choices[0].get("message"), dict):
                choices[0]["message"] = {**choices[0]["message"], "content": redaction.texts[-1]}
            response["choices"] = choices
        row.request, row.response, row.is_redacted = request, response, True
        self._session.flush()
        return row

    def delete(self, capture_id: str) -> None:
        """Soft delete."""
        row = self.get(capture_id)
        row.is_deleted = True
        self._session.flush()

    def promote(
        self,
        capture_ids: list[str],
        task_id: str | None,
        new_task_name: str | None,
        new_task_type: str | None,
    ) -> dict[str, Any]:
        """Turn captures into task examples (``source=captured``; held-out share reserved)."""
        tasks = TaskService(self._session)
        created = False
        if task_id:
            task = tasks.get(task_id)
        elif new_task_name and new_task_type:
            task, _ = tasks.create(
                TaskIn(
                    name=new_task_name,
                    task_type=cast(TaskType, new_task_type),
                    intake_mode="understudy",
                )
            )
            created = True
        else:
            raise InvalidInputError("give task_id, or new_task_name and new_task_type")
        examples: list[ExampleIn] = []
        rows: list[CapturedTraffic] = []
        for cid in capture_ids:
            row = self.get(cid)
            inp, out = last_user_text(row.request), assistant_text(row.response)
            if inp and out:
                examples.append(ExampleIn(input=inp, output=out))
                rows.append(row)
        if not examples:
            raise InvalidInputError("none of the captures has both a user message and a reply")
        result = tasks.add_examples(task.id, examples, source="captured")
        for row in rows:
            row.task_id = task.id
        if task.status == "draft" and tasks.counts(task.id)["train"] > 0:
            task.status = "ready"
        self._session.flush()
        return {
            "task_id": task.id,
            "created_task": created,
            **{k: v for k, v in result.items() if k != "counts"},
        }

    @staticmethod
    def task_exists(session: Session, task_id: str) -> bool:
        """Helper for the router."""
        return session.get(Task, task_id) is not None
