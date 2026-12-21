from pathlib import Path

import pytest

from cdpify.generator import __main__ as cli
from cdpify.generator.schemas import CDPSpecs, Domain


def test_main_generates_every_domain_into_explicit_paths(
    monkeypatch: pytest.MonkeyPatch,
    sample_protocol_spec,
    tmp_path: Path,
) -> None:
    js = sample_protocol_spec.model_copy(update={"domains": [Domain(domain="Other")]})
    specs = CDPSpecs(browser=sample_protocol_spec, js=js)
    spec_dir = tmp_path / "specs"
    output_dir = tmp_path / "domains"
    downloaded: list[Path] = []
    generated: list[tuple[list[str], Path]] = []

    def download(destination: Path) -> CDPSpecs:
        downloaded.append(destination)
        return specs

    def generate(domains: list[Domain], destination: Path) -> None:
        generated.append(([domain.domain for domain in domains], destination))

    monkeypatch.setattr(cli, "download_specs", download)
    monkeypatch.setattr(cli, "generate_domains", generate)

    cli.main(["--spec-dir", str(spec_dir), "--output-dir", str(output_dir)])

    assert downloaded == [spec_dir]
    assert generated == [(["Sample", "Other"], output_dir)]
