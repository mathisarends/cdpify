import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import ClassVar
from unittest.mock import AsyncMock, call

import pytest

from cdpify import (
    CdpClient,
    CDPCommandError,
    CdpConnection,
    CDPConnectionError,
    CDPSessionClosedError,
    CDPStreamClosedError,
    ReceivedEvent,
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

    def attach(
        self, session_id: str, target_id: str, *, parent: str | None = None
    ) -> None:
        self.emit(
            TransportEvent(
                "Target.attachedToTarget",
                {
                    "sessionId": session_id,
                    "targetInfo": {"targetId": target_id, "type": "page"},
                    "waitingForDebugger": False,
                },
                session_id=parent,
            )
        )

    def detach(self, session_id: str, *, parent: str | None = None) -> None:
        self.emit(
            TransportEvent(
                "Target.detachedFromTarget", {"sessionId": session_id}, parent
            )
        )

    def leave_unanswered(self, method: str) -> None:
        async def execute(**kwargs: object) -> dict[str, object]:
            if kwargs["method"] == method:
                await asyncio.Event().wait()
            return {}

        self.execute.side_effect = execute


async def _delivered(connection: CdpConnection) -> None:
    async with connection.listen_raw("Test.delivered") as marker:
        connection.transport.emit(TransportEvent("Test.delivered", {}))
        await marker.next(timeout_seconds=1)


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
        client.session_id = "session-2"  # type: ignore[misc] -- Read-only property.


@pytest.mark.asyncio
async def test_domains_cannot_be_reassigned_to_a_different_route() -> None:
    transport = _Transport()
    connection = CdpConnection(transport=transport)
    first = connection.for_session("A")
    second = connection.for_session("B")
    assert first.page is first.page
    assert first.page is not second.page
    with pytest.raises(AttributeError):
        first.page = second.page  # type: ignore[misc] -- Read-only property.
    with pytest.raises(AttributeError):
        connection.page = first.page  # type: ignore[misc] -- Read-only property.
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
        await session.execute("Page.enable", {}, None)  # type: ignore[call-arg] -- Keyword-only timeout.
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
        await session.execute(  # type: ignore[call-arg] -- Not a parameter.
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


@pytest.mark.asyncio
async def test_detach_succeeds_if_the_target_closes_first() -> None:
    transport = _Transport()
    async with CdpConnection(transport=transport) as connection:
        client = connection.for_session("A")

        async def reject(**kwargs: object) -> None:
            transport.detach("A")
            await client.wait_closed()
            raise CDPCommandError(
                "Target.detachFromTarget", -32602, "No session with given id"
            )

        transport.execute.side_effect = reject
        await client.detach()

        transport.execute.assert_awaited_once()
        assert client.is_closed is True


@pytest.mark.asyncio
async def test_detach_succeeds_if_the_connection_closes_first() -> None:
    transport = _Transport()
    async with CdpConnection(transport=transport) as connection:
        client = connection.for_session("A")

        async def lose_connection(**kwargs: object) -> None:
            await connection.disconnect()
            raise CDPConnectionError("Disconnected")

        transport.execute.side_effect = lose_connection
        await client.detach()

        assert client.is_closed is True


@pytest.mark.asyncio
async def test_rejected_detach_of_an_open_session_raises() -> None:
    transport = _Transport()
    async with CdpConnection(transport=transport) as connection:
        client = connection.for_session("unknown")
        transport.execute.side_effect = CDPCommandError(
            "Target.detachFromTarget", -32602, "No session with given id"
        )

        with pytest.raises(CDPCommandError, match="No session with given id"):
            await client.detach()

        assert client.is_closed is False


@pytest.mark.asyncio
async def test_open_session_always_has_the_same_client() -> None:
    transport = _Transport()
    async with CdpConnection(transport=transport) as connection:
        client = connection.for_session("A")

        assert connection.for_session("A") is client
        assert connection.for_session("B") is not client

        transport.detach("A")
        await asyncio.wait_for(client.wait_closed(), timeout=1)

        assert connection.for_session("A") is not client
        assert connection.for_session("A").is_closed is True


@pytest.mark.asyncio
async def test_attach_returns_the_client_that_knows_its_target() -> None:
    transport = _Transport()
    transport.execute.return_value = {"sessionId": "A"}
    async with CdpConnection(transport=transport) as connection:
        client = await connection.attach("target-1")

        assert client.target_id == "target-1"
        assert client.parent is connection
        assert connection.for_session("A") is client
        assert connection.for_session("unseen").target_id is None


@pytest.mark.asyncio
async def test_auto_attached_session_knows_its_target_and_parent() -> None:
    transport = _Transport()
    async with CdpConnection(transport=transport) as connection:
        transport.attach("tab", "target-tab")
        transport.attach("worker", "target-worker", parent="tab")
        await _delivered(connection)

        tab = connection.for_session("tab")
        worker = connection.for_session("worker")

        assert tab.target_id == "target-tab"
        assert tab.parent is connection
        assert worker.target_id == "target-worker"
        assert worker.parent is tab


@pytest.mark.asyncio
async def test_nested_session_detaches_through_its_parent() -> None:
    transport = _Transport()
    async with CdpConnection(transport=transport) as connection:
        transport.attach("tab", "target-tab")
        transport.attach("worker", "target-worker", parent="tab")
        await _delivered(connection)
        tab = connection.for_session("tab")
        worker = connection.for_session("worker")

        await worker.detach()

        transport.execute.assert_awaited_once_with(
            method="Target.detachFromTarget",
            params={"sessionId": "worker"},
            session_id="tab",
            timeout_seconds=None,
        )
        assert worker.is_closed is True
        assert tab.is_closed is False


@pytest.mark.asyncio
async def test_sessions_attached_through_a_closed_session_end_with_it() -> None:
    transport = _Transport()
    async with CdpConnection(transport=transport) as connection:
        transport.attach("tab", "target-tab")
        transport.attach("frame", "target-frame", parent="tab")
        transport.attach("worker", "target-worker", parent="frame")
        transport.attach("other", "target-other")
        await _delivered(connection)
        frame = connection.for_session("frame")
        worker = connection.for_session("worker")
        other = connection.for_session("other")
        async with worker.listen_raw() as events:
            transport.detach("tab")
            await asyncio.wait_for(worker.wait_closed(), timeout=1)

            with pytest.raises(CDPStreamClosedError):
                await events.next(timeout_seconds=1)
        assert frame.is_closed is True
        with pytest.raises(CDPSessionClosedError, match="'worker' is closed"):
            await worker.page.enable()
        assert other.is_closed is False


@pytest.mark.asyncio
async def test_wait_closed_returns_when_the_connection_ends() -> None:
    transport = _Transport()
    connection = CdpConnection(transport=transport)
    await connection.connect()
    client = connection.for_session("A")
    waiter = asyncio.create_task(client.wait_closed())
    await asyncio.sleep(0)
    assert client.is_closed is False
    assert not waiter.done()

    await connection.disconnect()

    await asyncio.wait_for(waiter, timeout=1)
    assert client.is_closed is True


@pytest.mark.asyncio
async def test_command_in_flight_fails_as_soon_as_chrome_detaches() -> None:
    transport = _Transport()
    transport.leave_unanswered("Runtime.evaluate")
    async with CdpConnection(
        transport=transport, default_timeout_seconds=30
    ) as connection:
        client = connection.for_session("A")
        other = connection.for_session("B")
        pending = asyncio.create_task(client.runtime.evaluate(expression="1"))
        unaffected = asyncio.create_task(other.runtime.evaluate(expression="1"))
        await asyncio.sleep(0)

        transport.detach("A")

        with pytest.raises(CDPSessionClosedError) as error:
            await asyncio.wait_for(pending, timeout=1)
        assert error.value.session_id == "A"
        assert not unaffected.done()
        unaffected.cancel()


@pytest.mark.asyncio
async def test_command_in_flight_fails_when_another_task_detaches() -> None:
    transport = _Transport()
    transport.leave_unanswered("Runtime.evaluate")
    async with CdpConnection(
        transport=transport, default_timeout_seconds=30
    ) as connection:
        client = connection.for_session("A")
        pending = asyncio.create_task(client.runtime.evaluate(expression="1"))
        await asyncio.sleep(0)

        await client.detach()

        with pytest.raises(CDPSessionClosedError, match="'A' is closed"):
            await asyncio.wait_for(pending, timeout=1)


@pytest.mark.asyncio
async def test_events_from_every_scope_carry_the_client_of_their_route() -> None:
    transport = _Transport()
    async with CdpConnection(transport=transport) as connection:
        tab = connection.for_session("A")
        async with connection.listen_all(_Event) as events:
            transport.emit(TransportEvent("Test.event", {"value": 1}, session_id="A"))
            transport.emit(TransportEvent("Test.event", {"value": 2}))

            from_tab = await events.next(timeout_seconds=1)
            from_root = await events.next(timeout_seconds=1)

        assert from_tab == ReceivedEvent(_Event(value=1), "A", tab)
        assert from_tab.client is tab
        assert from_root.client is connection
        assert from_root.session_id is None


async def _detach_worker(connection: CdpConnection, transport: _Transport) -> None:
    transport.detach("worker")


async def _detach_parent(connection: CdpConnection, transport: _Transport) -> None:
    transport.detach("tab")


async def _reconnect_and_reuse_the_worker_id(
    connection: CdpConnection, transport: _Transport
) -> None:
    await connection.disconnect()
    await connection.connect()
    transport.attach("worker", "different-target")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("end_session", "parent_stays_open", "current_worker_target"),
    [
        pytest.param(_detach_worker, True, None, id="detach"),
        pytest.param(_detach_parent, False, None, id="parent"),
        pytest.param(
            _reconnect_and_reuse_the_worker_id,
            False,
            "different-target",
            id="reconnect",
        ),
    ],
)
async def test_buffered_event_keeps_its_original_target_and_parent(
    end_session: Callable[[CdpConnection, _Transport], Awaitable[None]],
    parent_stays_open: bool,
    current_worker_target: str | None,
) -> None:
    transport = _Transport()
    async with CdpConnection(transport=transport) as connection:
        async with connection.listen_all(_Event) as events:
            transport.attach("tab", "page-target")
            transport.attach("worker", "worker-target", parent="tab")
            transport.emit(TransportEvent("Test.event", {"value": 7}, "worker"))
            await _delivered(connection)

            await end_session(connection, transport)
            await _delivered(connection)

            received = await events.next(timeout_seconds=1)
            assert received.value == _Event(value=7)
            worker = received.client
            assert isinstance(worker, CdpClient)
            assert worker.session_id == "worker"
            assert worker.is_closed
            assert worker.target_id == "worker-target"
            parent = worker.parent
            assert isinstance(parent, CdpClient)
            assert parent.target_id == "page-target"
            assert parent.is_closed is not parent_stays_open
            assert (parent is connection.for_session("tab")) is parent_stays_open
            assert connection.for_session("worker").target_id == current_worker_target
            with pytest.raises(CDPSessionClosedError):
                await worker.page.enable()


@pytest.mark.asyncio
async def test_buffered_event_read_after_reconnect_carries_a_closed_client() -> None:
    transport = _Transport()
    connection = CdpConnection(transport=transport)
    async with connection:
        events = connection.listen_all(_Event)
        transport.emit(TransportEvent("Test.event", {"value": 1}, session_id="A"))
        await _delivered(connection)
    async with connection:
        received = await events.next(timeout_seconds=1)

        assert isinstance(received.client, CdpClient)
        assert received.client.is_closed is True
        assert connection.for_session("A").is_closed is False
        with pytest.raises(CDPSessionClosedError, match="'A' is closed"):
            await received.client.execute("Page.enable")


@pytest.mark.asyncio
async def test_several_event_types_arrive_in_wire_order_on_one_session() -> None:
    @dataclass(kw_only=True, slots=True)
    class Other:
        __cdp_event__: ClassVar[str] = "Test.other"

        value: int = field(metadata={"cdp_name": "value"})

    transport = _Transport()
    async with CdpConnection(transport=transport) as connection:
        tab = connection.for_session("A")
        async with tab.listen(_Event, Other) as events:
            transport.emit(TransportEvent("Test.other", {"value": 1}, session_id="A"))
            transport.emit(TransportEvent("Test.event", {"value": 2}, session_id="B"))
            transport.emit(TransportEvent("Test.event", {"value": 3}, session_id="A"))

            first = await events.next(timeout_seconds=1)
            second = await events.next(timeout_seconds=1)

        assert (first, second) == (Other(value=1), _Event(value=3))
