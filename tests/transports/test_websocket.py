import asyncio
import gc
import json
import socket as socket_module
import traceback
from datetime import date, datetime, time, timedelta, timezone
from enum import Enum
from http import HTTPStatus
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, sentinel
from uuid import UUID

import pytest
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosedOK
from websockets.http11 import Request, Response

from cdpify import (
    UNSET,
    CdpCommandError,
    CdpConnection,
    CdpConnectionError,
    CdpTimeoutError,
    TransportEvent,
)
from cdpify.domains.input import TouchPoint
from cdpify.transports import websocket as websocket_module
from cdpify.transports.websocket import WebSocketTransport


class _Color(Enum):
    RED = "red"
    DAY = date(2026, 1, 2)


class _FakeWebSocket:
    def __init__(self) -> None:
        self.sent: asyncio.Queue[tuple[str | bytes, bool | None]] = asyncio.Queue()
        self.incoming: asyncio.Queue[bytes] = asyncio.Queue()
        self.closed = False

    async def send(self, payload: str | bytes, *, text: bool | None = None) -> None:
        self.sent.put_nowait((payload, text))

    async def recv(self, decode=None) -> bytes:
        assert decode is False
        return await self.incoming.get()

    async def close(self) -> None:
        self.closed = True

    def receive(self, message: dict) -> None:
        self.incoming.put_nowait(json.dumps(message).encode())


class _ScriptedWebSocket(_FakeWebSocket):
    def __init__(self, messages: list[str]) -> None:
        super().__init__()
        self._messages = iter(messages)
        self.exhausted = asyncio.Event()

    async def recv(self, decode=None) -> bytes:
        assert decode is False
        message = next(self._messages, None)
        if message is None:
            self.exhausted.set()
            raise ConnectionClosedOK(None, None)
        return message.encode()


@pytest.fixture
def socket(monkeypatch: pytest.MonkeyPatch) -> _FakeWebSocket:
    connection = _FakeWebSocket()
    monkeypatch.setattr(websocket_module, "connect", AsyncMock(return_value=connection))
    return connection


