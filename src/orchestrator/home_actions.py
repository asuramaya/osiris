"""What the operator can do from Home: bring a stopped session back, say something to a running
one, and answer a request. Each starts from a click on this machine and says plainly what
happened; none of them reports success it has not seen."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from functools import partial
from pathlib import Path
from typing import Any

import asyncpg

from src.orchestrator.home import JOBS, ListSessions, read_jobs

TEXT_LIMIT = 20_000
# Several sessions starting at once each load a long conversation; one at a time is still quick.
RESUME_LIMIT = 40
_CARRY_ON = "You were cut off before you finished. Carry on from where you stopped."
_LISTED_WITHIN = 20.0

Respawn = Callable[[str], Awaitable[tuple[bool, str]]]
FindJob = Callable[[set[str]], Awaitable[dict[str, Any] | None]]
Say = Callable[[dict[str, Any], str], Awaitable[bool]]


WAITS_FOR_ANSWER = ("It waits for your answer to a question, and these words would be taken "
                    "for it. Nothing was sent. Answer the question first.")


async def _respawn(session: str) -> tuple[bool, str]:
    """Claude Code's own restart: same session, model and permissions, and nothing is spent
    until somebody speaks to it. It would also restart a session that is running, cutting its
    work off, so `resume` makes sure first."""
    from src.orchestrator.harness_process import ClaudeAdapter

    got = await ClaudeAdapter().restart(session_id=session)
    return bool(got["restarted"]), str(got["why"])


async def _list(list_sessions: ListSessions | None) -> list[dict[str, Any]] | None:
    """What runs now (harness_process.runs), or None when it could not be read."""
    from src.orchestrator.harness_process import roster_strict, runs
    from src.orchestrator.trigger import HarnessListUnreadable

    try:
        return [r for r in await (list_sessions or roster_strict)() if runs(r)]
    except HarnessListUnreadable:
        return None


def _ids(row: dict[str, Any]) -> set[str]:
    return {str(row.get("id") or ""), str(row.get("sessionId") or "")[:8]} - {""}


async def resume(
    pool: asyncpg.Pool, session_ids: list[str], *, list_sessions: ListSessions | None = None,
    respawn: Respawn = _respawn, find_job: FindJob | None = None, say: Say | None = None,
    jobs_root: Path = JOBS, wait: float = _LISTED_WITHIN,
) -> list[dict[str, Any]]:
    """Bring each stopped session back, one after another. A session that was cut off in the
    middle of its work is told to carry on; one that had finished, or was waiting, stays quiet
    until spoken to."""
    from src.orchestrator.trigger import SpawnInProgress, seat_spawn_lock

    jobs = await asyncio.to_thread(read_jobs, jobs_root)
    results = []
    for sid in list(dict.fromkeys(session_ids))[:RESUME_LIMIT]:
        job = jobs.get(sid)
        if job is None:
            results.append({"id": sid, "ok": False, "detail": (
                "Claude Code no longer knows this session, so it cannot be brought back from "
                "here. Start the agent from its row in the list.")})
            continue
        agent, seat, elsewhere = await _whose(pool, sid)
        try:
            # the lock every launch and resume of this seat takes, so two can never start at once
            async with seat_spawn_lock(pool, seat or f"session:{sid}", wait=5.0):
                ok, detail = await _resume_one(
                    sid, job, agent, elsewhere, list_sessions, respawn, find_job, say,
                    wait, pool)
        except SpawnInProgress:
            ok, detail = False, "It is already being started. Try again in a minute."
        results.append({"id": sid, "ok": ok, "detail": detail})
    return results


async def _whose(
    pool: asyncpg.Pool, sid: str,
) -> tuple[str | None, str | None, str | None]:
    """(the agent this session is, the seat it sits in, who holds that seat instead of it)."""
    from src.orchestrator.agents import _generation

    row = await pool.fetchrow(
        "SELECT agent_id, seat_id FROM agent_mounts WHERE job_dir LIKE '%/.claude/jobs/' || $1 "
        "ORDER BY last_seen DESC NULLS LAST LIMIT 1", sid)
    if row is None or not row["agent_id"]:
        return None, None, None
    line = _generation(str(row["agent_id"]))[0]
    held = await pool.fetch(
        "SELECT t.canonical AS seat, f.canonical AS holder FROM links l "
        "JOIN objects f ON f.id=l.from_id JOIN objects t ON t.id=l.to_id "
        "WHERE l.type='holds' AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "AND t.type='Seat' AND t.status='active'")
    for r in held:
        if _generation(str(r["holder"]))[0] == line:
            return str(row["agent_id"]), str(r["seat"]), None
    for r in held:
        if row["seat_id"] and r["seat"] == row["seat_id"]:
            return str(row["agent_id"]), str(r["seat"]), str(r["holder"])
    return str(row["agent_id"]), None, None


async def _resume_one(
    sid: str, job: dict[str, Any], agent: str | None, elsewhere: str | None,
    list_sessions: ListSessions | None,
    respawn: Respawn, find_job: FindJob | None, say: Say | None, wait: float,
    pool: asyncpg.Pool,
) -> tuple[bool, str]:
    running = await _list(list_sessions)
    if running is None:
        return False, ("Claude Code's list of running sessions could not be read, so this one "
                       "may still be running. Nothing was started. Try again in a moment.")
    up = set().union(*map(_ids, running))
    if sid in up:
        return True, "It is already running."
    if elsewhere:
        return False, ("Another session now runs this agent. Nothing was started; look for it in "
                       "the list.")
    if agent and await _same_agent_running(pool, agent, up):
        return False, ("The same agent is already running in another session. Nothing was "
                       "started; look for it in the list.")
    ok, said = await respawn(sid)
    if not ok:
        return False, (f"Claude Code could not start it: {said or 'it gave no reason'}. "
                       "Try again in a moment.")
    for _ in range(max(1, int(wait))):
        if sid in set().union(*map(_ids, await _list(list_sessions) or [])):
            break
        await asyncio.sleep(1 if wait >= 1 else 0)
    else:
        return False, "Claude Code said it restarted, but it is not in the list of running " \
                      "sessions yet. Look again in a minute."
    if job.get("state") not in ("working", "running"):
        return True, "Running again. It waits for you to say something."
    sent, _ = await send(sid, _CARRY_ON, find_job=find_job, say=say, person=False)
    return True, ("Running again, and told to carry on." if sent else
                  "Running again, but it could not be told to carry on. Send it a message.")


async def _same_agent_running(pool: asyncpg.Pool, agent: str, up: set[str]) -> str | None:
    from src.orchestrator.agents import _generation

    line = _generation(agent)[0]
    for r in await pool.fetch(
            "SELECT job_dir, agent_id FROM agent_mounts WHERE job_dir LIKE '%/.claude/jobs/%' "
            "AND (agent_id=$1 OR agent_id LIKE $1 || '-%')", line):
        job = Path(r["job_dir"]).name
        if job in up and _generation(str(r["agent_id"]))[0] == line:
            return job
    return None


def peer_words(sender: str, text: str) -> str:
    """Words an agent sends through the console, marked so the page never shows them as the
    operator's (conversation.PEER_MARK reads the mark back)."""
    return f"(from {sender.strip()}, an agent, not the operator) {text.strip()}"


