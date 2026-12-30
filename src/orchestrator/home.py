"""Home: who is running, what is stopped until the operator acts, and what happened since they
last looked. Read-only. Sessions come from Claude Code itself, which already reports each one as
working, waiting or done, so no agent has to post its status anywhere."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg

from src.orchestrator import (
    asked,
    condense_act,
    condensing,
    harness_process,
    program_notes,
    programs,
)
from src.orchestrator.line_title import line_title
from src.orchestrator.requests import REQUEST_DAYS

_log = logging.getLogger(__name__)

JOBS = harness_process.jobs_root()
VISITS = Path.home() / ".osiris" / "console-visits.jsonl"

# How long an ended session stays on Home, and how long an agent's request does before it only
# counts as an older one in the mailbox: a first screen of backlog hides the urgent item.
ENDED_FOR = timedelta(hours=24)
REQUEST_FOR = timedelta(days=REQUEST_DAYS)
LOOK_BACK = timedelta(days=7)
LINE_FRESH = timedelta(minutes=5)   # how long a session's own status line is taken for "now"
# A record that says "working" while nothing was written for this long is a dead one (its record
# moves with every step it takes): it is counted and shown as idle, never as at work.
WORKING_STALE = timedelta(hours=1)
AWAITING_LIMIT = timedelta(hours=2)   # a command that ran longer does not keep an agent busy

_NAME_TAG = re.compile(r"^\[[^\]]*\]\s*")
_MAIL = re.compile(r"┌─ osiris mail.*?from\s*:\s*([\w.-]+)", re.S)
_ORDER = {"waiting": 0, "working": 1, "condensing": 1, "awaiting": 2, "idle": 3,
          "finished": 4, "stopped": 5}

ListSessions = Callable[[], Awaitable[list[dict[str, Any]]]]


def read_jobs(root: Path = JOBS) -> dict[str, dict[str, Any]]:
    """`{job id: its state file}`. A file being rewritten as we read is skipped this time."""
    jobs: dict[str, dict[str, Any]] = {}
    for path in root.glob("*/state.json"):
        try:
            state = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(state, dict):
            jobs[path.parent.name] = state
    return jobs


def session_url(job: dict[str, Any]) -> str | None:
    """The session's own page, from the id Claude Code records for remote control."""
    bridge = str(job.get("bridgeSessionId") or "")
    return f"https://claude.ai/code/session_{bridge[4:]}" if bridge.startswith("cse_") else None


