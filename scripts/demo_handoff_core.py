# ruff: noqa: E501
"""The handoff demo against the SMALL profile of the memory server (OSIRIS_MCP_PROFILE=core, nine tools).

    python scripts/demo_handoff_core.py

The same three real sessions as demo_handoff.py (Claude Code, then Crush, then Claude Code), the same throwaway
server, but the server lists only the nine core tools, and the second and third sessions take the handoff on
with `acknowledge`, the tool the small profile adds for it. Everything else is the demo's own. Nothing real is
touched: database, server and home folder are thrown away afterwards.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import demo_handoff as base  # noqa: E402
from handoff_stack import throwaway_stack  # noqa: E402
from scripted_model import Script  # noqa: E402

CORE = {"OSIRIS_MCP_PROFILE": "core"}
# a handoff is taken on by an explicit act, by an agent of another program (--no-acknowledge leaves it out)
ACK = "--no-acknowledge" not in sys.argv
# --real-claude MODEL lets a real model play the third session (it reads the tool wording; uses the local Claude login)
REAL = sys.argv[sys.argv.index("--real-claude") + 1] if "--real-claude" in sys.argv else None


def second_session(cwd: str) -> Script:
    yield "mount", {"cwd": cwd, "model": base.CRUSH_MODEL}
    seen = json.loads((yield "orient", {}))
    handoff = base._pick(seen["recent_decisions"], "handoff", is_handoff="true")
    if list(seen)[0] != "handoff" or seen["handoff"][0]["id"] != handoff["id"]:
        raise base.DemoFailed("orient did not show the open handoff first")
    if ACK:
        yield "acknowledge", {"ref": handoff["id"]}          # take the handoff on, by its own act
    promise = base._pick(seen["open_threads"], "open promise", kind="obligation")
    choice = base._pick(seen["recent_decisions"], "decision", kind="choice")
    full = json.loads((yield "recall", {"ref": choice["id"]}))
    pattern = re.search(r"\S+YYYYMMDD\S+", full["summary"])
    if not pattern or not full.get("rationale"):
        raise base.DemoFailed("the decision arrived without its rule or its reason")
    name = pattern[0].replace("YYYYMMDD", "20260105")
    (Path(cwd) / name).write_text("id,value\n")
    yield "record_decision", {
        "summary": f"The export command writes {name} and refuses to overwrite an existing file",
        "rationale": f"Follows the naming decision, whose reason was: {full['rationale']}",
        "kind": "choice", "repo": base.PROJECT, "grounds": [choice["id"]]}
    yield "thread", {"action": "resolve", "ref": promise["id"], "because": f"it writes {name}"}
    yield "open_thread", {"summary": "Document the export command in the readme", "kind": "obligation", "repo": base.PROJECT}
    yield "record_decision", {
        "summary": f"HANDOFF: the export command writes {name}, only the readme is left",
        "rationale": "The readme should name the file pattern.", "kind": "handoff", "repo": base.PROJECT}
    return f"Picked up the promise, wrote {name}, left the readme."


def third_session(cwd: str) -> Script:
    yield "mount", {"cwd": cwd, "model": base.CLAUDE_MODEL}
    seen = json.loads((yield "orient", {}))
    newest = base._pick(seen["recent_decisions"], "handoff", is_handoff="true")
    if list(seen)[0] != "handoff" or seen["handoff"][0]["id"] != newest["id"]:
        raise base.DemoFailed("orient did not show the open handoff first")
    if ACK and "picked_up" not in json.dumps(seen):
        raise base.DemoFailed("orient did not say who took the first handoff on")
    written = re.search(r"export-\d+\.csv", newest["summary"])
    if not written:
        raise base.DemoFailed("the newest handoff is not the second session's")
    if ACK:
        yield "acknowledge", {"ref": newest["id"]}
    promise = base._pick(seen["open_threads"], "open promise", kind="obligation")
    (Path(cwd) / "README.md").write_text(f"The export command writes {written[0]}.\n")
    yield "thread", {"action": "resolve", "ref": promise["id"], "because": f"the readme names {written[0]}"}
    yield "settle", {}
    return "Closed the readme promise."


def _config_crush(stack: Any, project: Path, model: Any) -> None:
    _original(stack, project, model)
    path = project / "crush.json"
    conf = json.loads(path.read_text())
    conf["permissions"]["allowed_tools"].append("mcp_osiris_acknowledge")   # the one tool the small profile adds
    path.write_text(json.dumps(conf, indent=2))


_original = base._config_crush


def main() -> int:
    crush, claude = base.find_crush(), shutil.which("claude")
    if not crush or not claude:
        print(f"demo_handoff_core: {'crush' if not crush else 'claude'} is not installed here")
        return 2
    base.second_session, base.third_session, base._config_crush = second_session, third_session, _config_crush
    with throwaway_stack(**CORE) as stack:
        try:
            entries = base.play(stack, crush, claude, REAL)
        except Exception as exc:  # noqa: BLE001
            print(f"FAILED: {exc}")
            return 1
        print("\nWho wrote what (small profile):")
        for e in entries:
            print(f"  {e['what']:9}{e['status'] or '':9} {e['harness']} / {e['model']}: {e['summary']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
