import subprocess
from pathlib import Path

from .errors import GenerationError

_ISOLATED_SETTINGS = ("--isolated", "--target-version", "py312")


def format_python_tree(directory: Path) -> None:
    _run_ruff(directory, "format")
    _run_ruff(directory, "check", "--select", "E,W,F,I,RUF100", "--fix")


def _run_ruff(directory: Path, *arguments: str) -> None:
    command = ["ruff", *arguments, *_ISOLATED_SETTINGS, str(directory)]

    try:
        subprocess.run(command, capture_output=True, text=True, check=True)
    except FileNotFoundError as error:
        raise GenerationError(
            "Ruff is required for generation; install cdpify[generator]"
        ) from error
    except subprocess.CalledProcessError as error:
        details = (error.stderr or error.stdout).strip()
        raise GenerationError(f"{' '.join(command)} failed:\n{details}") from error
