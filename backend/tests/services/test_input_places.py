"""V2 (27 Dec): the Recalculation inputs box is off the page, so no sentence the server sends may point at it."""

from __future__ import annotations

import ast
from pathlib import Path

SERVICES = Path(__file__).resolve().parents[2] / "app" / "services"


def _sentences(path: Path) -> list[str]:
    """Every string of a module but its docstrings, adjacent pieces joined."""

    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            out.append(node.value)
        elif isinstance(node, ast.JoinedStr):
            out.append("".join(str(v.value) if isinstance(v, ast.Constant) else "{}" for v in node.values))
    return out


def test_no_served_sentence_names_the_removed_recalculation_inputs_box() -> None:
    named = [(path.name, text) for path in sorted(SERVICES.rglob("*.py")) for text in _sentences(path)
             if "recalculation inputs" in text.lower()]
    assert named == []
