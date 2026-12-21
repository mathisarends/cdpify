import ast
import subprocess
import sys
import tomllib
from importlib.util import resolve_name
from pathlib import Path

_PROJECT_ROOT = Path(__file__).parents[1]
_PACKAGE_ROOT = _PROJECT_ROOT / "cdpify"
_GENERATOR_ONLY_PACKAGES = {"jinja2", "pydantic", "ruff"}
_OPTIONAL_TRANSPORT_PACKAGES = {"websockets"}
_OPTIONAL_ORJSON_PACKAGES = {"orjson"}


def test_generator_dependencies_are_optional() -> None:
    with (_PROJECT_ROOT / "pyproject.toml").open("rb") as pyproject_file:
        project = tomllib.load(pyproject_file)["project"]

    runtime_dependencies = {
        dependency.split("[", 1)[0].split(">", 1)[0].split("=", 1)[0]
        for dependency in project["dependencies"]
    }
    generator_dependencies = {
        dependency.split("[", 1)[0].split(">", 1)[0].split("=", 1)[0]
        for dependency in project["optional-dependencies"]["generator"]
    }

    assert runtime_dependencies.isdisjoint(_GENERATOR_ONLY_PACKAGES)
    assert _GENERATOR_ONLY_PACKAGES <= generator_dependencies


def test_websocket_dependency_is_optional() -> None:
    with (_PROJECT_ROOT / "pyproject.toml").open("rb") as pyproject_file:
        project = tomllib.load(pyproject_file)["project"]

    runtime_dependencies = {
        dependency.split("[", 1)[0].split(">", 1)[0].split("=", 1)[0]
        for dependency in project["dependencies"]
    }
    websocket_dependencies = {
        dependency.split("[", 1)[0].split(">", 1)[0].split("=", 1)[0]
        for dependency in project["optional-dependencies"]["websocket"]
    }

    assert runtime_dependencies.isdisjoint(_OPTIONAL_TRANSPORT_PACKAGES)
    assert _OPTIONAL_TRANSPORT_PACKAGES <= websocket_dependencies


def test_runtime_does_not_import_generator_code_or_dependencies() -> None:
    violations: list[str] = []

    for source_path in _PACKAGE_ROOT.rglob("*.py"):
        if "generator" in source_path.relative_to(_PACKAGE_ROOT).parts:
            continue

        for imported_name in _imported_names(source_path):
            top_level_name = imported_name.split(".", 1)[0]
            if imported_name.startswith("cdpify.generator") or (
                top_level_name in _GENERATOR_ONLY_PACKAGES
            ):
                relative_path = source_path.relative_to(_PROJECT_ROOT)
                violations.append(f"{relative_path}: {imported_name}")

    assert violations == []


def test_orjson_dependency_is_optional() -> None:
    with (_PROJECT_ROOT / "pyproject.toml").open("rb") as pyproject_file:
        project = tomllib.load(pyproject_file)["project"]

    assert project["dependencies"] == []
    assert any(
        dependency.startswith("orjson>=")
        for dependency in project["optional-dependencies"]["orjson"]
    )


def test_optional_websocket_dependency_is_isolated_to_its_transport() -> None:
    violations: list[str] = []

    for source_path in _PACKAGE_ROOT.rglob("*.py"):
        relative_package_path = source_path.relative_to(_PACKAGE_ROOT)
        if relative_package_path.parent == Path("transports"):
            continue

        for imported_name in _imported_names(source_path):
            if imported_name.split(".", 1)[0] in (
                _OPTIONAL_TRANSPORT_PACKAGES | _OPTIONAL_ORJSON_PACKAGES
            ):
                relative_path = source_path.relative_to(_PROJECT_ROOT)
                violations.append(f"{relative_path}: {imported_name}")

    assert violations == []


def test_core_package_imports_without_optional_dependencies() -> None:
    optional_packages = (
        _GENERATOR_ONLY_PACKAGES
        | _OPTIONAL_TRANSPORT_PACKAGES
        | _OPTIONAL_ORJSON_PACKAGES
    )
    blocked_modules = "; ".join(
        f"sys.modules[{package!r}] = None" for package in sorted(optional_packages)
    )
    imported = subprocess.run(
        [
            sys.executable,
            "-c",
            f"import sys; {blocked_modules}; from cdpify import CdpConnection; "
            "print(CdpConnection.__name__)",
        ],
        cwd=_PROJECT_ROOT,
        timeout=30,
        check=True,
        capture_output=True,
        text=True,
    )

    assert imported.stdout.strip() == "CdpConnection"


def test_default_transport_has_actionable_optional_dependency_error() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.modules['websockets'] = None; "
            "from cdpify import CdpConnection; CdpConnection('ws://example')",
        ],
        cwd=_PROJECT_ROOT,
        timeout=30,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert result.stderr.rstrip().endswith(
        "cdpify.error.CdpMissingExtraError: "
        "The default WebSocket transport requires cdpify[websocket]"
    )


def _imported_names(source_path: Path) -> set[str]:
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    package = ".".join(source_path.parent.relative_to(_PROJECT_ROOT).parts)
    imported_names: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            imported_names.add(module)
            imported_names.update(f"{module}.{alias.name}" for alias in node.names)

    return imported_names
