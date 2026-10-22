"""M6 Confidence Dispatcher: the three-way decision, the cascade, and the request log.

What this file does: for every chat request, (1) the task classifier picks a specialist or
none, (2) the local model answers (specialist adapter or generalist), (3) a confidence signal
judges the answer, (4) if it is low and escalation is allowed (not hard-local, budget left,
M7 sensitivity under the threshold) the *redacted* conversation goes to the cloud and the
answer is rehydrated, otherwise the local answer is served and the refusal is recorded.
Every request becomes a ``requests`` row. Manual override: ``model = "generalist"`` or an
adapter name skips the classifier.
Proposal: M6 Confidence Dispatcher and Cascade; M7 Privacy Firewall (called from here);
plan section 5 step 6.
Connects: installed as ``app.state.chat_server`` by ``nexus.main`` (replaces the Phase 1
pass-through); ``api.openai_compat`` calls ``complete`` / ``stream`` / ``models``;
``router.py`` exposes preview, settings, requests and precision.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus.api.openai_compat import (
    AUTO,
    GENERALIST,
    ChatCompletionIn,
    ChatCompletionOut,
    ModelInfo,
    XNexus,
    build_response,
    to_messages,
)
from nexus.core.errors import NotFoundError, UpstreamError
from nexus.core.settings_store import SettingsStore
from nexus.db.engine import SessionFactory
from nexus.db.models.serving import RequestLog
from nexus.db.models.tasks import Task, TaskExample
from nexus.db.models.training import Adapter
from nexus.ml.backends.base import ChatMessage, GenerationResult, StreamChunk
from nexus.modules.m5_registry.runtime import Runtime
from nexus.modules.m6_dispatcher.classifier import TaskClassifier
from nexus.modules.m6_dispatcher.cloud import CloudClient, MockCloudClient, OpenAICompatibleClient
from nexus.modules.m6_dispatcher.signals import get_signal
from nexus.modules.m7_privacy.service import escalation_allowed, leaks_in, redact, rehydrate

PREVIEW_CHARS = 200


@dataclass(slots=True)
class Decision:
    """Everything the dispatcher decided and measured for one request (feeds the log)."""

    route: str = "generalist"
    task_id: str | None = None
    task_slug: str | None = None
    adapter_id: str | None = None
    adapter_name: str | None = None
    task_match_score: float | None = None
    confidence: float | None = None
    escalated: bool = False
    escalation_refused: bool = False
    refusal_reason: str | None = None
    redaction_count: int = 0
    redacted_preview: str | None = None
    leak_count: int = 0
    swap_ms: float = 0.0
    cost_usd: float = 0.0
    model: str = ""


class DispatcherService:
    """The ``ChatServer`` the OpenAI-compatible endpoint talks to from Phase 5 on."""

    def __init__(
        self,
        session_factory: SessionFactory,
        runtime: Runtime,
        cloud_factory: Callable[[dict[str, Any]], CloudClient] | None = None,
    ) -> None:
        """Wire the dispatcher.

        Args:
            session_factory: For settings, tasks, adapters and the request log.
            runtime: The M5 runtime that generates locally.
            cloud_factory: Builds a cloud client from the settings dict (tests inject a spy).
        """
        self._sessions = session_factory
        self._runtime = runtime
        self._cloud_factory = cloud_factory or default_cloud_factory
        self.classifier = TaskClassifier()
        self._lock = threading.Lock()

    # --- classifier upkeep ---------------------------------------------------------------

    def ensure_classifier(self, session: Session) -> None:
        """Refit the classifier when tasks or examples changed since the last fit."""
        count = (
            session.scalar(
                select(func.count()).where(
                    TaskExample.is_deleted.is_(False), TaskExample.split != "held_out"
                )
            )
            or 0
        )
        latest = session.scalar(
            select(func.max(TaskExample.updated_at)).where(TaskExample.is_deleted.is_(False))
        )
        fingerprint = (int(count), str(latest))
        if self.classifier.fingerprint == fingerprint:
            return
        with self._lock:
            if self.classifier.fingerprint == fingerprint:
                return
            rows = session.execute(
                select(TaskExample.task_id, TaskExample.input).where(
                    TaskExample.is_deleted.is_(False), TaskExample.split != "held_out"
                )
            ).all()
            by_task: dict[str, list[str]] = {}
            for task_id, text in rows:
                by_task.setdefault(task_id, []).append(text)
            self.classifier.fit(by_task, fingerprint)

    def retrain(self) -> int:
        """Force a refit; returns the number of tasks known."""
        with self._sessions() as session:
            self.classifier.fingerprint = None
            self.ensure_classifier(session)
            return max(0, len(self.classifier._classes) - 1)

    # --- helpers -------------------------------------------------------------------------

    def _budget_used_today(self, session: Session) -> int:
        since = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        return int(
            session.scalar(
                select(func.count()).where(
                    RequestLog.escalated.is_(True), RequestLog.created_at >= since
                )
            )
            or 0
        )

    def _active_adapter(self, session: Session, task_id: str) -> Adapter | None:
        adapter = session.scalar(
            select(Adapter).where(Adapter.task_id == task_id, Adapter.is_active.is_(True))
        )
        if adapter is not None and adapter.backend != self._runtime.backend_name:
            return None  # trained for another backend; cannot be served here
        return adapter

    def _resolve_manual(self, session: Session, name: str) -> tuple[Task, Adapter]:
        adapter = session.scalar(
            select(Adapter)
            .where(Adapter.name == name)
            .order_by(Adapter.is_active.desc(), Adapter.version.desc())
        )
        if adapter is None:
            raise NotFoundError(
                f"no adapter named {name!r}; use 'auto', 'generalist' or an adapter name"
            )
        task = session.get(Task, adapter.task_id)
        assert task is not None
        return task, adapter

    @staticmethod
    def _system_prompt(task: Task) -> str | None:
        return (task.spec or {}).get("system_prompt")

    def _generate(
        self, messages: list[ChatMessage], adapter: Adapter | None, request: ChatCompletionIn
    ) -> tuple[GenerationResult, float]:
        before = self._runtime.last_swap_ms
        result = self._runtime.generate(
            messages,
            adapter_id=adapter.id if adapter else None,
            adapter_path=Path(adapter.path) if adapter else None,
            max_tokens=request.max_tokens,
            temperature=request.temperature,
            stop=request.stop,
        )
        swap = self._runtime.last_swap_ms if self._runtime.last_swap_ms != before else 0.0
        return result, float(swap or 0.0)

    # --- the decision --------------------------------------------------------------------

    def decide_and_generate(self, request: ChatCompletionIn) -> tuple[GenerationResult, Decision]:
        """Run the full cascade for one request and log it.

        Returns:
            ``(result, decision)`` where ``result.text`` is what the user gets.
        """
        started = time.perf_counter()
        with self._sessions() as session:
            store = SettingsStore(session)
            settings = store.all(mask_secrets=False)
            self.ensure_classifier(session)
            messages = to_messages(request)
            user_text = next((m.content for m in reversed(messages) if m.role == "user"), "")
            decision = Decision(model=self._runtime.model_id or "")

            # 1. Which model: manual override, or the classifier.
            task: Task | None = None
            adapter: Adapter | None = None
            if request.model == GENERALIST:
                decision.route = "generalist"
            elif request.model != AUTO:
                task, adapter = self._resolve_manual(session, request.model)
                decision.task_match_score = 1.0
            else:
                match = self.classifier.predict(user_text)
                decision.task_match_score = round(match.score, 4)
                if match.task_id and match.score >= float(settings["task_match_threshold"]):
                    task = session.get(Task, match.task_id)
                    adapter = self._active_adapter(session, match.task_id) if task else None
            if task is not None:
                decision.task_id, decision.task_slug = task.id, task.slug
            if adapter is not None:
                decision.route = "specialist"
                decision.adapter_id, decision.adapter_name = adapter.id, adapter.name
                system = self._system_prompt(task) if task else None
                if system and not any(m.role == "system" for m in messages):
                    messages = [ChatMessage("system", system), *messages]

            # 2. Local answer and its confidence.
            result, decision.swap_ms = self._generate(messages, adapter, request)
            signal = get_signal(str(settings["confidence_signal"]))
            decision.confidence = None if (c := signal(result)) is None else round(c, 4)
            confident = decision.confidence is None or decision.confidence >= float(
                settings["confidence_threshold"]
            )

            # 3. Escalate only when unsure and allowed; M7 guards the payload. A manual
            #    override (``model`` = adapter name or generalist) pins the route: the user
            #    chose that model and gets its answer, with the confidence reported.
            manual = request.model != AUTO
            if not confident and not manual:
                hard_local = (
                    request.hard_local
                    if request.hard_local is not None
                    else bool(settings["hard_local"])
                )
                budget = int(settings["escalation_budget_per_day"])
                if hard_local:
                    decision.escalation_refused, decision.refusal_reason = True, "hard_local"
                elif self._budget_used_today(session) >= budget:
                    decision.escalation_refused, decision.refusal_reason = True, "budget"
                else:
                    redaction = redact([m.content for m in messages])
                    decision.redaction_count = redaction.count
                    decision.redacted_preview = redaction.texts[-1][:PREVIEW_CHARS]
                    allowed, reason = escalation_allowed(
                        redaction, int(settings["sensitivity_threshold"])
                    )
                    if not allowed:
                        decision.escalation_refused, decision.refusal_reason = True, reason
                    else:
                        outbound = [
                            ChatMessage(m.role, t)
                            for m, t in zip(messages, redaction.texts, strict=True)
                        ]
                        decision.leak_count = leaks_in([m.content for m in outbound])
                        try:
                            cloud = self._cloud_factory(settings).complete(
                                outbound,
                                max_tokens=request.max_tokens,
                                temperature=request.temperature,
                            )
                        except UpstreamError as exc:
                            decision.escalation_refused, decision.refusal_reason = (
                                True,
                                f"upstream: {exc.message}",
                            )
                        else:
                            decision.route, decision.escalated = "cloud", True
                            decision.cost_usd, decision.model = cloud.cost_usd, cloud.model
                            result = GenerationResult(
                                text=rehydrate(cloud.text, redaction.placeholders),
                                logprobs=[],
                                prompt_tokens=cloud.tokens_in,
                                completion_tokens=cloud.tokens_out,
                                latency_ms=cloud.latency_ms,
                                model=cloud.model,
                                adapter=None,
                            )

            # 4. Log it.
            latency_ms = (time.perf_counter() - started) * 1000
            session.add(
                RequestLog(
                    input_preview=user_text[:PREVIEW_CHARS],
                    route=decision.route,
                    task_id=decision.task_id,
                    adapter_id=decision.adapter_id,
                    task_match_score=decision.task_match_score,
                    confidence=decision.confidence,
                    escalated=decision.escalated,
                    escalation_refused=decision.escalation_refused,
                    refusal_reason=decision.refusal_reason,
                    redaction_count=decision.redaction_count,
                    leak_count=decision.leak_count,
                    latency_ms=round(latency_ms, 2),
                    tokens_in=result.prompt_tokens,
                    tokens_out=result.completion_tokens,
                    cost_usd=decision.cost_usd,
                    backend=self._runtime.backend_name if not decision.escalated else "cloud",
                    model=decision.model,
                )
            )
            session.commit()
        return result, decision

    def x_nexus(self, decision: Decision, latency_ms: float) -> XNexus:
        """Build the response extension from a decision."""
        return XNexus(
            route=decision.route,  # type: ignore[arg-type]
            task=decision.task_slug,
            adapter=decision.adapter_name,
            task_match_score=decision.task_match_score,
            confidence=decision.confidence,
            escalated=decision.escalated,
            escalation_refused=decision.escalation_refused,
            refusal_reason=decision.refusal_reason,
            redactions=decision.redaction_count,
            redacted_preview=decision.redacted_preview,
            latency_ms=round(latency_ms, 2),
            swap_ms=round(decision.swap_ms, 3),
            cost_usd=decision.cost_usd,
            backend="cloud" if decision.escalated else self._runtime.backend_name,
            model=decision.model,
        )

    # --- ChatServer ----------------------------------------------------------------------

    def complete(self, request: ChatCompletionIn) -> ChatCompletionOut:
        """Answer a non-streaming request."""
        started = time.perf_counter()
        result, decision = self.decide_and_generate(request)
        label = decision.adapter_name or (
            GENERALIST if decision.route == "generalist" else decision.model
        )
        return build_response(
            result, label, self.x_nexus(decision, (time.perf_counter() - started) * 1000), started
        )

    def stream(self, request: ChatCompletionIn) -> Iterator[StreamChunk]:
        """Decide first (the gate needs the whole local answer), then stream the text."""
        result, decision = self.decide_and_generate(request)
        result.adapter = decision.adapter_name
        self._last_decision = decision
        words = result.text.split(" ")
        for i, word in enumerate(words):
            yield StreamChunk(text=word if i == 0 else " " + word)
        yield StreamChunk(text="", done=True, result=result)

    def finish_stream(self, request: ChatCompletionIn, result: GenerationResult) -> XNexus:
        """Extension block for a finished stream (the decision was taken in ``stream``)."""
        decision = getattr(self, "_last_decision", None) or Decision()
        return self.x_nexus(decision, result.latency_ms)

    def models(self) -> list[ModelInfo]:
        """auto, generalist, and every active adapter the runtime can serve."""
        now = int(time.time())
        out = [
            ModelInfo(id=AUTO, created=now, nexus_kind="auto"),
            ModelInfo(id=GENERALIST, created=now, nexus_kind="generalist"),
        ]
        with self._sessions() as session:
            for adapter in session.scalars(select(Adapter).where(Adapter.is_active.is_(True))):
                if adapter.backend == self._runtime.backend_name:
                    out.append(
                        ModelInfo(
                            id=adapter.name,
                            created=int(adapter.created_at.timestamp()),
                            nexus_kind="adapter",
                        )
                    )
        return out

    # --- preview and reports -------------------------------------------------------------

    def preview(self, text: str, model: str, hard_local: bool | None) -> dict[str, Any]:
        """The route the classifier would pick and whether escalation is possible."""
        with self._sessions() as session:
            settings = SettingsStore(session).all(mask_secrets=False)
            self.ensure_classifier(session)
            task: Task | None = None
            adapter: Adapter | None = None
            score, probs = 0.0, {}
            if model == GENERALIST:
                pass
            elif model != AUTO:
                task, adapter = self._resolve_manual(session, model)
                score = 1.0
            else:
                match = self.classifier.predict(text)
                score, probs = match.score, match.probabilities
                if match.task_id and match.score >= float(settings["task_match_threshold"]):
                    task = session.get(Task, match.task_id)
                    adapter = self._active_adapter(session, match.task_id) if task else None
            redaction = redact([text])
            hard = hard_local if hard_local is not None else bool(settings["hard_local"])
            used = self._budget_used_today(session)
            budget = int(settings["escalation_budget_per_day"])
            blocker = "hard_local" if hard else ("budget" if used >= budget else None)
            slugs = {t.id: t.slug for t in session.scalars(select(Task))}
            return {
                "planned_route": "specialist" if adapter else "generalist",
                "task_id": task.id if task else None,
                "task_slug": task.slug if task else None,
                "adapter_id": adapter.id if adapter else None,
                "adapter_name": adapter.name if adapter else None,
                "task_match_score": round(score, 4),
                "task_match_threshold": float(settings["task_match_threshold"]),
                "probabilities": {slugs.get(k, k): round(v, 4) for k, v in probs.items()},
                "escalation_possible": blocker is None,
                "escalation_blocker": blocker,
                "budget_used_today": used,
                "budget_per_day": budget,
                "sensitivity_score": redaction.score,
                "sensitivity_threshold": int(settings["sensitivity_threshold"]),
                "redactions": redaction.count,
            }

    def precision_report(self) -> dict[str, Any]:
        """Routing precision / recall on every task's held-out examples plus the background.

        This is the "dispatch precision/recall" number the proposal asks M8 to report; it
        lives here because it measures the classifier.
        """
        from nexus.modules.m6_dispatcher.classifier import BACKGROUND, NONE

        with self._sessions() as session:
            self.ensure_classifier(session)
            slugs = {t.id: t.slug for t in session.scalars(select(Task))}
            rows = session.execute(
                select(TaskExample.task_id, TaskExample.input).where(
                    TaskExample.is_deleted.is_(False), TaskExample.split == "held_out"
                )
            ).all()
        labelled: list[tuple[str, str]] = [(task_id, text) for task_id, text in rows]
        labelled += [(NONE, text) for text in BACKGROUND[:10]]
        tp: dict[str, int] = {}
        fp: dict[str, int] = {}
        fn: dict[str, int] = {}
        correct = 0
        for truth, text in labelled:
            match = self.classifier.predict(text)
            pred = match.task_id or NONE
            if pred == truth:
                correct += 1
                tp[truth] = tp.get(truth, 0) + 1
            else:
                fp[pred] = fp.get(pred, 0) + 1
                fn[truth] = fn.get(truth, 0) + 1
        classes = sorted({t for t, _ in labelled})

        def prec(c: str) -> float:
            denom = tp.get(c, 0) + fp.get(c, 0)
            return tp.get(c, 0) / denom if denom else 0.0

        def rec(c: str) -> float:
            denom = tp.get(c, 0) + fn.get(c, 0)
            return tp.get(c, 0) / denom if denom else 0.0

        task_classes = [c for c in classes if c != NONE]
        per_task = {
            slugs.get(c, c): {
                "precision": round(prec(c), 3),
                "recall": round(rec(c), 3),
                "n": float(sum(1 for t, _ in labelled if t == c)),
            }
            for c in task_classes
        }
        return {
            "n_examples": len(labelled),
            "n_tasks": len(task_classes),
            "accuracy": round(correct / len(labelled), 3) if labelled else 0.0,
            "macro_precision": round(sum(prec(c) for c in task_classes) / len(task_classes), 3)
            if task_classes
            else 0.0,
            "macro_recall": round(sum(rec(c) for c in task_classes) / len(task_classes), 3)
            if task_classes
            else 0.0,
            "per_task": per_task,
            "none_precision": round(prec(NONE), 3),
            "none_recall": round(rec(NONE), 3),
        }


def default_cloud_factory(settings: dict[str, Any]) -> CloudClient:
    """Build the cloud client the settings ask for (``mock`` or ``openai_compatible``)."""
    prices = dict(settings.get("token_prices_usd_per_1k") or {})
    if settings.get("cloud_provider") == "openai_compatible":
        return OpenAICompatibleClient(
            base_url=str(settings.get("cloud_base_url")),
            api_key=settings.get("cloud_api_key"),
            model=str(settings.get("cloud_model")),
            prices=prices,
        )
    return MockCloudClient(prices=prices)
