from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal, Self

from .domains import DomainAccessors
from .error import (
    CdpArgumentError,
    CdpConnectionError,
    CdpError,
    CdpMissingExtraError,
)
from .event_queue import OverflowPolicy
from .events import EventRouter, EventSubscription, SessionState
from .executor import BoundCommandExecutor
from .transport import CallbackTransport, Transport, TransportEvent
from .unset import UNSET, UnsetType

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ReceivedEvent[T]:
    value: T
    session_id: str | None
    client: CdpClient | CdpConnection


class _CdpEndpoint(DomainAccessors[BoundCommandExecutor]):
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
        timeout_seconds: float | UnsetType | None = UNSET,
    ) -> dict[str, Any]:  # smelt: ignore[typing/untyped-dict-return] -- Wire result.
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
        return self._event_router.listen_raw(
            method,
            session_id=self._executor.session_id,
            timeout_seconds=timeout_seconds,
            max_queue_size=max_queue_size,
            overflow=overflow,
        )


class CdpConnection(_CdpEndpoint):
    # smelt: ignore-next[complexity/excess-constructor-parameters] -- Users pass these published options by keyword.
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
                raise CdpConnectionError("Already connected")
            if self._disconnect_task is not None:
                await _wait_without_cancelling_or_raising(self._disconnect_task)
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
        async with self._connection_lock:
            task = self._disconnect_task
            if task is None or (task.done() and self.is_connected):
                task = asyncio.create_task(self._disconnect())
                task.add_done_callback(_retrieve_exception)
                self._disconnect_task = task
        await _wait_without_cancelling_or_raising(task)
        task.result()

    async def attach(self, target_id: str) -> CdpClient:
        router_of_request = self._event_router
        attached = await self.target.attach_to_target(target_id=target_id, flatten=True)
        router_of_request.ensure_session_open(attached.session_id)
        session = router_of_request.session(attached.session_id)
        session.target_id = target_id
        return self.for_session(attached.session_id)

    def for_session(self, session_id: str) -> CdpClient:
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
            self._release_event_handler_once_disconnected()

    def _release_event_handler_once_disconnected(self) -> None:
        if isinstance(self._transport, CallbackTransport) and not self.is_connected:
            self._transport.set_event_handler(None)

    async def _run_event_loop(self) -> None:
        try:
            async for event in self._transport.events():
                await self._dispatch_event(event)
        except asyncio.CancelledError:
            raise
        except Exception:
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
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._event_loop_task = None


class CdpClient(_CdpEndpoint):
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
        return self._session.session_id

    @property
    def target_id(self) -> str | None:
        return self._session.target_id

    @property
    def parent(self) -> CdpClient | CdpConnection:
        parent = self._session.parent
        if parent is None:
            return self._connection
        return self._connection._client_in(self._event_router, parent)

    @property
    def is_closed(self) -> bool:
        return self._session.is_closed

    async def wait_closed(self) -> None:
        await self._session.wait_closed()

    async def detach(self) -> None:
        if self.is_closed:
            return
        parent = self.parent
        try:
            await parent.target.detach_from_target(session_id=self.session_id)
        except CdpError:
            ended_while_detaching = self.is_closed
            if ended_while_detaching:
                return
            raise
        self._event_router.close_session(self.session_id)


async def _wait_without_cancelling_or_raising(task: asyncio.Task[None]) -> None:
    await asyncio.wait([task])


def _retrieve_exception(task: asyncio.Task[None]) -> None:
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
            raise CdpArgumentError("Pass either url or transport, not both")
        return transport
    if url is None:
        raise CdpArgumentError("CdpConnection requires either url or transport")

    try:
        from .transports.websocket import WebSocketTransport  # noqa: PLC0415 -- Needs the websocket extra.
    except ModuleNotFoundError as error:
        if error.name == "websockets":
            raise CdpMissingExtraError(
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
