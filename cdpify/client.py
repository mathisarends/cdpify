from __future__ import annotations

import asyncio
import logging
from functools import partial
from typing import Any, Literal, Self

from .domains import DomainAccessors
from .error import CDPConnectionError
from .event_queue import OverflowPolicy
from .events import EventRouter, EventSubscription, ReceivedEvent
from .executor import BoundCommandExecutor
from .transport import CallbackTransport, Transport, TransportEvent
from .unset import UNSET, UnsetType

logger = logging.getLogger(__name__)


class _CdpEndpoint(DomainAccessors[BoundCommandExecutor]):
    """Share one command route between generated domains, raw calls and listeners."""

    def __init__(
        self, executor: BoundCommandExecutor, event_router: EventRouter
    ) -> None:
        super().__init__(executor)
        self._event_router = event_router

    async def execute(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_seconds: float | None | UnsetType = UNSET,
    ) -> dict[str, Any]:
        """Send a wire-format command on the same route as the generated methods.

        Omit timeout_seconds to inherit the connection's command deadline.
        Pass None to disable the deadline for this call.
        """
        return await self._executor.execute(
            method=method, params=params, timeout_seconds=timeout_seconds
        )

    def listen[T](
        self,
        event_type: type[T],
        *,
        timeout_seconds: float | None = None,
        event_name: str | None = None,
        max_queue_size: int | None = None,
        overflow: OverflowPolicy | None = None,
    ) -> EventSubscription[T]:
        """Subscribe to events from this connection or bound session only.

        Pass a generated event class such as ``RequestWillBeSentEvent`` or a
        custom dataclass with ``event_name``. ``timeout_seconds`` limits each read.
        ``max_queue_size`` overrides the connection's default for this stream.
        Zero is unlimited. Full buffers terminate the stream with
        CDPEventOverflowError by default. Explicit overflow="drop_oldest"
        discards older events instead. Neither policy blocks command responses.
        See EventSubscription.dropped_events for the count of discarded events.
        Matching listeners share the same decoded model. Copy it for
        changes that should be private to this listener.
        """
        return self._event_router.listen(
            event_type,
            session_id=self._executor.session_id,
            timeout_seconds=timeout_seconds,
            event_name=event_name,
            max_queue_size=max_queue_size,
            overflow=overflow,
        )

    def listen_raw(
        self,
        method: str | None = None,
        *,
        timeout_seconds: float | None = None,
        max_queue_size: int | None = None,
        overflow: OverflowPolicy | None = None,
    ) -> EventSubscription[TransportEvent]:
        """Listen to undecoded events in this root/session scope.

        None matches all methods. Values carry the wire method, raw parameter
        dictionary and session ID. Subscribe before sending a triggering command.
        The lifetime, overflow and read-only data rules match listen().
        """
        return self._event_router.listen_raw(
            method,
            session_id=self._executor.session_id,
            timeout_seconds=timeout_seconds,
            max_queue_size=max_queue_size,
            overflow=overflow,
        )


