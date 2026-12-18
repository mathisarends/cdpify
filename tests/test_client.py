import asyncio
import gc
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, ClassVar

import pytest

from cdpify.client import CdpConnection
from cdpify.error import CDPConnectionError
from cdpify.transport import EventHandler, TransportEvent


class _FakeTransport:
    def __init__(self) -> None:
        self.is_connected = False
        self.executions: list[dict[str, Any]] = []
        self.result: dict[str, Any] = {}
        self._events: asyncio.Queue[TransportEvent | None] = asyncio.Queue()

    async def connect(self) -> None:
        self.is_connected = True

    async def disconnect(self) -> None:
        self.is_connected = False
        self._events.put_nowait(None)

    async def execute(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        self.executions.append(
            {
                "method": method,
                "params": params,
                "session_id": session_id,
                "timeout_seconds": timeout_seconds,
            }
        )
        return self.result

    async def events(self) -> AsyncIterator[TransportEvent]:
        while True:
            event = await self._events.get()
            if event is None:
                return
            yield event

    def emit(self, event: TransportEvent) -> None:
        self._events.put_nowait(event)


@dataclass
class _EventModel:
    __cdp_event__: ClassVar[str] = "Test.event"

    value: int = field(metadata={"cdp_name": "value"})


def test_requires_url_or_transport() -> None:
    with pytest.raises(TypeError, match="requires either url or transport"):
        CdpConnection()


def test_rejects_url_and_transport_together() -> None:
    with pytest.raises(TypeError, match="either url or transport"):
        CdpConnection("ws://example", transport=_FakeTransport())


def test_domain_clients_are_cached() -> None:
    client = CdpConnection(transport=_FakeTransport())
    properties = [
        "accessibility",
        "animation",
        "audits",
        "browser",
        "cache_storage",
        "cast",
        "console",
        "css",
        "debugger",
        "device_orientation",
        "dom",
        "dom_debugger",
        "dom_snapshot",
        "dom_storage",
        "emulation",
        "event_breakpoints",
        "fetch",
        "heap_profiler",
        "indexed_db",
        "input",
        "io",
        "layer_tree",
        "log",
        "media",
        "memory",
        "network",
        "overlay",
        "page",
        "performance",
        "profiler",
        "runtime",
        "schema",
        "security",
        "service_worker",
        "storage",
        "system_info",
        "target",
        "tethering",
        "tracing",
        "web_audio",
        "web_authn",
    ]

    for name in properties:
        first = getattr(client, name)
        second = getattr(client, name)
        assert first is second


@pytest.mark.asyncio
async def test_execute_delegates_to_transport() -> None:
    transport = _FakeTransport()
    transport.result = {"value": 42}
    client = CdpConnection(transport=transport)

    with pytest.raises(TypeError):
        await client.execute("Page.enable", {}, None)  # type: ignore[call-arg] -- Keyword-only timeout.
    assert transport.executions == []

    with pytest.raises(TypeError):
        await client.execute("Page.enable", session_id="S1")  # type: ignore[call-arg] -- Not a parameter.
    result = await client.for_session("S1").execute(
        "Runtime.evaluate",
        {"expression": "6 * 7"},
        timeout_seconds=2.0,
    )

    assert result == {"value": 42}
    assert transport.executions == [
        {
            "method": "Runtime.evaluate",
            "params": {"expression": "6 * 7"},
            "session_id": "S1",
            "timeout_seconds": None,
        }
    ]


@pytest.mark.asyncio
async def test_generated_domain_uses_transport_execute() -> None:
    transport = _FakeTransport()
    client = CdpConnection(transport=transport)

    await client.tracing.end()

    assert transport.executions == [
        {
            "method": "Tracing.end",
            "params": None,
            "session_id": None,
            "timeout_seconds": None,
        }
    ]


@pytest.mark.asyncio
async def test_connect_and_disconnect_manage_transport() -> None:
    transport = _FakeTransport()
    client = CdpConnection(transport=transport)

    await client.connect()
    assert client.is_connected is True

    await client.disconnect()
    assert client.is_connected is False


class _FailingTransport(_FakeTransport):
    def __init__(self, *, stays_open: bool) -> None:
        super().__init__()
        self.stays_open = stays_open
        self.disconnects = 0
        self.closing = asyncio.Event()
        self.finish_close = asyncio.Event()

    async def disconnect(self) -> None:
        self.disconnects += 1
        self.closing.set()
        await self.finish_close.wait()
        if self.disconnects == 1:
            self.is_connected = self.stays_open
            raise OSError("close failed")
        await super().disconnect()


class _FailingCallbackTransport(_FailingTransport):
    def set_event_handler(self, handler: EventHandler | None) -> None:
        if self.is_connected:
            raise CDPConnectionError("Set the event handler before connecting")
        self.handler = handler


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "transport_type", [_FailingTransport, _FailingCallbackTransport]
)
async def test_connection_is_reusable_after_transport_fails_to_disconnect(
    transport_type: type[_FailingTransport],
) -> None:
    transport = transport_type(stays_open=False)
    transport.finish_close.set()
    connection = CdpConnection(transport=transport)
    async with asyncio.timeout(5):
        await connection.connect()

        with pytest.raises(OSError, match="close failed"):
            await connection.disconnect()
        assert not connection.is_connected

        await connection.connect()
        assert connection.is_connected
        await connection.disconnect()

    assert transport.disconnects == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "transport_type", [_FailingTransport, _FailingCallbackTransport]
)
async def test_disconnect_retries_a_transport_that_stayed_open_after_failing(
    transport_type: type[_FailingTransport],
) -> None:
    transport = transport_type(stays_open=True)
    transport.finish_close.set()
    connection = CdpConnection(transport=transport)
    async with asyncio.timeout(5):
        await connection.connect()

        with pytest.raises(OSError, match="close failed"):
            await connection.disconnect()
        with pytest.raises(CDPConnectionError, match="Already connected"):
            await connection.connect()
        await connection.disconnect()
        assert not connection.is_connected

        await connection.connect()
        assert connection.is_connected
        await connection.disconnect()

    assert transport.disconnects == 3


