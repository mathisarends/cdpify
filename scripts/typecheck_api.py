from collections.abc import Mapping
from typing import Any, assert_type

from cdpify import (
    CdpClient,
    CdpConnection,
    EventSubscription,
    ReceivedEvent,
    TransportEvent,
)
from cdpify.domains import Page, network, runtime


# smelt: ignore-next[idioms/prefer-callable-instance] -- Implements the CommandExecutor protocol.
class _Executor:
    async def execute(
        self, *, method: str, params: dict[str, Any] | None
    ) -> dict[str, Any]:  # smelt: ignore[typing/untyped-dict-return] -- Wire result.
        raise NotImplementedError


# smelt: ignore-next[complexity/unused-definition] -- Pyright checks its assert_type calls.
async def _check_public_api(url: str) -> None:
    async with CdpConnection(url) as connection:
        assert_type(connection, CdpConnection)
        await _use_endpoint(connection)
        target = await connection.target.create_target(url="about:blank")
        attached = await connection.attach(target.target_id)
        assert_type(attached, CdpClient)
        assert_type(attached.session_id, str)
        assert_type(attached.target_id, str | None)
        assert_type(attached.parent, CdpClient | CdpConnection)
        assert_type(attached.is_closed, bool)
        await _use_endpoint(attached)
        bound = connection.for_session("S1")
        assert_type(bound, CdpClient)
        assert_type(bound.session_id, str)
        await _use_endpoint(bound)
        await attached.detach()
        async with connection.listen_all(network.RequestWillBeSentEvent) as events:
            received = await events.next(timeout_seconds=1)
            assert_type(received, ReceivedEvent[network.RequestWillBeSentEvent])
            assert_type(received.value.request.url, str)
            assert_type(received.client, CdpClient | CdpConnection)
            await _use_endpoint(received.client)
        assert_type(
            connection.listen_all(
                network.RequestWillBeSentEvent, network.LoadingFinishedEvent
            ),
            EventSubscription[
                ReceivedEvent[
                    network.RequestWillBeSentEvent | network.LoadingFinishedEvent
                ]
            ],
        )
        await attached.wait_closed()
        assert_type(connection.listen_all_raw(), EventSubscription[TransportEvent])
        assert_type(Page(connection), Page)
        assert_type(Page(_Executor()), Page)


async def _use_endpoint(client: CdpClient | CdpConnection) -> None:
    result = await client.runtime.evaluate(expression="1 + 1", return_by_value=True)
    assert_type(result, runtime.EvaluateResult)
    assert_type(
        client.listen(network.RequestWillBeSentEvent),
        EventSubscription[network.RequestWillBeSentEvent],
    )
    assert_type(
        client.listen(network.RequestWillBeSentEvent, network.LoadingFinishedEvent),
        EventSubscription[
            network.RequestWillBeSentEvent | network.LoadingFinishedEvent
        ],
    )
    raw = await client.execute("Page.enable")
    assert_type(raw, dict[str, Any])
    assert_type(client.listen_raw(), EventSubscription[TransportEvent])
    async with client.listen_raw() as events:
        event = await events.next(timeout_seconds=1)
        assert_type(event.params, Mapping[str, Any])
    assert_type(Page(client), Page)
    await client.runtime.call_function_on(
        function_declaration="function(x) {}",
        arguments=[runtime.CallArgument(value=None)],
    )
