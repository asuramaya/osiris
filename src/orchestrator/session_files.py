"""The files of the folder an agent works in, for the pane beside its conversation: where it works,
what is different there, finding a file by its name, and one file's change as rows.

Read only. What is never shown is chat_files.forbidden's rule, here for names as well: such a file
is counted and not named. The folder is the newest one the session's own record names (it may have
moved into a worktree since it started). An agent that sits in a folder never shown, such as its
seat's, works elsewhere: then it is the repository its edit steps wrote in last, and only then the
one it was started in. Never the home folder or anything above it, because "inside the folder" is
what makes a file readable.

GIT IS SOMEBODY ELSE'S CONFIGURATION. A repository can name programs for git to run (hooks,
filters, a diff of its own, a file watcher, a pager), and reading a folder must not run any of them.
`_Git` turns each off, lets git neither write nor use the network nor ask, ends it after a time and
takes a bounded amount of what it says. A path from the page only ever stands after `--`, and is
taken letter by letter, never as a pattern.

THE OTHER WORKTREES of the same repository can be read in the same way. Which one is asked for by a
short id, never by a path: the folder is looked up in what `git worktree list` says at that moment,
and it counts only when it is a worktree of this repository by its own word too. `place_in` is the
one door to a folder; everything that is never shown is never shown there either.

What the agent wrote itself is read from the edit steps of its transcript. Reading a very long one
takes seconds the first time, so it is done beside the answer and kept: `by_this_agent` is None and
`reading` true until then."""
from __future__ import annotations

import hashlib
import json
import os
import re
import select
import stat
import subprocess
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.orchestrator import conversation, step_view
from src.orchestrator.chat_files import PATH_MAX, forbidden

SHOWN = 200                         # changed files listed
FOUND = 50
COMMITS = 20                        # commits in one answer
TITLE_LONG = 200
DIFF_LINES = 2000                   # lines of one file's change
WALK_FILES, WALK_SECS = 20_000, 0.4     # a folder without git: names looked at, at most
GIT_SECS = 3.0
GIT_BYTES = 8 * 1024 * 1024
COUNT_BYTES = 1024 * 1024           # a new file larger than this is not counted in lines
COUNT_ALL = 8 * 1024 * 1024
CWD_REACH = 4 * 1024 * 1024
WAIT = 0.05                         # how long an answer waits for the transcript to be read
STEPS = 40                          # of one file, shown when there is no git to ask
_LAST = 200                         # newest edited files asked for where it works
_SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", ".tox", ".mypy_cache"}
_MAINS = ("refs/heads/main", "refs/heads/master", "refs/remotes/origin/HEAD",
          "refs/remotes/origin/main", "refs/remotes/origin/master")
LOOKING = "Looking for the folder it works in."
UNSEEN = "It sits in a folder that is never shown here, and has written in no other project."
GONE = "The folder it worked in is gone."
WIDE = "It works in a folder too wide to list, such as the home folder."
TREES = 60                          # worktrees of one repository listed
NO_TREE = "That worktree is not there any more."
NOT_CHANGED = "That file is not changed, or it is not there."


# ---- git, with everything a repository could make it run turned off ----------------------------


