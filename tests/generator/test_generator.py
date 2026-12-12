import importlib
import os
import sys
from pathlib import Path
from typing import get_type_hints

import pytest

from cdpify.generator import formatting, generator
from cdpify.generator.schemas import Domain


def test_custom_package_uses_its_own_lazy_domains(
    simple_domain: Domain, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Also find the venv's Ruff when pytest runs without shell activation.
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent), prepend=os.pathsep)
    generator.generate_domains([simple_domain], tmp_path / "custom_domains")
    monkeypatch.syspath_prepend(tmp_path)
    try:
        package = importlib.import_module("custom_domains")
        accessors = package.DomainAccessors(object())
        assert "custom_domains.sample.domain" not in sys.modules
        assert type(accessors.sample) is package.Sample
        hints = get_type_hints(package.DomainAccessors.sample.fget)
        assert hints["return"] is package.Sample
        assert accessors.sample is accessors.sample
    finally:
        for name in tuple(sys.modules):
            if name == "custom_domains" or name.startswith("custom_domains."):
                del sys.modules[name]


def test_generates_available_domain_modules(
    simple_domain: Domain, tmp_path: Path
) -> None:
    generator.generate_domains([simple_domain], tmp_path)
    directory = tmp_path / "sample"

    assert set(directory.glob("*.py")) == {
        directory / "__init__.py",
        directory / "domain.py",
        directory / "commands.py",
        directory / "events.py",
        directory / "types.py",
    }


def test_omits_empty_optional_modules(empty_domain: Domain, tmp_path: Path) -> None:
    generator.generate_domains([empty_domain], tmp_path)
    directory = tmp_path / "empty"

    assert set(directory.glob("*.py")) == {
        directory / "__init__.py",
        directory / "domain.py",
    }


def test_missing_ruff_has_actionable_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def raise_missing(*args: object, **kwargs: object) -> None:
        raise FileNotFoundError

    monkeypatch.setattr(formatting.subprocess, "run", raise_missing)

    with pytest.raises(RuntimeError, match=r"install cdpify\[generator\]"):
        formatting.format_python_tree(Path("generated"))


def test_domain_packages_cannot_overwrite_each_other(tmp_path: Path) -> None:
    domains = [Domain(domain="IndexedDB"), Domain(domain="IndexedDb")]
    with pytest.raises(ValueError, match="Duplicate domain module names: indexed_db"):
        generator.generate_domains(domains, tmp_path)

    assert list(tmp_path.iterdir()) == []
