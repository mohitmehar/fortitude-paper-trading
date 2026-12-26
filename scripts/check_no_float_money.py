"""R10, the static half: no ``float`` anywhere money is decided.

Rupees are integer paise and contract maths is ``Decimal``. A single ``float``
in the sizing path turns "most you can lose" into a number that is nearly right,
which is the worst kind of wrong for a figure a trader acts on.

ruff cannot express "no float in these modules", so this walks the AST of the
guarded modules and rejects:

- a call to ``float(...)``
- a float literal (``0.5``), including inside f-strings and collections
- an annotation of ``float``, ``list[float]``, ``dict[str, float]`` and so on

Guarded: ``fortitude_core.money``, ``fortitude_core.contracts``,
``fortitude_engine.risk``, ``fortitude_engine.orders``,
``fortitude_engine.costs``, ``fortitude_engine.paper``.

    python scripts/check_no_float_money.py [--root PATH]

Exits 1 with file:line for every hit.
"""

from __future__ import annotations

import argparse
import ast
import sys
from collections.abc import Iterator
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# Paths, relative to the repo root, where money is decided rather than displayed.
GUARDED = (
    "packages/core-py/fortitude_core/money.py",
    "packages/core-py/fortitude_core/contracts.py",
    "services/engine/fortitude_engine/risk",
    "services/engine/fortitude_engine/orders",
    "services/engine/fortitude_engine/costs",
    "services/engine/fortitude_engine/paper",
)

# `float` is legitimate for things that are not money: a timeout, a ratio used
# only for a log line, a seconds-since. Where that happens, the line carries
# this marker and says why.
ALLOW_MARKER = "# allow-float:"


def guarded_files(root: Path) -> Iterator[Path]:
    for entry in GUARDED:
        path = root / entry
        if path.is_file():
            yield path
        elif path.is_dir():
            yield from sorted(p for p in path.rglob("*.py") if "__pycache__" not in p.parts)


class FloatFinder(ast.NodeVisitor):
    def __init__(self, path: Path, source: str) -> None:
        self.path = path
        self.lines = source.splitlines()
        self.hits: list[tuple[int, str]] = []

    def _allowed(self, lineno: int) -> bool:
        index = lineno - 1
        return 0 <= index < len(self.lines) and ALLOW_MARKER in self.lines[index]

    def _record(self, lineno: int, what: str) -> None:
        if not self._allowed(lineno):
            self.hits.append((lineno, what))

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name) and node.func.id == "float":
            self._record(node.lineno, "float(...) call")
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        # bool is a subclass of int, not float; complex is not money either way.
        if isinstance(node.value, float):
            self._record(node.lineno, f"float literal {node.value!r}")
        self.generic_visit(node)

    def _check_annotation(self, annotation: ast.expr | None) -> None:
        if annotation is None:
            return
        for node in ast.walk(annotation):
            if isinstance(node, ast.Name) and node.id == "float":
                self._record(node.lineno, "float annotation")
            elif isinstance(node, ast.Constant) and node.value == "float":
                self._record(node.lineno, "float annotation (string form)")

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._check_annotation(node.annotation)
        self.generic_visit(node)

    def visit_arg(self, node: ast.arg) -> None:
        self._check_annotation(node.annotation)
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._check_annotation(node.returns)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._check_annotation(node.returns)
        self.generic_visit(node)


def check(root: Path) -> list[str]:
    problems: list[str] = []
    for path in guarded_files(root):
        source = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(source, filename=str(path))
        except SyntaxError as error:  # a broken file is ruff's problem, not ours
            problems.append(f"{path.relative_to(root).as_posix()}: could not parse ({error})")
            continue
        finder = FloatFinder(path, source)
        finder.visit(tree)
        rel = path.relative_to(root).as_posix()
        problems += [f"{rel}:{lineno}: {what}" for lineno, what in finder.hits]
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="R10: no float in the money path.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)

    problems = check(args.root)
    if problems:
        print("check_no_float_money: rupees are integer paise and contract maths is Decimal (R10).")
        print("")
        for line in problems:
            print(f"  - {line}")
        print("")
        print(f"If a value genuinely is not money, mark the line '{ALLOW_MARKER} <why>'.")
        return 1
    print("check_no_float_money: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
