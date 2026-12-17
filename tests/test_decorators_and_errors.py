import copy
import inspect
import pickle
from collections.abc import Callable

import pytest

import cdpify
from cdpify import error
from cdpify.domains.network import Response
from cdpify.error import (
    CDPCommandError,
    CDPConnectionError,
    CDPDecodeError,
    CDPError,
    CDPEventOverflowError,
    CDPSessionClosedError,
    CDPStreamClosedError,
    CDPTimeoutError,
)
from cdpify.shared.decorators import deprecated


def test_command_error_from_empty_response_uses_defaults() -> None:
    error = CDPCommandError.from_response("Page.enable", {})

    assert error.code == -1
    assert error.message == "Unknown error"
    assert error.data is None
    assert str(error) == "Page.enable failed with CDP error -1: Unknown error"


def test_command_error_includes_data_in_message() -> None:
    error = CDPCommandError.from_response(
        "DOM.getDocument",
        {"code": -32602, "message": "Invalid parameters", "data": "depth: int"},
    )

    assert str(error) == (
        "DOM.getDocument failed with CDP error -32602: Invalid parameters (depth: int)"
    )


def test_timeout_error_is_builtin_timeout_error() -> None:
    assert issubclass(CDPTimeoutError, TimeoutError)


_ERRORS = [
    CDPError("failed"),
    CDPConnectionError("Not connected"),
    CDPSessionClosedError("S1"),
    CDPCommandError("Page.navigate", -32000, "Cannot navigate", {"reason": "x"}),
    CDPTimeoutError("Page.enable timed out after 1s"),
    CDPStreamClosedError("closed"),
    CDPEventOverflowError(10, 11),
    CDPDecodeError(Response, ("status", "headers"), path=("response", "nested")),
]


def test_copy_cases_cover_every_error_class() -> None:
    defined = {
        value
        for value in vars(error).values()
        if isinstance(value, type) and issubclass(value, CDPError)
    }

    assert {type(case) for case in _ERRORS} == defined


@pytest.mark.parametrize(
    "clone",
    [copy.copy, copy.deepcopy, lambda original: pickle.loads(pickle.dumps(original))],
    ids=["copy", "deepcopy", "pickle"],
)
@pytest.mark.parametrize("case", _ERRORS, ids=lambda case: type(case).__name__)
def test_errors_survive_copying_and_pickling(
    case: CDPError, clone: Callable[[CDPError], CDPError]
) -> None:
    original = copy.copy(case)
    original.add_note("while loading the page")

    result = clone(original)

    assert type(result) is type(original)
    assert result is not original
    assert str(result) == str(case)
    assert result.args == case.args
    assert vars(result) == {**vars(case), "__notes__": ["while loading the page"]}


@pytest.mark.parametrize("module", [cdpify, error])
@pytest.mark.parametrize(
    ("old_name", "new_name"),
    [
        ("CDPException", "CDPError"),
        ("CDPConnectionException", "CDPConnectionError"),
        ("CDPCommandException", "CDPCommandError"),
        ("CDPTimeoutException", "CDPTimeoutError"),
    ],
)
def test_old_exception_names_are_deprecated_aliases(
    module: object, old_name: str, new_name: str
) -> None:
    with pytest.deprecated_call(match=new_name):
        alias = getattr(module, old_name)

    assert alias is getattr(error, new_name)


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
