import re
from functools import lru_cache

_WORD_AFTER_ANY_CHARACTER_EXCEPT_PLURAL_ACRONYM_S = re.compile(
    r"(.)([A-Z](?!s(?:$|[A-Z_]))[a-z]+)"
)
_UPPERCASE_AFTER_LOWERCASE_OR_DIGIT = re.compile(r"([a-z0-9])([A-Z])")


@lru_cache(maxsize=512)
def to_snake_case(name: str) -> str:
    words_split = _WORD_AFTER_ANY_CHARACTER_EXCEPT_PLURAL_ACRONYM_S.sub(r"\1_\2", name)
    return _UPPERCASE_AFTER_LOWERCASE_OR_DIGIT.sub(r"\1_\2", words_split).lower()
