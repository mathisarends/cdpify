from __future__ import annotations

import warnings
from collections.abc import Callable, Mapping
from functools import partial
from typing import Any, Self


class CDPError(Exception): ...


class CDPConnectionError(CDPError): ...


class CDPSessionClosedError(CDPConnectionError):
    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        super().__init__(f"Session {session_id!r} is closed")

    def __reduce__(self) -> tuple[Any, ...]:
        return type(self), (self.session_id,), self.__dict__


class CDPCommandError(CDPError):
    def __init__(
        self,
        method: str,
        code: int,
        message: str,
        data: Any = None,
    ) -> None:
        self.method = method
        self.code = code
        self.message = message
        self.data = data
        detail = f"{method} failed with CDP error {code}: {message}"
        if data:
            detail = f"{detail} ({data})"
        super().__init__(detail)

    def __reduce__(self) -> tuple[Any, ...]:
        arguments = (self.method, self.code, self.message, self.data)
        return type(self), arguments, self.__dict__

    @classmethod
    def from_response(cls, method: str, error: Mapping[str, Any]) -> Self:
        # smelt: ignore-next[modeling/excess-literal-key-lookups] -- CDP error adapter.
        return cls(
            method,
            code=error.get("code", -1),
            message=error.get("message", "Unknown error"),
            data=error.get("data"),
        )


class CDPTimeoutError(CDPError, TimeoutError): ...


class CDPStreamClosedError(CDPError): ...


class CDPEventOverflowError(CDPError):
    def __init__(self, max_queue_size: int, dropped_events: int) -> None:
        self.max_queue_size = max_queue_size
        self.dropped_events = dropped_events
        super().__init__(
            f"Event buffer exceeded max_queue_size={max_queue_size}; "
            f"discarded {dropped_events} events. Increase the limit or explicitly "
            'select overflow="drop_oldest" for a lossy stream.'
        )

    def __reduce__(self) -> tuple[Any, ...]:
        return type(self), (self.max_queue_size, self.dropped_events), self.__dict__


class CDPDecodeError(CDPError):
    def __init__(
        self,
        model_type: type,
        missing_fields: tuple[str, ...],
        *,
        path: tuple[str, ...] = (),
    ) -> None:
        self.model_type = model_type
        self.missing_fields = missing_fields
        self.path = path
        location = ".".join(path) or "<root>"
        super().__init__(
            f"Cannot decode {model_type.__module__}.{model_type.__qualname__} "
            f"at {location}: missing required fields {', '.join(missing_fields)}"
        )

    def __reduce__(self) -> tuple[Any, ...]:
        rebuild = partial(type(self), path=self.path)
        return rebuild, (self.model_type, self.missing_fields), self.__dict__

    def _prepend(self, name: str) -> CDPDecodeError:
        return type(self)(self.model_type, self.missing_fields, path=(name, *self.path))


def deprecated_exception(name: str) -> type[CDPError] | None:
    replacement = _DEPRECATED_NAMES.get(name)
    if replacement is not None:
        warnings.warn(
            f"{name} is deprecated, use {replacement.__name__} instead",
            DeprecationWarning,
            stacklevel=3,
        )
    return replacement


def exception_getattr(module_name: str) -> Callable[[str], type[CDPError]]:
    def __getattr__(name: str) -> type[CDPError]:
        replacement = deprecated_exception(name)
        if replacement is None:
            raise AttributeError(f"module {module_name!r} has no attribute {name!r}")
        return replacement

    return __getattr__


_DEPRECATED_NAMES = {
    "CDPException": CDPError,
    "CDPConnectionException": CDPConnectionError,
    "CDPCommandException": CDPCommandError,
    "CDPTimeoutException": CDPTimeoutError,
}


__getattr__ = exception_getattr(__name__)
