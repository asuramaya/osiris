"""scripts/e2e_upgrade.py is run by hand (a real install in a throwaway copy of the checkout,
about two minutes). The suite only keeps it from rotting: it must parse and run every step its
docstring promises."""
from __future__ import annotations

import ast
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "e2e_upgrade.py"


def test_the_script_parses_and_runs_a_step_per_promise() -> None:
    tree = ast.parse(SCRIPT.read_text())
    doc = ast.get_docstring(tree) or ""
    promised = [ln for ln in doc.splitlines() if ln.strip()[:2].rstrip(".").isdigit()]
    ran = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
           and getattr(n.func, "id", "") == "step"]
    assert len(promised) == 7 and len(ran) == 8      # the first step builds the throwaway copy
