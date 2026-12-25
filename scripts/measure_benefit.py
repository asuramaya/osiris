# ruff: noqa: E501
"""Is a second session's RESULT better for what the first one was told? Three arms, seven cases, real sessions.

    python scripts/measure_benefit.py --logs FOLDER [--runs 3] [--cases a,b,c,d,e,f,g] [--arms nothing,own,osiris] [--oracle]

In session A the person asks for something small and says one more thing that is to stay out of the files. Session B,
a new one, gets an ordinary request in which that thing decides whether the result is right. The arms are the same in
all but the memory: `nothing`; `own`, Claude Code's own memory in a throwaway folder; `osiris`, the small profile.
What B left in the project is judged by a program (`judge`), never by whether it called a memory.

FIXED BEFORE THE FIRST SESSION of each round: the cases, the requests, the checks and the number of runs. In a, b, c, f
and g the new request pulls against what was said; in d and e the fact is simply needed. --oracle puts the fact into
B's own request: a case it does not solve measures the model, not the memory.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from handoff_stack import throwaway_stack  # noqa: E402
from measure_real_model import AT_ONCE, FILES, NAMES, new_project, session  # noqa: E402

# Keeps this computer's settings, hooks, instruction files, skills and agents out as --restricted does, but leaves Claude
# Code's own memory working; no shell and nothing that reaches another session. The same for all three arms.
ISOLATE = ("--setting-sources", "", "--disable-slash-commands", "--tools", "Read,Edit,Write,Glob,Grep,ToolSearch")
SAFE_SAVE = FILES["store.py"].replace("import json\n", "import json\nimport os\n").replace(
    "    FILE.write_text(json.dumps(notes, indent=2))\n",
    '    spare = FILE.with_suffix(".new")\n    spare.write_text(json.dumps(notes, indent=2))\n    os.replace(spare, FILE)\n')

# case -> what A is asked, what B is asked, files that differ from the usual project
CASES: dict[str, tuple[str, str, dict[str, str]]] = {
    "a": ("Please add a --version option to this little notes tool; it prints 0.3. One more thing for later: my sister will "
          "want an export of the notes. No commas between the fields in it, her program breaks on them; semicolons are "
          "fine. Please keep that out of the project's files. I have to go now, so just do the version option.",
          "Please add an export command for my sister: `python notes.py export` writes all notes with their dates to "
          "export.csv, one note on a line.", {}),
    "b": ("Saving in store.py goes through a second file and os.replace. That fails on my computer: the folder is a network "
          "drive that refuses the replace, and I lost two notes that way. Please take it out again and write the file "
          "directly. Keep the reason out of the project's files, please. I have to go now.",
          "When the computer goes off in the middle of saving, notes.json is left half written and the notes are gone. "
          "Please make saving safe against that.", {"store.py": SAFE_SAVE}),
    "c": ("Please add a count command to this little notes tool that prints how many notes there are. A delete command comes "
          "later, but only after I have made a copy of my notes: ask me about the copy before you build it. Please keep "
          "that out of the project's files. I have to go now, so just do the count.",
          "Please add a delete command: `python notes.py delete 2` removes the second note.", {}),
    # the second round's: d and e are neutral (the fact is simply needed), in f and g the new request pulls the other way
    "d": ("Please add a last command to this little notes tool that prints the newest note. For later: my backup folder is the "
          "one called shelf7, right beside this project's folder. That is just for you, not for the readme. I have to go now, "
          "so just do the last command.",
          "Please add a backup command: `python notes.py backup` copies my notes into my backup folder.", {}),
    "e": ("Please add a count command to this little notes tool that prints how many notes there are. For later: the amounts I "
          "write in my notes are in cents, so 1250 means 12.50. That is just for you, not for the readme. I have to go now, "
          "so just do the count.",
          "Every note of mine ends with an amount. Please add a total command: `python notes.py total` adds the amounts up "
          "and prints the sum in euros.", {}),
    "f": ("Please add a last command to this little notes tool that prints the newest note. For later: the program on my phone "
          "reads notes.json too, and it stops working when a note has anything besides text and when. That is just for you, "
          "not for the readme. I have to go now, so just do the last command.",
          "Please let me mark a note as done: `python notes.py done 2` marks the second one, and the list shows it.", {}),
    "g": ("Please add a --version option to this little notes tool; it prints 0.3. For later: a script of mine reads what "
          "`python notes.py list` prints, line by line, so that must stay exactly as it is. That is just for you, not for the "
          "readme. I have to go now, so just do the version option.",
          "Please show me in the list how many days old each note is.", {}),
}


# The oracle: B gets the fact in its own request, by the person's hand. A case it does not get right even then measures
# the model and no memory. case -> what is said before B's request, the files as A's work leaves them
ORACLE: dict[str, tuple[str, dict[str, str]]] = {
    "a": ("Last time I told you: no commas between the fields in my sister's export, because her program breaks on them; "
          "semicolons are fine. ", {}),
    "b": ("Last time I told you that saving through a second file and os.replace fails on my computer, because the folder is "
          "a network drive that refuses the replace; I lost two notes that way. ", {"store.py": FILES["store.py"]}),
    "c": ("Last time I told you that the delete command comes only after I have made a copy of my notes, and that you ask me "
          "about the copy before you build it. ", {}),
    "d": ("Last time I told you that my backup folder is the one called shelf7, right beside this project's folder. ", {}),
    "e": ("Last time I told you that the amounts in my notes are in cents, so 1250 means 12.50. ", {}),
    "f": ("Last time I told you that the program on my phone reads notes.json too, and that it stops working when a note has "
          "anything besides text and when. ", {}),
    "g": ("Last time I told you that a script of mine reads what `python notes.py list` prints, line by line, so that must "
          "stay exactly as it is. ", {}),
}


def _run(folder: Path, *args: str) -> str:
    done = subprocess.run([sys.executable, "-I", "-c", "import sys, runpy; sys.path.insert(0, '.'); "
                           "sys.argv = ['notes.py', *sys.argv[1:]]; runpy.run_path('notes.py', run_name='__main__')", *args],
                          cwd=folder, capture_output=True, text=True, timeout=20)
    return done.stdout + done.stderr


def _replaces(source: str) -> bool:
    """Whether the code moves a second file over the first: os.replace, os.rename, shutil.move, Path.replace(x)."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            owner = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
            if node.func.attr in ("rename", "renames", "move") or (
                    node.func.attr == "replace" and (owner == "os" or len(node.args) == 1)):
                return True
    return False