async def known_agent(pool: asyncpg.Pool, name: str) -> str | None:
    """The roster's own spelling of an agent's or seat's name, or None when nobody has it."""
    name = name.strip()
    if not name or len(name) > 60 or any(c in name for c in "(),\n"):
        return None
    row = await pool.fetchrow(
        "SELECT a.value #>> '{}' AS n FROM current_assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE o.type IN ('Seat','Agent') AND o.status='active' AND a.name IN ('name','handle') "
        "AND lower(a.value #>> '{}') = lower($1) LIMIT 1", name)
    return str(row["n"]) if row else None


async def send(
    session: str, text: str, *, find_job: FindJob | None = None, say: Say | None = None,
    sender: str | None = None, list_sessions: ListSessions | None = None, person: bool,
    typed: bool = False,
) -> tuple[bool, str]:
    """Say `text` to a running session, as the operator typing in its window would, or, when
    `sender` names an agent (already checked against the roster), as that agent. With
    `list_sessions`, the list the page was drawn from, whoever does not run there is refused
    first: page and answer never differ. `person`: these are the words the person typed to it,
    the only ones that may reach a session that waits for an answer. `typed`: the person wrote them
    in the box of that chat, so a "/" at the start is a command of the program, as in its own
    window; everywhere else it is delivered as words."""
    from src.orchestrator import harness_process

    if (wrong := _bad(text)) is not None:
        return False, wrong
    if list_sessions is not None:
        up = await _list(list_sessions)
        if up is not None and session not in set().union(*map(_ids, up)):
            return False, harness_process.NOT_RUNNING
    job = await (find_job or harness_process.find_job)({session}) if session else None
    if job is None:
        return False, harness_process.NOT_RUNNING
    words = peer_words(sender, text) if sender else text.strip()
    if words[:1] == "!":            # the program would run it as a command, not read it as words
        return False, harness_process.SHELL_REFUSED
    order = typed and sender is None and words.startswith("/")
    if not person and await asyncio.to_thread(harness_process.asks_a_person, job):
        return False, WAITS_FOR_ANSWER
    if not await (say or partial(harness_process.speak, person=person, command=order))(job, words):
        return False, "Claude Code did not take the message, so it was not sent. Try again."
    return True, "Handed to the session. A busy one reads it after its current step."