def _when(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _state_of(row: dict[str, Any] | None, job: dict[str, Any]) -> str:
    if row is None:
        return "finished" if job.get("state") == "done" else "stopped"
    # "busy" is also said of a session whose turn is over while a command it started still runs (a
    # server, a watch); its own record tells the two apart: only an "active" one is in a turn. A
    # record that does not say is taken at the list's word.
    if row.get("status") == "busy" and job.get("tempo") not in ("idle", "blocked"):
        return "working"
    if row.get("status") == "waiting" or "blocked" in (row.get("state"), job.get("state")):
        return "waiting"
    if row.get("status") == "busy" and _holds(job):
        return "awaiting"   # its turn is over, its own command still runs: not asleep
    return "finished" if "done" in (row.get("state"), job.get("state")) else "idle"


_said_unreadable: list[float] = []


def _say_unreadable(why: str) -> None:
    """Write down why Claude Code's list could not be read, once in ten minutes: with no list
    nobody can be written to or started, and for ten hours nothing said so."""
    now = time.monotonic()
    if _said_unreadable and now - _said_unreadable[0] < 600:
        return
    _said_unreadable[:] = [now]
    _log.error("Claude Code's list of sessions cannot be read, so the console can write to "
               "nobody and start nobody: %s", why)


_FIRST_AWAITED: dict[str, datetime] = {}   # when each session was first seen waiting


def _holds(job: dict[str, Any]) -> str:
    """What a finished turn still has running that the session itself started: "command" (a shell
    command), "helper" or "work" (anything else but a monitor, which watches and holds nothing).
    "" if nothing."""
    flight = job.get("inFlight")
    if not isinstance(flight, dict) or int(flight.get("tasks") or 0) < 1:
        return ""
    kinds = [str(k) for k in (flight.get("kinds") or [])]
    real = [k for k in kinds if k != "monitor"]
    if not real:
        return ""
    if "local_bash" in real:
        return "command"
    return "helper" if any("agent" in k for k in real) else "work"


def _waits_for(held: str, doing: str) -> str:
    """The words for what it waits for: its tests, its build, a helper, or a running command."""
    if held == "helper":
        return "Waiting for a helper"
    step = (doing or "").lower()
    if "test" in step:
        return "Waiting for its tests"
    if "build" in step:
        return "Waiting for its build"
    return "Waiting for a running command"


def _can(row: dict[str, Any] | None, job: dict[str, Any], sure: bool) -> list[str]:
    """What the operator can do to this session from Home (home_actions.py does it). Nothing
    when Claude Code's list could not be read: restarting a running session cuts it off."""
    if row is not None:
        return ["send"] if row.get("kind", "background") == "background" else []
    return ["resume"] if sure and job else []


_STEPS = (
    (r"git|gh", "Working with git"),
    (r"pytest|py\.test|vitest|jest|mocha|(?:cargo|npm|pnpm|yarn|go|bun) test", "Running tests"),
    (r"ruff|mypy|eslint|tsc|pyright|flake8|prettier|(?:cargo|go) (?:clippy|check|vet)",
     "Checking the code"),
    (r"(?:cargo|npm|pnpm|yarn|go|bun|uv) (?:build|run build|sync|install|add)|make|pip3?|"
     r"npm|pnpm|yarn", "Building"),
    (r"ls|cat|head|tail|less|grep|rg|ugrep|find|fd|sed|awk|wc|sort|uniq|stat|tree|diff|file|"
     r"du|df|pwd|echo|printf|which|realpath|basename|dirname|readlink", "Looking through files"),
    (r"sleep|wait", "Waiting a moment"),
    (r"curl|wget|http|httpie", "Calling a service"),
    (r"systemctl|journalctl|ps|pgrep|pkill|kill|top|lsof|ss|ip|ping", "Checking services"),
    (r"docker|podman|kubectl", "Working with containers"),
    (r"psql|pg_dump|pg_restore|redis-cli|sqlite3", "Looking at a database"),
    (r"osiris", "Using Osiris"),
    (r"python3?|node|deno|bash|sh|ruby|perl", "Running a script"),
    (r"rm|mv|cp|mkdir|touch|chmod|ln|tar|zip|unzip", "Changing files"),
    (r"ssh|scp|rsync", "Talking to another machine"),
)
_WRAPPERS = {"sudo", "time", "nohup", "env", "command", "exec", "nice", "uv", "xargs", "timeout"}
_SECRETISH = re.compile(r"[=?@:]|^\$|^['\"]")
_FILEISH = re.compile(r"[/\\]|\.[A-Za-z0-9]{1,6}(?:\W|$)")


GENERIC_STEPS = frozenset({"Running a script", "Running a command"})
_LOOP_OPENERS = {"for", "case", "function", "select"}     # a whole segment that names nothing
_LOOP_WORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "}", "(", ")"}
_LOOP_ENDS = {"done", "fi", "esac"}
# a loop's condition, or the time said at the end of a wait: not a program
_NOTHING = {"true", "false", ":", "[", "[[", "test", "date"}


# What only prepares the shell: it names nothing
_SETUP = {"cd", "export", "set", "umask", "ulimit", "trap", "shopt", "source", ".", "unset",
          "declare", "local", "readonly", "alias", "pushd", "popd"}
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1.*?\n\s*\2\b", re.DOTALL)
_FOLLOWS = re.compile(
    r"\b(?:(?:docker|podman|kubectl)\s+(?:compose\s+)?logs|journalctl|tail)(?=[^;&|]*?"
    r"\s(?:-[a-zA-Z]*[fF]|--follow)\b)(?P<rest>[^;&|>]*)")
_SERVES = re.compile(
    r"\b(?:http\.server|uvicorn|gunicorn|(?:wrangler(?:\.js)?|vite|next|astro|npm run|pnpm|yarn)\s+"
    r"(?:dev|serve|preview)|[\w.-]*(?:serve|server|srv)\.(?:m?js|c?js|ts|py))\b(?P<rest>[^;&|>]*)")
_PORT = re.compile(r"(?:--port[= ]|-p[= ]?|^\s*|\s|:)(\d{4,5})\b")
_REPEATS = re.compile(
    r"\b(?:while|until)\b.*?\bdo\b.*?\bsleep\s+(\d+)([smh]?)\b.*?\bdone\b", re.DOTALL)


def _every(secs: int) -> str:
    for size, one, many in ((3600, "hour", "hours"), (60, "minute", "minutes")):
        if secs >= size and secs % size == 0:
            n = secs // size
            return f"every {one}" if n == 1 else f"every {n} {many}"
    return "every second" if secs == 1 else f"every {secs} seconds"