@pytest.mark.asyncio
async def test_concurrent_disconnects_share_one_failing_cleanup() -> None:
    transport = _FailingTransport(stays_open=False)
    connection = CdpConnection(transport=transport)
    async with asyncio.timeout(5):
        await connection.connect()
        cancelled, first, second = (
            asyncio.create_task(connection.disconnect()) for _ in range(3)
        )
        await transport.closing.wait()
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        assert not first.done()
        transport.finish_close.set()

        for waiter in (first, second):
            with pytest.raises(OSError, match="close failed"):
                await waiter

    assert transport.disconnects == 1


@pytest.mark.asyncio
async def test_failed_cleanup_after_sole_waiter_cancels() -> None:
    transport = _FailingTransport(stays_open=False)
    connection = CdpConnection(transport=transport)
    loop = asyncio.get_running_loop()
    previous = loop.get_exception_handler()
    errors = []
    loop.set_exception_handler(lambda loop, context: errors.append(context))
    try:
        async with asyncio.timeout(5):
            await connection.connect()
            waiter = asyncio.create_task(connection.disconnect())
            await transport.closing.wait()
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            transport.finish_close.set()
            await asyncio.sleep(0)
            await connection.connect()
            await connection.disconnect()
        del waiter
        await asyncio.sleep(0)
        gc.collect()
        assert transport.disconnects == 2
        assert errors == []
    finally:
        loop.set_exception_handler(previous)


