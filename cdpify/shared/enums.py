from enum import StrEnum
from typing import Self


class CDPStrEnum(StrEnum):
    @classmethod
    def _missing_(cls, value: object) -> Self | None:
        if not isinstance(value, str):
            return None

        uncached_member = str.__new__(cls, value)
        uncached_member._name_ = None  # pyright: ignore[reportAttributeAccessIssue] -- Undeclared values have no name.
        uncached_member._value_ = value
        return uncached_member