def _lasting(command: str) -> str:
    """What a command that stays running does: serves a page, follows a log, or looks again and
    again. "" for any other. What it serves comes first: a loop before it only waits for it."""
    text = _HEREDOC.sub(" ", command)
    if (serves := _SERVES.search(text)) and (port := _PORT.search(serves["rest"])):
        return f"Server on port {port[1]}"
    if follows := _FOLLOWS.search(text):
        words, skip = [], False
        for w in follows["rest"].split():
            if skip:
                skip = False
            elif w in ("--since", "--tail", "-n", "-c", "--until", "-u", "--unit"):
                skip = w not in ("-u", "--unit")
            elif not w.startswith("-") and not _NOT_A_NAME.search(w) and not _SECRETISH.search(w):
                words.append(w.rsplit("/", 1)[-1])
        return _cut(f"Following the log of {words[-1]}") if words else "Following a log"
    if repeats := _REPEATS.search(text):
        secs = int(repeats[1]) * {"": 1, "s": 1, "m": 60, "h": 3600}[repeats[2]]
        if secs >= 30:      # a shorter one waits for a thing and is named by what comes after
            return f"Checking {_every(secs)}"
    return ""


def _cut(text: str, limit: int = 60) -> str:
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _step_of(command: str) -> str:
    """What a shell command is for, in a few words, never the command itself. A shell loop, a cd, a
    sleep, a variable or a comment at the start says nothing: the first real program names it. A
    lone sleep is 'Waiting a moment'; nothing sensible left is 'Running a script'."""
    if lasting := _lasting(command):
        return lasting
    waited = False
    seen = False
    for part in re.split(r"&&|\|\||;|\n", command):
        words = part.strip().split()
        while words and (words[0] in _LOOP_WORDS or words[0] in _SETUP
                         or "=" in words[0] or words[0] in _WRAPPERS
                         or re.fullmatch(r"-\S*|\d+[smhd]?", words[0])):
            if words[0] in _SETUP and words[0] not in ("export", "set"):
                words = []      # its arguments name nothing either
            elif words[0] == "uv" and words[1:2] == ["run"]:
                words = words[2:]
            else:
                words = words[1:]
        if not words or words[0].startswith("#") or words[0] in _LOOP_OPENERS \
                or words[0] in _LOOP_ENDS or words[0] in _NOTHING:
            continue
        seen = True
        head = " ".join(words[:2]) if len(words) > 1 else words[0]
        base = words[0].rsplit("/", 1)[-1]
        if base in ("sleep", "wait"):
            waited = True
            continue
        for pattern, label in _STEPS:
            if re.fullmatch(pattern, base) or re.fullmatch(pattern, head):
                return label
        return _first_words(words) or "Running a script"
    if waited:
        return "Waiting a moment"
    return "Running a script" if seen or command.strip() else "Running a command"


_NOT_A_NAME = re.compile(r"[*?\[\]|<>&$`\\{}()~]")        # a glob, a pipe, a redirect, an expansion
_AN_ID = re.compile(r"(?:[0-9a-f]{6,}|\d+)(?:[-_.*][\w.*-]*)?$", re.IGNORECASE)


def _first_words(words: list[str]) -> str:
    """A command nothing above names: its first words, as a person reads them. A first word that
    is a glob, a pipe, a redirect or an id ('ab12cd*.jsonl null |') is nothing to say: empty, and
    the caller says 'Running a script'. Up to the first flag or pipe; nothing with =, ?, @ or : in
    it (it may be a key); a path is only its last name; 40 characters."""
    if not words or _NOT_A_NAME.search(words[0]) or _AN_ID.fullmatch(words[0].rsplit("/", 1)[-1]):
        return ""
    out: list[str] = []
    for w in words:
        if w.startswith("-") or _NOT_A_NAME.search(w):
            break           # what follows a flag or a pipe is not the words of the command
        if _SECRETISH.search(w):
            continue
        out.append(w.rsplit("/", 1)[-1] or w)
        if len(out) == 3:
            break
    text = " ".join(out)
    return text if len(text) <= 40 else text[:39].rstrip() + "…"


def plain_status(detail: str) -> str:
    """A session's status line without the raw command or file path in it: what is being done, in
    a few words. Text an agent wrote itself is left alone."""
    text = detail.strip()
    if text.startswith("Running "):
        return _step_of(text[len("Running "):].rstrip("…").strip("() "))
    for verb, label in (("Reading ", "Reading a file"), ("Writing ", "Writing a file"),
                        ("Editing ", "Editing a file")):
        if text.startswith(verb) and _FILEISH.search(text[len(verb):].split(" ")[0]):
            return label
    return text


# a message the session was given, held where its status line stands until it writes the next one
_GIVEN = re.compile(r"\s*(?:<|\(from |Summary: 1\.|You are \S+ [^,]*,? ?agent:|"
                    r"A private Osiris DM|This is \w+, not the operator)")


def _of_before(state: str, job: dict[str, Any]) -> bool:
    """Is it at work while its status line is still the one of the turn before?"""
    return state == "working" and str(job.get("state") or "working") != "working"


