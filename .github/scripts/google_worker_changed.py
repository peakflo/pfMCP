"""Decide whether a pfMCP change needs the private Google worker refreshed.

The Google worker runs this repository's image as a second container
(`python -m src.servers.google_worker`). This prints `true` when a changed
file is in that entry point's import closure or in the image build inputs,
and `false` otherwise.

Usage: git diff --name-only BASE HEAD | python google_worker_changed.py
"""

import ast
import sys
from pathlib import Path

ENTRY = "src.servers.google_worker"

# Files that change the image or the Python environment for every module.
# This script is listed so that changing the rules re-syncs the worker.
ALWAYS = frozenset(
    {
        "Dockerfile",
        ".dockerignore",
        "requirements.txt",
        ".github/scripts/google_worker_changed.py",
    }
)


def _module_file(root: Path, module: str):
    base = root.joinpath(*module.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _imports(path: Path, module: str, is_package: bool):
    tree = ast.parse(path.read_text(), filename=str(path))
    package = module if is_package else module.rpartition(".")[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = package.split(".")
                parts = parts[: len(parts) - node.level + 1]
                base = ".".join(parts + ([node.module] if node.module else []))
            else:
                base = node.module or ""
            yield base
            # `from src.x import y` may import the submodule src.x.y.
            for alias in node.names:
                yield f"{base}.{alias.name}"


def closure(root: Path, entry: str = ENTRY) -> set[str]:
    """Return the repository-relative files the entry point loads."""
    seen: set[str] = set()
    files: set[str] = set()
    pending = [entry]
    while pending:
        module = pending.pop()
        if module in seen or not (module == "src" or module.startswith("src.")):
            continue
        seen.add(module)
        # Importing a.b.c runs a/__init__.py and a/b/__init__.py first.
        parents = module.split(".")[:-1]
        pending.extend(".".join(parents[: i + 1]) for i in range(len(parents)))
        path = _module_file(root, module)
        if path is None:
            continue
        files.add(path.relative_to(root).as_posix())
        pending.extend(_imports(path, module, path.name == "__init__.py"))
    return files


def needs_refresh(changed: list[str], root: Path) -> bool:
    relevant = closure(root) | ALWAYS
    return any(name in relevant for name in changed)


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    changed = [line.strip() for line in sys.stdin if line.strip()]
    print("true" if needs_refresh(changed, root) else "false")


if __name__ == "__main__":
    main()
