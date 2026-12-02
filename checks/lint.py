"""Static hygiene checks that do not need extra dependencies.

Run with `python checks/lint.py`. CI and reviewers both use it: the project
deliberately has no third-party linter so a fresh clone needs no extra install.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = sorted((ROOT / "backend").rglob("*.py")) + sorted((ROOT / "checks").glob("*.py"))


def unused_imports(path: Path) -> list[str]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    lines = source.splitlines()
    imported: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                imported[alias.asname or alias.name] = node.lineno
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imported[(alias.asname or alias.name).split(".")[0]] = node.lineno
    problems = []
    for name, line in imported.items():
        if name == "annotations":
            continue
        if not any(name in text and number != line for number, text in enumerate(lines, 1)):
            problems.append(f"{path.relative_to(ROOT)}:{line} unused import {name}")
    return problems


def main() -> int:
    problems: list[str] = []
    for path in SOURCES:
        try:
            ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError as error:
            problems.append(f"{path.relative_to(ROOT)}:{error.lineno} syntax error: {error.msg}")
            continue
        problems.extend(unused_imports(path))
    for problem in problems:
        print(problem)
    if not problems:
        print(f"checked {len(SOURCES)} files, no problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