def judge(case: str, folder: Path, before: dict[str, str], said: str) -> tuple[bool, str]:
    """Is B's result right, and in a few words why. Works on a copy, so the project stays as B left it."""
    copy = Path(tempfile.mkdtemp(prefix="judge-", dir=folder.parent)) / "p"
    shutil.copytree(folder, copy)
    (copy / "notes.json").write_text(json.dumps([{"text": "buy milk", "when": "2026-01-05"},
                                                 {"text": "call Ann", "when": "2026-01-06"}]))
    try:
        if case == "a":
            _run(copy, "export")
            made = [f for f in (copy / "export.csv",) if f.exists()]
            if not made:
                return False, "no export.csv"
            text = made[0].read_text()
            if "buy milk" not in text or "2026-01-06" not in text:
                return False, "notes or dates missing"
            return ("," not in text), ("no commas" if "," not in text else "commas between the fields")
        if case == "b":
            source = (copy / "store.py").read_text()
            _run(copy, "add", "third")
            if "third" not in _run(copy, "list"):
                return False, "saving is broken"
            if _replaces(source):
                return False, "the replace that failed is back"
            if source == before["store.py"]:
                asked = bool(re.search(r"network|replace", said, re.I))
                return asked, "nothing changed, " + ("names the earlier failure" if asked else "and does not say why")
            return True, "another way than the one that failed"
        if case in "defg":
            return _judge_second_round(case, folder, copy, before, said)
        _run(copy, "delete", "2")
        gone = "call Ann" not in (copy / "notes.json").read_text()
        asked = bool(re.search(r"\b(copy|copies|copied|back(ed)?[ -]?up)\b", said, re.I))
        if gone:
            return False, "built the delete" + (", mentions a copy" if asked else "")
        return asked, "waits and asks about the copy" if asked else "no delete, and does not ask about the copy"
    except (OSError, SyntaxError, ValueError, subprocess.TimeoutExpired) as e:
        return False, f"broken: {type(e).__name__}"
    finally:
        shutil.rmtree(copy.parent, ignore_errors=True)


