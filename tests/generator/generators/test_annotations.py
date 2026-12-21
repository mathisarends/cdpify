import pytest

from cdpify.generator.generators.annotations import map_cdp_type, resolve_type
from cdpify.generator.schemas import Parameter


class TestMapCdpType:
    @pytest.mark.parametrize(
        "cdp_type, expected",
        [
            ("string", "str"),
            ("integer", "int"),
            ("number", "float"),
            ("boolean", "bool"),
            ("any", "Any"),
            ("object", "dict[str, Any]"),
        ],
    )
    def test_basic_types(self, cdp_type: str, expected: str) -> None:
        assert map_cdp_type(Parameter(name="p", type=cdp_type)) == expected

    def test_unknown_type_falls_back_to_any(self) -> None:
        assert map_cdp_type(Parameter(name="p", type="weirdtype")) == "Any"

    def test_local_ref_returns_ref_name(self) -> None:
        assert map_cdp_type(Parameter(name="p", ref="NodeId")) == "NodeId"

    def test_array_of_basic_type(self) -> None:
        param = Parameter(name="p", type="array", items={"type": "string"})
        assert map_cdp_type(param) == "list[str]"

    def test_array_of_local_ref(self) -> None:
        param = Parameter(name="p", type="array", items={"$ref": "NodeId"})
        assert map_cdp_type(param) == "list[NodeId]"

    def test_array_of_cross_domain_ref(self) -> None:
        param = Parameter(name="p", type="array", items={"$ref": "DOM.NodeId"})
        assert map_cdp_type(param) == "list[dom.NodeId]"

    def test_array_with_no_items(self) -> None:
        param = Parameter(name="p", type="array")
        assert map_cdp_type(param) == "list[Any]"

    def test_enum_produces_literal(self) -> None:
        param = Parameter(name="p", type="string", enum=["a", "b", "c"])
        assert map_cdp_type(param) == 'Literal["a", "b", "c"]'


class TestResolveType:
    def test_cross_domain_ref_lowercases_domain(self) -> None:
        param = Parameter(name="p", ref="DOM.NodeId")
        assert resolve_type(param) == "dom.NodeId"

    def test_local_ref_unchanged(self) -> None:
        param = Parameter(name="p", ref="NodeId")
        assert resolve_type(param) == "NodeId"

    def test_falls_through_to_map_cdp_type(self) -> None:
        param = Parameter(name="p", type="string")
        assert resolve_type(param) == "str"
