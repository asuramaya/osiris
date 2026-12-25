"""What a session is told when the database stopped under it, in plain words.

A raw "connection was closed in the middle of operation" or "cannot call Transaction.__aexit__()"
says nothing a person or a model can act on. The decisions of one settle are saved one after the
other, so a stop can leave some of them written; a repeat of the same words is not saved twice,
which is what makes 'run it again' the right advice."""
from __future__ import annotations

import asyncpg

READS = frozenset({"orient", "search", "recall", "graph_search", "get_status", "get_mail",
                   "inbox", "dossier", "threads", "composition"})

SAVING = ("The database stopped while this was being saved, so part of it may be written and "
          "part not. What was confirmed earlier is safe. Run the same call again once the "
          "database is back: words already saved are not saved twice.")
# a tool whose repeat would do the thing twice (a message, a start): look first
OTHER = ("The database stopped in the middle of this, so it may have been done or not. Once the "
         "database is back, look whether it was before you repeat it.")
REPEATABLE = frozenset({"record_decision", "open_thread", "settle"})
READING = ("The database is not answering right now (it stopped or is starting again). Nothing "
           "was changed. Try again in a moment.")

_CLOSED = ("connection was closed", "connection is closed", "connection has been closed",
           "connection was lost", "terminating connection", "the database system is",
           "connection refused", "connection reset")


def _chain(exc: BaseException) -> list[BaseException]:
    out: list[BaseException] = []
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        out.append(cur)
        seen.add(id(cur))
        cur = cur.__cause__ or cur.__context__
    return out


def _out_of_asyncpg(exc: BaseException) -> bool:
    """Did it come through the database driver? A refused connection can as well be the queue's,
    the console's or a terminal server's, and then the database has not stopped."""
    tb = exc.__traceback__
    while tb is not None:
        if "asyncpg" in tb.tb_frame.f_globals.get("__name__", "").split("."):
            return True
        tb = tb.tb_next
    return False


def database_stopped(exc: BaseException) -> bool:
    for e in _chain(exc):
        if isinstance(e, asyncpg.PostgresConnectionError):
            return True
        if isinstance(e, ConnectionError) and _out_of_asyncpg(e):
            return True
        if isinstance(e, asyncpg.InterfaceError) and any(
                w in str(e).lower() for w in _CLOSED):
            return True
        if isinstance(e, asyncpg.PostgresError) and any(w in str(e).lower() for w in _CLOSED):
            return True
        if isinstance(e, OSError) and _out_of_asyncpg(e) and any(
                w in str(e).lower() for w in _CLOSED):
            return True
    return False


FULL = ("The disk is full, so nothing could be saved or read. Nothing that was already saved was "
        "lost. Free some space, then run the same call again (the database is kept in "
        "Docker's folder: `docker system df` shows what takes the room).")


def disk_full(exc: BaseException) -> bool:
    return any(isinstance(e, asyncpg.DiskFullError) or "no space left on device" in str(e).lower()
               for e in _chain(exc))


def plain(tool: str, exc: BaseException) -> str | None:
    """One sentence for the session, or None when the failure is not the database stopping."""
    if disk_full(exc):
        return FULL
    if not database_stopped(exc):
        return None
    return READING if tool in READS else SAVING if tool in REPEATABLE else OTHER
