import weakref
from collections.abc import Callable
from types import TracebackType
from typing import Self

from cdpify.error import CdpEventOverflowError, CdpStreamClosedError
from cdpify.event_queue import EventQueue
from cdpify.unset import UNSET, UnsetType

from .dispatcher import RawCdpEvent


class EventSubscription[T]:
    def __init__(
        self,
        buffer: EventQueue[RawCdpEvent],
        convert: Callable[[RawCdpEvent], T],
        *,
        timeout_seconds: float | None,
        unsubscribe: Callable[[], None],
    ) -> None:
        self._buffer = buffer
        self._convert = convert
        self._timeout_seconds = timeout_seconds
        self._ended = False
        self._unsubscribe = weakref.finalize(self, unsubscribe)

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> T:
        event = await self._receive(self._timeout_seconds)
        if event is None:
            raise StopAsyncIteration
        return self._convert(event)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    @property
    def closed(self) -> bool:
        return self._ended or self._buffer.drained

    @property
    def dropped_events(self) -> int:
        return self._buffer.dropped_events

    async def next(self, timeout_seconds: float | None | UnsetType = UNSET) -> T:
        event = await self._receive(
            self._timeout_seconds if timeout_seconds is UNSET else timeout_seconds
        )
        if event is None:
            raise CdpStreamClosedError("Event stream is closed")
        return self._convert(event)

    async def aclose(self) -> None:
        if self._ended:
            return
        self._ended = True
        self._unsubscribe()
        self._buffer.finish(discard=True)

    async def _receive(self, timeout_seconds: float | None) -> RawCdpEvent | None:
        if self._ended:
            return None
        try:
            event = await self._buffer.get(timeout_seconds)
        except CdpEventOverflowError:
            await self.aclose()
            raise
        if event is None:
            self._ended = True
            self._unsubscribe()
        return event
