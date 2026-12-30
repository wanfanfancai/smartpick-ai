"""Keep business packages acyclic. Only backend.main composes the application."""

import ast
from graphlib import TopologicalSorter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "backend"
DEPENDENCIES = {
    "core": set(),
    "integrations": {"core"},
    "knowledge": {"core"},
    "visits": {"core"},
    "advisor": {"core", "knowledge", "visits"},
    "store": {"core", "knowledge", "advisor"},
}


def test_package_boundaries():
    graph = TopologicalSorter()
    for path in ROOT.rglob("*.py"):
        relative = path.relative_to(ROOT)
        if len(relative.parts) == 1:
            continue
        package = relative.parts[0]
        module = "backend." + ".".join(relative.with_suffix("").parts)
        allowed = DEPENDENCIES[package] | {package}
        for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
            if isinstance(node, ast.ImportFrom):
                assert not node.level, f"{path}:{node.lineno} use absolute imports"
                names = [node.module]
                if node.module in {"backend." + key for key in DEPENDENCIES}:
                    names += [node.module + "." + alias.name for alias in node.names]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            for name in names:
                if name == "backend" or name.startswith("backend."):
                    graph.add(module, name)
                    assert name.partition(".")[2].split(".")[0] in allowed, (
                        f"{path}:{node.lineno} imports {name}"
                    )

    graph.prepare()  # raises CycleError, including for imports inside a single package


def test_advisor_boundaries():
    for path in (ROOT / "advisor").rglob("*.py"):
        tree = ast.parse(path.read_text("utf8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if path.name in {
                    "turns.py",
                    "chat_repository.py",
                    "planning.py",
                    "tools.py",
                    "advice.py",
                    "advisor.py",
                }:
                    assert not node.module.startswith("fastapi"), path
                if path.name == "conversations.py":
                    assert not {a.name for a in node.names} & {"db", "rows", "query"}, path


def test_gateway_owns_transport():
    for path in ROOT.rglob("*.py"):
        if path == ROOT / "core" / "model_client.py":
            continue
        for node in ast.walk(ast.parse(path.read_text("utf8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert node.value not in {"/chat/completions", "/embeddings"}, path
                if node.value == "Bearer ":
                    assert path == ROOT / "integrations" / "retail.py", path
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                if node.value.id == "model_client":
                    assert node.attr in {"complete", "embeddings", "stream", "enabled"}, path
