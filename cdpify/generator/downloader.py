import json
from pathlib import Path
from urllib.request import urlopen

from .schemas import CDPSpecs, ProtocolSpec


def download_specs(destination: Path) -> CDPSpecs:
    destination.mkdir(parents=True, exist_ok=True)

    return CDPSpecs(
        browser=_fetch("browser_protocol.json", destination),
        js=_fetch("js_protocol.json", destination),
    )


_BASE_URL = (
    "https://raw.githubusercontent.com/"
    "ChromeDevTools/devtools-protocol/refs/heads/master/json"
)


def _fetch(filename: str, destination: Path) -> ProtocolSpec:
    with urlopen(f"{_BASE_URL}/{filename}", timeout=30) as response:
        data = json.load(response)

    (destination / filename).write_text(
        f"{json.dumps(data, indent=2)}\n", encoding="utf-8"
    )
    return ProtocolSpec.model_validate(data)
