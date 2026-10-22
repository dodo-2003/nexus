"""In-process event bus for job progress, and the Server-Sent Events formatter.

What this file does: jobs publish ``progress`` / ``log`` / ``done`` / ``error`` events; the
SSE endpoint subscribes and streams them to the browser. Late subscribers get the history
replayed, so a page that opens after a job started still shows the whole log.
Proposal: supports M3, M4 and M8 (every long job reports progress this way); ADR 0004.
Connects: ``core.jobs.JobRunner`` publishes; ``api.events`` subscribes; worker threads may call
``publish`` from any thread (it hops onto the event loop).
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

EventType = Literal["progress", "log", "done", "error", "cancelled"]
TERMINAL_EVENTS: frozenset[str] = frozenset({"done", "error", "cancelled"})

HISTORY_LIMIT = 2000  # events kept per job for replay (training logs can be long)


@dataclass(slots=True)
class Event:
    """One event about one job."""

    job_id: str
    type: EventType
    data: dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)

    def to_sse(self) -> str:
        """Render as an SSE frame (an ``event:`` line, a ``data:`` line, a blank line)."""
        payload = asdict(self)
        return f"event: {self.type}\ndata: {json.dumps(payload)}\n\n"


class EventBus:
    """Fan-out of job events to any number of async subscribers, with replay.

    Thread-safety: ``publish`` may be called from worker threads; it schedules the dispatch on
    the loop captured by ``bind``. On the loop thread it dispatches immediately.
    """

    def __init__(self) -> None:
        """Create an empty bus. Call ``bind`` once the event loop is running."""
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: int | None = None
        self._subscribers: dict[str, set[asyncio.Queue[Event]]] = defaultdict(set)
        self._history: dict[str, deque[Event]] = defaultdict(lambda: deque(maxlen=HISTORY_LIMIT))
        self._lock = threading.Lock()

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """Remember the event loop that owns the subscriber queues.

        Args:
            loop: The running loop (called from the FastAPI lifespan).
        """
        self._loop = loop
        self._loop_thread = threading.get_ident()

    def publish(self, job_id: str, type_: EventType, data: dict[str, Any] | None = None) -> None:
        """Emit an event for ``job_id`` from any thread.

        Args:
            job_id: The job the event is about.
            type_: progress / log / done / error / cancelled.
            data: JSON-serialisable payload.
        """
        event = Event(job_id=job_id, type=type_, data=data or {})
        if self._loop is None or threading.get_ident() == self._loop_thread:
            self._dispatch(event)
        else:
            self._loop.call_soon_threadsafe(self._dispatch, event)

    def _dispatch(self, event: Event) -> None:
        """Append to history and hand the event to every live subscriber (loop thread only)."""
        with self._lock:
            self._history[event.job_id].append(event)
            queues = list(self._subscribers.get(event.job_id, ()))
        for queue in queues:
            queue.put_nowait(event)

    def history(self, job_id: str) -> list[Event]:
        """Return the events recorded so far for ``job_id`` (oldest first)."""
        with self._lock:
            return list(self._history.get(job_id, ()))

    def is_finished(self, job_id: str) -> bool:
        """True when a terminal event has been published for ``job_id``."""
        return any(e.type in TERMINAL_EVENTS for e in self.history(job_id))

    async def subscribe(self, job_id: str, *, replay: bool = True) -> AsyncIterator[Event]:
        """Yield events for ``job_id`` until a terminal event arrives.

        Args:
            job_id: The job to follow.
            replay: Yield the recorded history first (default) so late joiners catch up.

        Yields:
            ``Event`` objects in order.
        """
        queue: asyncio.Queue[Event] = asyncio.Queue()
        with self._lock:
            backlog = list(self._history.get(job_id, ())) if replay else []
            self._subscribers[job_id].add(queue)
        try:
            for event in backlog:
                yield event
                if event.type in TERMINAL_EVENTS:
                    return
            while True:
                event = await queue.get()
                yield event
                if event.type in TERMINAL_EVENTS:
                    return
        finally:
            with self._lock:
                self._subscribers[job_id].discard(queue)

    def forget(self, job_id: str) -> None:
        """Drop the history of a job (used by tests and when jobs are pruned)."""
        with self._lock:
            self._history.pop(job_id, None)


def sse_comment(text: str = "keep-alive") -> str:
    """Return an SSE comment frame, used as a heartbeat so proxies keep the stream open."""
    return f": {text}\n\n"
