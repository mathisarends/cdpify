from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal, Self

from .domains import DomainAccessors
from .error import CDPConnectionError, CDPError
from .event_queue import OverflowPolicy
from .events import EventRouter, EventSubscription, SessionState
from .executor import BoundCommandExecutor
from .transport import CallbackTransport, Transport, TransportEvent
from .unset import UNSET, UnsetType

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ReceivedEvent[T]:
    """A typed CDP event together with the route it arrived on.

    ``client`` sends commands on that route: the client bound to
    ``session_id``, or the connection itself for a root event.
    """

    value: T
    session_id: str | None
    client: CdpClient | CdpConnection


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
        *event_types: type[T],
        timeout_seconds: float | None = None,
        event_name: str | None = None,
        max_queue_size: int | None = None,
        overflow: OverflowPolicy | None = None,
    ) -> EventSubscription[T]:
        """Subscribe to events from this connection or bound session only.

        Pass a generated event class such as ``RequestWillBeSentEvent`` or a
        custom dataclass with ``event_name``. Several classes share one stream
        that yields their events in the order Chrome sent them.
        ``timeout_seconds`` limits each read.
        ``max_queue_size`` overrides the connection's default for this stream.
        Zero is unlimited. Full buffers terminate the stream with
        CDPEventOverflowError by default. Explicit overflow="drop_oldest"
        discards older events instead. Neither policy blocks command responses.
        See EventSubscription.dropped_events for the count of discarded events.
        Matching listeners share the same decoded model. Copy it for
        changes that should be private to this listener.
        """
        return self._event_router.listen(
            *event_types,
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
        self._clients: dict[str, CdpClient] = {}
        self._new_router = partial(
            EventRouter,
            max_queue_size=max_queue_size,
            overflow=overflow,
            on_session_closed=self._forget_client,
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
                # An error from closing belongs to the callers of disconnect().
                await asyncio.wait([self._disconnect_task])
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
        """Close once; cancellation of a waiter does not interrupt cleanup.

        If the transport fails and stays connected, the next call tries again.
        """
        async with self._connection_lock:
            task = self._disconnect_task
            if task is None or (task.done() and self.is_connected):
                task = asyncio.create_task(self._disconnect())
                task.add_done_callback(_observe_disconnect)
                self._disconnect_task = task
        # Cancelling a waiter must leave the shared task running.
        await asyncio.wait([task])
        task.result()

    async def attach(self, target_id: str) -> CdpClient:
        """Create a new flat session for a target without changing tab focus."""
        router = self._event_router
        attached = await self.target.attach_to_target(target_id=target_id, flatten=True)
        # A late reply from an old connection cannot bind a new session.
        router.ensure_session_open(attached.session_id)
        # Transports may deliver the reply before Target.attachedToTarget.
        router.session(attached.session_id).target_id = target_id
        return self.for_session(attached.session_id)

    def for_session(self, session_id: str) -> CdpClient:
        """Return the client of a session ID, for example after auto-attach.

        This sends no command. An open session always has the same client, so
        its cached domains and its state are shared by everyone who asks.
        """
        client = self._clients.get(session_id)
        if client is None:
            client = CdpClient(self, session_id)
            if not client.is_closed:
                self._clients[session_id] = client
        return client

    def listen_all[T](
        self,
        *event_types: type[T],
        timeout_seconds: float | None = None,
        event_name: str | None = None,
        max_queue_size: int | None = None,
        overflow: OverflowPolicy | None = None,
    ) -> EventSubscription[ReceivedEvent[T]]:
        """Subscribe to matching events from the root and every target session.

        Accepts the same arguments as :meth:`listen`. Each event carries the
        client of its session, ready for the commands that answer it.
        """
        router = self._event_router

        def received(value: T, session_id: str | None) -> ReceivedEvent[T]:
            if session_id is None:
                return ReceivedEvent(value, None, self)
            return from_session(value, router.session(session_id))

        def from_session(value: T, session: SessionState) -> ReceivedEvent[T]:
            client = self._client_in(router, session)
            return ReceivedEvent(value, session.session_id, client)

        return router.listen_all(
            *event_types,
            wrap=received,
            wrap_closed=from_session,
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

    def _client_in(self, router: EventRouter, session: SessionState) -> CdpClient:
        if session.is_closed or router is not self._event_router:
            return CdpClient(self, session.session_id, _router=router, _session=session)
        return self.for_session(session.session_id)

    def _forget_client(self, session_id: str) -> None:
        self._clients.pop(session_id, None)

    async def _disconnect(self) -> None:
        await self._stop_event_loop()
        try:
            await self._transport.disconnect()
        finally:
            self._event_router.close()
            # Transports reject a new handler while connected. After a failed
            # close, that would hide the original error.
            if isinstance(self._transport, CallbackTransport) and not self.is_connected:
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

    def __init__(
        self,
        connection: CdpConnection,
        session_id: str,
        *,
        _router: EventRouter | None = None,
        _session: SessionState | None = None,
    ) -> None:
        router = connection._event_router if _router is None else _router
        self._connection = connection
        self._session = router.session(session_id) if _session is None else _session
        executor = BoundCommandExecutor(
            connection.transport,
            self._session,
            default_timeout_seconds=connection._default_timeout_seconds,
        )
        super().__init__(executor, router)

    @property
    def session_id(self) -> str:
        """The session ID Chrome assigned to this attachment."""
        return self._session.session_id

    @property
    def target_id(self) -> str | None:
        """The target this session is attached to.

        None for a session ID the connection never saw being attached.
        """
        return self._session.target_id

    @property
    def parent(self) -> CdpClient | CdpConnection:
        """The client whose session attached this one, or the root connection.

        Chrome reports auto-attached workers and frames on the session that
        enabled auto-attach. That session also receives their detach events.
        """
        parent = self._session.parent
        if parent is None:
            return self._connection
        return self._connection._client_in(self._event_router, parent)

    @property
    def is_closed(self) -> bool:
        """Whether the session detached, its target closed or the connection ended."""
        return self._session.is_closed

    async def wait_closed(self) -> None:
        """Wait until the session ends for any of the reasons of is_closed."""
        await self._session.wait_closed()

    async def detach(self) -> None:
        """Detach this session and end its streams, leaving the target open.

        The command is sent on the route that attached the session, so nested
        sessions detach the same way as root attachments. Does nothing if the
        session has already ended, for example because its tab was closed.
        """
        if self.is_closed:
            return
        try:
            await self.parent.target.detach_from_target(session_id=self.session_id)
        except CDPError:
            # The session can end while the command is on its way. Chrome reports
            # that before it rejects the command for the unknown session.
            if self.is_closed:
                return
            raise
        # Some transports deliver the reply before Target.detachedFromTarget.
        self._event_router.close_session(self.session_id)


def _observe_disconnect(task: asyncio.Task[None]) -> None:
    # All waiters may have cancelled. Observing the error here still lets
    # every remaining waiter receive it through task.result().
    if not task.cancelled():
        task.exception()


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
