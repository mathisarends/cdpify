import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import ClassVar
from unittest.mock import AsyncMock, call

import pytest

from cdpify import (
    CdpClient,
    CdpConnection,
    CDPSessionClosedError,
    CDPStreamClosedError,
)
from cdpify.transport import TransportEvent


@dataclass(kw_only=True, slots=True)
class _Event:
    __cdp_event__: ClassVar[str] = "Test.event"

    value: int = field(metadata={"cdp_name": "value"})


class _Transport:
    def __init__(self) -> None:
        self.is_connected = False
        self.execute = AsyncMock(return_value={})
        self._events: asyncio.Queue[TransportEvent | None] = asyncio.Queue()

    async def connect(self) -> None:
        self._events = asyncio.Queue()
        self.is_connected = True

    async def disconnect(self) -> None:
        self.is_connected = False
        self._events.put_nowait(None)

    async def events(self) -> AsyncIterator[TransportEvent]:
        while True:
            event = await self._events.get()
            if event is None:
                return
            yield event

    def emit(self, event: TransportEvent) -> None:
        self._events.put_nowait(event)


@pytest.mark.asyncio
async def test_attach_requests_flat_session_and_routes_commands() -> None:
    transport = _Transport()
    transport.execute.return_value = {"sessionId": "session-1"}
    connection = CdpConnection(transport=transport)

    client = await connection.attach("target-1")
    assert isinstance(client, CdpClient)
    assert client.session_id == "session-1"
    await client.page.enable()

    assert transport.execute.await_args_list == [
        call(
            method="Target.attachToTarget",
            params={"targetId": "target-1", "flatten": True},
            session_id=None,
            timeout_seconds=None,
        ),
        call(
            method="Page.enable",
            params={},
            session_id="session-1",
            timeout_seconds=None,
        ),
    ]


def test_connection_and_bound_client_have_distinct_lifetimes() -> None:
    transport = _Transport()
    connection = CdpConnection(transport=transport)

    client = connection.for_session("session-1")
    transport.execute.assert_not_called()

    assert not isinstance(connection, CdpClient)
    assert not hasattr(connection, "session_id")
    assert not hasattr(connection, "detach")
    assert type(client) is CdpClient
    assert client.session_id == "session-1"
    connection_only = {
        "connect",
        "disconnect",
        "transport",
        "is_connected",
        "attach",
        "for_session",
        "listen_all",
        "listen_all_raw",
    }
    assert connection_only <= set(dir(connection))
    assert connection_only.isdisjoint(dir(client))
    assert not hasattr(connection, "bind_session")
    with pytest.raises(AttributeError):
        client.session_id = "session-2"  # type: ignore[misc]


@pytest.mark.asyncio
async def test_domains_cannot_be_reassigned_to_a_different_route() -> None:
    transport = _Transport()
    connection = CdpConnection(transport=transport)
    first = connection.for_session("A")
    second = connection.for_session("B")
    assert first.page is first.page
    assert first.page is not second.page
    with pytest.raises(AttributeError):
        first.page = second.page  # type: ignore[misc]
    with pytest.raises(AttributeError):
        connection.page = first.page  # type: ignore[misc]
    await first.page.enable()
    await connection.page.enable()
    assert [c.kwargs["session_id"] for c in transport.execute.await_args_list] == [
        "A",
        None,
    ]


def test_rejects_empty_session_id() -> None:
    connection = CdpConnection(transport=_Transport())

    with pytest.raises(ValueError, match="must not be empty"):
        connection.for_session("")


@pytest.mark.asyncio
async def test_generated_commands_are_bound_to_session() -> None:
    transport = _Transport()
    session = CdpConnection(transport=transport).for_session("session-2")

    await session.page.enable()

    assert transport.execute.await_args_list == [
        call(
            method="Page.enable",
            params={},
            session_id="session-2",
            timeout_seconds=None,
        )
    ]


@pytest.mark.asyncio
async def test_low_level_execute_cannot_override_bound_session() -> None:
    transport = _Transport()
    session = CdpConnection(transport=transport).for_session("session-2")

    with pytest.raises(TypeError):
        await session.execute("Page.enable", {}, None)  # type: ignore[call-arg]
    transport.execute.assert_not_called()

    await session.execute(
        "Runtime.evaluate", {"expression": "1 + 1"}, timeout_seconds=None
    )

    transport.execute.assert_awaited_once_with(
        method="Runtime.evaluate",
        params={"expression": "1 + 1"},
        session_id="session-2",
        timeout_seconds=None,
    )
    with pytest.raises(TypeError):
        await session.execute(  # type: ignore[call-arg]
            "Runtime.evaluate",
            session_id="another-session",
        )


