import asyncio
from collections.abc import Awaitable
from typing import Any

from cdpify.error import CDPSessionClosedError


class SessionState:
    __slots__ = (
        "session_id",
        "target_id",
        "parent",
        "_closed",
        "_commands",
        "_interrupted",
    )

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.target_id: str | None = None
        self.parent: SessionState | None = None
        self._closed = asyncio.Event()
        self._commands: set[asyncio.Task[Any]] = set()
        self._interrupted: set[asyncio.Task[Any]] = set()

    @property
    def parent_id(self) -> str | None:
        return self.parent.session_id if self.parent is not None else None

    @property
    def is_closed(self) -> bool:
        return self._closed.is_set()

    def ensure_open(self) -> None:
        if self._closed.is_set():
            raise CDPSessionClosedError(self.session_id)

    async def wait_closed(self) -> None:
        await self._closed.wait()

    def close(self) -> None:
        if self._closed.is_set():
            return
        self._closed.set()
        if self._commands:
            loop = next(iter(self._commands)).get_loop()
            loop.call_soon(self._interrupt_commands_still_unanswered)

    async def run_until_closed[T](self, command: Awaitable[T]) -> T:
        task = asyncio.current_task()
        if task is None:
            return await command
        cancellations_by_caller = task.cancelling()
        self._commands.add(task)
        try:
            return await command
        except asyncio.CancelledError:
            if task not in self._interrupted:
                raise
            also_cancelled_by_caller = task.uncancel() > cancellations_by_caller
            if also_cancelled_by_caller:
                raise
            raise CDPSessionClosedError(self.session_id) from None
        finally:
            self._commands.discard(task)
            self._interrupted.discard(task)

    def _interrupt_commands_still_unanswered(self) -> None:
        for task in tuple(self._commands):
            self._interrupted.add(task)
            task.cancel()
