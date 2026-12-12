from cdpify.generator.generators import accessors
from cdpify.generator.schemas import Domain


def test_generates_typed_cached_domain_accessors() -> None:
    output = accessors.generate([Domain(domain="Page"), Domain(domain="DOMStorage")])

    assert "class DomainAccessors[ExecutorT: CommandExecutor]:" in output
    assert "def __init__(self, executor: ExecutorT)" in output
    assert "self._executor = executor" in output
    assert "def page(self) -> _Domains.Page:" in output
    assert "def dom_storage(self) -> _Domains.DOMStorage:" in output
    assert "return _Domains.Page(self._executor)" in output


def test_accessors_import_domains_on_first_access() -> None:
    output = accessors.generate([Domain(domain="Page")])

    typed, runtime = output.split("else:")
    assert "from .page import Page as Page" in typed
    assert "import Page" not in runtime
    assert "_Domains = import_module(__spec__.parent)" in runtime
    assert "@property\n    def page(" in output
    assert "@cached_property\n    def _page(" in output
