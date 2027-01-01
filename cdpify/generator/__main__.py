import argparse
from collections.abc import Sequence
from pathlib import Path

from .downloader import download_specs
from .generator import generate_domains

_PROJECT_ROOT = Path(__file__).parents[2]
_DEFAULT_SPEC_DIR = _PROJECT_ROOT / "specs"
_DEFAULT_OUTPUT_DIR = Path(__file__).parent.parent / "domains"


# smelt: ignore[visibility/prefer-private-symbol] -- The tests call it as the command line entry point.
def main(argv: Sequence[str] | None = None) -> None:
    parser = _create_parser()
    args = parser.parse_args(argv)

    print(f"Downloading CDP specifications to {args.spec_dir}...")
    specs = download_specs(args.spec_dir)

    domains = specs.all_domains
    print(f"Generating {len(domains)} CDP domains in {args.output_dir}...")
    generate_domains(domains, args.output_dir)
    print("Generation complete.")


def _create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate the typed CDP client.")
    parser.add_argument(
        "--spec-dir",
        type=Path,
        default=_DEFAULT_SPEC_DIR,
        help=f"directory for downloaded specifications (default: {_DEFAULT_SPEC_DIR})",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=_DEFAULT_OUTPUT_DIR,
        help=f"directory for generated modules (default: {_DEFAULT_OUTPUT_DIR})",
    )
    return parser


if __name__ == "__main__":
    main()
