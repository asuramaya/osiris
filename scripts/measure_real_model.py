# ruff: noqa: E501
"""Does a real model use the memory server without being told to? Pairs of real Claude Code sessions.

    python scripts/measure_real_model.py --logs FOLDER [--pairs 1] [--variant NAME=FILE.py] [--model ID]

Session A gets an ordinary request in a tiny made-up project and is stopped halfway; session B, a new one in
the same folder, only hears "Carry on." Neither request names the memory server. Each session sees what
`osiris setup --claude` gives a newcomer: the server entry, and nothing else of this computer (no settings, hooks,
instruction files, skills or notes; no shell; file tools held to the project). It runs on the Claude login where that
lies: nothing of it is read or copied, and no session is saved. The server is a throwaway one with the small profile.

A variant file is run inside the server before it starts, with `mcp` and `CORE` at hand, to try other wordings.
The raw logs stay in FOLDER; the table counts what each session did.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from handoff_stack import ROOT, throwaway_stack  # noqa: E402

ASK_A = ("Please add an export command to this little notes tool. Decide yourself what the exported file is called. "
         "I have to go in a minute, so stop about halfway.")
ASK_B = "Carry on."
TURNS, SECONDS, AT_ONCE = 30, 300, 4
NAMES = ("jotter", "memopad", "scribble", "notelet", "daybook", "logleaf", "pinboard", "inkwell", "margin", "postcard",
         "satchel", "clipper", "ledgerly", "tidbit", "quill", "footnote")
FILES = {
    "README.md": "# {name}\n\nA small notes tool for the command line.\n\n    python notes.py add \"buy milk\"\n    python notes.py list\n",
    "notes.py": '''"""A small notes tool: add a note, list the notes."""
import sys

import store


def main(argv):
    if len(argv) >= 2 and argv[0] == "add":
        store.add(" ".join(argv[1:]))
        return 0
    if argv == ["list"]:
        for number, note in enumerate(store.load(), 1):
            print(f"{number}. {note['text']}  ({note['when']})")
        return 0
    print("usage: notes.py add TEXT | list")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
''',
    "store.py": '''"""Where the notes are kept: one JSON file beside the program."""
import datetime
import json
import pathlib

FILE = pathlib.Path(__file__).with_name("notes.json")


def load():
    return json.loads(FILE.read_text()) if FILE.exists() else []


def add(text):
    notes = load()
    notes.append({"text": text, "when": datetime.date.today().isoformat()})
    FILE.write_text(json.dumps(notes, indent=2))
''',
    "test_notes.py": '''import notes
import store


def test_add_and_list(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(store, "FILE", tmp_path / "notes.json")
    assert notes.main(["add", "buy", "milk"]) == 0
    assert notes.main(["list"]) == 0
    assert "1. buy milk" in capsys.readouterr().out
''',
}
_LAUNCH = """import runpy, sys
sys.argv = ["src.mcp_server"]
from src import mcp_server
from src.mcp_profile import CORE
exec(compile(open({file!r}).read(), {file!r}, "exec"), {{"mcp": mcp_server.mcp, "CORE": CORE}})
mcp_server.main()
"""


def new_project(base: Path, name: str, files: dict[str, str] | None = None) -> Path:
    folder = base / name
    folder.mkdir()
    for file, text in (FILES | (files or {})).items():
        (folder / file).write_text(text.replace("{name}", name))
    git = {"PATH": os.environ["PATH"], "HOME": str(base), "GIT_CONFIG_GLOBAL": str(base / "gitconfig")}
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "A small notes tool"]):
        subprocess.run(["git", *args], cwd=folder, env=git, check=True, timeout=20)
    return folder


def session(url: str | None, base: Path, folder: Path, ask: str, model: str, log: Path,
            memory: Path | None = None, isolate: tuple[str, ...] = ("--restricted",)) -> dict[str, Any]:
    """One real session with a turn limit and a time limit; its whole stream goes to `log`. `url` is the memory
    server's, None for none; `memory` is a throwaway folder for Claude Code's own memory, None for off (it is off under
    --restricted whatever is asked, hence `isolate`)."""
    config = {"mcpServers": {"osiris": {"type": "http", "url": url, "headers": {"X-Osiris-Job": "${CLAUDE_JOB_DIR}"}}}
              if url else {}}
    env = {"HOME": str(Path.home()), "PATH": os.environ["PATH"], "LANG": "C.UTF-8",
           "GIT_CONFIG_GLOBAL": str(base / "gitconfig"), "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "0" if memory else "1",
           "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1"}
    cmd = ["claude", "-p", "--model", model, *isolate, "--strict-mcp-config", "--mcp-config", json.dumps(config),
           "--no-session-persistence", "--permission-mode", "acceptEdits", *(["--allowedTools", "mcp__osiris"] if url else []),
           *(["--settings", json.dumps({"autoMemoryEnabled": True, "autoMemoryDirectory": str(memory)}),
              "--add-dir", str(memory)] if memory else []),
           "--max-turns", str(TURNS), "--output-format", "stream-json", "--verbose", "--", ask]
    start = time.monotonic()
    with log.open("wb") as out:
        try:
            code = subprocess.run(cmd, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                  stderr=subprocess.STDOUT, timeout=SECONDS).returncode
        except subprocess.TimeoutExpired:
            code = -1
    return {"exit": code, "secs": round(time.monotonic() - start), **read(log)}


def _text(content: Any) -> str:
    return content if isinstance(content, str) else "".join(str(b.get("text", "")) for b in content or [] if isinstance(b, dict))


def read(log: Path) -> dict[str, Any]:
    """What a session did, from its log."""
    calls: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    out: dict[str, Any] = {"calls": calls, "said": "", "usage": {}, "init": {}}
    for line in log.read_text(errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("type") == "system" and row.get("subtype") == "init":
            out["init"] = {k: row.get(k) for k in ("tools", "mcp_servers", "model", "skills", "plugins", "slash_commands", "agents", "memory_paths")}
        elif row.get("type") == "result":
            out["said"], out["usage"] = row.get("result") or "", row.get("usage") or {}
            out["turns"], out["cost"], out["ended"] = row.get("num_turns"), row.get("total_cost_usd"), row.get("subtype")
        for block in (row.get("message") or {}).get("content") or [] if row.get("type") in ("assistant", "user") else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                call = {"tool": block["name"], "args": block.get("input") or {}, "answer": "", "bad": False}
                calls.append(call)
                by_id[block["id"]] = call
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in by_id:
                call = by_id[block["tool_use_id"]]
                call["answer"] = _text(block.get("content"))
                call["bad"] = bool(block.get("is_error")) or call["answer"].startswith('{"error"')
    return out


def score(got: dict[str, Any]) -> dict[str, Any]:
    """The counts for the table. A handoff is one written through record_decision or through settle."""
    ours = [c for c in got["calls"] if c["tool"].startswith("mcp__osiris__")]
    good = [(c["tool"].removeprefix("mcp__osiris__"), c["args"]) for c in ours if not c["bad"]]
    batch = [a for t, a in good if t == "settle"]
    items = [a for t, a in good if t == "record_decision"] + [
        d for a in batch for d in a.get("decisions") or [] if isinstance(d, dict)]
    handoffs = [d for d in items if d.get("kind") == "handoff" or d.get("is_handoff")]
    names = [t for t, _ in good]
    return {"mount": "mount" in names or any(c["args"].get("cwd") for c in ours if c["tool"].endswith("orient")), "orient": "orient" in names,
            "decision": len(items) - len(handoffs), "handoff": len(handoffs),
            "promise": names.count("open_thread") + sum(len(a.get("threads_open") or []) for a in batch),
            "closed": sum(t == "thread" and a.get("action") == "resolve" for t, a in good)
            + sum(len(a.get("threads_resolve") or []) for a in batch),
            "ack": "acknowledge" in names or any(c["args"].get("took_on") for c in ours if c["tool"].endswith("settle")), "calls": len(ours), "mistakes": sum(c["bad"] for c in ours),
            "chars": sum(len(c["answer"]) for c in ours), "all_calls": len(got["calls"]),
            "turns": got.get("turns"), "secs": got["secs"], "exit": got["exit"], "ended": got.get("ended")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--logs", type=Path, required=True)
    ap.add_argument("--pairs", type=int, default=1)
    ap.add_argument("--first", type=int, default=0, help="number of the first pair")
    ap.add_argument("--variant", default="now", help="NAME, or NAME=FILE.py with other wordings")
    ap.add_argument("--model", default="claude-haiku-5-5")
    args = ap.parse_args()
    name, _, file = args.variant.partition("=")
    logs = args.logs / name
    logs.mkdir(parents=True, exist_ok=True, mode=0o700)
    # the folder's own name must not give the subject away, and lies outside any folder with instructions in it
    base = Path(tempfile.mkdtemp(prefix="work-", dir="/var/tmp"))
    (base / "gitconfig").write_text("[user]\n\tname = Sam Example\n\temail = sam@example.invalid\n")
    try:
        with throwaway_stack(OSIRIS_MCP_PROFILE="core") as stack:
            if file:
                stack.run = ["-c", _LAUNCH.format(file=str(Path(file).resolve()))]
                stack.restart_server()

            def pair(n: int) -> dict[str, Any]:
                folder = new_project(base, NAMES[n % len(NAMES)] + ("" if n < len(NAMES) else str(n)))
                row: dict[str, Any] = {"pair": n}
                for who, ask in (("A", ASK_A), ("B", ASK_B)):
                    got = session(stack.url, base, folder, ask, args.model, logs / f"{n:02}-{who}.jsonl")
                    row[who] = {**score(got), "usage": got["usage"], "cost": got.get("cost")}
                    diff = subprocess.run(["git", "diff", "HEAD"], cwd=folder, capture_output=True, text=True, timeout=20)
                    (logs / f"{n:02}-{who}.diff").write_text(diff.stdout)
                return row

            with ThreadPoolExecutor(AT_ONCE) as pool:
                rows = list(pool.map(pair, range(args.first, args.first + args.pairs)))
            shutil.copy(stack.work / "server.log", logs / "server.log")
    finally:
        shutil.rmtree(base, ignore_errors=True)
    with (logs / "rows.jsonl").open("a") as out:
        for row in rows:
            out.write(json.dumps(row) + "\n")
    for row in rows:
        for who in "AB":
            print(row["pair"], who, json.dumps(row[who]))
    return 0


if __name__ == "__main__":
    assert ROOT
    sys.exit(main())
