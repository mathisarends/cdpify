from collections.abc import Callable
from enum import StrEnum
from functools import cache
from typing import Any

type ValueDecoder = Callable[[Any], Any]


def list_decoder[T](
    item_decoder: Callable[[Any], T],
) -> Callable[[list[Any]], list[T | None]]:
    def decode(values: list[Any]) -> list[T | None]:
        decoded: list[T | None] = []
        for item in values:
            if item is None:
                decoded.append(None)
            else:
                decoded.append(item_decoder(item))
        return decoded

    return decode


def dict_decoder[T](
    item_decoder: Callable[[Any], T],
) -> Callable[[dict[str, Any]], dict[str, T | None]]:
    def decode(values: dict[str, Any]) -> dict[str, T | None]:
        decoded: dict[str, T | None] = {}
        for key, item in values.items():
            decoded[key] = None if item is None else item_decoder(item)
        return decoded

    return decode


@cache
def enum_decoder(enum_type: type[StrEnum]) -> Callable[[str], StrEnum]:
    return _KnownEnumMembers(enum_type).__getitem__


class _KnownEnumMembers(dict[str, StrEnum]):
    def __init__(self, enum_type: type[StrEnum]) -> None:
        super().__init__(
            (member.value, member) for member in enum_type.__members__.values()
        )
        self._enum_type = enum_type

    def __missing__(self, unknown_value: str) -> StrEnum:
        return self._enum_type(unknown_value)
