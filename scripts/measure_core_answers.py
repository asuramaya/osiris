# ruff: noqa: E501
"""What a newcomer reads back from the small profile: the size and the words of each answer.

    python scripts/measure_core_answers.py [--show] [--heavy]

One real Claude Code session, driven by a scripted model, walks the first steps against a throwaway
memory server (its own database, gone afterwards) that lists only the nine small tools. The table gives
the characters of each answer, and `--show` prints the words, so the first errors a new agent meets
can be read as that agent reads them. Never touches the real graph.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import demo_handoff as base  # noqa: E402
from handoff_stack import throwaway_stack  # noqa: E402
from scripted_model import Script, ScriptedModel  # noqa: E402

SHOW = "--show" in sys.argv
BAD = "no-such-id"


def first_session(cwd: str) -> Script:
    yield "orient", {}                                                  # before mount
    yield "record_decision", {"summary": "Use plain files for the pilot", "kind": "choice"}   # before mount
    yield "mount", {"cwd": cwd}
    yield "record_decision", {"summary": "   ", "kind": "choice"}
    yield "record_decision", {"summary": "A decision with a made-up kind", "kind": "verdict"}
    yield "record_decision", {"summary": "A decision with no kind at all"}
    yield "open_thread", {"summary": "A promise with a made-up kind", "kind": "wish"}
    yield "recall", {"ref": BAD}
    yield "thread", {"ref": BAD, "action": "resolve"}
    return "done"


def second_session(cwd: str) -> Script:
    yield "mount", {"cwd": cwd}
    yield "acknowledge", {"ref": BAD}
    first = json.loads((yield "record_decision", {
        "summary": "Use the plain files for the pilot", "kind": "choice", "rationale": "Nothing to run for one person.",
        "repo": base.PROJECT}))
    yield "acknowledge", {"ref": first["id"]}                          # a decision that is no handoff
    yield "orient", {}                                                  # the first orient: a few decisions
    yield "settle", {"decisions": [{"summary": "Stop here; the readme is next", "kind": "handoff", "repo": base.PROJECT}]}
    yield "settle", {"decisions": [{"summary": "", "kind": "choice"}, {"summary": "A second, good decision", "kind": "choice", "repo": base.PROJECT}]}
    return "done"


def heavy_session(cwd: str) -> Script:
    """A heavy project: 200 decisions with 600-character summaries, 40 open promises, 6 handoffs (kept out of the table)."""
    yield "mount", {"cwd": cwd}
    long = "The reason is long on purpose, written the way a busy agent writes it at the end of a day. " * 7
    for part in range(4):
        yield "settle", {"decisions": [{"summary": f"Heavy {part * 50 + n}: {long}"[:600], "kind": "choice", "repo": base.PROJECT} for n in range(50)]}
    yield "settle", {"threads_open": [{"summary": f"Promise {n}: {long}"[:300], "kind": "task", "repo": base.PROJECT} for n in range(40)]}
    yield "settle", {"decisions": [{"summary": f"Handoff {n}: {long}"[:600], "kind": "handoff", "repo": base.PROJECT} for n in range(6)]}
    return "done"


def third_session(cwd: str) -> Script:
    yield "mount", {"cwd": cwd}
    yield "orient", {}                                                  # 50 decisions and an open handoff
    yield "settle", {}
    return "done"


def seed_session(cwd: str) -> Script:
    """Fifty decisions in all, the way a long project piles them up (one batch, kept out of the table)."""
    yield "mount", {"cwd": cwd}
    items = [{"summary": f"Choice {n}: take option {n} for the pilot work, because the first try showed the other two were slower and harder to explain to a new person",
              "rationale": f"Reason number {n}: " + "we tried the options on a small sample and this one was the simplest to keep working. " * 3,
              "kind": "choice", "repo": base.PROJECT} for n in range(47)]
    yield "settle", {"decisions": items}
    return "done"


def collect(claude: str, heavy: bool = False) -> list[tuple[str, dict[str, Any], str]]:
    """(tool, arguments, answer) of every call of the walk, in order, from real Claude Code sessions."""
    rows: list[tuple[str, dict[str, Any], str]] = []
    with throwaway_stack(OSIRIS_MCP_PROFILE="core") as stack:
        project = stack.work / base.PROJECT
        project.mkdir()
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        model = ScriptedModel(base.CLAUDE_MODEL)
        try:
            for session in ((first_session, second_session, seed_session, third_session) if not heavy else (heavy_session, third_session)):
                model.play(lambda session=session: session(str(project)))  # type: ignore[misc]
                base.run_claude(stack, project, claude, scripted=model)
                if model.error:
                    raise RuntimeError(f"a session stopped: {model.error}")
                if session not in (seed_session, heavy_session):
                    rows += model.transcript
        finally:
            model.close()
    return rows


def main() -> int:
    claude = shutil.which("claude")
    if not claude:
        print("measure_core_answers: claude is not installed here")
        return 2
    rows = collect(claude, heavy="--heavy" in sys.argv)
    seen_orient = 0
    print(f"{'call':32} {'characters':>10}")
    for tool, args, answer in rows:
        label = tool
        if tool == "orient":
            seen_orient += 1
            label = f"orient ({['before mount', 'a few decisions', '50 decisions'][min(seen_orient - 1, 2)]})"
        print(f"{label:32} {len(answer):>10}   {'ERROR' if '\"error\"' in answer else ''}")
        if SHOW:
            print("    args:", json.dumps(args)[:200])
            print("    " + answer[:6500].replace("\n", "\n    "))
    return 0


if __name__ == "__main__":
    sys.exit(main())