def _tells_little(state: str, job: dict[str, Any], now: datetime) -> bool:
    """Is it at work and its line is of before, too old, or only names a kind of command?"""
    if state != "working":
        return False
    at = _when(job.get("updatedAt"))
    return (_of_before(state, job) or (at is not None and now - at > LINE_FRESH)
            or plain_status(str(job.get("detail") or "")) in GENERIC_STEPS | {""})


def asked_words(job: dict[str, Any]) -> str:
    """What the session asks the person, or ""."""
    return asked.title(job.get("block")) or str(job.get("needs") or "")


def _line_of(state: str, job: dict[str, Any], doing: str = "", limit: int = 160) -> str:
    """One line on what the session does now, or what it waits for, in its own words. `doing` is
    what its transcript says of the turn that goes on (doing_now.py), if the line tells little."""
    result = job.get("output")
    if state == "finished" and isinstance(result, dict) and result.get("result"):
        return _short(result["result"], limit)
    needs = asked_words(job)
    if state in ("waiting", "stopped") and needs:
        return _short(needs, limit)
    detail = str(job.get("detail") or "")
    if doing or (_of_before(state, job) and not _MAIL.search(detail)):
        return _short(doing, limit)
    if mail := _MAIL.search(detail):
        return f"Reading mail from {mail.group(1)}"
    if detail in ("", "stopped") or _GIVEN.match(detail):
        return ""
    return _short(plain_status(detail), limit)


def _short(text: Any, limit: int = 160) -> str:
    flat = re.sub(r"\s+", " ", re.sub(r"[*`#]+", "", str(text))).strip()
    return flat if len(flat) <= limit else flat[:limit - 1].rsplit(" ", 1)[0] + "…"