@pytest.mark.asyncio
async def test_execute_timeout_includes_sending_and_can_recover(
    socket: _FakeWebSocket,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_send = socket.send
    cancelled = asyncio.Event()

    async def blocked_send(payload, *, text=None) -> None:
        await original_send(payload, text=text)
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    async with WebSocketTransport("ws://example") as transport:
        with monkeypatch.context() as patch:
            patch.setattr(socket, "send", blocked_send)
            with pytest.raises(CdpTimeoutError):
                await transport.execute("Runtime.enable", timeout_seconds=0.02)
        assert cancelled.is_set()

        expired_payload, _ = socket.sent.get_nowait()
        expired_id = json.loads(expired_payload)["id"]
        command = asyncio.create_task(transport.execute("Page.enable"))
        payload, _ = await asyncio.wait_for(socket.sent.get(), timeout=1.0)
        active_id = json.loads(payload)["id"]

        socket.receive({"id": expired_id, "result": {"expired": True}})
        socket.receive({"id": active_id, "result": {"ok": True}})
        assert await asyncio.wait_for(command, timeout=1.0) == {"ok": True}


@pytest.mark.asyncio
async def test_execute_requires_connection() -> None:
    transport = WebSocketTransport("ws://example")

    with pytest.raises(CdpConnectionError):
        await transport.execute("Runtime.enable")


@pytest.mark.asyncio
async def test_execute_raises_command_error_and_connection_stays_usable(
    socket: _FakeWebSocket,
) -> None:
    async with WebSocketTransport("ws://example") as transport:
        command = asyncio.create_task(transport.execute("Page.enable"))
        payload, _ = await asyncio.wait_for(socket.sent.get(), timeout=1.0)
        request = json.loads(payload)
        assert request["params"] == {}
        socket.receive(
            {
                "id": request["id"],
                "error": {"code": 9, "message": "failed"},
            }
        )

        with pytest.raises(CdpCommandError) as error:
            await asyncio.wait_for(command, timeout=1.0)
        assert error.value.method == "Page.enable"
        assert error.value.code == 9
        assert str(error.value) == "Page.enable failed with CDP error 9: failed"

        following = asyncio.create_task(transport.execute("Page.enable"))
        payload, _ = await asyncio.wait_for(socket.sent.get(), timeout=1.0)
        socket.receive({"id": json.loads(payload)["id"], "result": {"ok": True}})
        assert await asyncio.wait_for(following, timeout=1.0) == {"ok": True}


@pytest.mark.asyncio
async def test_disconnect_fails_waiting_commands_and_closes_socket(
    socket: _FakeWebSocket,
) -> None:
    async with WebSocketTransport("ws://example") as transport:
        command = asyncio.create_task(transport.execute("Page.enable"))
        await asyncio.wait_for(socket.sent.get(), timeout=1.0)

        await transport.disconnect()

        assert socket.closed
        assert not transport.is_connected
        with pytest.raises(CdpConnectionError, match="Disconnected"):
            await asyncio.wait_for(command, timeout=1.0)


@pytest.mark.asyncio
async def test_client_forwards_explicit_connection_options(monkeypatch) -> None:
    dial = AsyncMock(return_value=_ScriptedWebSocket([]))
    monkeypatch.setattr(websocket_module, "connect", dial)
    client = CdpConnection(
        "ws://example",
        compression="deflate",
        open_timeout_seconds=4,
        close_timeout_seconds=3,
    )
    await client.connect()
    dial.assert_awaited_once_with(
        "ws://example",
        max_size=100 * 1024 * 1024,
        additional_headers=None,
        compression="deflate",
        open_timeout=4,
        close_timeout=3,
    )
    await client.disconnect()


def _set_environment_proxy(monkeypatch: pytest.MonkeyPatch, port: int) -> None:
    variables_websockets_prefers_to_http_proxy = (
        "no_proxy",
        "ws_proxy",
        "socks_proxy",
        "https_proxy",
    )
    for name in variables_websockets_prefers_to_http_proxy:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    for name in ("http_proxy", "HTTP_PROXY"):
        monkeypatch.setenv(name, f"http://127.0.0.1:{port}")


@pytest.mark.asyncio
async def test_proxy_from_environment_is_used_for_remote_hosts_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proxy_requests = []

    async def reject(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        proxy_requests.append(await reader.readline())
        writer.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
        writer.close()

    async with (
        await asyncio.start_server(reject, "127.0.0.1", 0) as proxy,
        serve(ServerConnection.wait_closed, "127.0.0.1", 0) as browser,
    ):
        _set_environment_proxy(monkeypatch, proxy.sockets[0].getsockname()[1])
        port = browser.sockets[0].getsockname()[1]
        async with WebSocketTransport(f"ws://127.0.0.1:{port}") as transport:
            assert transport.is_connected
        with pytest.raises(CdpConnectionError, match="502"):
            await WebSocketTransport("ws://browser.example").connect()

    assert proxy_requests == [b"CONNECT browser.example:80 HTTP/1.1\r\n"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("host", "expected_proxy"),
    [
        ("localhost", None),
        ("LOCALHOST", None),
        ("browser.localhost", None),
        ("127.0.0.1", None),
        ("127.1.2.3", None),
        ("[::1]", None),
        ("localhost.example", sentinel.proxy_omitted),
        ("192.168.0.2", sentinel.proxy_omitted),
        ("[2001:db8::1]", sentinel.proxy_omitted),
    ],
)
async def test_only_loopback_hosts_override_the_proxy_default(
    monkeypatch: pytest.MonkeyPatch, host: str, expected_proxy: object
) -> None:
    _set_environment_proxy(monkeypatch, 9)
    dial = AsyncMock(return_value=_ScriptedWebSocket([]))
    monkeypatch.setattr(websocket_module, "connect", dial)

    async with WebSocketTransport(f"ws://{host}:9222/devtools/browser/id"):
        dial.assert_awaited_once()

    assert dial.await_args.kwargs.get("proxy", sentinel.proxy_omitted) is expected_proxy


@pytest.mark.asyncio
async def test_localhost_does_not_wait_for_an_address_that_never_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop = asyncio.get_running_loop()
    connect_socket = loop.sock_connect

    async def resolve(host: str, port: int, **_: object) -> list[tuple[object, ...]]:
        assert host == "localhost"
        return [
            (socket_module.AF_INET, socket_module.SOCK_STREAM, 0, "", (address, port))
            for address in ("127.0.0.2", "127.0.0.1")
        ]

    async def ignore_first_address(
        sock: socket_module.socket, address: tuple[str, int]
    ) -> None:
        if address[0] == "127.0.0.2":
            await asyncio.Event().wait()
        await connect_socket(sock, address)

    async with serve(ServerConnection.wait_closed, "127.0.0.1", 0) as browser:
        port = browser.sockets[0].getsockname()[1]
        monkeypatch.setattr(loop, "getaddrinfo", resolve)
        monkeypatch.setattr(loop, "sock_connect", ignore_first_address)
        async with WebSocketTransport(
            f"ws://localhost:{port}", open_timeout_seconds=5
        ) as transport:
            assert transport.is_connected


@pytest.mark.asyncio
@pytest.mark.parametrize("is_uvloop", [False, True])
async def test_only_asyncio_loops_receive_the_address_delay(
    monkeypatch: pytest.MonkeyPatch, is_uvloop: bool
) -> None:
    dial = AsyncMock(return_value=_ScriptedWebSocket([]))
    monkeypatch.setattr(websocket_module, "connect", dial)
    if is_uvloop:
        uvloop_asyncio = SimpleNamespace(
            **vars(asyncio) | {"get_running_loop": asyncio.AbstractEventLoop}
        )
        monkeypatch.setattr(websocket_module, "asyncio", uvloop_asyncio)

    async with WebSocketTransport("ws://localhost:9222/devtools/browser/id"):
        dial.assert_awaited_once()

    assert ("happy_eyeballs_delay" in dial.await_args.kwargs) is not is_uvloop


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "endpoint"),
    [
        ("wss://host.example/?apiKey=s3cret", "wss://host.example"),
        ("wss://host.example:8443/s3cret/cdp", "wss://host.example:8443"),
        ("wss://user:s3cret@host.example/", "wss://host.example"),
        ("ws://[::1]:9222/s3cret", "ws://[::1]:9222"),
    ],
)
async def test_connection_log_names_only_the_endpoint(
    socket: _FakeWebSocket, caplog: pytest.LogCaptureFixture, url: str, endpoint: str
) -> None:
    with caplog.at_level("DEBUG", logger="cdpify"):
        async with WebSocketTransport(url) as transport:
            assert transport.url == url

    assert f"Connecting to {endpoint}" in caplog.messages
    assert "s3cret" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "detail"),
    [
        ("http://host.example:9222/?apiKey=s3cret", "http://host.example:9222 ("),
        ("https://user:s3cret@host.example/s3cret", "https://host.example ("),
        ("wss://s3cret@host.example", "username provided without password"),
        ("wss://host.example/#s3cret", "fragment identifier"),
        ("wss:///s3cret", "hostname isn't provided"),
        ("user:s3cret@host.example", "<invalid URL>"),
        ("wss://user:s3cret/", "malformed host or port"),
        ("wss://[s3cret/", "malformed host or port"),
    ],
)
async def test_invalid_url_is_rejected_without_exposing_it(
    caplog: pytest.LogCaptureFixture, url: str, detail: str
) -> None:
    with (
        caplog.at_level("DEBUG", logger="cdpify"),
        pytest.raises(CdpConnectionError, match="ws:// or wss:// URL") as error,
    ):
        await WebSocketTransport(url).connect()

    assert detail in str(error.value)
    assert error.value.__context__ is None
    assert "s3cret" not in "".join(traceback.format_exception(error.value))
    assert "s3cret" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "target", ["https://host.example", "ws://host.example:s3cret", "ws://[s3cret]"]
)
async def test_rejected_redirect_does_not_expose_its_target(target: str) -> None:
    async def redirect(connection: ServerConnection, request: Request) -> Response:
        response = connection.respond(HTTPStatus.FOUND, "")
        response.headers["Location"] = f"{target}{request.path}"
        return response

    async with serve(
        ServerConnection.wait_closed, "127.0.0.1", 0, process_request=redirect
    ) as server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/?apiKey=s3cret"
        with pytest.raises(CdpConnectionError, match="redirect") as error:
            await WebSocketTransport(url).connect()

    assert "s3cret" not in "".join(traceback.format_exception(error.value))


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["json", "orjson"])
async def test_message_loop_skips_malformed_messages(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    backend: str,
) -> None:
    monkeypatch.setattr(
        websocket_module,
        "orjson",
        None if backend == "json" else pytest.importorskip("orjson"),
    )
    socket = _ScriptedWebSocket(
        [
            "not json",
            "null",
            '{"foo": "bar"}',
            '{"method": "Page.loadEventFired", "params": {}}',
        ]
    )
    monkeypatch.setattr(websocket_module, "connect", AsyncMock(return_value=socket))

    with caplog.at_level("WARNING"):
        async with WebSocketTransport("ws://example") as transport:
            async with asyncio.timeout(2):
                events = [event async for event in transport.events()]

    assert [event.method for event in events] == ["Page.loadEventFired"]
    assert "Dropping malformed CDP message" in caplog.text
    assert "Unknown CDP message format" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["json", "orjson"])