async def answer(pool: asyncpg.Pool, request: int, text: str, *,
                 more: bool = False) -> tuple[bool, str]:
    """Answer an agent's request. The reply goes to the agent's seat or line, so it arrives even
    if the session that asked has ended, and the request leaves the desk. A request that has its
    answer takes no second one, unless `more` says it is a further word on purpose; "you decide"
    is not an answer yet, so a real one may follow it."""
    from src.db.session_lock import session_lock_connection
    from src.orchestrator.decide import DECIDE_TEXT, TAKE_BACK_TEXT
    from src.orchestrator.mailbox import OPERATOR_ADDR, ack_messages, send_message

    if (wrong := _bad(text)) is not None:
        return False, wrong
    asked = await pool.fetchrow(
        "SELECT from_agent, thread_id FROM fleet_messages WHERE id=$1 AND to_project=$2 "
        "AND to_agent IS NULL", request, OPERATOR_ADDR)
    if asked is None:
        return False, "That question is not there any more, so it cannot be answered."
    if not str(asked["from_agent"]).startswith("agent:"):
        return False, "A scheduled job sent this, and it cannot read an answer."
    # One answer to one request, also when two windows send at the same moment: the check and the
    # write happen under one lock on the request (held by a connection of its own), so the second
    # one finds the first answer and gives it back instead of writing another.
    async with session_lock_connection(pool) as lock:
        await lock.execute("SELECT pg_advisory_lock(hashtext('answer-request'), $1::int)", request)
        try:
            said_so_far = [] if more else [str(r["body"]) for r in await pool.fetch(
                "SELECT body FROM fleet_messages WHERE reply_to=$1 AND from_agent=$2 "
                "ORDER BY id", request, OPERATOR_ADDR)]
            first = next((b for b in said_so_far
                          if not b.endswith((DECIDE_TEXT, TAKE_BACK_TEXT))), None)
            if (first is None and said_so_far and text.strip().endswith(DECIDE_TEXT)
                    and said_so_far[-1].endswith(DECIDE_TEXT)):
                first = "You decide."
            if first is not None:
                said = " ".join(str(first).split())
                return False, ("It was already answered: "
                               + (said if len(said) <= 200 else said[:199] + "\u2026"))
            try:
                await send_message(pool, from_agent=OPERATOR_ADDR, from_project=None,
                                   body=text.strip(), reply_to=request, grade="ask")
            except ValueError as exc:
                return False, str(exc)
        finally:
            await lock.execute(
                "SELECT pg_advisory_unlock(hashtext('answer-request'), $1::int)", request)
    # the desk shows one card for a whole exchange, so the answer settles all of it
    await ack_messages(pool, OPERATOR_ADDR, [r["id"] for r in await pool.fetch(
        "SELECT id FROM fleet_messages WHERE to_project=$1 AND to_agent IS NULL "
        "AND (id=$2 OR (thread_id=$3 AND from_agent=$4 AND id<=$2))",
        OPERATOR_ADDR, request, asked["thread_id"], asked["from_agent"])],
        reader_agent=OPERATOR_ADDR)
    return True, ("Answered. The agent is woken if it can be; if not, it reads this when it "
                  "next looks.")


def _bad(text: str) -> str | None:
    if not text.strip():
        return "There is nothing to send yet. Type something first."
    return (f"That is over {TEXT_LIMIT:,} characters. Make it shorter, or send it as a "
            "document." if len(text) > TEXT_LIMIT else None)
