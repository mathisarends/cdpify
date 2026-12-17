from __future__ import annotations

from enum import Enum
from typing import Literal

_JSON_UNENCODABLE_VALUE = Ellipsis
_VALUE_IN_EARLIER_PICKLES = 0


class UnsetType(Enum):
    """The singleton marker for an omitted, potentially null-valued CDP field."""

    UNSET = _JSON_UNENCODABLE_VALUE

    def __bool__(self) -> Literal[False]:
        return False

    def __repr__(self) -> str:
        return "UNSET"

    @classmethod
    def _missing_(cls, value: object) -> UnsetType | None:
        return cls.UNSET if value == _VALUE_IN_EARLIER_PICKLES else None


UNSET = UnsetType.UNSET
