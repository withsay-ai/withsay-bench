"""R6: the strong rule and the truth oracle import neither the product nor each other. Read by parsing."""

import ast
from pathlib import Path

import pytest

BENCH = Path(__file__).parents[2]
BANNED = {
    "rule": ("withsay", "wsbench.oracle", "wsbench.gen", "wsbench.arms"),
    "oracle": ("withsay", "wsbench.rule", "wsbench.arms", "wsbench.gen"),
}


def imported(path: Path, root: Path):
    package = list(path.relative_to(root).parent.parts)
    for node in ast.walk(ast.parse(path.read_text("utf-8"), str(path))):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            module = ".".join(base + ([node.module] if node.module else []))
            yield from (f"{module}.{a.name}" for a in node.names)


def violations(root: Path, part: str):
    return [
        f"{path.relative_to(root)}: {name}"
        for path in sorted((root / "wsbench" / part).rglob("*.py"))
        for name in imported(path, root)
        if any(name == b or name.startswith(b + ".") for b in BANNED[part])
    ]


@pytest.mark.parametrize("part", BANNED)
def test_independent(part):
    assert violations(BENCH, part) == []


def test_checker_sees_every_import_form(tmp_path):
    pkg = tmp_path / "wsbench" / "rule" / "deep"
    pkg.mkdir(parents=True)
    (pkg / "bad.py").write_text(
        "import withsay.client\nfrom wsbench import oracle\nfrom ...gen import actions\n"
        "def f():\n    from .. import x\n    from wsbench.arms import build_action\n"
        "from wsbench import schema, store\nimport withsayer\n"
    )
    assert [v.split(": ")[1] for v in violations(tmp_path, "rule")] == [
        "withsay.client", "wsbench.oracle", "wsbench.gen.actions", "wsbench.arms.build_action",
    ]  # fmt: skip
