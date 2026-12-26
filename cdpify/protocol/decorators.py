import functools
import inspect
import sys
import warnings
from collections.abc import Callable
from typing import Any


class _Deprecated:
    def __init__(
        self,
        message: str,
        /,
        *,
        category: type[Warning] | None = DeprecationWarning,
        stacklevel: int = 1,
    ) -> None:
        if not isinstance(message, str):
            # smelt: ignore-next[modeling/prefer-domain-exception] -- Backport of warnings.deprecated, which raises TypeError.
            raise TypeError(f"Expected a message string, not {type(message).__name__}")
        self.message = message
        self.category = category
        self.stacklevel = stacklevel

    def __call__[F: Callable[..., Any]](self, func: F) -> F:
        message, category, stacklevel = self.message, self.category, self.stacklevel
        if category is None:
            func.__deprecated__ = message  # type: ignore[attr-defined] -- PEP 702 marker.
            return func

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            warnings.warn(message, category, stacklevel=stacklevel + 1)
            return func(*args, **kwargs)

        if inspect.iscoroutinefunction(func):
            wrapper = inspect.markcoroutinefunction(wrapper)
        func.__deprecated__ = message  # type: ignore[attr-defined] -- PEP 702 marker.
        wrapper.__deprecated__ = message  # type: ignore[attr-defined] -- PEP 702 marker.
        return wrapper  # type: ignore[return-value] -- wraps() keeps the signature of F.


if sys.version_info >= (3, 13):
    deprecated = warnings.deprecated
else:
    deprecated = _Deprecated