class _Git:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {
            "GIT_OPTIONAL_LOCKS": "0", "GIT_LITERAL_PATHSPECS": "1", "GIT_TERMINAL_PROMPT": "0",
            "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none", "GIT_PAGER": "cat",
            "LC_ALL": "C"}
        self._settings([("core.fsmonitor", "false"), ("core.hooksPath", os.devnull),
                        ("core.pager", "cat"), ("core.quotePath", "false")])
        names = self.output("config", "--list", "-z", "--name-only")
        drivers = {n.split(".", 1)[1].rsplit(".", 1)[0] for n in (names or b"").decode(
            errors="surrogateescape").split("\0") if n.startswith("filter.") and n.count(".") > 1}
        self._settings([(f"filter.{d}.{key}", value) for d in sorted(drivers) for key, value in (
            ("clean", ""), ("smudge", ""), ("process", ""), ("required", "false"))])

    def _settings(self, more: list[tuple[str, str]]) -> None:
        """Through the environment and not `-c`: a name may hold any character, `=` as well."""
        at = int(self.env.get("GIT_CONFIG_COUNT", "0"))
        for n, (key, value) in enumerate(more, at):
            self.env |= {f"GIT_CONFIG_KEY_{n}": key, f"GIT_CONFIG_VALUE_{n}": value}
        self.env["GIT_CONFIG_COUNT"] = str(at + len(more))

    def output(self, *args: str) -> bytes | None:
        """What git says, cut at GIT_BYTES; None when it fails, is missing or takes too long."""
        said, end = self.partly(*args)
        return said if end in ("whole", "cut") else None

    def partly(self, *args: str) -> tuple[bytes, str]:
        """What git said up to its end, and which end it was: `whole`, `cut` at GIT_BYTES, `late`
        after GIT_SECS, or `failed`."""
        try:
            proc = subprocess.Popen(
                ["git", "--no-pager", *args], cwd=self.folder, env=self.env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except (OSError, ValueError):
            return b"", "failed"
        assert proc.stdout is not None
        fd, said = proc.stdout.fileno(), bytearray()
        until = time.monotonic() + GIT_SECS
        try:
            while True:
                left = until - time.monotonic()
                if left <= 0 or not select.select([fd], [], [], left)[0]:
                    return bytes(said), "late"
                block = os.read(fd, 1 << 16)
                if not block:
                    break
                said += block
                if len(said) > GIT_BYTES:
                    return bytes(said), "cut"
            ended = proc.wait(timeout=max(0.1, until - time.monotonic()))
            return bytes(said), "failed" if ended else "whole"
        except subprocess.TimeoutExpired:
            return bytes(said), "late"
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            proc.stdout.close()

    def line(self, *args: str) -> str | None:
        said = self.output(*args)
        return said.decode(errors="surrogateescape").strip("\n") if said else None


_DIFF = ("-M", "-l200", "--no-ext-diff", "--no-textconv", "--no-color",
         "--ignore-submodules=all")


# ---- where it works ----------------------------------------------------------------------------


class Place:
    """The folder a session works in. `git` is None when it is no repository; `common` is where the
    repository itself lies, the same for all its worktrees."""

    def __init__(self, folder: Path, root: Path, git: _Git | None, home: Path,
                 common: Path | None = None) -> None:
        self.folder, self.root, self.git, self.home = folder, root, git, home
        self.common = common


def _wide(folder: Path, home: Path) -> bool:
    return folder == home or folder in home.parents


def newest_cwd(transcript: Path) -> str | None:
    """The folder named by the newest line of the conversation that names one."""
    try:
        size = transcript.stat().st_size
        for offset, raw in conversation.newest_first(transcript, size):
            if size - offset > CWD_REACH:
                return None
            if raw is None or b'"cwd"' not in raw:
                continue
            try:
                entry = json.loads(raw)
            except ValueError:
                continue
            if isinstance(entry, dict) and isinstance(entry.get("cwd"), str) and not entry.get(
                    "isSidechain"):
                return str(entry["cwd"])
    except OSError:
        pass
    return None


def _at(named: Any, home: Path) -> Place | str:
    """The place this folder is in, or why it is not shown."""
    if not isinstance(named, str) or not named.startswith("/") or "\0" in named:
        return GONE
    folder = Path(os.path.realpath(named))
    if not folder.is_dir():
        return GONE
    if _wide(folder, home):
        return WIDE
    if (no := forbidden(folder, home, folder)) is not None:
        return no
    git = _Git(folder)
    told = (git.line("rev-parse", "--path-format=absolute", "--show-toplevel",
                     "--git-common-dir") or "").split("\n")
    if len(told) != 2:
        return Place(folder, folder, None, home)
    top, common = Path(os.path.realpath(told[0])), Path(told[1])
    # a repository can say that its files lie elsewhere; only the folder it is in counts
    if (top != folder and top not in folder.parents) or _wide(top, home) or forbidden(
            top, home, top) is not None:
        return Place(folder, folder, None, home)
    git.folder = top
    return Place(top, common.parent if common.name == ".git" else top, git, home,
                 Path(os.path.realpath(common)))


def _wrote_last(files: dict[str, dict[str, Any]], home: Path) -> Place | None:
    """The place of the newest edit step that lies in a repository and may be shown."""
    dirs = dict.fromkeys(os.path.dirname(p) for p, _ in sorted(
        files.items(), key=lambda f: str(f[1]["at"] or ""), reverse=True)[:_LAST])
    for d in dirs:
        here = Path(d)
        if any((up / ".git").exists() for up in (here, *here.parents)):
            place = _at(d, home)
            if isinstance(place, Place) and place.git is not None:
                return place
    return None


_CD = re.compile(
    rb"(?:\bcd|\bgit -C|\bworktree add)\s+(/[^\s\"\\;&|)'`]+)")
_CD_TRIES = 60                      # folders named by shell commands looked at, newest first


def _entered_last(transcript: Path, home: Path) -> Place | None:
    """The newest folder of a repository that the shell commands of this conversation went into
    (cd, git -C): an agent that starts in its seat folder and works in a worktree by absolute paths
    leaves no edit step, but its commands name the worktree."""
    seen: set[bytes] = set()
    tried = 0
    try:
        size = transcript.stat().st_size
        for offset, raw in conversation.newest_first(transcript, size):
            if size - offset > CWD_REACH or tried >= _CD_TRIES:
                break
            if raw is None or (b"cd /" not in raw and b"-C /" not in raw):
                continue
            if b'"isSidechain":true' in raw:
                continue
            for named in reversed(_CD.findall(raw)):
                if named in seen:
                    continue
                seen.add(named)
                tried += 1
                here = Path(named.decode("utf-8", "replace"))
                if not any((up / ".git").exists() for up in (here, *here.parents)):
                    continue
                place = _at(str(here), home)
                if isinstance(place, Place) and place.git is not None:
                    return place
    except OSError:
        pass
    return None


def place_of(state: dict[str, Any], transcript: Path | None, home: Path | None = None,
             wait: float = GIT_SECS) -> Place | str:
    """Where this session works now, or why nothing of it is shown, in plain words."""
    home = Path(os.path.realpath(home or Path.home()))
    now = _at((newest_cwd(transcript) if transcript else None) or state.get("cwd"), home)
    if isinstance(now, Place) or transcript is None:
        return now
    files = _read_edits(transcript, wait)
    if files is None:
        return LOOKING
    if (place := _wrote_last(files, home)) is not None:
        return place
    if (place := _entered_last(transcript, home)) is not None:
        return place
    start = _at(state.get("cwd"), home)
    return start if isinstance(start, Place) or now in (GONE, WIDE) else UNSEEN


# ---- the other worktrees of the repository -----------------------------------------------------


def tree_id(folder: Path) -> str:
    """What the page calls a worktree: short, always the same for one folder, and not a path."""
    return hashlib.sha256(os.fsencode(folder)).hexdigest()[:12]


def _listed(place: Place) -> list[Path]:
    """The folders git names as worktrees of this repository, the main one first."""
    said = place.git.output("worktree", "list", "--porcelain", "-z") if place.git else None
    out = []
    for entry in _text(said or b"").split("\0\0"):
        words = entry.strip("\0").split("\0")
        if words[0].startswith("worktree /") and "bare" not in words:
            out.append(Path(os.path.realpath(words[0].removeprefix("worktree "))))
    return out


def _tree_at(place: Place, folder: Path) -> Place | None:
    """This worktree as a place, when it is really one of the same repository and may be shown. The
    list of worktrees is only a file in the repository: the folder has to say the same."""
    if folder == place.folder:
        return place
    there = _at(str(folder), place.home)
    same = isinstance(there, Place) and there.folder == folder and there.common == place.common
    return there if same and isinstance(there, Place) else None


def place_in(state: dict[str, Any], transcript: Path | None, tree: str = "",
             home: Path | None = None, wait: float = GIT_SECS) -> Place | str:
    """The folder to read: where this session works, or with `tree` that worktree of the same
    repository. A reason in plain words when there is none."""
    place = place_of(state, transcript, home, wait)
    if isinstance(place, str) or not tree or tree == tree_id(place.folder):
        return place
    folder = next((f for f in _listed(place) if tree_id(f) == tree), None)
    return (_tree_at(place, folder) if folder is not None else None) or NO_TREE


def _tree_row(place: Place, main: Path | None) -> dict[str, Any]:
    """One worktree as the page lists it. `changes` counts the files not committed yet, without
    those that are never named."""
    assert place.git is not None
    base, name = _base(place.git)
    rows = _all_changes(place, "HEAD" if name is not None else base or "HEAD")
    many = len(rows) > SHOWN * 5        # each name is looked at below; past this the number does
    return {"id": tree_id(place.folder), "name": _said(place.folder.name),
            "folder": _said(str(place.folder)), "main": place.folder == main,
            "branch": place.git.line("symbolic-ref", "--short", "-q", "HEAD"),
            "changes": len(rows) if many else sum(_never(
                place, r["path"], *([r["from"]] if "from" in r else [])) is None for r in rows)}


Worker = tuple[str, str, dict[str, Any], Path | None]      # job, name, state, transcript


def worktrees(here: list[Worker], *, home: Path | None = None, wait: float = WAIT,
              others: list[Worker] | None = None) -> dict[str, Any]:
    """{repos: [{name, trees: [{id, name, folder, branch, main, changes, agents: [{id, name}],
    job}], more}], reading, why}: the worktrees of the repositories the sessions of `here` work
    in, with who works in each, from `here` and `others`. `job` is a session the worktree can be
    read through. `reading` is true while it is still being found out where somebody works."""
    asked = [*here, *(o for o in others or [] if o[0] not in {h[0] for h in here})]
    with ThreadPoolExecutor(4, thread_name_prefix="worktrees") as pool:
        places = list(pool.map(lambda w: place_of(w[2], w[3], home, wait), asked))
        repos: dict[Path, tuple[str, Place]] = {}
        at: dict[Path, list[dict[str, str]]] = {}
        for n, (worker, place) in enumerate(zip(asked, places, strict=True)):
            if isinstance(place, Place) and place.common is not None:
                at.setdefault(place.folder, []).append({"id": worker[0], "name": worker[1]})
                if n < len(here):
                    repos.setdefault(place.common, (worker[0], place))
        out = []
        for job, place in repos.values():
            folders = _listed(place) or [place.folder]
            trees = [t for t in pool.map(lambda f, p=place: _tree_at(p, f), folders[:TREES]) if t]
            rows = list(pool.map(lambda t, m=folders[0]: _tree_row(t, m), trees))
            for tree, row in zip(trees, rows, strict=True):
                row["agents"] = at.get(tree.folder, [])
                row["job"] = row["agents"][0]["id"] if row["agents"] else job
            out.append({"name": _said(place.root.name), "trees": rows,
                        "more": max(0, len(folders) - TREES)})
    told = [p for p in places[:len(here)] if isinstance(p, str) and p != LOOKING]
    return {"repos": out, "reading": LOOKING in places,
            "why": None if out else told[0] if told else None}


def mark_ignored(place: Place, path: str, listing: dict[str, Any]) -> dict[str, Any]:
    """The listing of one folder with `ignored` on what git leaves out there (what is built or
    downloaded, as .gitignore says). Without an answer from git nothing is marked."""
    at = os.path.normpath(path or ".")
    if place.git is None or at.startswith(("/", "..", "~")):
        return listing
    said = place.git.output("ls-files", "--others", "--ignored", "--exclude-standard",
                            "--directory", "-z", "--", at)
    base = "" if at == "." else at + "/"
    out = {n.rstrip("/") for n in _text(said or b"").split("\0")}
    whole = at in out or any(base.startswith(n + "/") for n in out if n)
    return listing | {"entries": [
        e | {"ignored": True} if whole or base + str(e["name"]) in out else e
        for e in listing["entries"]]}


# ---- what the agent wrote itself ---------------------------------------------------------------


class _Edits:
    """The edit steps of one transcript: {path: {at, created, added, removed, steps}}, read
    forward once and then only what was added since."""

    def __init__(self, path: Path) -> None:
        self.path, self.offset = path, 0
        self.files: dict[str, dict[str, Any]] = {}
        self.pending: Future[None] | None = None

    def read_on(self) -> None:
        with self.path.open("rb") as fh:
            if fh.seek(0, os.SEEK_END) < self.offset:
                self.offset, self.files = 0, {}
            fh.seek(self.offset)
            carry, skipping = b"", False
            while block := fh.read(4 * 1024 * 1024):    # in pieces: other work goes on between
                cut = block.rfind(b"\n") + 1
                if not cut:
                    carry = b"" if skipping else carry + block
                    if len(carry) > conversation.MAX_LINE:
                        carry, skipping = b"", True
                    continue
                if skipping:
                    first = block.find(b"\n") + 1
                    data, start, skipping = block[first:cut], fh.tell() - len(block) + first, False
                else:
                    data, start = carry + block[:cut], fh.tell() - len(block) - len(carry)
                self._look(data, start)
                carry = block[cut:]
                self.offset = start + len(data)

    def _look(self, data: bytes, start: int) -> None:
        done = 0
        while True:
            # as a key of its own these stand unescaped; inside anything said the quotes are escaped
            hits = [h for h in (data.find(b'"structuredPatch":', done),
                                data.find(b'"bashEditDiff":', done)) if h >= 0]
            if not hits:
                return
            begin = data.rfind(b"\n", done, min(hits)) + 1 or done
            done = data.find(b"\n", min(hits)) + 1
            for path, step in _wrote(data[begin:done]):
                kept = self.files.setdefault(path, {"created": step["created"], "added": 0,
                                                    "removed": 0, "steps": []})
                kept["at"] = step["at"]
                kept["added"] += step["added"]
                kept["removed"] += step["removed"]
                kept["steps"] = [*kept["steps"], start + begin][-STEPS:]


def _wrote(raw: bytes) -> list[tuple[str, dict[str, Any]]]:
    """[(path, {at, created, added, removed, hunks})] of one transcript line."""
    try:
        entry = json.loads(raw)
    except ValueError:
        return []
    done = entry.get("toolUseResult") if isinstance(entry, dict) else None
    if not isinstance(done, dict) or done.get("gitOperation") or entry.get("isSidechain"):
        return []       # what git itself changed (a rebase, a checkout) is not an edit of its own
    files: list[tuple[Any, Any, bool]] = []
    if "structuredPatch" in done:
        created = done.get("type") == "create"
        hunks = step_view._hunks(done["structuredPatch"])
        if created and not hunks:
            hunks = step_view._whole(str(done.get("content") or ""))
        files.append((done.get("filePath"), hunks, created))
    shell = done.get("bashEditDiff")
    if isinstance(shell, dict) and isinstance(shell.get("files"), list):
        for f in shell["files"]:
            if isinstance(f, dict):
                hunks = step_view._hunks(f.get("hunks"))
                files.append((f.get("filePath"), hunks, any(
                    h["old"] in (0, 1) and all(ln.startswith("+") for ln in h["lines"])
                    for h in hunks[:1]) and len(hunks) == 1))
    return [(os.path.normpath(path), {
        "at": entry.get("timestamp"), "created": created, "hunks": hunks,
        "added": sum(ln.startswith("+") for h in hunks for ln in h["lines"]),
        "removed": sum(ln.startswith("-") for h in hunks for ln in h["lines"])})
        for path, hunks, created in files if isinstance(path, str) and path.startswith("/")]


_edits: dict[Path, _Edits] = {}
_edits_lock = threading.Lock()
_readers = ThreadPoolExecutor(2, thread_name_prefix="edit-steps")


def _read_edits(transcript: Path, wait: float) -> dict[str, dict[str, Any]] | None:
    """{path: what the edit steps of this conversation did}, None while they are being read."""
    with _edits_lock:
        kept = _edits.pop(transcript, None) or _Edits(transcript)
        _edits[transcript] = kept               # the one asked for last is forgotten last
        for old in [k for k, e in _edits.items() if e.pending is None or e.pending.done()][:-40]:
            del _edits[old]
        if kept.pending is None or kept.pending.done():
            kept.pending = _readers.submit(kept.read_on)
        pending = kept.pending
    try:
        pending.result(timeout=wait)
    except TimeoutError:
        return None
    except OSError:
        return {}
    return dict(kept.files)


def _own_edits(transcript: Path, place: Place, wait: float) -> dict[str, dict[str, Any]] | None:
    """The same for the files of this folder, by their path in it."""
    files = _read_edits(transcript, wait)
    if files is None:
        return None
    out: dict[str, dict[str, Any]] = {}
    folders: dict[str, str] = {}
    for path, did in files.items():
        head, name = os.path.split(path)
        if head not in folders:
            folders[head] = os.path.realpath(head)
        real = Path(folders[head]) / name
        if place.folder in real.parents:
            out[real.relative_to(place.folder).as_posix()] = did
    return out


# ---- what is different -------------------------------------------------------------------------


_HASH = re.compile(r"[0-9a-f]{7,64}")


def _text(raw: bytes) -> str:
    return raw.decode(errors="surrogateescape")


def _said(path: str) -> str:
    """A name as a page can hold it: letters that are no text come out as question marks."""
    return path.encode(errors="surrogateescape").decode(errors="replace")


def _parse(said: bytes) -> list[dict[str, Any]]:
    """`git diff --raw --numstat -z` as [{path, state, from?, added, removed}]."""
    words = [_text(w) for w in said.split(b"\0")]
    rows: dict[str, dict[str, Any]] = {}
    at = 0
    while at < len(words) - 1:
        word = words[at]
        if word.startswith(":"):
            letter = word.rsplit(" ", 1)[-1][:1]
            two = letter in "RC"
            path = words[at + 2 if two and at + 2 < len(words) else at + 1]
            rows[path] = {"path": path, "added": None, "removed": None, "state": {
                "A": "new", "C": "new", "D": "removed", "R": "renamed"}.get(letter, "changed")}
            if letter == "R":
                rows[path]["from"] = words[at + 1]
            at += 3 if two else 2
            continue
        added, _, rest = word.partition("\t")
        removed, _, path = rest.partition("\t")
        if not path and at + 2 < len(words):
            path = words[at + 2]
            at += 2
        if path in rows and added.isdigit() and removed.isdigit():
            rows[path] |= {"added": int(added), "removed": int(removed)}
        at += 1
    return list(rows.values())


def _base(git: _Git) -> tuple[str | None, str | None]:
    """(the commit the branch left the main one at, the main one's name)."""
    refs = (git.line("for-each-ref", "--format=%(refname) %(symref)", *_MAINS) or "").split("\n")
    known = [r.split(" ", 1) for r in refs if r]
    if git.line("rev-parse", "--verify", "-q", "HEAD") is None:     # nothing committed yet
        return git.line("hash-object", "-t", "tree", os.devnull), None
    if known:
        name = next((b or a for a, b in known)).rsplit("/", 1)[-1]
        # with several (this computer's main and the server's) the nearest place counts
        if (found := git.line("merge-base", "HEAD", *(a for a, _ in known))) is not None:
            return found.split("\n")[0], name
    return "HEAD", None


def _count(path: Path, room: int) -> tuple[int | None, int]:
    """(lines of a new file or None, bytes read)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None, 0
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > min(COUNT_BYTES, room):
            return None, 0
        data = os.read(fd, COUNT_BYTES)
    except OSError:
        return None, 0
    finally:
        os.close(fd)
    if b"\0" in data:
        return None, len(data)
    return data.count(b"\n") + (data[-1:] not in (b"", b"\n")), len(data)


def _never(place: Place, *paths: str) -> str | None:
    """Why one of these paths of the folder is never shown, or None."""
    for path in paths:
        full = place.folder / path
        for one in {full, Path(os.path.realpath(full))}:
            if (why := forbidden(one, place.home, place.folder)) is not None:
                return why
    return None


def _between(place: Place, commit: str) -> tuple[str, str] | None:
    """(what a commit was made from, the commit), when it is one this place's work stands on. What
    comes in is only ever a hash, never a name or a range."""
    if place.git is None or not _HASH.fullmatch(commit):
        return None
    whole = place.git.line("rev-parse", "--verify", "-q", f"{commit}^{{commit}}")
    if whole is None or place.git.output("merge-base", "--is-ancestor", whole, "HEAD") is None:
        return None
    before = place.git.line("rev-parse", "--verify", "-q", f"{whole}^1") or place.git.line(
        "hash-object", "-t", "tree", os.devnull)
    return (before, whole) if before else None


def _committed(place: Place, ends: tuple[str, str]) -> list[dict[str, Any]]:
    assert place.git is not None
    return _parse(place.git.output("diff", "--raw", "--numstat", "-z", *_DIFF, *ends, "--") or b"")


def _all_changes(place: Place, base: str) -> list[dict[str, Any]]:
    assert place.git is not None
    rows = _parse(place.git.output("diff", "--raw", "--numstat", "-z", *_DIFF, base, "--") or b"")
    known = {r["path"] for r in rows if r["state"] != "removed"}
    fresh = place.git.output("ls-files", "-z", "--others", "--exclude-standard") or b""
    rows += [{"path": p, "state": "new", "added": None, "removed": 0, "untracked": True}
             for p in map(_text, fresh.split(b"\0")[:-1]) if p not in known and not p.endswith("/")]
    return rows


def _dated(place: Place, rows: list[dict[str, Any]]) -> None:
    """The file's own time in each row, and the rows newest first; removed ones, without a time,
    last."""
    for r in rows:
        try:
            r["_at"] = 0.0 if r["state"] == "removed" else os.lstat(
                place.folder / r["path"]).st_mtime
        except (OSError, ValueError):
            r["_at"] = 0.0
    rows.sort(key=lambda r: (-r["_at"], r["path"]))


def changes(state: dict[str, Any], transcript: Path | None, *, tree: str = "",
            home: Path | None = None, wait: float = WAIT) -> dict[str, Any]:
    """The answer of GET /sessions/{job}/files: {folder, name, root, git, branch, base, changed,
    more, hidden, reading}, or {folder: None, why, reading}. `changed` is against the main branch;
    `open` (with open_more, open_hidden) is the part of it that is not committed yet."""
    place = place_in(state, transcript, tree, home, wait)
    if isinstance(place, str):
        return {"folder": None, "why": place, "reading": place == LOOKING}
    own = _own_edits(transcript, place, wait) if transcript is not None else {}
    branch = name = None
    if place.git is not None:
        base, name = _base(place.git)
        branch = place.git.line("symbolic-ref", "--short", "-q", "HEAD")
        rows = _all_changes(place, base or "HEAD")
    else:
        rows = []
        for path, did in (own or {}).items():
            there = os.path.lexists(place.folder / path)
            rows.append({"path": path, "added": did["added"], "removed": did["removed"],
                         "state": "removed" if not there else
                         "new" if did["created"] else "changed"})
    shown, more, hidden = _shown(place, rows, own)
    out = {"folder": str(place.folder), "tree": tree_id(place.folder),
           "name": place.folder.name, "root": str(place.root),
           "git": place.git is not None, "branch": branch, "base": name, "changed": shown,
           "more": more, "hidden": hidden, "reading": own is None}
    if place.git is not None:
        head = "HEAD" if name is not None else base or "HEAD"
        out["open"], out["open_more"], out["open_hidden"] = _shown(
            place, _all_changes(place, head), own)
    return out


def _shown(place: Place, rows: list[dict[str, Any]], own: dict[str, dict[str, Any]] | None,
           ) -> tuple[list[dict[str, Any]], int, int]:
    """(the rows as the page gets them, newest first; how many more; how many are never named)."""
    _dated(place, rows)
    shown: list[dict[str, Any]] = []
    hidden = more = 0
    room = COUNT_ALL
    for r in rows:
        if len(shown) >= SHOWN:
            more += 1
            continue
        if _never(place, r["path"], *([r["from"]] if "from" in r else [])) is not None:
            hidden += 1
            continue
        if r.pop("untracked", False):
            r["added"], read = _count(place.folder / r["path"], room)
            room -= read
        when = r.pop("_at")
        shown.append(r | {k: _said(r[k]) for k in ("path", "from") if k in r} | {
            "when": datetime.fromtimestamp(when, UTC).isoformat(timespec="seconds")
            if when else None,
            "by_this_agent": None if own is None else r["path"] in own})
    return shown, more, hidden


# ---- the last commits --------------------------------------------------------------------------


def commits(state: dict[str, Any], transcript: Path | None, skip: int = 0, *,
            tree: str = "", home: Path | None = None) -> dict[str, Any]:
    """The answer of GET /sessions/{job}/files/commits: {commits: [{id, title, who, when}], more},
    newest first, of the branch it works on. A name, never an address; one too long to show whole
    is empty."""
    place = place_in(state, transcript, tree, home)
    if isinstance(place, str) or place.git is None:
        return {"commits": [], "more": False}
    said = place.git.output("log", "-z", f"-n{COMMITS + 1}", f"--skip={max(0, skip)}",
                            "--no-show-signature", "--format=%H%n%an%n%cI%n%s", "HEAD", "--")
    rows = [c.split("\n", 3) for c in _said(_text(said or b"")).split("\0") if c]
    return {"commits": [{"id": r[0], "who": r[1] if len(r[1]) <= TITLE_LONG else "",
                         "when": r[2], "title": r[3][:TITLE_LONG]}
                        for r in rows[:COMMITS] if len(r) == 4], "more": len(rows) > COMMITS}


def commit_files(state: dict[str, Any], transcript: Path | None, commit: str, *,
                 tree: str = "", home: Path | None = None) -> dict[str, Any] | None:
    """The answer of GET /sessions/{job}/files/commits/{id}: {changed, more, hidden}, or None when
    the work of this session does not stand on that commit."""
    place = place_in(state, transcript, tree, home)
    if isinstance(place, str) or (ends := _between(place, commit)) is None:
        return None
    named = [r for r in sorted(_committed(place, ends), key=lambda r: str(r["path"]))]
    seen = [r for r in named
            if _never(place, r["path"], *([r["from"]] if "from" in r else [])) is None]
    return {"changed": [r | {k: _said(r[k]) for k in ("path", "from") if k in r}
                        for r in seen[:SHOWN]],
            "more": max(0, len(seen) - SHOWN), "hidden": len(named) - len(seen)}


# ---- finding a file by its name ----------------------------------------------------------------


def _walk(folder: Path) -> list[str]:
    out: list[str] = []
    until, seen = time.monotonic() + WALK_SECS, 0
    for at, folders, files in os.walk(folder):
        folders[:] = sorted(d for d in folders if d not in _SKIP)
        rel = os.path.relpath(at, folder)
        for f in files:
            out.append(f if rel == "." else f"{rel}/{f}")
        seen += len(files) + len(folders)
        if seen > WALK_FILES or time.monotonic() > until:
            break
    return out


def rank(names: list[str], words: str) -> list[str]:
    """The names that hold every word typed, best first: the file's own name before its folders,
    a name that begins with a word before one that only holds it, then the shorter path."""
    parts = words.lower().split()
    if not parts:
        return []
    scored = []
    for path in names:
        low = path.lower()
        if not all(p in low for p in parts):
            continue
        name = low.rsplit("/", 1)[-1]
        score = sum(0 if name in (p, p.rsplit("/", 1)[-1]) or name.rsplit(".", 1)[0] == p else
                    1 if name.startswith(p) else 2 if p in name else 4 for p in parts)
        scored.append((score, len(path), path))
    return [path for _, _, path in sorted(scored)]


def find(state: dict[str, Any], transcript: Path | None, words: str, *,
         tree: str = "", home: Path | None = None) -> dict[str, Any]:
    """The answer of GET /sessions/{job}/files/find: {found: [{path, name}], more}."""
    place = place_in(state, transcript, tree, home) if words.strip() else ""
    if isinstance(place, str):
        return {"found": [], "more": 0}
    if place.git is not None:
        said = place.git.output(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard") or b""
        names = list(dict.fromkeys(map(_text, said.split(b"\0")[:-1])))
    else:
        names = _walk(place.folder)
    ranked = rank(names, words[:200])
    found: list[dict[str, str]] = []
    looked = 0
    for path in ranked:
        if len(found) >= FOUND:
            break
        looked += 1
        if os.path.lexists(place.folder / path) and not path.endswith("/") and _never(
                place, path) is None:
            found.append({"path": _said(path), "name": _said(path.rsplit("/", 1)[-1])})
    return {"found": found, "more": len(ranked) - looked}


# ---- one file's change -------------------------------------------------------------------------

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _patch(said: bytes) -> list[dict[str, Any]]:
    """The hunks of a patch, counted by their own headings so that no line of a file, whatever it
    says, is taken for a heading."""
    hunks: list[dict[str, Any]] = []
    old = new = 0
    for line in said.decode(errors="replace").split("\n"):
        if old <= 0 and new <= 0:
            if m := _HUNK.match(line):
                old, new = int(m[2] or 1), int(m[4] or 1)
                hunks.append({"old": int(m[1]), "new": int(m[3]), "lines": []})
            continue
        sign = line[:1]
        if sign == "\\":
            continue
        old -= sign in (" ", "-", "")
        new -= sign in (" ", "+", "")
        hunks[-1]["lines"].append(line or " ")
    return hunks


def _read_new(path: Path) -> tuple[list[dict[str, Any]], str | None]:
    """(a new file's lines as one hunk, or why there are none)."""
    try:
        if stat.S_ISLNK(os.lstat(path).st_mode):
            return [], "It is a link to another place."
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return [], "It cannot be read."
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return [], "It is not an ordinary file."
        data = os.read(fd, COUNT_BYTES)
    except OSError:
        return [], "It cannot be read."
    finally:
        os.close(fd)
    if b"\0" in data:
        return [], "It is not a text file."
    return ([{"old": 0, "new": 1, "lines": ["+" + ln for ln in data.decode(
        errors="replace").removesuffix("\n").split("\n")]}] if data else []), None if data else (
        "It is empty.")


def _inside(place: Place, path: str) -> bool:
    """Is this a path of the folder, spelled as this module gives them, with no link leading out?"""
    if not path or "\0" in path or len(path) > PATH_MAX or path.startswith("/") or (
            os.path.normpath(path) != path or path.split("/", 1)[0] in ("..", ".")):
        return False
    held = Path(os.path.realpath(os.path.dirname(place.folder / path)))
    return held == place.folder or place.folder in held.parents


def diff(state: dict[str, Any], transcript: Path | None, path: str, commit: str = "", *,
         tree: str = "", home: Path | None = None) -> dict[str, Any] | None:
    """The answer of GET /sessions/{job}/files/diff: {kind, state, diffs} as step_view draws it, or
    None when the file is not changed or not in the folder. Against the main branch; `commit` asks
    for what one commit did to it, and `now` for what is not committed yet."""
    place = place_in(state, transcript, tree, home)
    if isinstance(place, str) or not _inside(place, path):
        return None
    if (why := _never(place, path)) is not None:
        return {"kind": "edit", "state": "changed", "diffs": [
            {"path": path, "added": 0, "removed": 0, "hunks": [], "why": why}]}
    hunks: list[dict[str, Any]] = []
    no: str | None = None
    if place.git is not None:
        ends: tuple[str, ...]
        if commit and commit != "now":
            if (two := _between(place, commit)) is None:
                return None
            ends, rows = two, _committed(place, two)
        else:
            base, name = _base(place.git)
            ends = ("HEAD",) if commit and name is not None else (base or "HEAD",)
            rows = _all_changes(place, ends[0])
        row = next((r for r in rows if r["path"] == path), None)
        if row is None:
            return None
        if row.get("untracked"):
            hunks, no = _read_new(place.folder / path)
        else:
            both = [row["from"], path] if "from" in row else [path]
            if _never(place, both[0]) is not None:
                hunks, no = [], "It was made from a file that is never shown."
            else:
                hunks = _patch(place.git.output("diff", "-p", "-U3", *_DIFF, *ends, "--", *both)
                               or b"")
                no = None if hunks else (
                    "It is not a text file." if row["added"] is None else
                    "Only its name changed." if row["state"] == "renamed" else
                    "It is empty." if row["state"] in ("new", "removed") else
                    "Only its permissions changed.")
    else:
        own = _own_edits(transcript, place, GIT_SECS) if transcript is not None else {}
        did = (own or {}).get(path)
        if did is None or transcript is None:
            return None
        row = {"state": "removed" if not os.path.lexists(place.folder / path) else
               "new" if did["created"] else "changed", "added": did["added"],
               "removed": did["removed"]}
        with transcript.open("rb") as fh:
            for at in did["steps"]:
                fh.seek(at)
                hunks += [h for p, step in _wrote(fh.readline(conversation.MAX_LINE))
                          if Path(os.path.realpath(os.path.dirname(p))) / os.path.basename(p)
                          == place.folder / path for h in step["hunks"]]
    one = step_view._diffs([{"path": path, "hunks": hunks, "new_file": row["state"] == "new"}],
                           room=DIFF_LINES)[0]
    if row["added"] is not None and row["removed"] is not None:
        one |= {"added": row["added"], "removed": row["removed"]}
    if no is not None:
        one["why"] = no
    return {"kind": "edit", "state": row["state"], "diffs": [one]}
