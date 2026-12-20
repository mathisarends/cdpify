import asyncio
from collections import deque
from typing import Literal

from .error import CdpEventOverflowError

type OverflowPolicy = Literal["error", "drop_oldest"]


def validate_queue_options(max_queue_size: int, *, overflow: OverflowPolicy) -> None:
    if not isinstance(max_queue_size, int):
        raise TypeError("max_queue_size must be an integer")
    if max_queue_size < 0:
        raise ValueError("max_queue_size must be non-negative")
    if overflow not in ("error", "drop_oldest"):
        raise ValueError('overflow must be "error" or "drop_oldest"')


class EventQueue[T]:
    __slots__ = (
        "_items",
        "_ready",
        "_closed",
        "_max_size",
        "_overflow",
        "_error",
        "dropped_events",
    )

    def __init__(
        self, max_queue_size: int = 0, *, overflow: OverflowPolicy = "error"
    ) -> None:
        validate_queue_options(max_queue_size, overflow=overflow)
        self._items: deque[T] = deque()
        self._ready = asyncio.Event()
        self._closed = False
        self._max_size = max_queue_size
        self._overflow: OverflowPolicy = overflow
        self._error: CdpEventOverflowError | None = None
        self.dropped_events = 0

    def push(self, item: T) -> None:
        if self._closed:
            return
        if self._max_size and len(self._items) >= self._max_size:
            if self._overflow == "error":
                self.dropped_events += len(self._items) + 1
                self._error = CdpEventOverflowError(self._max_size, self.dropped_events)
                self.finish(discard=True)
                return
            self._items.popleft()
            self.dropped_events += 1
        self._items.append(item)
        self._ready.set()

    @property
    def failed(self) -> bool:
        return self._error is not None

    @property
    def drained(self) -> bool:
        return self._closed and not self._items

    def finish(self, *, discard: bool = False) -> None:
        self._closed = True
        if discard:
            self._items.clear()
        self._ready.set()

    async def get(self, timeout_seconds: float | None = None) -> T | None:
        if timeout_seconds is None or self._ready.is_set():
            return await self._receive()
        if timeout_seconds <= 0:
            raise TimeoutError
        return await asyncio.wait_for(self._receive(), timeout=timeout_seconds)

    async def _receive(self) -> T | None:
        while not self._items:
            if self._error is not None:
                raise self._error
            if self._closed:
                return None
            await self._ready.wait()
        item = self._items.popleft()
        if not self._items and not self._closed:
            self._ready.clear()
        return item