@pytest.mark.asyncio
async def test_sessions_are_safe_to_use_concurrently() -> None:
    transport = _Transport()
    connection = CdpConnection(transport=transport)
    session_a = connection.for_session("A")
    session_b = connection.for_session("B")

    await asyncio.gather(
        session_a.page.enable(),
        session_b.page.enable(),
    )

    assert transport.execute.await_count == 2
    transport.execute.assert_has_awaits(
        [
            call(
                method="Page.enable",
                params={},
                session_id="A",
                timeout_seconds=None,
            ),
            call(
                method="Page.enable",
                params={},
                session_id="B",
                timeout_seconds=None,
            ),
        ],
        any_order=True,
    )


@pytest.mark.asyncio
async def test_session_listener_filters_other_sessions() -> None:
    transport = _Transport()
    connection = CdpConnection(transport=transport)
    await connection.connect()
    stream = connection.for_session("A").listen(_Event, timeout_seconds=1.0)
    next_event = asyncio.create_task(anext(stream))
    await asyncio.sleep(0)

    transport.emit(TransportEvent("Test.event", {"value": 2}, session_id="B"))
    transport.emit(TransportEvent("Test.event", {"value": 1}, session_id="A"))

    assert await asyncio.wait_for(next_event, timeout=1.0) == _Event(value=1)
    await stream.aclose()
    await connection.disconnect()


@pytest.mark.asyncio
async def test_detach_invalidates_all_clients_for_one_session() -> None:
    transport = _Transport()
    async with CdpConnection(transport=transport) as connection:
        client = connection.for_session("A")
        page = client.page
        other = connection.for_session("A")
        events = client.listen_raw()
        transport.emit(TransportEvent("Target.detachedFromTarget", {"sessionId": "A"}))
        with pytest.raises(CDPStreamClosedError):
            await events.next(timeout_seconds=1)
        with pytest.raises(CDPSessionClosedError) as error:
            await page.enable()
        assert error.value.session_id == "A"
        with pytest.raises(CDPSessionClosedError):
            await other.execute("Page.enable")
        with pytest.raises(CDPSessionClosedError):
            client.listen(_Event)
        with pytest.raises(CDPSessionClosedError):
            connection.for_session("A").listen_raw()
        transport.execute.assert_not_awaited()
        await connection.for_session("B").page.enable()
        assert transport.execute.await_args.kwargs["session_id"] == "B"


@pytest.mark.asyncio
async def test_reconnect_does_not_reactivate_old_clients() -> None:
    transport = _Transport()
    connection = CdpConnection(transport=transport)
    async with connection:
        old = connection.for_session("A")
        cached = old.page
    async with connection:
        with pytest.raises(CDPSessionClosedError):
            await cached.enable()
        with pytest.raises(CDPSessionClosedError):
            old.listen_raw()
        with pytest.raises(CDPSessionClosedError):
            await old.detach()
        await connection.for_session("A").page.enable()
        transport.execute.assert_awaited_once_with(
            method="Page.enable", params={}, session_id="A", timeout_seconds=None
        )


@pytest.mark.asyncio
async def test_attach_cannot_bind_an_old_reply_after_reconnect() -> None:
    transport = _Transport()
    connection = CdpConnection(transport=transport)

    async def delayed_reply(**kwargs: object) -> dict[str, str]:
        await connection.disconnect()
        await connection.connect()
        return {"sessionId": "A"}

    transport.execute.side_effect = delayed_reply
    async with connection:
        with pytest.raises(CDPSessionClosedError) as error:
            await connection.attach("target")
        assert error.value.session_id == "A"
        assert connection.is_connected


@pytest.mark.asyncio
async def test_detach_uses_root_and_ends_the_session_even_without_an_event() -> None:
    transport = _Transport()
    async with CdpConnection(transport=transport) as connection:
        first = connection.for_session("A")
        alias = connection.for_session("A")
        cached = alias.page
        async with alias.listen_raw() as events:
            await first.detach()
            with pytest.raises(CDPStreamClosedError):
                await events.next(timeout_seconds=1)
        with pytest.raises(CDPSessionClosedError):
            await cached.enable()
        with pytest.raises(CDPSessionClosedError):
            await alias.detach()
        with pytest.raises(CDPSessionClosedError):
            await connection.for_session("A").execute("Page.enable")
        transport.execute.assert_awaited_once_with(
            method="Target.detachFromTarget",
            params={"sessionId": "A"},
            session_id=None,
            timeout_seconds=None,
        )
        await connection.for_session("B").page.enable()
        assert transport.execute.await_args.kwargs["session_id"] == "B"


@pytest.mark.asyncio
async def test_unsuccessful_detach_leaves_session_usable() -> None:
    transport = _Transport()
    async with CdpConnection(transport=transport) as connection:
        client = connection.for_session("A")
        transport.execute.side_effect = [RuntimeError("detach failed"), {}]
        with pytest.raises(RuntimeError, match="detach failed"):
            await client.detach()
        await client.page.enable()
        assert transport.execute.await_args.kwargs["session_id"] == "A"
