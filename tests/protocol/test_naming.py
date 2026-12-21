import pytest

from cdpify.protocol.naming import to_snake_case


class TestToSnakeCase:
    @pytest.mark.parametrize(
        "name, expected",
        [
            ("simple", "simple"),
            ("camelCase", "camel_case"),
            ("PascalCase", "pascal_case"),
            ("setSPCTransactionMode", "set_spc_transaction_mode"),
            ("setBlockedURLs", "set_blocked_urls"),
            ("getIDsForNode", "get_ids_for_node"),
            ("getDOMNode", "get_dom_node"),
            ("parseHTML", "parse_html"),
            ("AXTree", "ax_tree"),
            ("getSSLCertificate", "get_ssl_certificate"),
            ("X", "x"),
        ],
    )
    def test_handles_acronyms(self, name: str, expected: str) -> None:
        assert to_snake_case(name) == expected
