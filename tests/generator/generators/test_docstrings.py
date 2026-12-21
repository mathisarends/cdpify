from cdpify.generator.generators.docstrings import format_docstring


class TestFormatDocstring:
    def test_empty_returns_empty(self) -> None:
        assert format_docstring("") == ""

    def test_wraps_with_triple_quotes(self) -> None:
        result = format_docstring("Hello world.", indent=0)
        assert result.startswith('"""')
        assert result.endswith('"""')
        assert "Hello world." in result

    def test_respects_indent(self) -> None:
        result = format_docstring("Hi.", indent=4)
        assert result.splitlines() == ['    """', "    Hi.", '    """']

    def test_wraps_long_text(self) -> None:
        text = " ".join(["word"] * 50)
        result = format_docstring(text, indent=4)
        body_lines = [
            line for line in result.splitlines() if line.strip() and '"""' not in line
        ]
        assert len(body_lines) > 1
        assert all(len(line) <= 88 for line in body_lines)
