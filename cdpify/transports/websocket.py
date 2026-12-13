import asyncio
import ipaddress
import itertools
import json
import logging
from collections.abc import AsyncIterator
from datetime import date, time
from enum import Enum
from typing import Any, Literal, Self
from urllib.parse import urlsplit
from uuid import UUID

import websockets
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import InvalidStatus, InvalidURI, SecurityError
from websockets.uri import WebSocketURI, parse_uri

from cdpify.error import CDPCommandError, CDPConnectionError
from cdpify.event_queue import EventQueue, OverflowPolicy
from cdpify.executor import with_command_timeout
from cdpify.transport import EventHandler, TransportEvent
from cdpify.unset import UNSET

logger = logging.getLogger(__name__)

try:
    import orjson
except ModuleNotFoundError:
    orjson = None

# The delay RFC 8305 recommends between connection attempts.
_NEXT_ADDRESS_DELAY_SECONDS = 0.25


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
        self._pending_requests: dict[int, asyncio.Future[dict[str, Any]]] = {}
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
        """Oldest events discarded by events(); reset on each connection."""
        return self._event_queue.dropped_events

    def set_event_handler(self, handler: EventHandler | None) -> None:
        """Select callback delivery before connecting; None selects events()."""
        if self.is_connected:
            raise CDPConnectionError("Set the event handler before connecting")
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
                raise CDPConnectionError("Already connected")

            try:
                self._ws = await self._open_websocket()
            except BaseException:
                # An early reader must also wake on a failed or cancelled dial.
                self._event_queue.finish()
                raise

            self._is_shutting_down = False
            self._shutdown_task = None
            # Reuse the initial queue for readers waiting before connect().
            # A previous stream must remain available for draining.
            if self._event_stream_closed or self._event_queue.drained:
                self._event_queue = EventQueue(
                    self._max_queue_size, overflow=self._overflow
                )
            self._event_stream_closed = False
            self._message_loop_task = asyncio.create_task(self._run_message_loop())
            logger.info("Connected")

    async def disconnect(self) -> None:
        """Wait for shared cleanup, even if another caller or the peer started it."""
        async with self._connection_lock:
            task = self._start_shutdown()
        await asyncio.shield(task)

    async def execute(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        if not self.is_connected or self._is_shutting_down:
            raise CDPConnectionError("Not connected")

        message_id = next(self._message_ids)

        message = _build_message(message_id, method, params, session_id)
        future = _create_pending_request(self._pending_requests, message_id)

        try:
            return await with_command_timeout(
                method,
                timeout_seconds,
                self._send_and_receive(message_id, method, message, future),
            )
        finally:
            self._pending_requests.pop(message_id, None)
            if not future.done():
                future.cancel()
            elif not future.cancelled():
                # Disconnect can fail the response future while send() is still
                # waiting. Observe that failure even if sending raises first.
                future.exception()

    def events(self) -> AsyncIterator[TransportEvent]:
        """Bind to the current stream now, even if iteration starts later."""
        if self._event_handler is not None:
            raise RuntimeError("Events are being delivered to the event handler")
        return _read_events(self._event_queue)

    async def _open_websocket(self) -> ClientConnection:
        endpoint = _parse_url(self.url)
        logger.info("Connecting to %s", _redact_url(self.url))
        options = _loopback_options() if _is_loopback(endpoint.host) else {}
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
            # Parsing a redirect can raise InvalidURI or a plain ValueError
            # quoting a secret from the target's malformed host or port.
            if isinstance(error, (InvalidURI, SecurityError)) or isinstance(
                error.__context__, InvalidStatus
            ):
                raise CDPConnectionError(
                    "Connection failed: cannot follow the server's redirect"
                ) from None
            raise CDPConnectionError(f"Connection failed: {error}") from error

    async def _send_and_receive(
        self,
        message_id: int,
        method: str,
        message: dict[str, Any],
        future: asyncio.Future[dict[str, Any]],
    ) -> dict[str, Any]:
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
                    # Drop failures from parsing or handling a single message.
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
            # Receive failures end the stream and enter the common cleanup path.
            logger.exception("Message loop error")
        finally:
            if not self._is_shutting_down:
                # This receive loop is already ending: cleanup must not cancel
                # or wait for it while it waits for cleanup in turn.
                await asyncio.shield(
                    self._start_shutdown(stop_message_loop=False, closed=closed)
                )

    async def _process_message(self, raw: str | bytes) -> None:
        if orjson is None:
            message = json.loads(raw)
        else:
            try:
                message = orjson.loads(raw)
            except orjson.JSONDecodeError:
                # Chrome can send escaped lone UTF-16 surrogates from JS strings.
                message = json.loads(raw)

        if "id" in message:
            self._handle_response(message)
        elif "method" in message:
            await self._handle_event(message)
        else:
            logger.warning("Unknown CDP message format: %s", message)

    def _handle_response(self, message: dict[str, Any]) -> None:
        message_id = message["id"]
        future = self._pending_requests.get(message_id)
        if not future or future.done():
            return

        future.set_result(message)

    async def _handle_event(self, message: dict[str, Any]) -> None:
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
            # Wake pending commands with the close reason first. End their
            # sessions before any of those callers can reconnect while the
            # socket is still being drained. connect() waits for this task.
            self._fail_pending_requests(closed)
            await self._finish_event_stream()
        finally:
            await self._close_websocket()

        logger.info("Disconnected")

    async def _stop_message_loop(self) -> None:
        task = self._message_loop_task
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._message_loop_task = None

    def _fail_pending_requests(
        self, closed: websockets.exceptions.ConnectionClosed | None
    ) -> None:
        for future in self._pending_requests.values():
            if not future.done():
                # Every waiting task raises its own error with its own traceback.
                future.set_exception(_connection_lost_error(closed))
        self._pending_requests.clear()

    async def _close_websocket(self) -> None:
        connection = self._ws
        if connection is None:
            return
        # Unread events fill the receive buffer and would hold back the peer's
        # Close frame until the close timeout expires.
        reader = asyncio.create_task(_discard_incoming(connection))
        try:
            await connection.close()
        except Exception as error:
            # A failing socket close must still release local resources.
            logger.debug("Websocket close error: %s", error)
        finally:
            self._ws = None
            reader.cancel()
            await asyncio.wait([reader])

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
        message: dict[str, Any],
    ) -> None:
        connection = self._ws
        if connection is None:
            raise CDPConnectionError("Not connected")
        logger.debug("-> #%s: %s", message_id, method)
        payload = _encode_message(message)
        try:
            await connection.send(payload, text=True)
        except websockets.exceptions.ConnectionClosed as error:
            raise CDPConnectionError("Connection closed while sending") from error

    async def _await_response(
        self,
        message_id: int,
        method: str,
        future: asyncio.Future[dict[str, Any]],
    ) -> dict[str, Any]:
        response = await future

        if "error" in response:
            logger.debug("<- #%s: error", message_id)
            raise CDPCommandError.from_response(method, response["error"])
        logger.debug("<- #%s: OK", message_id)
        return response.get("result", {})