async def test_websocket_round_trip_preserves_lone_surrogates(
    monkeypatch: pytest.MonkeyPatch, backend: str
) -> None:
    monkeypatch.setattr(
        websocket_module,
        "orjson",
        None if backend == "json" else pytest.importorskip("orjson"),
    )
    params = {"value": chr(0xD800)}

    async def echo(socket: ServerConnection) -> None:
        command = json.loads(await socket.recv())
        await socket.send(
            json.dumps({"id": command["id"], "result": command["params"]})
        )
        await socket.wait_closed()

    async with serve(echo, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with WebSocketTransport(f"ws://127.0.0.1:{port}") as transport:
            result = await transport.execute(
                "Runtime.callFunctionOn", params, timeout_seconds=2.0
            )
            assert result == params


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["json", "orjson"])
@pytest.mark.parametrize(
    ("value", "error_type", "message"),
    [
        (float("nan"), ValueError, "not JSON compliant"),
        (float("inf"), ValueError, "not JSON compliant"),
        ([{"nested": float("-inf")}], ValueError, "not JSON compliant"),
        (UNSET, TypeError, "UNSET"),
        ([{"nested": UNSET}], TypeError, "UNSET"),
        ([None, UNSET], TypeError, "UNSET"),
        (TouchPoint(x=1, y=2, radius_x=3), TypeError, "TouchPoint"),
    ],
)
async def test_unsupported_parameter_is_rejected_before_sending(
    monkeypatch: pytest.MonkeyPatch,
    socket: _FakeWebSocket,
    backend: str,
    value: object,
    error_type: type[Exception],
    message: str,
) -> None:
    monkeypatch.setattr(
        websocket_module,
        "orjson",
        None if backend == "json" else pytest.importorskip("orjson"),
    )
    async with WebSocketTransport("ws://example") as transport:
        with pytest.raises(error_type, match=message):
            await transport.execute(
                "Test.command", {"value": value}, timeout_seconds=1.0
            )
        assert socket.sent.empty()

        params = {"value": None, "text": "null", "number": 1.5}
        command = asyncio.create_task(transport.execute("Test.command", params))
        payload, _ = await asyncio.wait_for(socket.sent.get(), timeout=1.0)
        request = json.loads(payload)
        assert request["params"] == params
        socket.receive({"id": request["id"], "result": {"ok": True}})
        assert await asyncio.wait_for(command, timeout=1.0) == {"ok": True}


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["json", "orjson"])
@pytest.mark.parametrize(
    "neighbor",
    ["plain", None, chr(0xD800)],
    ids=["plain", "null", "lone-surrogate"],
)
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (_Color.RED, "red"),
        (_Color.DAY, "2026-01-02"),
        (UUID(int=1), "00000000-0000-0000-0000-000000000001"),
        (date(2026, 1, 2), "2026-01-02"),
        (time(3, 4, 5), "03:04:05"),
        (
            datetime(2026, 1, 2, 3, 4, 5, 6),  # noqa: DTZ001 -- A naive value is the case.
            "2026-01-02T03:04:05.000006",
        ),
        (
            datetime(2026, 1, 2, tzinfo=timezone(timedelta(minutes=19, seconds=32))),
            "2026-01-02T00:00:00+00:19:32",
        ),
    ],
)
async def test_json_backends_encode_the_same_python_types(
    monkeypatch: pytest.MonkeyPatch,
    socket: _FakeWebSocket,
    backend: str,
    neighbor: str | None,
    value: object,
    expected: str,
) -> None:
    monkeypatch.setattr(
        websocket_module,
        "orjson",
        None if backend == "json" else pytest.importorskip("orjson"),
    )
    async with WebSocketTransport("ws://example") as transport:
        command = asyncio.create_task(
            transport.execute("Test.command", {"value": [value], "next": neighbor})
        )
        payload, _ = await asyncio.wait_for(socket.sent.get(), timeout=1.0)
        request = json.loads(payload)
        assert request["params"] == {"value": [expected], "next": neighbor}
        socket.receive({"id": request["id"], "result": {}})
        await asyncio.wait_for(command, timeout=1.0)


