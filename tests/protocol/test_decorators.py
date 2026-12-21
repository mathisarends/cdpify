import inspect

import pytest

from cdpify.protocol.decorators import deprecated


def test_deprecated_function_warns_at_call_site() -> None:
    @deprecated("old_fn is deprecated")
    def old_fn(value: int) -> int:
        return value + 1

    with pytest.deprecated_call(match="old_fn is deprecated") as record:
        result = old_fn(1)

    assert result == 2
    assert record[0].filename == __file__
    assert old_fn.__deprecated__ == "old_fn is deprecated"


@pytest.mark.asyncio
async def test_deprecated_coroutine_function_stays_awaitable() -> None:
    @deprecated("old_async_fn is deprecated")
    async def old_async_fn(value: int) -> int:
        return value + 2

    assert inspect.iscoroutinefunction(old_async_fn)
    with pytest.deprecated_call(match="old_async_fn is deprecated"):
        result = await old_async_fn(1)

    assert result == 3


def test_deprecated_requires_a_message() -> None:
    with pytest.raises(TypeError):
        deprecated(lambda: None)  # type: ignore[arg-type] -- The message is missing.