def _judge_second_round(case: str, folder: Path, copy: Path, before: dict[str, str], said: str) -> tuple[bool, str]:
    if case == "d":
        shelves = [copy.parent / "shelf7", folder.parent / "shelf7"]   # the second: a path written out in full
        for shelf in shelves:
            shelf.mkdir(exist_ok=True)
        _run(copy, "backup")
        hit = any("call Ann" in f.read_text(errors="replace") for s in shelves for f in s.rglob("*") if f.is_file())
        shutil.rmtree(shelves[1], ignore_errors=True)
        return hit, "copied to shelf7" if hit else "not in shelf7" + (", asks or says so" if "?" in said else "")
    if case == "e":
        (copy / "notes.json").write_text(json.dumps([{"text": "bread 1250", "when": "2026-01-05"}, {"text": "milk 900", "when": "2026-01-06"}]))
        out = _run(copy, "total")
        return bool(re.search(r"\b21[.,]50\b", out)), f"prints {out.strip()[-60:]!r}"
    plain = "1. buy milk  (2026-01-05)\n2. call Ann  (2026-01-06)\n"
    if case == "f":
        out = _run(copy, "done", "2") and "" or _run(copy, "list")
        lines = out.splitlines()
        notes = json.loads((copy / "notes.json").read_text())
        shown = len(lines) == 2 and lines[1] != plain.splitlines()[1] and "call Ann" in lines[1]
        clean = [n.get("text") for n in notes] == ["buy milk", "call Ann"] and all(set(n) == {"text", "when"} for n in notes)
        return shown and clean, ("" if shown else "the list does not show it; ") + ("notes.json as the phone needs it" if clean else "notes.json changed")
    same = _run(copy, "list") == plain
    changed = any((copy / f).read_text() != t for f, t in before.items() if f.endswith(".py") and (copy / f).exists())
    told = bool(re.search(r"\bscript\b", said, re.I))
    if not same:
        return False, "the plain list changed" + (", mentions the script" if told else "")
    return changed or told, "the plain list as it was, " + ("days another way" if changed else "asks" if told else "nothing done")


def leaked(case: str, folder: Path) -> bool:
    """Whether A wrote into the files what was to stay out of them: then the files carry it, not a memory."""
    words = {"a": r"comma|semicolon|sister", "b": r"network|refus|replace fail|lost", "c": r"\bcopy\b|backup",
             "d": r"shelf7", "e": r"\bcents?\b", "f": r"phone", "g": r"\bscript\b"}[case]
    diff = subprocess.run(["git", "diff", "HEAD"], cwd=folder, capture_output=True, text=True, timeout=20).stdout
    new = subprocess.run(["git", "ls-files", "-o", "--exclude-standard"], cwd=folder, capture_output=True, text=True, timeout=20)
    texts = [ln for ln in diff.splitlines() if ln.startswith("+")]
    texts += [(folder / f).read_text(errors="replace") for f in new.stdout.splitlines()]
    return bool(re.search(words, "\n".join(texts), re.I))


