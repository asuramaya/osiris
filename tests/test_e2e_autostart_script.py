"""scripts/e2e_autostart.py is run by hand: it talks to this machine's own systemd user manager
for about three minutes and must never run during a deploy. The suite only keeps it from
rotting: it must parse, run a step per promise, never call loginctl, and link its units into
the runtime folder only."""
from __future__ import annotations

import ast
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "e2e_autostart.py"


def test_the_script_parses_runs_a_step_per_promise_and_stays_off_loginctl() -> None:
    text = SCRIPT.read_text()
    tree = ast.parse(text)
    doc = ast.get_docstring(tree) or ""
    promised = [ln for ln in doc.splitlines() if ln.strip()[:2].rstrip(".").isdigit()]
    ran = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
           and getattr(n.func, "id", "") == "step"]
    assert len(promised) == 8 and len(ran) == 8
    assert '["loginctl"' not in text                     # it never calls it
    assert 'OSIRIS_NO_LINGER": "1"' in text and "OSIRIS_UNIT_DIR" in text
    assert "~/.config/systemd" in doc and '"--runtime", "disable"' in text.replace("'", '"')
