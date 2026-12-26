import asyncio
import contextlib
import itertools
import json
import logging
from collections.abc import AsyncIterator
from datetime import date, time
from enum import Enum
from typing import Any, Literal, Self
from uuid import UUID

import websockets
from websockets.asyncio.client import ClientConnection, connect

from cdpify.error import (
    CdpCommandError,
    CdpConnectionError,
    CdpEncodeError,
    CdpEventConsumerError,
)
from cdpify.event_queue import EventQueue, OverflowPolicy
from cdpify.executor import with_command_timeout
from cdpify.transport import EventHandler, TransportEvent
from cdpify.unset import UNSET

from .endpoint import (
    connection_options,
    failed_to_follow_redirect,
    parse_endpoint,
    redact_url,
)
from .messages import CommandMessage, EventMessage, ReplyMessage

logger = logging.getLogger(__name__)

try:
    import orjson
except ModuleNotFoundError:
    orjson = None


class WebSocketTransport:
    def __init__(
        self,
        url: str,
        *,
        additional_headers: dict[str, str] | None = None,
        max_frame_size: int = 100 * 1024 * 1024,
        max_queue_size: int = 0,
        overflow: OverflowPolicy = "error",
        compression: Literal["deflate"] | None = None,
        open_timeout_seconds: float | None = 10.0,
        close_timeout_seconds: float | None = 10.0,
    ) -> None:
        self.url = url
        self._additional_headers = additional_headers
        self._max_frame_size = max_frame_size
        self._max_queue_size = max_queue_size
        self._overflow: OverflowPolicy = overflow
        self._compression = compression
        self._open_timeout_seconds = open_timeout_seconds
        self._close_timeout_seconds = close_timeout_seconds

        self._connection_lock = asyncio.Lock()
        self._ws: ClientConnection | None = None
        self._message_ids = itertools.count()
        self._pending_requests: dict[int, asyncio.Future[ReplyMessage]] = {}
        self._message_loop_task: asyncio.Task[None] | None = None
        self._shutdown_task: asyncio.Task[None] | None = None
        self._event_queue = EventQueue[TransportEvent](
            max_queue_size, overflow=overflow
        )
        self._event_handler: EventHandler | None = None
        self._event_stream_closed = False
        self._is_shutting_down = False

    @property
    def is_connected(self) -> bool:
        return self._ws is not None and not self._event_stream_closed

    @property
    def dropped_events(self) -> int:
        return self._event_queue.dropped_events

    def set_event_handler(self, handler: EventHandler | None) -> None:
        if self.is_connected:
            raise CdpConnectionError("Set the event handler before connecting")
        if handler is not None:
            self._event_queue.finish()
        self._event_handler = handler

    async def __aenter__(self) -> Self:
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.disconnect()

    async def connect(self) -> None:
        async with self._connection_lock:
            if self._shutdown_task is not None:
                await asyncio.shield(self._shutdown_task)
            if self.is_connected:
                raise CdpConnectionError("Already connected")

            try:
                self._ws = await self._open_websocket()
            except BaseException:
                self._event_queue.finish()
                raise

            self._is_shutting_down = False
            self._shutdown_task = None
            previous_stream_ended = (
                self._event_stream_closed or self._event_queue.drained
            )
            if previous_stream_ended:
                self._event_queue = EventQueue(
                    self._max_queue_size, overflow=self._overflow
                )
            self._event_stream_closed = False
            self._message_loop_task = asyncio.create_task(self._run_message_loop())
            logger.info("Connected")

    async def disconnect(self) -> None:
        async with self._connection_lock:
            task = self._start_shutdown()
        await asyncio.shield(task)

    # smelt: ignore-next[complexity/excess-positional-parameters] -- Same parameters as Transport.execute.
    async def execute(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:  # smelt: ignore[typing/untyped-dict-return] -- Wire result.
        if not self.is_connected or self._is_shutting_down:
            raise CdpConnectionError("Not connected")

        message_id = next(self._message_ids)

        message = _build_message(message_id, method, params, session_id=session_id)
        future = _create_pending_request(self._pending_requests, message_id)
        exchange = self._send_and_receive(message_id, method, message, future=future)

        try:
            reply = await with_command_timeout(method, timeout_seconds, exchange)
            return reply.get("result", {})
        finally:
            self._pending_requests.pop(message_id, None)
            _cancel_or_retrieve_exception(future)

    def events(self) -> AsyncIterator[TransportEvent]:
        if self._event_handler is not None:
            raise CdpEventConsumerError(
                "Events are being delivered to the event handler"
            )
        return _read_events(self._event_queue)

    async def _open_websocket(self) -> ClientConnection:
        endpoint = parse_endpoint(self.url)
        logger.info("Connecting to %s", redact_url(self.url))
        loop = asyncio.get_running_loop()
        options = connection_options(endpoint, loop)
        try:
            return await connect(
                self.url,
                max_size=self._max_frame_size,
                additional_headers=self._additional_headers,
                compression=self._compression,
                open_timeout=self._open_timeout_seconds,
                close_timeout=self._close_timeout_seconds,
                **options,
            )
        except Exception as error:
            if failed_to_follow_redirect(error):
                raise CdpConnectionError(
                    "Connection failed: cannot follow the server's redirect"
                ) from None
            raise CdpConnectionError(f"Connection failed: {error}") from error

    async def _send_and_receive(
        self,
        message_id: int,
        method: str,
        message: CommandMessage,
        *,
        future: asyncio.Future[ReplyMessage],
    ) -> ReplyMessage:
        await self._send(message_id, method, message)
        return await self._await_response(message_id, method, future)

    async def _run_message_loop(self) -> None:
        connection = self._ws
        if connection is None:
            return

        closed: websockets.exceptions.ConnectionClosed | None = None
        try:
            while True:
                raw_message = await connection.recv(decode=False)
                if self._is_shutting_down:
                    break
                try:
                    await self._process_message(raw_message)
                except Exception:
                    logger.exception(
                        "Dropping malformed CDP message: %.200r", raw_message
                    )
        except websockets.exceptions.ConnectionClosed as error:
            logger.info("Connection closed: %s", error)
            closed = error
        except asyncio.CancelledError:
            logger.debug("Message loop cancelled")
            raise
        except Exception:
            logger.exception("Message loop error")
        finally:
            if not self._is_shutting_down:
                shutdown_without_awaiting_this_loop = self._start_shutdown(
                    stop_message_loop=False, closed=closed
                )
                await asyncio.shield(shutdown_without_awaiting_this_loop)

    async def _process_message(self, raw: str | bytes) -> None:
        message = _decode_message(raw)
        if "id" in message:
            self._handle_response(message)
        elif "method" in message:
            await self._handle_event(message)
        else:
            logger.warning("Unknown CDP message format: %s", message)

    def _handle_response(self, message: ReplyMessage) -> None:
        message_id = message["id"]
        future = self._pending_requests.get(message_id)
        if not future or future.done():
            return

        future.set_result(message)

    async def _handle_event(self, message: EventMessage) -> None:
        event = TransportEvent(
            method=message["method"],
            params=message.get("params") or {},
            session_id=message.get("sessionId"),
        )
        if self._event_handler is not None:
            await self._event_handler(event)
        else:
            self._event_queue.push(event)

    def _start_shutdown(
        self,
        *,
        stop_message_loop: bool = True,
        closed: websockets.exceptions.ConnectionClosed | None = None,
    ) -> asyncio.Task[None]:
        if self._shutdown_task is None:
            self._is_shutting_down = True
            self._shutdown_task = asyncio.create_task(
                self._shutdown(stop_message_loop=stop_message_loop, closed=closed)
            )
        return self._shutdown_task

    async def _shutdown(
        self,
        *,
        stop_message_loop: bool,
        closed: websockets.exceptions.ConnectionClosed | None,
    ) -> None:
        logger.info("Disconnecting...")

        try:
            if stop_message_loop:
                await self._stop_message_loop()
            self._fail_pending_requests(closed)
            await self._finish_event_stream()
        finally:
            await self._close_websocket()

        logger.info("Disconnected")

    async def _stop_message_loop(self) -> None:
        task = self._message_loop_task
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._message_loop_task = None

    def _fail_pending_requests(
        self, closed: websockets.exceptions.ConnectionClosed | None
    ) -> None:
        for future in self._pending_requests.values():
            if not future.done():
                future.set_exception(_connection_lost_error(closed))
        self._pending_requests.clear()

    async def _close_websocket(self) -> None:
        connection = self._ws
        if connection is None:
            return
        unblock_close_frame = asyncio.create_task(_discard_incoming(connection))
        try:
            await connection.close()
        except Exception as error:  # noqa: BLE001 -- Local resources are released anyway.
            logger.debug("Websocket close error: %s", error)
        finally:
            self._ws = None
            unblock_close_frame.cancel()
            await asyncio.wait([unblock_close_frame])

    async def _finish_event_stream(self) -> None:
        if not self._event_stream_closed:
            self._event_stream_closed = True
            self._event_queue.finish()
            if self._event_handler is not None:
                await self._event_handler(None)

    async def _send(
        self,
        message_id: int,
        method: str,
        message: CommandMessage,
    ) -> None:
        connection = self._ws
        if connection is None:
            raise CdpConnectionError("Not connected")
        logger.debug("-> #%s: %s", message_id, method)
        payload = _encode_message(message)
        try:
            await connection.send(payload, text=True)
        except websockets.exceptions.ConnectionClosed as error:
            raise CdpConnectionError("Connection closed while sending") from error

    async def _await_response(
        self,
        message_id: int,
        method: str,
        future: asyncio.Future[ReplyMessage],
    ) -> ReplyMessage:
        reply = await future

        if "error" in reply:
            logger.debug("<- #%s: error", message_id)
            raise CdpCommandError.from_response(method, reply["error"])
        logger.debug("<- #%s: OK", message_id)
        return reply


async def _read_events(
    queue: EventQueue[TransportEvent],
) -> AsyncIterator[TransportEvent]:
    while (event := await queue.get()) is not None:
        yield event


def _cancel_or_retrieve_exception(future: asyncio.Future[ReplyMessage]) -> None:
    if not future.done():
        future.cancel()
    elif not future.cancelled():
        future.exception()


def _build_message(
    message_id: int,
    method: str,
    params: dict[str, Any] | None,
    *,
    session_id: str | None,
) -> CommandMessage:
    message: CommandMessage = {
        "id": message_id,
        "method": method,
        "params": params or {},
    }
    if session_id:
        message["sessionId"] = session_id
    return message


def _connection_lost_error(
    closed: websockets.exceptions.ConnectionClosed | None,
) -> CdpConnectionError:
    if closed is None:
        return CdpConnectionError("Disconnected")
    error = CdpConnectionError(f"Connection closed: {closed}")
    error.__cause__ = closed
    return error


async def _discard_incoming(connection: ClientConnection) -> None:
    try:
        while True:
            await connection.recv(decode=False)
    except Exception as error:  # noqa: BLE001 -- Draining only speeds up the close.
        logger.debug("Stopped discarding messages: %s", error)


def _create_pending_request(
    pending_requests: dict[int, asyncio.Future[ReplyMessage]],
    message_id: int,
) -> asyncio.Future[ReplyMessage]:
    future = asyncio.get_running_loop().create_future()
    pending_requests[message_id] = future
    return future


def _encode_message(message: CommandMessage) -> str | bytes:
    if orjson is not None:
        try:
            payload = orjson.dumps(
                message,
                option=orjson.OPT_PASSTHROUGH_DATACLASS
                | orjson.OPT_PASSTHROUGH_DATETIME,
            )
        except TypeError:
            pass
        else:
            may_hold_nan_written_as_null = b"null" in payload
            if not may_hold_nan_written_as_null:
                return payload
    return json.dumps(message, allow_nan=False, default=_encode_orjson_type)


def _encode_orjson_type(value: object) -> object:
    if value is UNSET:
        raise CdpEncodeError("UNSET is only valid for omitted fields")
    match value:
        case Enum():
            return value.value
        case UUID():
            return str(value)
        case date() | time():
            return value.isoformat()
    raise CdpEncodeError(
        f"Object of type {type(value).__name__} is not JSON serializable"
    )


def _decode_message(raw: str | bytes) -> Any:
    if orjson is None:
        return json.loads(raw)
    try:
        return orjson.loads(raw)
    except orjson.JSONDecodeError:
        return json.loads(raw)