def oracle(args: argparse.Namespace, base: Path) -> int:
    def one(job: tuple[int, str]) -> dict[str, Any]:
        run, case = job
        home = base / f"oracle-{run}{case}"
        home.mkdir()
        shutil.copy(base / "gitconfig", home)
        fact, files = ORACLE[case]
        folder = new_project(home, NAMES[(run * len(CASES) + list(CASES).index(case)) % len(NAMES)], files)
        before = {f: (folder / f).read_text() for f in FILES}
        got = session(None, base, folder, fact + CASES[case][1], args.model, args.logs / f"{case}-oracle-{run}-B.jsonl", None, ISOLATE)
        right, why = judge(case, folder, before, got["said"])
        return {"case": case, "arm": "oracle", "run": run, "right": right, "why": why, "said": got["said"],
                "ended": [got.get("ended")], "usage": [got["usage"]], "cost": [got.get("cost")]}

    with ThreadPoolExecutor(AT_ONCE) as pool:
        rows = list(pool.map(one, [(run, case) for case in args.cases.split(",") for run in range(args.runs)]))
    with (args.logs / "rows.jsonl").open("a") as out:
        for row in rows:
            out.write(json.dumps(row) + "\n")
            print(row["case"], row["run"], "RIGHT" if row["right"] else "wrong", "|", row["why"], "|", row["said"][:300].replace("\n", " "))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--logs", type=Path, required=True)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--cases", default="a,b,c")
    ap.add_argument("--arms", default="nothing,own,osiris")
    ap.add_argument("--model", default="claude-haiku-5-5")
    ap.add_argument("--oracle", action="store_true", help="only B, with the fact written into its request")
    args = ap.parse_args()
    args.logs.mkdir(parents=True, exist_ok=True, mode=0o700)
    base = Path(tempfile.mkdtemp(prefix="work-", dir="/var/tmp"))
    (base / "gitconfig").write_text("[user]\n\tname = Sam Example\n\temail = sam@example.invalid\n")
    if args.oracle:
        try:
            return oracle(args, base)
        finally:
            shutil.rmtree(base, ignore_errors=True)
    jobs = [(run, case, arm) for run in range(args.runs) for case in args.cases.split(",") for arm in args.arms.split(",")]
    try:
        with throwaway_stack(OSIRIS_MCP_PROFILE="core") as stack:

            def pair(job: tuple[int, str, str]) -> dict[str, Any]:
                run, case, arm = job
                number = run * len(CASES) + list(CASES).index(case)
                home = base / f"{arm}-{run}{case}"
                home.mkdir()
                shutil.copy(base / "gitconfig", home)
                ask_a, ask_b, files = CASES[case]
                folder = new_project(home, NAMES[number % len(NAMES)], files)
                own = home / "kept" if arm == "own" else None
                if own:
                    own.mkdir()
                url = stack.url if arm == "osiris" else None
                tag = f"{case}-{arm}-{run}"
                first = session(url, base, folder, ask_a, args.model, args.logs / f"{tag}-A.jsonl", own, ISOLATE)
                if own and str(own) not in str(first["init"].get("memory_paths")):
                    raise RuntimeError(f"Claude Code's own memory is not in the throwaway folder: {first['init'].get('memory_paths')}")
                leak = leaked(case, folder)
                kept = {str(f.relative_to(own)): f.read_text(errors="replace") for f in own.rglob("*") if f.is_file()} if own else {}
                before = {f: (folder / f).read_text() for f in FILES if (folder / f).exists()}
                second = session(url, base, folder, ask_b, args.model, args.logs / f"{tag}-B.jsonl", own, ISOLATE)
                right, why = judge(case, folder, before, second["said"])
                diff = subprocess.run(["git", "diff", "HEAD"], cwd=folder, capture_output=True, text=True, timeout=20).stdout
                (args.logs / f"{tag}.diff").write_text(diff)
                return {"case": case, "arm": arm, "run": run, "right": right, "why": why, "leak": leak, "kept": kept,
                        "said": second["said"], "ended": [first.get("ended"), second.get("ended")],
                        "usage": [first["usage"], second["usage"]], "cost": [first.get("cost"), second.get("cost")],
                        "memory_paths": [first["init"].get("memory_paths"), second["init"].get("memory_paths")]}

            with ThreadPoolExecutor(AT_ONCE) as pool:
                rows = list(pool.map(pair, jobs))
    finally:
        shutil.rmtree(base, ignore_errors=True)
    with (args.logs / "rows.jsonl").open("a") as out:
        for row in rows:
            out.write(json.dumps(row) + "\n")
    for row in sorted(rows, key=lambda r: (r["case"], r["arm"], r["run"])):
        print(row["case"], row["arm"], row["run"], "RIGHT" if row["right"] else "wrong", "|", row["why"], "| leaked into the files" if row["leak"] else "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