@pytest.mark.asyncio
async def test_event_without_params_has_empty_params(monkeypatch) -> None:
    socket = _ScriptedWebSocket(
        [
            '{"method": "Page.loadEventFired", "params": null}',
            '{"method": "Page.domContentEventFired"}',
        ]
    )
    monkeypatch.setattr(websocket_module, "connect", AsyncMock(return_value=socket))
    async with WebSocketTransport("ws://example") as transport:
        async with asyncio.timeout(2):
            events = [event async for event in transport.events()]

    assert [event.params for event in events] == [{}, {}]


@pytest.mark.asyncio
async def test_bounded_transport_drains_latest_events_on_disconnect(
    monkeypatch,
) -> None:
    socket = _ScriptedWebSocket(
        [
            json.dumps({"method": "Test.event", "params": {"value": value}})
            for value in range(5)
        ]
    )
    monkeypatch.setattr(websocket_module, "connect", AsyncMock(return_value=socket))
    async with WebSocketTransport(
        "ws://example", max_queue_size=2, overflow="drop_oldest"
    ) as transport:
        await asyncio.wait_for(socket.exhausted.wait(), timeout=1.0)
        await transport.disconnect()
        await transport.disconnect()

        async with asyncio.timeout(2):
            assert [event.params["value"] async for event in transport.events()] == [
                3,
                4,
            ]
        assert transport.dropped_events == 3


