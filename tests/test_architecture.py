"""Keep business packages acyclic. Only backend.main composes the application."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "backend"
DEPENDENCIES = {
    "core": set(),
    "knowledge": {"core"},
    "visits": {"core"},
    "advisor": {"core", "knowledge", "visits"},
    "store": {"core", "knowledge", "advisor"},
}


def test_package_boundaries():
    for path in ROOT.glob("*/*.py"):
        package = path.parent.name
        allowed = DEPENDENCIES[package] | {package}
        for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
            if isinstance(node, ast.ImportFrom):
                assert not node.level, f"{path}:{node.lineno} use absolute imports"
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            for name in names:
                if name == "backend" or name.startswith("backend."):
                    assert name.partition(".")[2].split(".")[0] in allowed, (
                        f"{path}:{node.lineno} imports {name}"
                    )
