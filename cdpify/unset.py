from __future__ import annotations

from enum import Enum
from typing import Literal


class UnsetType(Enum):
    """The singleton marker for an omitted, potentially null-valued CDP field."""

    # orjson serializes enums by value before a custom encoder can see them.
    # Keep the marker unencodable so it reaches the same check as stdlib JSON.
    UNSET = Ellipsis

    def __bool__(self) -> Literal[False]:
        # A script result that is undefined must not pass a truth test.
        return False

    def __repr__(self) -> str:
        return "UNSET"

    @classmethod
    def _missing_(cls, value: object) -> UnsetType | None:
        # Pickles from earlier releases refer to the member by its old value.
        return cls.UNSET if value == 0 else None


UNSET = UnsetType.UNSET