class CdpConnection(_CdpEndpoint):
    """Own a CDP transport and send commands directly to its root endpoint.

    Use attach() or for_session() to obtain a client for one target session.
    """

    def __init__(
        self,
        url: str | None = None,
        *,
        transport: Transport | None = None,
        additional_headers: dict[str, str] | None = None,
        max_frame_size: int = 100 * 1024 * 1024,
        default_timeout_seconds: float | None = 30.0,
        max_queue_size: int = 0,
        overflow: OverflowPolicy = "error",
        compression: Literal["deflate"] | None = None,
        open_timeout_seconds: float | None = 10.0,
        close_timeout_seconds: float | None = 10.0,
    ) -> None:
        transport = _resolve_transport(
            url,
            transport=transport,
            additional_headers=additional_headers,
            max_frame_size=max_frame_size,
            max_queue_size=max_queue_size,
            overflow=overflow,
            compression=compression,
            open_timeout_seconds=open_timeout_seconds,
            close_timeout_seconds=close_timeout_seconds,
        )

        self._transport = transport
        self._default_timeout_seconds = default_timeout_seconds
        executor = BoundCommandExecutor(
            transport, default_timeout_seconds=default_timeout_seconds
        )
        self._new_router = partial(
            EventRouter, max_queue_size=max_queue_size, overflow=overflow
        )
        super().__init__(executor, self._new_router())
        self._connection_lock = asyncio.Lock()
        self._event_loop_task: asyncio.Task[None] | None = None
        self._disconnect_task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> Self:
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.disconnect()

    @property
    def transport(self) -> Transport:
        return self._transport

    @property
    def is_connected(self) -> bool:
        return self._transport.is_connected

    async def connect(self) -> None:
        async with self._connection_lock:
            if self.is_connected:
                raise CDPConnectionError("Already connected")
            if self._disconnect_task is not None:
                await asyncio.shield(self._disconnect_task)
            self._disconnect_task = None
            if self._event_router.is_closed:
                self._event_router = self._new_router()
            callback_transport = (
                self._transport
                if isinstance(self._transport, CallbackTransport)
                else None
            )
            if callback_transport is not None:
                callback_transport.set_event_handler(self._dispatch_event)
            try:
                await self._transport.connect()
            except BaseException:
                self._event_router.close()
                if callback_transport is not None:
                    callback_transport.set_event_handler(None)
                raise
            if callback_transport is None:
                self._event_loop_task = asyncio.create_task(self._run_event_loop())

    async def disconnect(self) -> None:
        """Close once; cancellation of a waiter does not interrupt cleanup."""
        async with self._connection_lock:
            if self._disconnect_task is None:
                self._disconnect_task = asyncio.create_task(self._disconnect())
            task = self._disconnect_task
        await asyncio.shield(task)

    async def attach(self, target_id: str) -> CdpClient:
        """Create a new flat session for a target without changing tab focus."""
        router = self._event_router
        attached = await self.target.attach_to_target(target_id=target_id, flatten=True)
        # A late reply from an old connection cannot bind a new session.
        router.ensure_session_open(attached.session_id)
        return self.for_session(attached.session_id)

    def for_session(self, session_id: str) -> CdpClient:
        """Bind an existing session ID locally, for example after auto-attach."""
        return CdpClient(self, session_id)

    def listen_all[T](
        self,
        event_type: type[T],
        *,
        timeout_seconds: float | None = None,
        event_name: str | None = None,
        max_queue_size: int | None = None,
        overflow: OverflowPolicy | None = None,
    ) -> EventSubscription[ReceivedEvent[T]]:
        """Subscribe to matching events from the root and every target session.

        Accepts the same arguments as :meth:`listen`.
        """
        return self._event_router.listen_all(
            event_type,
            timeout_seconds=timeout_seconds,
            event_name=event_name,
            max_queue_size=max_queue_size,
            overflow=overflow,
        )

    def listen_all_raw(
        self,
        method: str | None = None,
        *,
        timeout_seconds: float | None = None,
        max_queue_size: int | None = None,
        overflow: OverflowPolicy | None = None,
    ) -> EventSubscription[TransportEvent]:
        """Listen to wire dictionaries from the root and every target session."""
        return self._event_router.listen_raw(
            method,
            session_id=None,
            all_sessions=True,
            timeout_seconds=timeout_seconds,
            max_queue_size=max_queue_size,
            overflow=overflow,
        )

    async def _disconnect(self) -> None:
        await self._stop_event_loop()
        try:
            await self._transport.disconnect()
        finally:
            self._event_router.close()
            if isinstance(self._transport, CallbackTransport):
                self._transport.set_event_handler(None)

    async def _run_event_loop(self) -> None:
        try:
            async for event in self._transport.events():
                await self._dispatch_event(event)
        except asyncio.CancelledError:
            raise
        except Exception:
            # Custom transports can raise arbitrary errors while iterating.
            logger.exception("Transport event loop error")
        finally:
            self._event_router.close()

    async def _dispatch_event(self, event: TransportEvent | None) -> None:
        if event is None:
            self._event_router.close()
            return
        logger.debug("Event: %s", event.method)
        handled = await self._event_router.dispatch(event)
        if not handled:
            logger.debug("Unhandled event: %s", event.method)

    async def _stop_event_loop(self) -> None:
        task = self._event_loop_task
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._event_loop_task = None


class CdpClient(_CdpEndpoint):
    """Send commands and receive events on a single flat CDP session.

    Obtain a client from CdpConnection.attach() or CdpConnection.for_session().
    """

    def __init__(self, connection: CdpConnection, session_id: str) -> None:
        if not session_id:
            raise ValueError("session_id must not be empty")
        self._connection = connection
        self._session_id = session_id
        router = connection._event_router
        executor = BoundCommandExecutor(
            connection.transport,
            session_id,
            default_timeout_seconds=connection._default_timeout_seconds,
            check_session=router.ensure_session_open,
        )
        super().__init__(executor, router)

    @property
    def session_id(self) -> str:
        """The session ID Chrome assigned to this attachment."""
        return self._session_id

    async def detach(self) -> None:
        """Detach a root attachment and end its streams, leaving the target open.

        For a nested attachment, use the parent client to send
        ``parent.target.detach_from_target(session_id=child.session_id)``.
        """
        self._event_router.ensure_session_open(self.session_id)
        target = self._connection.target
        await target.detach_from_target(session_id=self.session_id)
        # Some transports deliver the reply before Target.detachedFromTarget.
        self._event_router.close_session(self.session_id)


def _resolve_transport(
    url: str | None,
    *,
    transport: Transport | None,
    additional_headers: dict[str, str] | None,
    max_frame_size: int,
    max_queue_size: int,
    overflow: OverflowPolicy,
    compression: Literal["deflate"] | None,
    open_timeout_seconds: float | None,
    close_timeout_seconds: float | None,
) -> Transport:
    if transport is not None:
        if url is not None:
            raise TypeError("Pass either url or transport, not both")
        return transport
    if url is None:
        raise TypeError("CdpConnection requires either url or transport")

    try:
        from .transports.websocket import WebSocketTransport
    except ModuleNotFoundError as error:
        if error.name == "websockets":
            raise RuntimeError(
                "The default WebSocket transport requires cdpify[websocket]"
            ) from error
        raise

    return WebSocketTransport(
        url,
        additional_headers=additional_headers,
        max_frame_size=max_frame_size,
        max_queue_size=max_queue_size,
        overflow=overflow,
        compression=compression,
        open_timeout_seconds=open_timeout_seconds,
        close_timeout_seconds=close_timeout_seconds,
    )