def says(
    state: str, words: str, at: str | None, *, asks: bool = False, waits: str = "",
    quiet: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The one sentence on what an agent does now: {before, words, at, kind}. `words` are the
    agent's own, `before` is what makes them readable, and either can be empty. `at` is there only
    where it is the time of these very words, so a page prints an age only then. The pages print
    this and put nothing together themselves."""
    def out(kind: str, before: str, text: str = "", when: str | None = None) -> dict[str, Any]:
        text = text if before else text[:1].upper() + text[1:]
        return {"before": before, "words": text, "at": when, "kind": kind}

    if quiet is not None:
        return out("paused", "", str(quiet["words"]))
    if state == "condensing":       # what it said before is of before
        return out("condenses", "", "Its memory is being condensed.")
    if asks and state in ("waiting", "stopped"):
        return out("asks", "Asks you:", words, at)
    if state == "waiting":          # for whom is not known: it may be somebody else
        return out("waits", "Waiting:", words, at) if words else out("waits", "", "Waiting.", at)
    if state == "awaiting":
        waits = waits or "Waiting for a running command"
        return out("waits", f"{waits}:", words) if words else out("waits", "", f"{waits}.")
    if state == "working":          # its words may be of the turn that goes on, `at` is not
        return out("works", "", words) if words else out("begins", "", "Has just begun.")
    if state == "stopped":
        return out("off", "Not running. Left off:", words, at) if words \
            else out("off", "", "Not running.")
    return out("last", "Last:", words, at) if words else out("none", "", "Has said nothing yet.")


def says_off(
    headline: str | None, left: datetime | None, seen: datetime | None, now: datetime,
) -> dict[str, Any]:
    """The same for an agent that nobody runs: where its newest hand-over (`left`) says it left
    off, else since when it is away, else only that it does not run."""
    if headline and left:
        return {"before": "Not running. Left off:", "words": headline, "at": left.isoformat(),
                "kind": "off"}
    words = "Not running."
    if last := max((t for t in (left, seen) if t), default=None):
        day = last.astimezone()
        year = f" {day.year}" if day.year != now.astimezone().year else ""
        words = f"Not running since {day.day} {day:%B}{year}."
    return {"before": "", "words": words, "at": None, "kind": "off"}


def sessions(
    listed: list[dict[str, Any]] | None, jobs: dict[str, dict[str, Any]],
    projects: dict[str, str], now: datetime, agents: dict[str, str] | None = None,
    doing: Callable[[dict[str, Any]], str] | None = None,
) -> list[dict[str, Any]]:
    """Every running session, then those that ended lately. `listed` is Claude Code's own list
    of running sessions, or None when it could not be read: the state files alone cannot tell a
    running session from one that died, so each is then marked by its file and `unsure`. `doing`
    reads what a session at work does, asked only where its own line tells little of it."""
    every = {str(r.get("id") or str(r.get("sessionId"))[:8]): r for r in listed or []}
    running = {k: r for k, r in every.items() if harness_process.runs(r)}
    out = []
    for job_id in {*jobs, *every}:
        row, job = running.get(job_id), jobs.get(job_id, {})
        at = _when(job.get("updatedAt"))
        if row is None:
            if job_id not in every and (at is None or now - at > ENDED_FOR):
                continue
            state = _state_of(row, job) if listed is not None else {
                "blocked": "waiting", "done": "finished", "stopped": "stopped"}.get(
                str(job.get("state")), "working")
        else:
            state = _state_of(row, job)
        if state == "working" and at is not None and now - at > WORKING_STALE:
            state = "idle"
        memory = condensing.now({"sessionId": job.get("sessionId") or row.get("sessionId")},
                                now) if row is not None else None
        if memory:      # nobody waits for it and it is not at rest, whatever its list says
            state = "condensing"
        act = condense_act.read(job_id) if row is not None else None
        if act is not None:
            condense_act.end_if_over(job_id, bool(memory))
        since = None
        if state == "awaiting":
            since = _FIRST_AWAITED.setdefault(job_id, at or now)
            if now - since > AWAITING_LIMIT:
                state = "idle"   # a command this long is no sign of an agent at work
        if state != "awaiting":
            _FIRST_AWAITED.pop(job_id, None)
        name = str(job.get("name") or every.get(job_id, {}).get("name") or job_id)
        # a wait nobody can answer (the usage limit, its osiris tools away) is said at the agent
        quiet = quiet_wait(job.get("needs") or job.get("detail"), at, now) \
            if state in ("waiting", "stopped") else None
        # it stopped with a question that nobody answered: the question still stands
        asked = state == "stopped" and quiet is None and job.get("state") == "blocked" \
            and bool(job.get("needs"))
        cwd = str(job.get("cwd") or every.get(job_id, {}).get("cwd") or "")
        now_at = doing(job) if doing is not None and _tells_little(
            state, job, now) else ""
        line = quiet["words"] if quiet else _line_of(state, job, now_at)
        whole = line if quiet else _line_of(state, job, now_at, 1000)
        asked_of = asked_words(job) if state in ("waiting", "stopped") else ""
        waits = _waits_for(_holds(job), doing(job) if doing is not None else "") \
            if state == "awaiting" else ""
        out.append({
            "id": job_id, "session": job_id, "object": (agents or {}).get(job_id),
            "name": _NAME_TAG.sub("", name).capitalize(), "state": state,
            **({"waits": waits, "since": since.isoformat()} if state == "awaiting" and since
               else {"condensing": memory, "since": memory["since"]} if memory else {}),
            **({"asked": True} if asked else {}),
            **({"condense_act": {"phase": act["phase"], "line": condense_act.line(act),
                                 "since": act["since"], "by": act.get("by")}} if act else {}),
            "project": projects.get(job_id) or Path(cwd).name or "elsewhere",
            "line": line, **({"whole": whole} if whole != line else {}),
            "says": says(state, whole, at.isoformat() if at else None,
                         asks=bool(asked_of), waits=waits, quiet=quiet),
            "needs": bool(job.get("needs")), "quiet": quiet,
            "at": at.isoformat() if at else None,
            # the session still runs (a finished turn, not a closed session): the list keeps it
            "open": row is not None,
            "url": session_url(job), "command": harness_process.attach_command(job_id),
            "can": _can(row, job, listed is not None)})
    return sorted(out, key=lambda s: (_ORDER[s["state"]], s["project"], s["name"]))


_MCP = re.compile(r"/mcp\b|\bmcp\b|memory server|osiris (?:tools?|server)|osiris'?s? (?:mcp|tools)",
                  re.IGNORECASE)
_AWAY = re.compile(r"reconnect|restor|\baway\b|\bgone\b|\bdown\b|unavailable|not available|"
                   r"disconnect|\blost\b|missing|not connected|failed to connect|can'?t reach|"
                   r"cannot reach|offline|came back|bring (?:it )?back", re.IGNORECASE)
_LIMIT = re.compile(r"(?:hit|reached|exceeded|used up|out of)\b[^.]{0,40}\blimit|usage limit|"
                    r"5-hour limit|five-hour limit|limit (?:reached|resets)", re.IGNORECASE)
_RESETS = re.compile(r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m", re.IGNORECASE)


def is_reconnect_advice(text: Any) -> bool:
    """A waiting line that speaks of the osiris memory server or its tools being away ('/mcp
    reconnect osiris', 'restore the osiris MCP server so settle can run'): after a restart of the
    memory server its tools are gone and the agent says so. No answer helps it, so it is a quiet
    mark at the agent, never 'needs you'. Not a list of phrases: it speaks of the server or its
    tools AND of their being away."""
    t = str(text or "")
    return len(t) <= 600 and bool(_MCP.search(t)) and bool(_AWAY.search(t))


def quiet_wait(text: Any, at: datetime | None, now: datetime) -> dict[str, Any] | None:
    """What a waiting session is waiting for when no person can answer it: {kind, words, until}.
    'reconnect' (its memory tools are away) and 'paused' (the usage limit: 'You have hit your
    5-hour limit, resets 3:20am'); the reset time, read as this computer's clock after the moment
    the session stopped, says when it can go on. Nothing here starts anything: starting a paused
    agent costs usage, so only a person does it."""
    t = str(text or "")
    if is_reconnect_advice(t):
        return {"kind": "reconnect", "until": None,
                "words": "Its osiris tools are away; nothing you can answer helps it."}
    if not _LIMIT.search(t) or len(t) > 600:
        return None
    m = _RESETS.search(t)
    if m is None:
        return {"kind": "paused", "until": None,
                "words": "Paused by the usage limit; it goes on when the limit resets."}
    hour = int(m[1]) % 12 + (12 if m[3].lower() == "p" else 0)
    base = (at or now).astimezone()
    reset = base.replace(hour=hour, minute=int(m[2] or 0), second=0, microsecond=0)
    if reset <= base:
        reset += timedelta(days=1)
    clock = f"{int(m[1])}:{int(m[2] or 0):02d} {m[3].upper()}M"
    if now >= reset:
        return {"kind": "paused", "until": reset.isoformat(), "words":
                f"The usage limit reset at {clock}: it can go on now. Starting it uses your usage, "
                "so it waits for you."}
    return {"kind": "paused", "until": reset.isoformat(),
            "words": f"Paused by the usage limit until {clock}. It goes on after that."}


async def retired_senders(pool: asyncpg.Pool, senders: list[str]) -> set[str]:
    """Which of these agents sat only on seats that are retired. A request from one of them asks
    nobody any more: nobody can act on the answer. It stays in Mail as it is, not Needs you."""
    if not senders:
        return set()
    rows = await pool.fetch(
        "SELECT f.canonical AS agent FROM links l JOIN objects f ON f.id=l.from_id "
        "JOIN objects s ON s.id=l.to_id WHERE l.type='holds' AND s.type='Seat' "
        "AND f.canonical = ANY($1::text[]) GROUP BY f.canonical "
        "HAVING bool_and(s.status='retired')", list(dict.fromkeys(senders)))
    return {str(r["agent"]) for r in rows}


def needs_you(
    session_rows: list[dict[str, Any]], desk: dict[str, Any], failed: list[dict[str, str]],
    now: datetime, retired: frozenset[str] | set[str] = frozenset(),
) -> tuple[list[dict[str, Any]], int]:
    """What only the operator can move, and how many older requests are left in the mailbox.
    A stopped session, a live request, or a failure; never a notice, an idea or a backlog item."""
    items: list[dict[str, Any]] = []
    for s in session_rows:
        if s.get("quiet") or quiet_wait(s.get("line"), None, now):
            continue        # no answer helps it: a quiet mark at the agent, not a question
        if s["state"] == "waiting" or (s["state"] == "stopped" and s["needs"]):
            items.append({"kind": "session", "label": "Waiting" if s["state"] == "waiting"
                          else "Stopped", "title": f"{s['name']} needs your input"
                          if s["state"] == "waiting" else f"{s['name']} stopped, needing you",
                          "text": s.get("whole") or s["line"], "project": s["project"],
                          "at": s["at"],
                          "url": s["url"], "command": s["command"],
                          "id": s["id"], "session": s["id"], "can": s["can"]})
    older = 0
    for band, label in (("needs_decision", "Decide"), ("needs_hands", "To do")):
        for card in desk.get(band, []):
            # a scheduled job may ask for hands (keys, drives), but its reports are not requests
            sender = str(card["from"])
            if not sender.startswith("agent:") and sender != "cron:at_home":
                continue
            if sender in retired:
                continue        # its seat is retired: nobody is left to act on the answer
            at = _when(card["when"])
            if at is None or now - at > REQUEST_FOR:
                older += 1
                continue
            items.append({"kind": "request", "label": label, "id": card["id"], "from": sender,
                          "title": line_title(card["body"], card.get("headline"), limit=140,
                                              owed_here=True),
                          "text": card["body"],
                          "headline": card.get("headline"),
                          "project": card["from_project"], "at": card["when"],
                          "can": ["answer"] if sender.startswith("agent:") else []})
    items += [{"kind": "failure", "label": "Failed", "title": f["what"], "text": "",
               "command": f"journalctl --user -u {f['unit']} -n 50", "project": None, "at": None,
               "can": []}
              for f in failed]
    return items, older


async def failed_units() -> list[dict[str, str]]:
    """Osiris's own services and scheduled jobs whose last run failed."""
    try:
        out = await programs.printed(
            "systemctl", "--user", "list-units", "osiris*", "--state=failed", "--output=json",
            limit=5)
        rows = json.loads(out or b"[]")
    except (OSError, ValueError, TimeoutError):
        return []
    failed = []
    for r in rows:
        what = re.split(r" [\u2014(]", str(r.get("description") or r["unit"]))[0]
        # a failed timer is worse than a failed run: the job is no longer scheduled at all
        failed.append({"unit": r["unit"], "what": f"{what}: no longer scheduled"
                       if r["unit"].endswith(".timer") else f"{what}: last run failed"})
    return failed


async def happened(pool: asyncpg.Pool, since: datetime) -> list[dict[str, Any]]:
    """Per project since `since`: commits, decisions and threads closed, busiest first."""
    from src.orchestrator.filing import projects_of

    kinds = {r["id"]: r["kind"] for r in await pool.fetch(
        "SELECT id, lower(type) AS kind FROM objects "
        "WHERE type IN ('Commit','Decision') AND created_at > $1 AND status='active' "
        "UNION ALL SELECT DISTINCT a.object_id, 'closed' FROM current_assertions a "
        "JOIN objects o ON o.id=a.object_id AND o.type='Thread' "
        "WHERE a.name='status' AND a.value #>> '{}' = 'resolved' AND a.observed_at > $1",
        since)}
    filed = await projects_of(pool, list(kinds))
    names = {r["id"]: str(r["canonical"]).removeprefix("repo:") for r in await pool.fetch(
        "SELECT id, canonical FROM objects WHERE id = ANY($1::uuid[])", list(set(filed.values())))}
    by: dict[str, Counter[str]] = {}
    for oid, kind in kinds.items():
        if (project := names.get(filed.get(oid))) is not None:
            by.setdefault(project, Counter())[kind] += 1
    return [{"project": p, "commits": c["commit"], "decisions": c["decision"],
             "closed": c["closed"]}
            for p, c in sorted(by.items(), key=lambda kv: (-kv[1].total(), kv[0]))]


async def _mounted_jobs(pool: asyncpg.Pool) -> tuple[dict[str, str], dict[str, str]]:
    """Each session's project, and the latest session of each agent line."""
    from src.orchestrator.agents import _generation

    rows = await pool.fetch(
        "SELECT job_dir, project, agent_id FROM agent_mounts "
        "WHERE job_dir LIKE '%/.claude/jobs/%' ORDER BY last_seen")
    return ({Path(r["job_dir"]).name: str(r["project"]) for r in rows if r["project"]},
            {_generation(r["agent_id"])[0]: Path(r["job_dir"]).name for r in rows
             if r["agent_id"]})


async def _agent_objects(pool: asyncpg.Pool) -> dict[str, str]:
    """Each session's own Agent object on the map, by the identity it mounted under."""
    rows = await pool.fetch(
        "SELECT DISTINCT ON (m.job_dir) m.job_dir, o.id FROM agent_mounts m "
        "JOIN objects o ON o.canonical = m.agent_id AND o.type = 'Agent' "
        "WHERE m.job_dir LIKE '%/.claude/jobs/%' ORDER BY m.job_dir, m.last_seen DESC")
    return {Path(r["job_dir"]).name: str(r["id"]) for r in rows}


async def seatless(
    pool: asyncpg.Pool, session_rows: list[dict[str, Any]], now: datetime,
) -> list[dict[str, Any]]:
    """Agents working without their seat: started but never checked in, or running under a
    seat's name while Osiris knows the session as somebody else. Either way its mail and its
    memory go to an identity nobody is using, and nothing else on the page would say so."""
    from src.orchestrator.agents import _generation
    from src.orchestrator.launch_tickets import never_checked_in

    def item(name: str, title: str, text: str, job: str | None, project: str | None,
             at: str | None) -> dict[str, Any]:
        row = next((s for s in session_rows if s["id"] == job), {})
        return {"kind": "seat", "label": "No seat", "title": f"{name.capitalize()} {title}",
                "text": text, "project": row.get("project") or project, "at": at,
                "url": row.get("url"), "command": row.get("command"),
                "id": row.get("id"), "session": row.get("id"), "can": row.get("can", [])}

    late = await never_checked_in(pool, now)
    out = [item(t["name"], "was started but never checked in",
                "It may not be running, or it may not have reached Osiris.",
                t["session"], t["project"], t["at"].isoformat()) for t in late]
    running = {s["id"]: s for s in session_rows if s["state"] not in ("finished", "stopped")}
    known = {Path(r["job_dir"]).name: _generation(r["agent_id"])[0] for r in await pool.fetch(
        "SELECT job_dir, agent_id FROM agent_mounts WHERE job_dir LIKE '%/.claude/jobs/%'")}
    holders: dict[str, str] = {}
    for r in await pool.fetch(
            "SELECT DISTINCT ON (s.id) lower(h.value #>> '{}') AS handle, a.canonical AS holder "
            "FROM objects s JOIN current_assertions h ON h.object_id=s.id AND h.name='handle' "
            "JOIN links l ON l.to_id=s.id AND l.type='holds' "
            " AND (l.valid_until IS NULL OR l.valid_until > now()) "
            "JOIN objects a ON a.id=l.from_id WHERE s.type='Seat' AND s.status='active' "
            "ORDER BY s.id, h.confidence DESC, h.observed_at DESC, h.id DESC"):
        holders[_generation(r["holder"])[0]] = r["handle"]
    told = {t["session"] for t in late}
    for job, s in running.items():
        if (job not in told and job in known and known[job] not in holders
                and s["name"].lower() in holders.values()):
            out.append(item(s["name"], "is running without its seat",
                            "Osiris knows this session as a visitor, so it does not get "
                            "the seat's mail or history.", job, None, s["at"]))
    return out


def look_since(since: datetime | None, now: datetime) -> datetime:
    """The start of what 'happened' covers: the reader's own, at most LOOK_BACK ago."""
    return max(since or now - timedelta(days=1), now - LOOK_BACK)


async def read_home(
    pool: asyncpg.Pool, *, since: datetime | None = None, now: datetime | None = None,
    list_sessions: ListSessions | None = None,
    failures: Callable[[], Awaitable[list[dict[str, str]]]] = failed_units,
    jobs_root: Path = JOBS,
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    since = look_since(since, now)
    core, done = await asyncio.gather(
        read_home_core(pool, now=now, list_sessions=list_sessions, failures=failures,
                       jobs_root=jobs_root),
        happened(pool, since))
    return join_home(core, since, done)


def join_home(core: dict[str, Any], since: datetime, done: Any) -> dict[str, Any]:
    """Home's answer: the part that does not depend on the reader (read_home_core) and the part
    that does (what happened since `since`), in the order the page has always had them."""
    return {"sessions": core["sessions"], "unsure": core["unsure"], "needs_you": core["needs_you"],
            "older_requests": core["older_requests"], "owed": core["owed"],
            "program": core.get("program", []),
            "since": since.isoformat(), "happened": done, "now": core["now"]}


async def read_home_core(
    pool: asyncpg.Pool, *, now: datetime | None = None,
    list_sessions: ListSessions | None = None,
    failures: Callable[[], Awaitable[list[dict[str, str]]]] = failed_units,
    jobs_root: Path = JOBS,
) -> dict[str, Any]:
    """The same for every reader: the sessions, what needs the operator, what is owed. Kept ready
    once for all of them (see the /home route), where `happened` is read per reader."""
    from src.orchestrator import doing_now
    from src.orchestrator.agents import _generation
    from src.orchestrator.harness_process import roster_strict
    from src.orchestrator.mailbox import read_desk
    from src.orchestrator.trigger import HarnessListUnreadable

    now = now or datetime.now(UTC)

    async def listing() -> list[dict[str, Any]] | None:
        try:
            return await (list_sessions or roster_strict)()
        except HarnessListUnreadable as exc:
            _say_unreadable(str(exc))
            return None

    agents_read = asyncio.ensure_future(_agent_objects(pool))
    listed, jobs, (projects, lines), desk, failed = await asyncio.gather(
        listing(), asyncio.to_thread(read_jobs, jobs_root), _mounted_jobs(pool),
        read_desk(pool), failures())
    agents = await agents_read
    rows = await asyncio.to_thread(sessions, listed, jobs, projects, now, agents, doing_now.of)
    senders = [str(c["from"]) for band in ("needs_decision", "needs_hands")
               for c in desk.get(band, []) if str(c["from"]).startswith("agent:")]
    items, older = needs_you(rows, desk, failed, now, await retired_senders(pool, senders))
    items += await seatless(pool, rows, now)
    program = await program_notes.read(now)
    # a request is answered where it was asked: point it at the session of the agent behind it
    for item in items:
        if item["kind"] == "request" and (
                job := lines.get(_generation(str(item["from"]))[0])) in jobs:
            item["url"] = session_url(jobs[job])
            item["command"] = harness_process.attach_command(job)
            item["session"] = job
    return {"sessions": rows, "unsure": listed is None, "needs_you": items,
            "older_requests": older, "owed": desk.get("owed"), "program": program,
            "now": now.isoformat()}


def record_visit(surface: str, path: Path = VISITS, now: datetime | None = None) -> None:
    """Note which page was opened, on this machine only: whether Home earns its place is decided
    from this after two weeks. Losing a line is fine; failing the page is not."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as f:
            f.write(json.dumps({"at": (now or datetime.now(UTC)).isoformat(timespec="seconds"),
                                "page": surface}) + "\n")
    except OSError:
        return
