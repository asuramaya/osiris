"""What `osiris launch` and `osiris resume` say to a person at a terminal.

At most three short lines by default: what happened and, only when needed, one next step as a
command to copy. Internals (the harness's quirks, ledger rows, hop counts, byte sizes, model
ids, a refusal's full diagnostic) sit behind `--verbose`. Pure text, no I/O, so the wording is
pinned by tests and one voice serves both verbs.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

_UNTRUSTED = re.compile(r"not trusted", re.I)


def is_untrusted(text: object) -> bool:
    """Claude Code refused a directory the user has not trusted yet."""
    return bool(_UNTRUSTED.search(str(text)))


def home_short(path: str) -> str:
    """`/home/me/code/x` as `~/code/x`, for a line a person reads and copies."""
    home = str(Path.home())
    if path == home:
        return "~"
    if path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


_TRUST_DIR = re.compile(r"`claude` in (\S+?) once", re.I)


def untrusted_line(verb: str, cwd: str, detail: object = "") -> str:
    """Granting trust stays the person's own act; osiris only says exactly where. The
    harness names the directory it refused; that one is used when the message carries it."""
    m = _TRUST_DIR.search(str(detail))
    if m:
        cwd = m.group(1)
    short = home_short(cwd)
    name = Path(cwd).name or short
    return (f"osiris {verb}: {name} is not trusted by Claude Code yet: run  "
            f"cd {short} && claude  , accept, then {verb} again.")


def first_sentence(text: object, limit: int = 160) -> str:
    """The first sentence of a diagnostic, never cut mid-word, for the default line."""
    flat = " ".join(str(text).split())
    m = re.match(r"(.+?[.!?])(?:\s|$)", flat)
    out = m.group(1) if m else flat
    if len(out) > limit:
        out = out[:limit].rsplit(" ", 1)[0] + "..."
    return out


def tree_restored(verb: str, line: str) -> str:
    """One line when a seat's worktree had been removed and was put back."""
    return f"osiris {verb}: " + line.replace(str(Path.home()), "~", 1) + "."


def running(verb: str, handle: str, window: str | None) -> str:
    where = f" ('{window}' in claude agents)" if window else ""
    return f"osiris {verb}: {handle} is running{where}."


def started_new(handle: str, window: str | None) -> str:
    """The fresh-session half of launch's one answer ("continued <sid>" is `resumed`)."""
    where = f" ('{window}' in claude agents)" if window else ""
    return f"osiris launch: {handle} started a new session{where}."


def already_running(verb: str, handle: str) -> str:
    return f"osiris {verb}: {handle} is already running; nothing started."


def started_not_visible(verb: str, handle: str) -> str:
    return (f"osiris {verb}: {handle} was started but is not in claude agents yet; "
            "check `osiris fleet` in a few seconds.")


def never_appeared(verb: str, handle: str, session: str) -> str:
    return (f"osiris {verb}: {handle} did not start (session {session} never appeared). "
            f"Check: claude logs {session}")


def resumed(verb: str, handle: str, sid: str) -> str:
    return f"osiris {verb}: {handle} resumed (session {sid[:8]})."


def not_seated(verb: str, handle: str) -> str:
    return (f"osiris {verb}: {handle} is running, but its seat is not confirmed yet. "
            f"If it does not check in, Home will say so.")


def nothing_to_resume(handle: str) -> str:
    return (f"osiris resume: {handle} has nothing to resume. "
            f"Start a new session instead: osiris launch {handle}")


def cannot_verify(verb: str, handle: str, sid: str) -> str:
    return (f"osiris {verb}: {handle}'s last session ({sid[:8]}) can't be confirmed as its "
            f"own, so it was not resumed. Start a new session instead: osiris launch {handle}")


def other_account(verb: str, handle: str) -> str:
    return (f"osiris {verb}: {handle}'s history is from another Claude account; continued "
            "from osiris's copy (brief + recall).")


def rebuild_hint(sid: str) -> str:
    """The ready alternatives, one short line, after the other-account note."""
    return f"Also: osiris rebuild-transcript {sid[:8]} --to crush|dsh"


def how_to_open(to: str, session_id: str, where: str, cwd: str | None) -> str:
    """The one command that opens a rebuilt session, so nobody has to look it up."""
    if to == "crush":
        return f"open it: cd {home_short(where)} && crush --session {session_id}"
    if to == "dsh":
        return (f"open it: cd {home_short(cwd or where)} && npx @deepseek-ai/dsh web, then "
                f"choose session {session_id}")
    return f"open it from {home_short(where)}"


def would_not_start(verb: str, handle: str, reason: object) -> str:
    return (f"osiris {verb}: Claude Code would not start {handle}: "
            f"{first_sentence(reason).rstrip('.')}. Nothing is running.")