async def _read_events(
    queue: EventQueue[TransportEvent],
) -> AsyncIterator[TransportEvent]:
    while (event := await queue.get()) is not None:
        yield event


def _parse_url(url: str) -> WebSocketURI:
    """Reject invalid URLs early, because websockets repeats them in its errors."""
    try:
        return parse_uri(url)
    except InvalidURI as error:
        problem = error.msg
    except ValueError:
        # The message from urllib can quote the part it could not parse.
        problem = "malformed host or port"
    raise CDPConnectionError(
        f"Expected a ws:// or wss:// URL, got {_redact_url(url)} ({problem})"
    )


def _redact_url(url: str) -> str:
    """Keep the scheme, host and port. Any other part can contain an API key."""
    try:
        parts = urlsplit(url)
        port = "" if parts.port is None else f":{parts.port}"
    except ValueError:
        return "<invalid URL>"
    host = parts.hostname
    if host is None:
        return "<invalid URL>"
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme}://{host}{port}"


def _is_loopback(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _loopback_options() -> dict[str, Any]:
    # By default, websockets applies the proxy settings of the environment
    # or system to every host, including a browser on this machine.
    options: dict[str, Any] = {"proxy": None}
    # Chrome listens on 127.0.0.1 only, but localhost can resolve to ::1 first.
    # Windows takes two seconds to refuse that, so try the next address earlier.
    # Other event loops, such as uvloop, do not accept this option.
    if isinstance(asyncio.get_running_loop(), asyncio.BaseEventLoop):
        options["happy_eyeballs_delay"] = _NEXT_ADDRESS_DELAY_SECONDS
    return options


def _build_message(
    message_id: int,
    method: str,
    params: dict[str, Any] | None,
    session_id: str | None,
) -> dict[str, Any]:
    message = {
        "id": message_id,
        "method": method,
        "params": params or {},
    }
    if session_id:
        message["sessionId"] = session_id
    return message


def _connection_lost_error(
    closed: websockets.exceptions.ConnectionClosed | None,
) -> CDPConnectionError:
    """Pass on why the socket closed, unless our own disconnect() closed it."""
    if closed is None:
        return CDPConnectionError("Disconnected")
    error = CDPConnectionError(f"Connection closed: {closed}")
    error.__cause__ = closed
    return error


async def _discard_incoming(connection: ClientConnection) -> None:
    try:
        while True:
            await connection.recv(decode=False)
    except Exception as error:
        # Usually ConnectionClosed. Reading only speeds up the closing handshake,
        # so no failure here may interrupt it.
        logger.debug("Stopped discarding messages: %s", error)


def _create_pending_request(
    pending_requests: dict[int, asyncio.Future[dict[str, Any]]],
    message_id: int,
) -> asyncio.Future[dict[str, Any]]:
    future = asyncio.get_running_loop().create_future()
    pending_requests[message_id] = future
    return future


def _encode_message(message: dict[str, Any]) -> str | bytes:
    """Encode with the same result or error whether or not orjson is installed.

    The standard library decides wherever orjson would behave differently:
    it accepts lone UTF-16 surrogates, rejects dataclasses, NaN and infinity,
    and keeps the seconds of a UTC offset, which orjson rounds to minutes.
    """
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
            # orjson writes NaN and infinity as null. Finding the text is far
            # cheaper than checking every parameter of every command.
            if b"null" not in payload:
                return payload
    return json.dumps(message, allow_nan=False, default=_encode_orjson_type)


def _encode_orjson_type(value: object) -> object:
    """Convert the types that orjson supports and the standard library does not."""
    if value is UNSET:
        raise TypeError("UNSET is only valid for omitted fields")
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (date, time)):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")
