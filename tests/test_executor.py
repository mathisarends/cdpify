import asyncio

import pytest

from cdpify import CdpConnection, CDPTimeoutError
from cdpify.executor import BoundCommandExecutor


class SlowTransport:
    def __init__(self) -> None:
        self.cancelled = False
        self.timeout_seconds = None

    async def execute(self, method, params=None, session_id=None, timeout_seconds=None):
        self.timeout_seconds = timeout_seconds
        try:
            await asyncio.Event().wait()
        finally:
            self.cancelled = True


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["root", "session", "raw", "raw_session"])
async def test_client_deadline_enforces_custom_transports(scope) -> None:
    transport = SlowTransport()
    client = CdpConnection(transport=transport, default_timeout_seconds=0.01)
    with pytest.raises(CDPTimeoutError):
        if scope == "root":
            await client.runtime.enable()
        elif scope == "session":
            await client.for_session("S1").runtime.enable()
        else:
            sender = client.for_session("S1") if scope == "raw_session" else client
            await sender.execute("Runtime.enable")
    assert transport.cancelled
    assert transport.timeout_seconds is None


@pytest.mark.asyncio
async def test_outer_timeout_preserves_builtin_exception_and_cleans_request() -> None:
    transport = SlowTransport()
    executor = BoundCommandExecutor(transport, default_timeout_seconds=30)
    with pytest.raises(TimeoutError) as error:
        async with asyncio.timeout(0.01):
            await executor.execute("Runtime.enable")
    assert not isinstance(error.value, CDPTimeoutError)
    assert transport.cancelled


@pytest.mark.asyncio
async def test_none_explicitly_disables_default_and_cancellation_is_preserved() -> None:
    transport = SlowTransport()
    executor = BoundCommandExecutor(transport, default_timeout_seconds=0.001)
    task = asyncio.create_task(executor.execute("Runtime.enable", timeout_seconds=None))
    await asyncio.sleep(0.01)
    assert not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=1.0)
    assert transport.cancelled
    assert transport.timeout_seconds is None


@pytest.mark.asyncio
async def test_transport_timeout_error_is_not_relabelled_as_own_deadline() -> None:
    class FailingTransport:
        async def execute(self, **kwargs):
            raise TimeoutError("transport-specific failure")

    executor = BoundCommandExecutor(FailingTransport())
    with pytest.raises(TimeoutError, match="transport-specific failure") as error:
        await executor.execute("Runtime.enable")
    assert not isinstance(error.value, CDPTimeoutError)
