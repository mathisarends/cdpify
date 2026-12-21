import copy
import pickle
from collections.abc import Callable

import pytest

from cdpify import (
    CdpArgumentError,
    CdpCommandError,
    CdpConnectionError,
    CdpDecodeError,
    CdpEncodeError,
    CdpError,
    CdpEventConsumerError,
    CdpEventOverflowError,
    CdpMissingExtraError,
    CdpSessionClosedError,
    CdpStreamClosedError,
    CdpTimeoutError,
    error,
)
from cdpify.domains.network import Response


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


@pytest.mark.parametrize(
    ("error_class", "builtin"),
    [
        (CdpTimeoutError, TimeoutError),
        (CdpArgumentError, TypeError),
        (CdpArgumentError, ValueError),
        (CdpEncodeError, TypeError),
        (CdpMissingExtraError, ImportError),
        (CdpEventConsumerError, RuntimeError),
    ],
    ids=lambda value: value.__name__,
)
def test_errors_keep_their_builtin_base(
    error_class: type[CdpError], builtin: type[Exception]
) -> None:
    assert issubclass(error_class, builtin)


_ERRORS = [
    CdpError("failed"),
    CdpArgumentError("session_id must not be empty"),
    CdpEncodeError("UNSET is only valid for omitted fields"),
    CdpMissingExtraError("The default WebSocket transport requires cdpify[websocket]"),
    CdpEventConsumerError("Events are being delivered to the event handler"),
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
