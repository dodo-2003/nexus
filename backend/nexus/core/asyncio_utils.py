"""Small helpers for mixing blocking ML code with the async API.

What this file does: ``iter_in_thread`` runs a synchronous generator (a backend's
``stream_generate``) in a worker thread and yields its items asynchronously, so streamed chat
does not block the event loop.
Proposal: M5 runtime and M6 serving (streaming), M2 proxy.
Connects: ``api.openai_compat`` and ``api.proxy``.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator

_END = object()


async def iter_in_thread[T](make_iterator: Callable[[], Iterator[T]]) -> AsyncIterator[T]:
    """Drive a blocking iterator in a thread and yield its items on the event loop.

    Args:
        make_iterator: A zero-argument callable returning the sync iterator (called in the
            worker thread so that heavy setup also happens off the loop).

    Yields:
        The iterator's items in order. Exceptions propagate to the consumer.
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[object] = asyncio.Queue()

    def _produce() -> None:
        try:
            for item in make_iterator():
                loop.call_soon_threadsafe(queue.put_nowait, item)
        except BaseException as exc:
            loop.call_soon_threadsafe(queue.put_nowait, exc)
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, _END)

    producer = asyncio.create_task(asyncio.to_thread(_produce))
    try:
        while True:
            item = await queue.get()
            if item is _END:
                break
            if isinstance(item, BaseException):
                raise item
            yield item  # type: ignore[misc]
    finally:
        await producer
