import asyncio
from collections.abc import Awaitable
from typing import Any

from cdpify.error import CDPSessionClosedError


class SessionState:
    """What a connection knows about one flat session, shared by its clients.

    ``target_id`` and ``parent`` come from ``Target.attachedToTarget``. A
    parent of None means the session was attached through the root connection.
    """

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
        """Mark the session as ended and release everything that waits on it."""
        if self._closed.is_set():
            return
        self._closed.set()
        if self._commands:
            # A reply that arrived just before the detach resumes its command
            # first, so only commands Chrome will never answer are interrupted.
            loop = next(iter(self._commands)).get_loop()
            loop.call_soon(self._interrupt_commands)

    async def run[T](self, command: Awaitable[T]) -> T:
        """Await a command, raising CDPSessionClosedError once the session ends.

        Chrome does not answer commands that are in flight when their session
        detaches. Without this, they would wait for the command deadline.
        """
        task = asyncio.current_task()
        if task is None:
            return await command
        cancelling = task.cancelling()
        self._commands.add(task)
        try:
            return await command
        except asyncio.CancelledError:
            # As with asyncio.timeout(), a cancellation requested by the
            # caller in the same step takes precedence over our own.
            if task in self._interrupted and task.uncancel() <= cancelling:
                raise CDPSessionClosedError(self.session_id) from None
            raise
        finally:
            self._commands.discard(task)
            self._interrupted.discard(task)

    def _interrupt_commands(self) -> None:
        for task in tuple(self._commands):
            self._interrupted.add(task)
            task.cancel()
