"""Commits take turns, and the line of those waiting can be seen.

Each agent used to wait for the commits of the others with a loop of its own, and a loop that has
ended says nothing: two agents waited half an hour for a job that was gone. Here a job takes a
ticket (a small file under ~/.osiris/commit-queue), says every 30 seconds what it waits for, how
long it has been waiting and its process number, and commits when no ticket of a living job is in
front of it and no other `git commit` is running. A ticket whose process is gone, or whose heartbeat
is older than the ceiling, is shown as dead and is passed over, so a dead job never holds the line.

  uv run python scripts/commit_queue.py run <worktree> <message file> [--log FILE] [--owner NAME]
  uv run python scripts/commit_queue.py list

With --owner NAME the job tells that agent when it ends, passed or refused, in a mail graded ask
(so a session that is idle is woken): the commit's name, or the tests that failed and where the
gate's whole report is. Nobody has to look at a log to know.

The commit itself is the ordinary `git commit -F`; its own gate is not touched.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

BEAT_SECS = 30.0
DEAD_AFTER_SECS = 120.0       # a heartbeat this old is a job that is gone, whatever its process
KEEP_DONE_SECS = 3600.0
POLL_SECS = 2.0


def queue_dir() -> Path:
    home = Path.home() / ".osiris" / "commit-queue"
    return Path(os.environ.get("OSIRIS_COMMIT_QUEUE_DIR") or home)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _read(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


def _words(secs: float) -> str:
    s = int(round(secs))
    return f"{s} s" if s < 60 else f"{s // 60} min {s % 60:02d} s"


def tickets(directory: Path | None = None, now: float | None = None) -> list[dict[str, Any]]:
    """Every ticket, oldest first, each with `state`: waiting, committing, done, or dead (its
    process is gone or its heartbeat is older than DEAD_AFTER_SECS while it was not done)."""
    directory = directory or queue_dir()
    now = time.time() if now is None else now
    found: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        t = _read(path)
        if not t or "pid" not in t:
            continue
        t["file"] = str(path)
        if t.get("state") in ("waiting", "committing") and (
                not _alive(int(t["pid"])) or now - float(t.get("beat", 0)) > DEAD_AFTER_SECS):
            t["state"] = "dead"
        found.append(t)
    found.sort(key=lambda t: (float(t.get("since", 0)), int(t["pid"])))
    return found


def _other_commits(mine: int) -> list[tuple[int, str]]:
    """Running `git commit` processes that are not this job's own: (pid, worktree)."""
    out: list[tuple[int, str]] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == mine:
            continue
        try:
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if len(argv) >= 2 and argv[0].endswith(b"git") and argv[1] == b"commit":
            try:
                where = os.readlink(entry / "cwd")
            except OSError:
                where = "somewhere"
            out.append((int(entry.name), where))
    return out


OUTSIDE_WAIT_SECS = 180.0     # a commit that stands outside the queue is waited for this long
AT_ONCE = 2                   # then this job starts beside it: two at once, never three


def what_stands_before(
    me: dict[str, Any], directory: Path, now: float,
    other_commits: Callable[[int], list[tuple[int, str]]] = _other_commits,
) -> str | None:
    """What this job waits for, in words, or None when it may commit: a living ticket in front of
    it, or a commit someone started by hand (waited for at most OUTSIDE_WAIT_SECS: the others
    may not use the queue, and waiting for them could go on for ever; then it starts beside
    them, up to AT_ONCE commits at a time)."""
    for t in tickets(directory, now):
        if t["state"] in ("waiting", "committing") and int(t["pid"]) != int(me["pid"]) and (
                float(t.get("since", 0)), int(t["pid"])) < (float(me["since"]), int(me["pid"])):
            return (f"the job of {Path(str(t.get('worktree', '?'))).name} (process {t['pid']}, "
                    f"waiting {_words(now - float(t['since']))})")
    outside = other_commits(int(me["pid"]))
    if outside and (now - float(me["since"]) < OUTSIDE_WAIT_SECS or len(outside) >= AT_ONCE):
        pid, where = outside[0]
        return f"a commit in {Path(where).name} (process {pid}) that stands outside the queue"
    return None