@pytest.mark.asyncio
async def test_listen_yields_only_typed_root_events() -> None:
    transport = _FakeTransport()
    client = CdpConnection(transport=transport)
    await client.connect()
    stream = client.listen(_EventModel, timeout_seconds=1.0)

    next_event_task = asyncio.create_task(anext(stream))
    await asyncio.sleep(0)
    transport.emit(
        TransportEvent(
            method="Test.event",
            params={"value": 8},
            session_id="S1",
        )
    )
    transport.emit(TransportEvent(method="Test.event", params={"value": 7}))
    event = await asyncio.wait_for(next_event_task, timeout=1.0)

    assert event.value == 7

    await stream.aclose()
    await client.disconnect()


@pytest.mark.asyncio
async def test_listen_all_preserves_session_metadata_in_envelope() -> None:
    transport = _FakeTransport()
    client = CdpConnection(transport=transport)
    await client.connect()
    stream = client.listen_all(_EventModel, timeout_seconds=1.0)

    next_event_task = asyncio.create_task(anext(stream))
    await asyncio.sleep(0)
    transport.emit(
        TransportEvent(
            method="Test.event",
            params={"value": 7},
            session_id="S1",
        )
    )
    received = await asyncio.wait_for(next_event_task, timeout=1.0)

    assert received.value == _EventModel(value=7)
    assert received.session_id == "S1"

    await stream.aclose()
    await client.disconnect()


@pytest.mark.asyncio
async def test_listen_ends_when_transport_stream_ends() -> None:
    transport = _FakeTransport()
    client = CdpConnection(transport=transport)
    await client.connect()
    stream = client.listen(_EventModel)
    next_event_task = asyncio.create_task(anext(stream, None))
    await asyncio.sleep(0)

    transport.emit(TransportEvent(method="Test.event", params={"value": 1}))
    first = await asyncio.wait_for(next_event_task, timeout=1.0)
    await transport.disconnect()
    remaining = [event async for event in stream]

    assert first == _EventModel(value=1)
    assert remaining == []
    await client.disconnect()


@pytest.mark.asyncio
async def test_listen_ends_on_client_disconnect() -> None:
    transport = _FakeTransport()
    client = CdpConnection(transport=transport)
    await client.connect()
    events = client.listen_raw()

    async def consume() -> list[_EventModel]:
        return [event async for event in client.listen(_EventModel)]

    consumer = asyncio.create_task(consume())
    await asyncio.sleep(0)
    await client.disconnect()

    assert events.closed
    assert await asyncio.wait_for(consumer, timeout=1.0) == []


@pytest.mark.asyncio
async def test_listen_after_disconnect_ends_immediately() -> None:
    transport = _FakeTransport()
    client = CdpConnection(transport=transport)
    await client.connect()
    await client.disconnect()

    events = [event async for event in client.listen(_EventModel)]

    assert events == []


@pytest.mark.asyncio
async def test_listen_receives_events_emitted_before_first_read() -> None:
    transport = _FakeTransport()
    client = CdpConnection(transport=transport)
    await client.connect()

    async with (
        client.listen(_EventModel) as events,
        client.listen_raw() as dispatched,
    ):
        transport.emit(TransportEvent(method="Test.event", params={"value": 3}))
        await dispatched.next(timeout_seconds=1.0)

        assert await events.next(timeout_seconds=1.0) == _EventModel(value=3)

    await client.disconnect()


@pytest.mark.asyncio
async def test_raw_listeners_preserve_scope_method_and_wire_names() -> None:
    transport = _FakeTransport()
    async with CdpConnection(transport=transport) as client:
        root = client.listen_raw("Future.event")
        tab = client.for_session("S1").listen_raw()
        all_events = client.listen_all_raw()
        messages = [
            TransportEvent("Future.event", {"wireName": 1}),
            TransportEvent("Another.event", {"wireName": 2}, "S1"),
            TransportEvent("Future.event", {"wireName": 3}, "S2"),
        ]
        for event in messages:
            transport.emit(event)
        await transport.disconnect()

        async with asyncio.timeout(2):
            assert [e async for e in root] == messages[:1]
            assert [e async for e in tab] == messages[1:2]
            assert [e async for e in all_events] == messages
