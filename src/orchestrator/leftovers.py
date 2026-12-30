"""Programs an agent started that are still running though the agent's session is gone.

An agent's servers and commands can outlive it, and nobody sees them. Shown is only what can be
proven to be such a program, and each condition leaves out what it cannot answer:

- its own environment names the session and the process that started it
  (harness_process.started_by);
- that session does not run by the program's own list, has not for a minute, and the process that
  started it is no agent's process any more. A list that cannot be read shows nothing;
- it has no terminal, stands under no running agent and in no service or container, belongs to the
  same user, and is not the program itself. That holds for everything it started as well: if one of
  its children is something else, the whole of it is left alone.

Ending one looks all of this up again, for the same process id with the same start, and holds each
process by a handle (pidfd), so that a number given to another program meanwhile is never hit."""
from __future__ import annotations

import asyncio
import contextlib
import ctypes
import os
import re
import signal
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.orchestrator import harness_process

PROC = Path("/proc")
GONE_FOR = 60.0             # a session that restarts is away for a moment
ASKED_NICELY = 5.0          # seconds between the request to end and the end
_CONTAINER = re.compile(r"docker|containerd|libpod|podman|lxc|kubepods|machine\.slice")
_WORKTREE = re.compile(r"/([^/]+)/\.claude/worktrees/([^/ ]+)")

Listing = Callable[[], Awaitable[list[dict[str, Any]]]]


@dataclass
class Process:
    pid: int
    parent: int
    start: int                  # clock ticks since the computer started: with the id, one process
    tty: int
    uid: int
    exe: str | None
    argv: list[str]
    folder: str
    unit: str                   # the control group it stands in
    memory: int                 # bytes, with what is swapped out
    by: tuple[str, int] | None  # the session and the process that started it


@dataclass
class Leftover:
    root: Process
    session: str
    all: list[Process] = field(default_factory=list)    # the root first, parents before children


def read_one(pid: int, root: Path = PROC) -> Process | None:
    """One process as it stands now; None when it is gone or not ours to read."""
    at = root / str(pid)
    try:
        uid = at.stat().st_uid
        after = (at / "stat").read_text().rpartition(")")[2].split()
        environ = (at / "environ").read_bytes()
        argv = [a.decode("utf8", "replace")
                for a in (at / "cmdline").read_bytes().split(b"\0") if a]
        unit = (at / "cgroup").read_text().strip().rpartition(":")[2]
        kb = {k: int(v.split()[0]) for k, _, v in (
            line.partition(":") for line in (at / "status").read_text().splitlines())
            if k in ("RssAnon", "VmSwap")}
    except (OSError, ValueError, IndexError):
        return None

    def link(name: str) -> str | None:
        try:
            return os.readlink(at / name)
        except OSError:
            return None

    return Process(pid, int(after[1]), int(after[19]), int(after[4]), uid, link("exe"), argv,
                   (link("cwd") or "").removesuffix(" (deleted)"), unit,
                   sum(kb.values()) * 1024, harness_process.started_by(environ))


def read_all(root: Path = PROC) -> dict[int, Process]:
    """This user's processes. Those of others cannot be read and are nobody's business here."""
    pids = [int(p.name) for p in root.iterdir() if p.name.isdigit()]
    return {p.pid: p for pid in pids if (p := read_one(pid, root)) is not None}


def _harness(p: Process | None) -> bool:
    exe = (p.exe or "").removesuffix(" (deleted)") if p else ""
    return p is not None and (harness_process.is_body(exe)
                              or bool(p.argv) and Path(p.argv[0].split(" ")[0]).name
                              == harness_process.PROGRAM)


def _apart(p: Process, uid: int) -> bool:
    """Nothing here says that it is somebody else's: no terminal, no service, no container."""
    return (p.uid == uid and p.tty == 0 and not _harness(p)
            and not p.unit.endswith(".service") and not _CONTAINER.search(p.unit))


def find(seen: dict[int, Process], running: Iterable[str], uid: int) -> list[Leftover]:
    """The leftovers among these processes; `running` are the sessions that run now."""
    runs = {r[:8] for r in running}
    children: dict[int, list[Process]] = {}
    for p in seen.values():
        children.setdefault(p.parent, []).append(p)

    def left(p: Process) -> bool:
        return (p.by is not None and p.by[0][:8] not in runs and not _harness(seen.get(p.by[1]))
                and _apart(p, uid))

    def above(p: Process) -> list[Process]:
        out: list[Process] = []
        while (up := seen.get(p.parent)) is not None and up not in out and up is not p:
            out.append(up)
            p = up
        return out

    out = []
    for p in seen.values():
        ups = above(p)
        if not left(p) or any(_harness(u) for u in ups) or any(left(u) for u in ups):
            continue
        tree, todo = [p], [p]
        while todo:
            for child in sorted(children.get(todo.pop(0).pid, []), key=lambda c: c.start):
                if child not in tree:
                    tree.append(child)
                    todo.append(child)
        # a child that another agent, a terminal or a service has to do with: hands off all of it
        if all(_apart(c, uid) and (c.by is None or c.by[0][:8] not in runs) for c in tree):
            assert p.by is not None
            out.append(Leftover(p, p.by[0], tree))
    return sorted(out, key=lambda one: one.root.start)