@pytest.mark.asyncio
async def test_reader_started_before_connect_receives_first_stream(
    socket: _FakeWebSocket,
) -> None:
    transport = WebSocketTransport("ws://example")
    stream = transport.events()
    reader = asyncio.create_task(anext(stream))
    await asyncio.sleep(0)
    async with transport:
        socket.receive({"method": "Test.first"})
        first = await asyncio.wait_for(reader, timeout=1)
        assert first.method == "Test.first"
    assert await asyncio.wait_for(anext(stream, None), timeout=1) is None


@pytest.mark.asyncio
async def test_failed_connect_releases_early_reader_and_retry_uses_fresh_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    socket = _FakeWebSocket()
    connect = AsyncMock(side_effect=[OSError("connection refused"), socket])
    monkeypatch.setattr(websocket_module, "connect", connect)
    transport = WebSocketTransport("ws://example")
    reader = asyncio.create_task(anext(transport.events(), None))
    await asyncio.sleep(0)
    with pytest.raises(CdpConnectionError, match="connection refused"):
        await transport.connect()
    assert await asyncio.wait_for(reader, timeout=1) is None
    async with transport:
        socket.receive({"method": "Test.retry"})
        event = await asyncio.wait_for(anext(transport.events()), timeout=1)
        assert event.method == "Test.retry"


