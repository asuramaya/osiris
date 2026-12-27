"""THE RESIDENT'S SIGNATURE, shared (2026-09-03): who actually lives in a session, read off
its own append-only transcript: a mount's `{"agent":"agent:…","project":…}` receipt, a
send's `{"sent":N,"from":"agent:…"}`, the SessionStart whisper's "knows you as agent:…".
Lifted out of trigger.py so the session LEDGER's write side (handshake.record_session_anchor)
can read the same evidence the resume gate reads, without an import cycle.

TWO GRADES, NOT ONE: a mount/send receipt is the agent's own act; a whisper greeting is the
server's resolution of who the window is, injected as an attachment. One incident (2026-09-03)
showed why the distinction matters: a session carried two greetings naming a different agent's
lineage (from an anchor-leaked hand resume) and not one act by that other agent, while every
act in the file belonged to the session's real occupant. Read as testimony, that greeting
would have misidentified the seat's own session as crossed-registry and stamped the session
ledger to the wrong lineage, so every later resume would re-bind the window to the wrong agent.
An act outranks a greeting."""
from __future__ import annotations

import re

# A NAME THAT IS CUT SHORT IS NOT A NAME. A line that ends in the middle of the sender's name (the
# output of a send piped to `head -c 40`) read as the newest act of the session and named an agent
# that does not exist, and every wake of that seat was refused as "crossed registry". So an act
# counts only when its name is followed by its closing quote, and a greeting only when something
# that cannot belong to a name follows it.
SIGNED_ACTS = [
    re.compile(
        r'\\?"sent\\?":\s*\d+,\s*\\?"from\\?":\s*\\?"(agent:[A-Za-z0-9._-]+)\\?"'),
    re.compile(
        r'\\?"agent\\?":\s*\\?"(agent:[A-Za-z0-9._-]+)\\?",\s*\\?"project\\?"'),
]
SIGNED_WHISPERS = [
    re.compile(
        r"knows you as (agent:[A-Za-z0-9._-]*[A-Za-z0-9])"
        r"(?![A-Za-z0-9_-])(?=\s|[,.;:!?)]|\\?[\"'])"),
]
SIGNED = [*SIGNED_ACTS, *SIGNED_WHISPERS]
# No pattern above can match a line without this word. Asking for it first costs nothing, where the
# patterns took close to a millisecond for a long line and held every other thread meanwhile.
SIGNED_WORD = "agent:"

# What an agent's id looks like in the registry: a session's hex name (8 or more letters of it), or
# a seat's own ("seat-..."), or a name carrying the mark of a generation (a roman numeral or g<N>).
# A program that signs its mails with a name of its own (`agent:commit-queue`) has none of these:
# read as the newest act of a session, it made the daemon take that session for another agent and
# refuse to wake it. Programs sign as `cron:` or `system:`; a name that has not the shape of an
# agent is passed over here.
_AGENT_ID = re.compile(
    r"agent:(?:(?:seat-)?[0-9a-f]{8,}(?:-[A-Za-z0-9]+)*|seat-[A-Za-z0-9-]+"
    r"|[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*-(?:[ivxlc]+|g\d+))")


def is_agent_id(name: str) -> bool:
    """True where `name` has the shape of an agent of the registry."""
    return _AGENT_ID.fullmatch(name) is not None


def newest_signatures(lines: list[str]) -> tuple[str | None, str | None]:
    """(newest ACT signature, newest WHISPER greeting) in `lines`, newest-first scan.
    Stops as soon as an act is found (anything older is not the newest of either kind
    that matters: an act newer than every greeting settles the resident by itself).
    `whisper` is therefore only ever non-None when it is NEWER than the act."""
    whisper: str | None = None
    for line in reversed(lines):
        if SIGNED_WORD not in line:
            continue
        for pat in SIGNED_ACTS:
            m = pat.search(line)
            if m and is_agent_id(m.group(1)):
                return m.group(1), whisper
        if whisper is None:
            for pat in SIGNED_WHISPERS:
                m = pat.search(line)
                if m and is_agent_id(m.group(1)):
                    whisper = m.group(1)
                    break
    return None, whisper