class Watch:
    """Which sessions were seen gone, and since when: a session that restarts is not gone."""

    def __init__(self) -> None:
        self._gone: dict[str, float] = {}

    def settled(self, found: list[Leftover], now: float) -> list[Leftover]:
        here = {one.session for one in found}
        self._gone = {s: self._gone.get(s, now) for s in here}
        return [one for one in found if now - self._gone[one.session] >= GONE_FOR]


async def current(listing: Listing, watch: Watch, *, root: Path = PROC,
                  uid: int | None = None) -> list[Leftover]:
    """What is left over now. Raises what `listing` raises: without the list nothing is known."""
    rows = [r for r in await listing() if harness_process.runs(r)]
    running = {str(r.get("sessionId") or "")[:8] for r in rows} | {
        str(r.get("id") or "")[:8] for r in rows}
    seen = await asyncio.to_thread(read_all, root)
    found = find(seen, running - {""}, os.getuid() if uid is None else uid)
    return watch.settled(found, time.monotonic())


def booted(root: Path = PROC) -> float:
    for line in (root / "stat").read_text().splitlines():
        if line.startswith("btime "):
            return float(line.split()[1])
    return 0.0


def shown(one: Leftover, names: Callable[[str], str], projects: dict[str, str],
          began: float) -> dict[str, Any]:
    """One leftover for the page. The command itself is not sent: it can hold a password."""
    from src.orchestrator.home import _step_of

    p, job = one.root, one.session[:8]
    inside = _WORKTREE.search(p.folder + "/")
    return {
        "pid": p.pid, "start": str(p.start), "name": _step_of(" ".join(p.argv)),
        "agent": names(f"agent:{job}"), "job": job,
        "project": projects.get(job) or (inside.group(1) if inside else None),
        "where": f"the worktree {inside.group(2)}" if inside
                 else f"the folder {Path(p.folder).name}" if Path(p.folder).name else None,
        "since": began + p.start / os.sysconf("SC_CLK_TCK"),
        "memory": sum(c.memory for c in one.all), "others": len(one.all) - 1}


async def end(listing: Listing, watch: Watch, pid: int, start: str, *, root: Path = PROC,
              uid: int | None = None, wait: float = ASKED_NICELY) -> tuple[bool, str]:
    """End one leftover and everything it started, if it still is what the page showed."""
    one = next((o for o in await current(listing, watch, root=root, uid=uid)
                if o.root.pid == pid and str(o.root.start) == start), None)
    if one is None:
        return False, "It is not running any more, or it belongs to somebody again. Nothing ended."
    held: list[int] = []
    try:
        for p in one.all:
            try:
                handle = _call(_PIDFD_OPEN, p.pid, 0)
            except OSError:
                continue            # it ended by itself
            now = read_one(p.pid, root)
            if now is None or now.start != p.start:
                os.close(handle)    # the number belongs to another program by now
            else:
                held.append(handle)
        _signal(held, signal.SIGTERM)
        if await _all_ended(held, wait):
            return True, "Ended."
        _signal(held, signal.SIGKILL)
        if await _all_ended(held, 2.0):
            return True, "Ended."
        return False, "It was told to end and has not ended yet."
    finally:
        for h in held:
            os.close(h)


async def _all_ended(handles: list[int], within: float) -> bool:
    for _ in range(max(1, round(within / 0.1))):
        if all(_ended(h) for h in handles):
            return True
        await asyncio.sleep(0.1)
    return all(_ended(h) for h in handles)


# asked of the kernel itself (these numbers are the same on every kind of processor): the Python
# that uv installs is built without os.pidfd_open and signal.pidfd_send_signal
_PIDFD_SEND_SIGNAL, _PIDFD_OPEN = 424, 434


def _call(number: int, *args: int) -> int:
    libc = ctypes.CDLL(None, use_errno=True)
    got = int(libc.syscall(ctypes.c_long(number), *(ctypes.c_long(a) for a in args)))
    if got < 0:
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
    return got


def _signal(handles: list[int], what: signal.Signals) -> None:
    for h in handles:
        with contextlib.suppress(ProcessLookupError):       # it ended by itself
            _call(_PIDFD_SEND_SIGNAL, h, int(what), 0, 0)


def _ended(handle: int) -> bool:
    """A handle can be read once its process has ended."""
    import select

    poll = select.poll()
    poll.register(handle, select.POLLIN)
    return bool(poll.poll(0))
