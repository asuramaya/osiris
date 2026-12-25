"""scripts/e2e_newcomer.py is run by hand (it installs for real on its own ports and takes about
a minute; never from the test suite, two runs would fight over the install's ports). The suite
only keeps it from rotting: it must import, and every step its docstring promises must exist."""
from __future__ import annotations

import ast
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "e2e_newcomer.py"


def test_the_script_parses_and_runs_every_promised_step() -> None:
    tree = ast.parse(SCRIPT.read_text())
    doc = ast.get_docstring(tree) or ""
    promised = [ln for ln in doc.splitlines() if ln.strip()[:2].rstrip(".").isdigit()]
    ran = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
           and getattr(n.func, "id", "") == "step"]
    assert len(promised) == len(ran) == 9


def test_it_imports_where_the_demo_does() -> None:
    sys.path.insert(0, str(SCRIPT.parent))
    try:
        import e2e_newcomer  # noqa: F401
    finally:
        sys.path.remove(str(SCRIPT.parent))
