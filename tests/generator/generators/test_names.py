import pytest

from cdpify.generator.generators.names import (
    to_enum_name,
    to_identifier,
    to_pascal_case,
)


class TestToPascalCase:
    @pytest.mark.parametrize(
        "name, expected",
        [
            ("foo", "Foo"),
            ("fooBar", "FooBar"),
            ("AlreadyPascal", "AlreadyPascal"),
            ("a", "A"),
        ],
    )
    def test_capitalizes_first_only(self, name: str, expected: str) -> None:
        assert to_pascal_case(name) == expected

    def test_empty_input(self) -> None:
        assert to_pascal_case("") == ""


class TestToEnumName:
    def test_combines_snake_case_and_upper(self) -> None:
        assert to_enum_name("getDOMNode") == "GET_DOM_NODE"
        assert to_enum_name("clear") == "CLEAR"


@pytest.mark.parametrize(
    ("cdp_name", "expected"),
    [("or", "or_"), ("not", "not_"), ("from", "from_"), ("urlPattern", "url_pattern")],
)
def test_to_identifier_escapes_python_keywords(cdp_name: str, expected: str) -> None:
    assert to_identifier(cdp_name) == expected
