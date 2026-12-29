"""Search in conversations, for the operator's console only.

What was said is read from Claude Code's own transcript files, the same ones the conversation page
opens, and from no copy: no word index and nothing written anywhere. A search walks the files
newest first, each file from its end backwards, and works in pieces: one call reads for about a
second and says where it stopped (`next`), and the console asks again for the next piece while the
box is open. Which sessions can be searched is the same rule as the conversation page: a job with a
state file whose current session has a transcript on this machine.

Speed comes from not parsing. A line is looked at only if it starts like a turn (the many
bookkeeping lines do not), is not a tool's output or a thought, nor a call of a tool unless it sends
words or files to somebody, and holds the longest word of the
question in its raw bytes, written as JSON writes it (an umlaut may be escaped, a quote or a line
break always is). Only then is it parsed, and the words are checked on what was really said.

A hit shows one line around the words. A line that looks like it holds a key, a password or a
token is not shown: the hit says so and still opens the conversation. The words are never logged
here and a hit holds only the short line, never the whole message.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from src.orchestrator import conversation, home

BUDGET = 1.0            # seconds one call reads for
MAX_HITS = 20           # hits one call may bring
THREADS = 2             # files read at once
CHUNK = 1024 * 1024
LONGEST_QUERY = 100
SNIPPET = 150           # characters of the line shown around the words
HIDDEN = "A line here is hidden, it looks like it holds a key."
_WHO = ("you", "agent", "peer")
_QUIET_FOR = 2 * 86400  # seconds: a file written this lately is in use, keep its cache

# the beginning of a turn line; bookkeeping lines begin with {"type":...
_TURN = b'{"parentUuid"'
_NOT_SAID = (b'"type":"tool_result"', b'"tool_use_id"', b'"type":"tool_use"', b'"type":"thinking"',
             b'"type":"redacted_thinking"', b'"type":"image"')
# a call that says something to somebody is said, though it is written as a step
_SENDS = (b'"name":"SendMessage"', b'__send"', b'"name":"SendUserFile"')
_BLOCKS = b'"content":[{"'
_AT_START = 1600        # how far into a line its first block says what it is

_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\bsk-(?:ant-)?[A-Za-z0-9_-]{16,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}"
    r"|\bxox[abprs]-[A-Za-z0-9-]{10,}|\bAKIA[0-9A-Z]{16}\b|\bAIza[0-9A-Za-z_-]{30,}"
    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"
    r"|\b(?:password|passwd|secret|token|api[_-]?key|private[_-]?key|credential)s?\b"
    r"[\"']?\s*[:=]\s*[\"']?[^\s\"'<>]{6,}"
    r"|\bpostgres(?:ql)?://[^\s:@/]+:[^\s@/]+@",
    re.IGNORECASE)
# a long token that mixes upper case, lower case and digits (a bare hash is lower case or digits)
_LONG = re.compile(r"[A-Za-z0-9_+/=-]{32,}")


def looks_like_key(text: str) -> bool:
    if _KEY.search(text):
        return True
    for m in _LONG.finditer(text):
        t = m.group(0)
        if (any(c.isupper() for c in t) and any(c.islower() for c in t)
                and any(c.isdigit() for c in t)):
            return True
    return False


def words_of(query: str) -> list[str]:
    seen: list[str] = []
    for w in str(query or "")[:LONGEST_QUERY].casefold().split():
        if w not in seen:
            seen.append(w)
    return seen[:8]


def needles_of(words: list[str]) -> list[bytes]:
    """The raw forms the longest word can take in a file: as written, and as JSON escapes it, in
    lower case (the chunk is lower-cased before it is looked in) and for a non-ASCII word also
    in the other cases, since bytes.lower() leaves those alone."""
    if not words:
        return []
    ascii_words = [w for w in words if w.isascii()]
    word = max(ascii_words or words, key=len)
    forms = {word, word.upper(), word.capitalize(), word.title()} if not word.isascii() else {word}
    out: set[bytes] = set()
    for f in forms:
        out.add(f.encode("utf-8").lower() if f.isascii() else f.encode("utf-8"))
        out.add(json.dumps(f, ensure_ascii=True)[1:-1].encode("ascii").lower())
    return sorted(out)


def _said(raw: bytes) -> bool:
    """Whether a line can be something a person or an agent said, from its beginning only."""
    if not raw.startswith(_TURN):
        return False
    head = raw[:160]
    if b'"attachment":' in head:
        # words sent while the agent worked are kept as an attachment; every other one is a notice
        return b'"attachment":{"type":"queued_command"' in head and (
            b'"commandMode":"prompt"' in raw)
    at = raw.find(_BLOCKS, 0, _AT_START)
    if at >= 0:
        tail = raw[at:at + 200]
        if b'"type":"tool_use"' in tail:
            return any(n in raw for n in _SENDS)
        if any(m in tail for m in _NOT_SAID):
            return False
    return True


def _best_line(text: str, words: list[str]) -> tuple[str, int]:
    """The line of `text` that holds the most of the words (the first such), and where the first
    of them stands in it."""
    best, best_n, best_at = "", -1, 0
    for line in text.split("\n"):
        low = line.casefold()
        n = sum(w in low for w in words)
        if n > best_n:
            best, best_n = line, n
            best_at = min((i for i in (low.find(w) for w in words) if i >= 0), default=0)
    return best, best_at


def _line_around(text: str, words: list[str]) -> str:
    """One line of `text` around the words, at most SNIPPET characters."""
    line, rel = _best_line(text, words)
    if len(line) > SNIPPET:
        a = max(0, rel - SNIPPET // 3)
        tail = "…" if a + SNIPPET < len(line) else ""
        line = ("…" if a else "") + line[a: a + SNIPPET].strip() + tail
    return re.sub(r"\s+", " ", line).strip()


def _wide_line(text: str, words: list[str]) -> str:
    """The same line, up to 4000 characters of it, for the key check (the shown part is shorter)."""
    return _best_line(text, words)[0][:4000]


def hits_in_line(
    raw: bytes, offset: int, words: list[str], intent: str = "",
) -> list[dict[str, Any]]:
    items, _ = conversation.parse_line(offset, raw, intent)
    found: list[dict[str, Any]] = []
    for it in items:
        if it.get("who") not in _WHO and not it.get("out"):
            continue
        text = str(it.get("text") or "")
        low = text.casefold()
        if not text or not all(w in low for w in words):
            continue
        wide = _wide_line(text, words)
        hidden = looks_like_key(wide) or looks_like_key(_line_around(text, words))
        found.append({"at_item": it["id"], "at": it.get("at"),
                      "who": "agent" if it.get("out") else it["who"],
                      "line": "" if hidden else _line_around(text, words), "hidden": hidden})
    return found


def scan_file(
    path: Path, words: list[str], needles: list[bytes], *, end: int | None, deadline: float,
    stop: Callable[[], bool], room: Callable[[], int], intent: str = "",
) -> tuple[list[dict[str, Any]], int | None]:
    """Hits in one file, newest first, reading backwards from `end`. Returns (hits, where to go on
    from) with None when the whole file is done. Stops at the deadline, when told to, or when the
    call has all the hits it may bring."""
    out: list[dict[str, Any]] = []
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return out, None
    try:
        size = os.fstat(fd).st_size
        keep_cache = time.time() - os.fstat(fd).st_mtime < _QUIET_FOR
        pos = size if end is None else min(end, size)
        carry = b""
        skipping = False
        while pos > 0:
            if stop() or time.monotonic() > deadline or len(out) >= room():
                # resume just before the oldest byte not yet looked at, on a line start: the
                # unfinished line is read again
                return out, pos + len(carry) if not skipping else pos
            take = min(CHUNK, pos)
            pos -= take
            block = os.pread(fd, take, pos)
            if not keep_cache and hasattr(os, "posix_fadvise"):
                os.posix_fadvise(fd, pos, take, os.POSIX_FADV_DONTNEED)
            if skipping:
                cut = block.rfind(b"\n")
                if cut < 0:
                    continue
                block, skipping = block[:cut], False
                data = block
            else:
                data = block + carry
            first = data.find(b"\n")
            if first < 0:
                carry = data
                if len(carry) > conversation.MAX_LINE:
                    carry, skipping = b"", True
                continue
            carry = data[:first]
            if len(carry) > conversation.MAX_LINE:
                carry, skipping = b"", True
            body = data[first + 1:]
            if body and any(n in body.lower() for n in needles):
                base = pos + first + 1 if not skipping else pos + first + 1
                offs = []
                o = base
                lines = body.split(b"\n")
                for ln in lines:
                    offs.append(o)
                    o += len(ln) + 1
                for off, ln in reversed(list(zip(offs, lines, strict=True))):
                    if not ln or len(ln) > conversation.MAX_LINE or not _said(ln):
                        continue
                    if not any(n in ln.lower() for n in needles):
                        continue
                    for h in hits_in_line(ln, off, words, intent):
                        out.append(h)
                    if len(out) >= room():
                        return out, off
        if carry and not skipping and _said(carry) and any(n in carry.lower() for n in needles):
            out.extend(hits_in_line(carry, 0, words, intent))
        return out, None
    finally:
        os.close(fd)


# ---- which files, in what order ---------------------------------------------------------------

def _transcripts(projects: Path) -> dict[str, Path]:
    """Session id -> transcript file, from one pass over the folders."""
    found: dict[str, Path] = {}
    try:
        folders = [e.path for e in os.scandir(projects) if e.is_dir()]
    except OSError:
        return found
    for folder in folders:
        try:
            for e in os.scandir(folder):
                if e.name.endswith(".jsonl") and e.is_file():
                    found[e.name[:-6]] = Path(e.path)
        except OSError:
            continue
    return found


def searchable(jobs_root: Path | None = None, projects: Path | None = None) -> list[dict[str, Any]]:
    """The sessions the conversation page can open, newest transcript first:
    {job, path, mtime_ns, size, name, intent}."""
    jobs = home.read_jobs(jobs_root or home.JOBS)
    files = _transcripts(projects or conversation.PROJECTS)
    rows: list[dict[str, Any]] = []
    for job, state in jobs.items():
        sid = str(state.get("sessionId") or "")
        path = files.get(sid) if conversation._SESSION_ID.match(sid) else None
        if path is None:
            continue
        try:
            st = path.stat()
        except OSError:
            continue
        rows.append({"job": job, "path": path, "mtime_ns": st.st_mtime_ns, "size": st.st_size,
                     "name": home._NAME_TAG.sub("", str(state.get("name") or job)).capitalize(),
                     "intent": str(state.get("intent") or "")})
    rows.sort(key=lambda r: (-r["mtime_ns"], r["job"]))
    return rows


# one search at a time: a new run ends the old one, here on the server and not only on the page
_LOCK = threading.Lock()
_CURRENT: dict[str, str | None] = {"run": None}
_POOL = ThreadPoolExecutor(max_workers=THREADS, thread_name_prefix="talk-search")


def begin(run: str) -> None:
    with _LOCK:
        _CURRENT["run"] = run


def ended(run: str) -> bool:
    return _CURRENT["run"] != run


def _niceness(level: int) -> int | None:
    try:
        old = os.getpriority(os.PRIO_PROCESS, threading.get_native_id())
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), level)
        return old
    except (OSError, AttributeError):
        return None


def search_piece(
    query: str, cursor: dict[str, Any] | None, *, run: str,
    cancelled: threading.Event | None = None,
    budget: float = BUDGET, jobs_root: Path | None = None, projects: Path | None = None,
    extra_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """One piece of a search: {hits, next, at, count}. `next` is None when everything has been
    read; otherwise it is the cursor for the following piece."""
    words = words_of(query)
    if not words:
        return {"hits": [], "next": None, "at": None, "count": 0}
    needles = needles_of(words)
    rows = searchable(jobs_root, projects)
    if extra_rows:       # conversations of agents that do not run: the same rows, one per session
        rows = sorted(rows + extra_rows, key=lambda r: (-r["mtime_ns"], r["job"]))
    cursor = cursor or {}
    upto = cursor.get("upto")                       # [mtime_ns, job] of the last file started
    # when the search began: a file never started that was written to after that has a newer date
    # than the cursor knows and is still to do, not skipped
    since = int(cursor.get("since") or time.time_ns())
    seen = {str(j) for j in cursor.get("seen") or []}
    partial = {str(j): int(e) for j, e in (cursor.get("partial") or [])}
    by_job = {r["job"]: r for r in rows}
    queue: list[tuple[dict[str, Any], int | None]] = [
        (by_job[j], e) for j, e in partial.items() if j in by_job]
    for r in rows:
        if r["job"] in partial:
            continue
        behind = upto is not None and (-r["mtime_ns"], r["job"]) <= (-int(upto[0]), str(upto[1]))
        if behind and not (r["mtime_ns"] > since and r["job"] not in seen):
            continue
        if r["job"] in seen and r["mtime_ns"] > since:
            continue
        queue.append((r, None))
    deadline = time.monotonic() + budget
    hits: list[dict[str, Any]] = []
    lock = threading.Lock()
    taken = {"i": 0}
    started: list[dict[str, Any]] = []
    unfinished: dict[str, int] = {}

    def stop() -> bool:
        return ended(run) or bool(cancelled and cancelled.is_set())

    def room() -> int:
        return MAX_HITS - len(hits)

    def worker() -> None:
        old = _niceness(15)
        try:
            while not stop() and time.monotonic() < deadline and room() > 0:
                with lock:
                    i = taken["i"]
                    if i >= len(queue):
                        return
                    taken["i"] += 1
                    row, end = queue[i]
                    if end is None:
                        started.append(row)
                found, left = scan_file(
                    row["path"], words, needles, end=end, deadline=deadline, stop=stop,
                    room=room, intent=row["intent"])
                with lock:
                    for h in found:
                        hits.append({**h, "job": row["job"], "name": row["name"],
                                     **(row.get("hit") or {})})
                        if row.get("opens"):
                            hits[-1]["cursor"] = row["opens"](h["at_item"])
                    if left is not None:
                        unfinished[row["job"]] = left
        finally:
            if old is not None:
                _niceness(old)

    futures = [_POOL.submit(worker) for _ in range(THREADS)]
    for f in futures:
        f.result()
    # files nobody got to are still ahead; those begun and not finished are in `unfinished`
    nxt_i = taken["i"]
    if ended(run):
        return {"hits": [], "next": None, "at": None, "count": 0, "ended": True}
    hits.sort(key=lambda h: str(h.get("at") or ""), reverse=True)
    more = nxt_i < len(queue) or bool(unfinished)
    last = started[-1] if started else None
    nxt = None
    if more:
        # how far the search has got only moves back: a file written to since can be newer
        marks = [(r["mtime_ns"], r["job"]) for r in started]
        if upto is not None:
            marks.append((int(upto[0]), str(upto[1])))
        key = list(min(marks)) if marks else None
        nxt = {"upto": key, "partial": [[j, e] for j, e in unfinished.items()], "since": since,
               "seen": sorted(seen | {r["job"] for r in started} | set(partial))}
    at = None
    if last is not None:
        oldest = min(started, key=lambda r: r["mtime_ns"])
        at = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(oldest["mtime_ns"] / 1e9)) + "Z"
    return {"hits": hits, "next": nxt, "at": at, "count": len(hits)}
