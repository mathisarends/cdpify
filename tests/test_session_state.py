import asyncio

import pytest

from cdpify.error import CDPSessionClosedError
from cdpify.events import SessionState


async def _never_answered() -> str:
    await asyncio.Event().wait()
    return "unreachable"


async def _answered_by(reply: asyncio.Future[str]) -> str:
    return await reply


class TestLifetime:
    def test_new_session_is_open(self) -> None:
        state = SessionState("S1")

        state.ensure_open()

        assert state.is_closed is False
        assert state.target_id is None
        assert state.parent_id is None

    def test_closed_session_rejects_further_use(self) -> None:
        state = SessionState("S1")

        state.close()
        state.close()

        assert state.is_closed is True
        with pytest.raises(CDPSessionClosedError, match="'S1' is closed"):
            state.ensure_open()

    @pytest.mark.asyncio
    async def test_wait_closed_returns_once_the_session_ends(self) -> None:
        state = SessionState("S1")
        waiter = asyncio.create_task(state.wait_closed())
        await asyncio.sleep(0)
        assert not waiter.done()

        state.close()

        await asyncio.wait_for(waiter, timeout=1.0)
        await asyncio.wait_for(state.wait_closed(), timeout=1.0)


class TestCommandsInFlight:
    @pytest.mark.asyncio
    async def test_command_returns_its_result_while_the_session_is_open(self) -> None:
        state = SessionState("S1")
        reply: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        reply.set_result("done")

        assert await state.run_until_closed(_answered_by(reply)) == "done"

    @pytest.mark.asyncio
    async def test_closing_interrupts_every_unanswered_command(self) -> None:
        state = SessionState("S1")
        first = asyncio.create_task(state.run_until_closed(_never_answered()))
        second = asyncio.create_task(state.run_until_closed(_never_answered()))
        await asyncio.sleep(0)

        state.close()

        with pytest.raises(CDPSessionClosedError) as error:
            await asyncio.wait_for(first, timeout=1.0)
        assert error.value.session_id == "S1"
        with pytest.raises(CDPSessionClosedError, match="'S1' is closed"):
            await asyncio.wait_for(second, timeout=1.0)

    @pytest.mark.asyncio
    async def test_reply_delivered_just_before_closing_is_returned(self) -> None:
        state = SessionState("S1")
        reply: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        command = asyncio.create_task(state.run_until_closed(_answered_by(reply)))
        await asyncio.sleep(0)

        reply.set_result("closed the page")
        state.close()

        assert await asyncio.wait_for(command, timeout=1.0) == "closed the page"

    @pytest.mark.asyncio
    async def test_cancellation_by_the_caller_is_not_relabelled(self) -> None:
        state = SessionState("S1")
        command = asyncio.create_task(state.run_until_closed(_never_answered()))
        await asyncio.sleep(0)

        command.cancel()

        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(command, timeout=1.0)
        assert state.is_closed is False

    @pytest.mark.asyncio
    async def test_cancellation_by_the_caller_wins_over_a_closing_session(
        self,
    ) -> None:
        state = SessionState("S1")
        command = asyncio.create_task(state.run_until_closed(_never_answered()))
        await asyncio.sleep(0)

        state.close()
        await asyncio.sleep(0)
        command.cancel()

        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(command, timeout=1.0)

    @pytest.mark.asyncio
    async def test_outer_timeout_stays_a_builtin_timeout(self) -> None:
        state = SessionState("S1")

        with pytest.raises(TimeoutError) as error:
            async with asyncio.timeout(0.01):
                await state.run_until_closed(_never_answered())

        assert not isinstance(error.value, CDPSessionClosedError)
        assert state.is_closed is False

    @pytest.mark.asyncio
    async def test_interrupted_task_can_continue_with_other_work(self) -> None:
        state = SessionState("S1")

        async def recover() -> str:
            try:
                await state.run_until_closed(_never_answered())
            except CDPSessionClosedError:
                await asyncio.sleep(0)
                return "recovered"
            return "unreachable"

        task = asyncio.create_task(recover())
        await asyncio.sleep(0)
        state.close()

        assert await asyncio.wait_for(task, timeout=1.0) == "recovered"
        assert task.cancelling() == 0