def take_turn_and_commit(
    worktree: str, message_file: str, log: str | None = None, *,
    directory: Path | None = None, commit: Callable[[str, str], int] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    other_commits: Callable[[int], list[tuple[int, str]]] = _other_commits,
    owner: str | None = None, tell: Callable[[str, str], None] | None = None,
) -> int:
    """Take a ticket, wait for the turn saying so every BEAT_SECS, commit, leave the ticket as
    done. Returns the exit code of the commit."""
    directory = directory or queue_dir()
    directory.mkdir(parents=True, exist_ok=True)
    pid = os.getpid()
    t0 = time.time()
    me: dict[str, Any] = {"pid": pid, "worktree": worktree, "since": t0, "beat": t0,
                          "state": "waiting", "says": "taking a ticket", "log": log}
    path = directory / f"{int(t0 * 1000)}-{pid}.json"
    _write(path, me)

    def say(text: str) -> None:
        line = f"{time.strftime('%H:%M:%S', time.gmtime())} UTC process {pid}: {text}"
        me["says"], me["beat"] = text, time.time()
        _write(path, me)
        print(line, flush=True)
        if log:
            with open(log, "a") as fh:
                fh.write(line + "\n")

    last_beat = 0.0
    while True:
        now = time.time()
        blocker = what_stands_before(me, directory, now, other_commits)
        if blocker is None:
            break
        if now - last_beat >= BEAT_SECS:
            say(f"waiting for {blocker}; here {_words(now - t0)}")
            last_beat = now
        sleep(POLL_SECS)
    me["state"] = "committing"
    say("committing")
    runner = commit or _git_commit
    beating = threading.Event()

    def keep_beating() -> None:      # the commit blocks for minutes: the ticket must not look dead
        while not beating.wait(BEAT_SECS):
            me["beat"] = time.time()
            _write(path, me)
    threading.Thread(target=keep_beating, daemon=True).start()
    started_at = Path(log).stat().st_size if log and Path(log).exists() else 0
    try:
        code = runner(worktree, message_file) if log is None else _run_logged(
            runner, worktree, message_file, log)
    finally:
        beating.set()
    me["state"], me["code"] = "done", code
    say(f"done, exit {code}")
    _clean(directory)
    if owner:
        said = ""
        if log and Path(log).exists():
            with open(log, errors="replace") as fh:
                fh.seek(started_at)
                said = fh.read()
        (tell or tell_owner)(owner, outcome_words(worktree, code, said, log))
    return code


def outcome_words(worktree: str, code: int, said: str, log: str | None) -> str:
    """What to tell the owner: the commit's name, or the tests that failed (named) and where the
    whole report of the gate stands."""
    where = Path(worktree).name
    if code == 0:
        head = subprocess.run(["git", "log", "--oneline", "-1"], cwd=worktree, capture_output=True,
                              text=True, timeout=30).stdout.strip()
        return f"The commit of {where} went through: {head[:200]}."
    failing = []
    for line in said.splitlines():
        t = line.strip()
        if t.startswith("FAILED ") and t not in failing:
            failing.append(t.removeprefix("FAILED ").split(" - ")[0])
    refused = "REFUSED" in said
    words = f"The commit of {where} was " + ("REFUSED by the gate" if refused else
                                           f"not made (exit {code})")
    if failing:
        words += ": failing tests: " + "; ".join(failing[:10])
    elif refused:
        reasons = [ln.strip() for ln in said.splitlines() if ln.strip().endswith(": FAILED")]
        words += (": " + "; ".join(reasons[:6])) if reasons else ""
    return words + (f". The whole report: {log}" if log else ".")


def tell_owner(owner: str, words: str) -> None:
    """The ordinary `osiris send`, graded ask: it wakes an idle agent, so nobody has to look."""
    osiris = Path(sys.executable).parent / "osiris"
    try:
        subprocess.run([str(osiris), "send", words, "--to-agent", owner, "--grade", "ask",
                        "--actor", "cron:commit-queue"], capture_output=True, text=True,
                       timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        print(f"could not tell {owner}: {words}", file=sys.stderr, flush=True)


def _git_commit(worktree: str, message_file: str, out: Any = None) -> int:
    """The ordinary `git commit -F`; what it says (the gate's report) goes to `out`, the log."""
    return subprocess.run(["git", "commit", "-qF", message_file], cwd=worktree, stdout=out,
                          stderr=subprocess.STDOUT if out is not None else None,
                          timeout=3600).returncode


def _run_logged(runner: Callable[..., int], worktree: str, message_file: str, log: str) -> int:
    with open(log, "a") as fh:
        try:
            return runner(worktree, message_file, fh)
        except TypeError:           # a runner that takes no output file (a test's own)
            return runner(worktree, message_file)


def _clean(directory: Path) -> None:
    """Forget tickets that are done or dead for a while, so the list stays short."""
    now = time.time()
    for t in tickets(directory, now):
        if t["state"] in ("done", "dead") and now - float(t.get("beat", 0)) > KEEP_DONE_SECS:
            try:
                Path(t["file"]).unlink()
            except OSError:
                pass


def show(directory: Path | None = None, out: Any = None) -> int:
    """The list: who waits, who commits, who is gone, with the last words of each."""
    out = out or sys.stdout
    now = time.time()
    rows = tickets(directory, now)
    if not rows:
        print("No commit job is waiting or recent.", file=out)
        return 0
    for t in rows:
        age = _words(now - float(t.get("since", now)))
        beat = _words(now - float(t.get("beat", now)))
        print(f"{t['state']:10} process {t['pid']:<8} {Path(str(t.get('worktree', '?'))).name:24} "
              f"here {age}, last word {beat} ago: {t.get('says', '')}", file=out)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="wait for a turn, then commit with the message file")
    r.add_argument("worktree")
    r.add_argument("message_file")
    r.add_argument("--log")
    r.add_argument("--owner", help="the agent to tell, by mail, when the job ends")
    sub.add_parser("list", help="show the waiting, committing and dead jobs")
    args = ap.parse_args(argv)
    if args.cmd == "list":
        return show()
    return take_turn_and_commit(args.worktree, args.message_file, args.log, owner=args.owner)


if __name__ == "__main__":
    sys.exit(main())