@pytest.mark.asyncio
async def test_failed_close_is_logged_and_allows_reconnecting(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class BrokenCloseSocket(_FakeWebSocket):
        async def close(self) -> None:
            raise RuntimeError("close failed")

    connect = AsyncMock(side_effect=[BrokenCloseSocket(), _FakeWebSocket()])
    monkeypatch.setattr(websocket_module, "connect", connect)
    transport = WebSocketTransport("ws://example")

    await transport.connect()
    await transport.disconnect()

    assert not transport.is_connected
    assert "RuntimeError: close failed" in caplog.text
    async with transport:
        assert transport.is_connected


@pytest.mark.asyncio
async def test_failed_drain_is_logged_and_allows_reconnecting(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class BrokenDrainSocket(_FakeWebSocket):
        async def recv(self, decode=None) -> bytes:
            if transport.is_connected:
                return await super().recv(decode)
            raise RuntimeError("drain failed")

        async def close(self) -> None:
            await asyncio.sleep(0)

    transport = WebSocketTransport("ws://example")
    connect = AsyncMock(side_effect=[BrokenDrainSocket(), _FakeWebSocket()])
    monkeypatch.setattr(websocket_module, "connect", connect)

    await transport.connect()
    await transport.disconnect()

    assert not transport.is_connected
    assert "RuntimeError: drain failed" in caplog.text
    async with transport:
        assert transport.is_connected


@pytest.mark.asyncio
async def test_cancelling_first_connect_ends_waiting_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = asyncio.Event()

    async def dial(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(websocket_module, "connect", dial)
    transport = WebSocketTransport("ws://example")
    async with asyncio.timeout(2):
        reader = asyncio.create_task(anext(transport.events(), None))
        opening = asyncio.create_task(transport.connect())
        await started.wait()
        opening.cancel()
        with pytest.raises(asyncio.CancelledError):
            await opening
        assert await reader is None


@pytest.mark.asyncio
async def test_selecting_callback_delivery_releases_waiting_reader() -> None:
    transport = WebSocketTransport("ws://example")
    reader = asyncio.create_task(anext(transport.events(), None))
    await asyncio.sleep(0)
    transport.set_event_handler(AsyncMock())
    assert await asyncio.wait_for(reader, timeout=1) is None


@pytest.mark.asyncio
async def test_unread_iterator_stays_bound_to_original_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = _ScriptedWebSocket(['{"method":"Test.first"}'])
    second = _ScriptedWebSocket(['{"method":"Test.second"}'])
    monkeypatch.setattr(
        websocket_module, "connect", AsyncMock(side_effect=[first, second])
    )
    transport = WebSocketTransport("ws://example")
    async with asyncio.timeout(2):
        async with transport:
            original = transport.events()
            await first.exhausted.wait()
        async with transport:
            await second.exhausted.wait()
            assert [e.method async for e in original] == ["Test.first"]
            assert [e.method async for e in transport.events()] == ["Test.second"]


@pytest.mark.asyncio
async def test_disconnect_wakes_transport_reader() -> None:
    transport = WebSocketTransport("ws://example", max_queue_size=1)
    reader = asyncio.create_task(anext(transport.events(), None))
    await asyncio.sleep(0)

    await transport.disconnect()

    assert await asyncio.wait_for(reader, timeout=1.0) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["json", "orjson"])
async def test_json_backends_send_text_and_decode_events_and_responses(
    monkeypatch: pytest.MonkeyPatch,
    backend: str,
    socket: _FakeWebSocket,
) -> None:
    monkeypatch.setattr(
        websocket_module,
        "orjson",
        None if backend == "json" else pytest.importorskip("orjson"),
    )
    value = "Grüße 🌍"
    async with WebSocketTransport("ws://example") as transport:
        task = asyncio.create_task(
            transport.execute("Test.command", {"text": value}, session_id="S1")
        )
        payload, text = await asyncio.wait_for(socket.sent.get(), timeout=1.0)
        assert isinstance(payload, bytes if backend == "orjson" else str)
        assert text is True
        request = json.loads(payload)
        assert isinstance(request["id"], int)
        assert request == {
            "id": request["id"],
            "method": "Test.command",
            "params": {"text": value},
            "sessionId": "S1",
        }
        socket.receive({"id": request["id"], "result": {"ok": True}})
        socket.receive(
            {
                "method": "Test.event",
                "sessionId": "S1",
                "params": {"text": value},
            }
        )

        assert await asyncio.wait_for(task, timeout=1.0) == {"ok": True}
        event = await asyncio.wait_for(anext(transport.events()), timeout=1.0)
        assert event == TransportEvent("Test.event", {"text": value}, "S1")


@pytest.mark.asyncio
async def test_callback_stream_closes_once_and_excludes_iterator(monkeypatch) -> None:
    socket = _ScriptedWebSocket(['{"method":"Test.event"}'])
    monkeypatch.setattr(websocket_module, "connect", AsyncMock(return_value=socket))
    transport = WebSocketTransport("ws://example")
    handler = AsyncMock()
    transport.set_event_handler(handler)

    async with transport:
        with pytest.raises(RuntimeError, match="event handler"):
            await anext(transport.events())

        await asyncio.wait_for(socket.exhausted.wait(), timeout=1.0)
        await transport.disconnect()

    assert [call.args[0] for call in handler.await_args_list] == [
        TransportEvent("Test.event", {}),
        None,
    ]


def test_websocket_transport_rejects_negative_queue_limit() -> None:
    with pytest.raises(ValueError, match="max_queue_size"):
        WebSocketTransport("ws://example", max_queue_size=-1)


@pytest.mark.asyncio
async def test_reconnect_resets_buffer_without_migrating_old_readers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def messages(values: list[int]) -> _ScriptedWebSocket:
        return _ScriptedWebSocket(
            [
                json.dumps({"method": "Test.event", "params": {"value": value}})
                for value in values
            ]
        )

    monkeypatch.setattr(
        websocket_module,
        "connect",
        AsyncMock(side_effect=[messages([1, 2, 3]), messages([4])]),
    )
    transport = WebSocketTransport(
        "ws://example", max_queue_size=2, overflow="drop_oldest"
    )
    await transport.connect()
    old_events = transport.events()
    assert (await anext(old_events)).params == {"value": 2}
    assert transport.dropped_events == 1

    await transport.disconnect()
    await transport.connect()

    assert transport.dropped_events == 0
    assert [event.params["value"] async for event in old_events] == [3]
    assert [event.params["value"] async for event in transport.events()] == [4]
    await transport.disconnect()


@pytest.mark.asyncio
async def test_disconnect_during_send_handles_error_without_future_leak(
    monkeypatch: pytest.MonkeyPatch, loop_errors: list[dict[str, Any]]
) -> None:
    class SendingSocket(_FakeWebSocket):
        def __init__(self) -> None:
            super().__init__()
            self.sending = asyncio.Event()
            self.finished = asyncio.Event()

        async def send(self, payload: str | bytes, *, text=None) -> None:
            self.sending.set()
            await self.finished.wait()
            raise ConnectionClosedOK(None, None)

        async def close(self) -> None:
            self.finished.set()

    transport = WebSocketTransport("ws://example")
    socket = SendingSocket()
    monkeypatch.setattr(websocket_module, "connect", AsyncMock(return_value=socket))
    await transport.connect()
    command = asyncio.create_task(transport.execute("Runtime.evaluate"))
    await asyncio.wait_for(socket.sending.wait(), timeout=1.0)
    await transport.disconnect()
    with pytest.raises(CdpConnectionError):
        await asyncio.wait_for(command, timeout=1.0)
    del command
    gc.collect()
    await asyncio.sleep(0)
    assert not transport.is_connected
    assert loop_errors == []
