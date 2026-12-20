import copy
import inspect
import pickle
from collections.abc import Callable

import pytest

from cdpify import (
    CdpCommandError,
    CdpConnectionError,
    CdpDecodeError,
    CdpError,
    CdpEventOverflowError,
    CdpSessionClosedError,
    CdpStreamClosedError,
    CdpTimeoutError,
    error,
)
from cdpify.domains.network import Response
from cdpify.shared.decorators import deprecated


def test_command_error_from_empty_response_uses_defaults() -> None:
    error = CdpCommandError.from_response("Page.enable", {})

    assert error.code == -1
    assert error.message == "Unknown error"
    assert error.data is None
    assert str(error) == "Page.enable failed with CDP error -1: Unknown error"


def test_command_error_includes_data_in_message() -> None:
    error = CdpCommandError.from_response(
        "DOM.getDocument",
        {"code": -32602, "message": "Invalid parameters", "data": "depth: int"},
    )

    assert str(error) == (
        "DOM.getDocument failed with CDP error -32602: Invalid parameters (depth: int)"
    )


def test_timeout_error_is_builtin_timeout_error() -> None:
    assert issubclass(CdpTimeoutError, TimeoutError)


_ERRORS = [
    CdpError("failed"),
    CdpConnectionError("Not connected"),
    CdpSessionClosedError("S1"),
    CdpCommandError("Page.navigate", -32000, "Cannot navigate", {"reason": "x"}),
    CdpTimeoutError("Page.enable timed out after 1s"),
    CdpStreamClosedError("closed"),
    CdpEventOverflowError(10, 11),
    CdpDecodeError(Response, ("status", "headers"), path=("response", "nested")),
]


def test_copy_cases_cover_every_error_class() -> None:
    defined = {
        value
        for value in vars(error).values()
        if isinstance(value, type) and issubclass(value, CdpError)
    }

    assert {type(case) for case in _ERRORS} == defined


@pytest.mark.parametrize(
    "clone",
    [copy.copy, copy.deepcopy, lambda original: pickle.loads(pickle.dumps(original))],
    ids=["copy", "deepcopy", "pickle"],
)
@pytest.mark.parametrize("case", _ERRORS, ids=lambda case: type(case).__name__)
def test_errors_survive_copying_and_pickling(
    case: CdpError, clone: Callable[[CdpError], CdpError]
) -> None:
    original = copy.copy(case)
    original.add_note("while loading the page")

    result = clone(original)

    assert type(result) is type(original)
    assert result is not original
    assert str(result) == str(case)
    assert result.args == case.args
    assert vars(result) == {**vars(case), "__notes__": ["while loading the page"]}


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
