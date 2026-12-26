"""R10 for the lab: no ``float`` anywhere the backtester, gate or indicators do money maths.

scripts/check_no_float_money.py guards a fixed list of paths that predates this
module; this test applies the same rule to the lab, the scanner's figures and the
indicator library without touching that script.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
GUARDED = [
    ROOT / "services/worker/fortitude_worker/lab",
    ROOT / "services/worker/fortitude_worker/scanner/venues.py",
    ROOT / "services/worker/fortitude_worker/scanner/evidence.py",
    ROOT / "packages/indicators-py/fortitude_indicators",
]


def _files() -> list[Path]:
    out: list[Path] = []
    for entry in GUARDED:
        out += sorted(entry.rglob("*.py")) if entry.is_dir() else [entry]
    return out


def test_no_float_in_the_money_path() -> None:
    hits: list[str] = []
    for path in _files():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            where = f"{path.relative_to(ROOT)}:{getattr(node, 'lineno', 0)}"
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "float":
                hits.append(f"{where} float(...)")
            elif isinstance(node, ast.Constant) and isinstance(node.value, float):
                hits.append(f"{where} float literal {node.value!r}")
            elif isinstance(node, ast.Name) and node.id == "float":
                hits.append(f"{where} float annotation")
    assert hits == []
    assert len(_files()) >= 12  # the guard is looking at something
