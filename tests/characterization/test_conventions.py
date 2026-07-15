import ast
from pathlib import Path


RETAINED_TESTS = (
    Path(__file__).parents[1] / "test_cli.py",
    Path(__file__).parents[1] / "test_dry_run.py",
    Path(__file__).parents[1] / "test_integration.py",
    Path(__file__).parents[1] / "test_userbinds.py",
)


def test_retained_tests_never_silently_return():
    """The fixed retained inventory must assert or explicitly skip."""
    offenders = []
    for path in RETAINED_TESTS:
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not node.name.startswith("test_"):
                continue
            for child in ast.walk(node):
                if isinstance(child, ast.Return) and child.value is None:
                    offenders.append(f"{path.name}:{child.lineno}")

    assert offenders == [], "silent test returns: " + ", ".join(offenders)
