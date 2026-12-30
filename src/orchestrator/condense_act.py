"""Settling and condensing as one act: the person asks once (Condense now, or /compact typed in the
box) and Osiris does both steps in the right order, with one line in the chat saying where it is.

1. If the agent is in the middle of a turn, the request is taken and waits for that turn to end
   (phase "waiting"); nothing is refused.
2. The agent writes its hand-over (phase "saving"), unless the newest one already covers its last
   work (the same rule the stop hook uses: no tool call and no new message since its last complete
   settle). It is asked in words, once; the act then waits for the turn to end and looks again.
3. The program is asked to condense (phase "condensing", the line that already existed while a
   memory is condensed; `condensing.py` says when it ends and `condensed` stays in the chat after).

If the first step does not come (it was asked, the turn ended and the hand-over still does not
cover the work, or it took longer than SAVE_WAIT), the act stops at phase "unsaved" and says so:
the person may condense anyway (`go_on`), or leave it. Nothing is condensed without a hand-over
unless the person says so.

A person may also ask to condense an agent in the middle of a very long turn (`cut=True`, only the
button asks). The turn is then stopped at the next free moment (no call open, nothing running for
the agent, `turn_cut.py`), the agent is woken in the same session with the same settings and writes
its hand-over, is condensed, and is told to go on. If its hand-over does not come it is not
condensed: it is told to go on and the page says so. Whatever was stopped is stopped by its own id,
and a session is never started a second time while it is alive (that would make a copy).

The state of an act is one small file for each session (`~/.local/state/osiris/condense-acts`), so
the page and a restart of the console both see it; the work itself runs as one background task for
each session in this process."""
from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.orchestrator import harness_process, turn_cut

_log = logging.getLogger(__name__)

FOLDER_ENV = "OSIRIS_CONDENSE_ACTS_DIR"
_DEFAULT = "~/.local/state/osiris/condense-acts"
POLL = 3.0                  # seconds between looks at the program's list
GRACE = 20.0                # a turn after the asking is over: how long the hand-over may still come
_TAIL = 256 * 1024          # of the conversation's file, the end is read for the boundary
TURN_WAIT = 6 * 3600.0      # how long a request waits for a turn to end
SAVE_WAIT = 15 * 60.0       # how long the hand-over may take once it is asked for
WORDS_SAVING = (
    "Before your memory is condensed, write your hand-over now: call settle() with what is done, "
    "what is left and what to avoid, and make it the last thing you do in this turn. It is "
    "condensed right after.")

FREE_WAIT = turn_cut.FREE_WAIT
BACK_WAIT = 90.0            # how long a stopped agent may take to be running again
MODE_SETTLE = 2.0           # after it runs again: how long the program has to write its mode down
WORDS_GO_ON = (
    "Your memory was condensed in the middle of your work. Go on where you left off: your "
    "hand-over and the summary tell you where you were, and the folder has what you did. Look at "
    "it before you trust your memory of it.")
WORDS_GO_ON_PLAIN = (
    "Your turn was stopped to condense your memory, and that did not happen. Go on where you left "
    "off.")

WAITING, SAVING, UNSAVED, CONDENSING = "waiting", "saving", "unsaved", "condensing"
FREEING, STOPPING, WAKING, MISSED = "freeing", "stopping", "waking", "missed"
STOPPED = " It is stopped: start it from Home."
SAYS = {
    WAKING: "Waking it to write its hand-over.",
    FREEING: "Waiting for a moment with nothing running to stop its turn at.",
    STOPPING: "Stopping its turn, then asking for its hand-over.",
    MISSED: "No free moment came, so nothing was stopped.",
    WAITING: "Condensing waits for this turn to end.",
    SAVING: "Saving what it knows.",
    UNSAVED: "It did not write its hand-over.",
    CONDENSING: "Condensing its memory.",
}
_TASKS: dict[str, asyncio.Task[None]] = {}


def folder() -> Path:
    return Path(os.environ.get(FOLDER_ENV) or _DEFAULT).expanduser()


def _file(key: str) -> Path:
    return folder() / f"{key[:8]}.json"


def read(session: str) -> dict[str, Any] | None:
    """The act of this session: {phase, since, by, keep, why?} or None."""
    try:
        got = json.loads(_file(session).read_text())
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) and got.get("phase") in SAYS else None


def _write(session: str, record: dict[str, Any] | None) -> None:
    path = _file(session)
    if record is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record))
    os.replace(tmp, path)


def line(act: dict[str, Any] | None) -> str:
    """The one line for the chat: where it is, in plain words."""
    if not act:
        return ""
    text = SAYS.get(str(act.get("phase")), "")
    if act.get("phase") == UNSAVED and act.get("why"):
        text = f"{text} {act['why']}"
    return text


def covered(transcript: str | None) -> bool:
    """Does the newest complete settle cover the agent's last work? The rule of the stop hook: no
    tool call that did something and no new message since it. Not known counts as not covered."""
    if not transcript:
        return False
    from scripts.osiris_hook import _since_settle, _uncovered

    return not _uncovered(_since_settle(transcript))


def _turn_over(row: dict[str, Any] | None) -> bool:
    from src.orchestrator import agent_acts

    if row is None or not agent_acts._alive(row):
        return False
    if not agent_acts._busy(row):
        return True
    # The list says "busy" for an agent that holds a standing watch even when its turn is over
    # (seen on a real session: its own record said done and idle). Its own record is asked then:
    # idle, and nothing but watches running.
    state = turn_cut.state_of(str(row.get("id") or ""))
    return bool(state and state.get("tempo") == "idle" and not turn_cut.running_now(state))


async def _row(session: str, list_sessions: Any) -> dict[str, Any] | None:
    from src.orchestrator import agent_acts

    row, _ = await agent_acts._checked(session, list_sessions)
    return row


async def _wait_turn(session: str, list_sessions: Any, limit: float) -> dict[str, Any] | None:
    """The session's row once it is between turns; None when it went away or `limit` ran out."""
    end = time.monotonic() + limit
    while time.monotonic() < end:
        row = await _row(session, list_sessions)
        if row is None:
            return None
        if _turn_over(row):
            return row
        await asyncio.sleep(POLL)
    return None


def _forget(session: str, _task: Any) -> None:
    _TASKS.pop(session, None)


def _transcript(session: str) -> str | None:
    from src.orchestrator import conversation

    state = conversation.find_job(session[:8])
    path = conversation.find_transcript(state) if state else None
    return str(path) if path else None


def _size(session: str) -> int:
    path = _transcript(session)
    try:
        return os.stat(path).st_size if path else 0
    except OSError:
        return 0


async def _run(
    pool: Any, session: str, keep: str, by: str, list_sessions: Any, adapter: Any,
    save_wait: float, turn_wait: float, *, since: str | None = None, asked: bool = False,
) -> None:
    from src.orchestrator import agent_acts, wake_periods

    base = {"since": since or datetime.now(UTC).isoformat(), "by": by, "keep": keep}
    try:
        row = await _row(session, list_sessions)
        if row is not None and not _turn_over(row):
            _write(session, {**base, "phase": WAITING})
            row = await _wait_turn(session, list_sessions, turn_wait)
        if row is None:
            _write(session, None)
            return
        sid = str(row.get("sessionId") or session)
        if not covered(_transcript(session)):
            _write(session, {**base, "phase": SAVING})
            size = _size(session)
            if not asked:
                said = await adapter.say(session_id=sid, text=WORDS_SAVING)
                if not said.get("said"):
                    _write(session, {**base, "phase": UNSAVED,
                                     "why": str(said.get("why") or "It could not be asked.")})
                    return
            saved = await _wait_saved(session, list_sessions, save_wait, size)
            if saved is None:
                return
            if not saved:
                _write(session, {**base, "phase": UNSAVED,
                                 "why": "It was asked, and its hand-over still does not cover "
                                        "its last work."})
                return
        await _condense(pool, session, sid, keep, base, adapter, agent_acts, wake_periods)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - an act that broke says so, never hangs the page
        _log.warning("settling and condensing failed for %s", session, exc_info=True)
        _write(session, {**base, "phase": UNSAVED, "why": "Something went wrong on the way."})
    finally:
        _TASKS.pop(session[:8], None)


async def _wait_saved(session: str, list_sessions: Any, limit: float, size: int) -> bool | None:
    """Wait for the hand-over after it was asked for: True when its turn is over and it covers the
    work; False when it does not come (the time ran out, or a turn began after the asking, is over
    and the hand-over still does not cover the work after GRACE more); None when the session went
    away. A turn counts as begun when the program's list shows it at work or the conversation's file
    grew since the asking."""
    end = time.monotonic() + limit
    began = False
    over_since: float | None = None
    while time.monotonic() < end:
        await asyncio.sleep(POLL)
        row = await _row(session, list_sessions)
        if row is None:
            _write(session, None)
            return None
        if not _turn_over(row):
            began, over_since = True, None
            continue
        if covered(_transcript(session)):
            return True
        began = began or _size(session) > size
        if began:
            over_since = over_since if over_since is not None else time.monotonic()
            if time.monotonic() - over_since >= GRACE:
                return False
    return False


async def _condense(
    pool: Any, session: str, sid: str, keep: str, base: dict[str, Any], adapter: Any,
    agent_acts: Any, wake_periods: Any,
) -> None:
    got = await adapter.compact(session_id=sid, keep=keep)
    if not got.get("said"):
        _write(session, {**base, "phase": UNSAVED,
                         "why": str(got.get("why") or "It was not sent.")})
        return
    seat = await agent_acts._seat_of(pool, session)
    if seat is not None:
        await wake_periods.hold(pool, seat)         # no scheduled wake while it condenses
    _write(session, {**base, "phase": CONDENSING, "condensing_at": datetime.now(UTC).isoformat()})


# ── condensing in the middle of a very long turn ──

def _effort_of(session: str, row: dict[str, Any] | None) -> str | None:
    from src.orchestrator import harness_panel

    state = turn_cut.state_of(session)
    if state is None:
        return None
    try:
        got = harness_panel.read(state, row).get("effort")
    except Exception:  # noqa: BLE001 - not readable is not known
        return None
    return str(got) if got else None


async def _wait_free(session: str, list_sessions: Any, limit: float) -> tuple[str, str]:
    """Wait for a free moment: ("free", ""), ("over", "") when the turn ended by itself,
    ("gone", "") when the session went away, or ("none", why) when `limit` ran out."""
    end = time.monotonic() + limit
    why = ""
    while True:
        row = await _row(session, list_sessions)
        if row is None:
            return "gone", ""
        if _turn_over(row):
            return "over", ""
        free, why = await asyncio.to_thread(turn_cut.free_moment, session)
        if free:
            return "free", ""
        if time.monotonic() >= end:
            return "none", why
        await asyncio.sleep(POLL)


def _gap(session: str, row: dict[str, Any] | None, before: dict[str, Any]) -> str | None:
    return turn_cut.truth_gap(turn_cut.state_of(session), row, before)


async def _wait_state(session: str, list_sessions: Any, limit: float, alive: bool) -> bool:
    """Wait until the session is alive (or, with `alive` False, not alive any more)."""
    from src.orchestrator import agent_acts

    end = time.monotonic() + limit
    while time.monotonic() < end:
        row = await _row(session, list_sessions)
        if (row is not None and agent_acts._alive(row)) == alive:
            return True
        await asyncio.sleep(1.0)
    return False


async def _run_cut(
    pool: Any, session: str, keep: str, by: str, list_sessions: Any, adapter: Any,
    save_wait: float, turn_wait: float, free_wait: float, *, since: str | None = None,
    prior: str | None = None, watches: list[str] | None = None, mode_was: str | None = None,
) -> None:
    """The act for an agent in the middle of a turn. `prior` is the phase a restarted console found
    in the file: only a stop that was written down is followed by a start (an agent somebody
    else stopped is not started)."""
    from src.orchestrator import agent_acts, wake_periods

    base: dict[str, Any] = {"since": since or datetime.now(UTC).isoformat(), "by": by,
                            "keep": keep, "cut": True,
                            "watches": watches if watches is not None else turn_cut.watches_of(
                                turn_cut.state_of(session)),
                            "mode_was": mode_was or turn_cut.chat_mode(
                                turn_cut.state_of(session), None)}
    try:
        row = await _row(session, list_sessions)
        if row is None:
            _write(session, None)
            return
        sid = str(row.get("sessionId") or session)
        before = turn_cut.options_of(turn_cut.state_of(session))
        if before is None:
            _write(session, {**base, "phase": MISSED, "why": "Its settings (model, permission mode "
                             "and folder) cannot be read, so nothing was stopped."})
            return
        effort = await asyncio.to_thread(_effort_of, session, row)
        if prior == SAVING:
            size = _size(session)
        elif prior == WAKING and agent_acts._alive(row):    # woken, and the console went
            if _turn_over(row) and not await asyncio.to_thread(covered, _transcript(session)):
                await adapter.say(session_id=sid, text=WORDS_SAVING)
            _write(session, {**base, "phase": SAVING})
            await _saved_then_condense(pool, session, sid, keep, base, effort, list_sessions,
                                       adapter, save_wait, _size(session), agent_acts, wake_periods)
            return
        else:
            if agent_acts._alive(row):
                if not _turn_over(row) and prior in (None, FREEING, STOPPING, WAITING):
                    gap = await asyncio.to_thread(_gap, session, row, before)
                    if gap:
                        _write(session, {**base, "phase": MISSED, "why": f"{gap} Nothing was "
                                         "stopped."})
                        return
                if not _turn_over(row):
                    _write(session, {**base, "phase": FREEING})
                    got, why = await _wait_free(session, list_sessions, free_wait)
                    if got == "gone":
                        _write(session, None)
                        return
                    if got == "none":
                        _write(session, {**base, "phase": MISSED,
                                         "why": f"{why} It was tried for "
                                                f"{int(free_wait // 60)} minutes."})
                        return
                    if got == "over":       # its turn ended by itself: the ordinary act
                        _write(session, {k: v for k, v in base.items() if k != "cut"})
                        await _run(pool, session, keep, by, list_sessions, adapter, save_wait,
                                   turn_wait, since=str(base["since"]))
                        return
                    gap = await asyncio.to_thread(_gap, session, row, before)
                    if gap:                 # it changed while a free moment was waited for
                        _write(session, {**base, "phase": MISSED, "why": f"{gap} Nothing was "
                                         "stopped."})
                        return
                    _write(session, {**base, "phase": STOPPING})
                    stopped = await adapter.stop(session_id=sid)
                    if not stopped.get("stopped") or not await _wait_state(
                            session, list_sessions, BACK_WAIT, alive=False):
                        _write(session, {**base, "phase": MISSED, "why": "It could not be stopped, "
                                         "so it was left as it was."})
                        return
                else:                       # between turns already: the ordinary act
                    _write(session, {k: v for k, v in base.items() if k != "cut"})
                    await _run(pool, session, keep, by, list_sessions, adapter, save_wait,
                               turn_wait, since=str(base["since"]))
                    return
            elif prior not in (STOPPING, WAKING):   # not running, and not stopped by this act
                _write(session, None)
                return
            await _bring_back(pool, session, sid, keep, base, before, effort, list_sessions,
                              adapter, save_wait, agent_acts, wake_periods)
            return
        await _saved_then_condense(pool, session, sid, keep, base, effort, list_sessions, adapter,
                                   save_wait, size, agent_acts, wake_periods)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - an act that broke says so, never hangs the page
        _log.warning("condensing in a turn failed for %s", session, exc_info=True)
        try:
            row = await _row(session, list_sessions)
            down = row is not None and not agent_acts._alive(row)
        except Exception:  # noqa: BLE001 - not known is said as stopped, the safe reading
            down = True
        _write(session, {**base, "phase": UNSAVED, "why": "Something went wrong on the way."
                         + (STOPPED if down else "")})
    finally:
        _TASKS.pop(session[:8], None)


async def _bring_back(
    pool: Any, session: str, sid: str, keep: str, base: dict[str, Any], before: dict[str, Any],
    effort: str | None, list_sessions: Any, adapter: Any, save_wait: float, agent_acts: Any,
    wake_periods: Any,
) -> None:
    """The agent is stopped: read the end of its file again, wake it in the same session with the
    same settings and ask for the hand-over (or, where one covers its work, for the condensing)."""
    from src.orchestrator import transcript_cut

    path = _transcript(session)
    seen = await asyncio.to_thread(transcript_cut.scan_end, Path(path)) if path else None
    if seen is None:
        _write(session, {**base, "phase": UNSAVED, "why": "Its chat could not be read after the "
                         "stop, so it was not started again." + STOPPED})
        return
    await asyncio.to_thread(turn_cut.keep_mark, session, seen["last_free"])
    words = WORDS_SAVING + turn_cut.loose_words(seen["open"]) + turn_cut.watch_words(
        base.get("watches") or [])
    if not seen["open"] and await asyncio.to_thread(covered, path):
        words = ("/compact " + keep).strip()        # the watches are named when it goes on
    row = await _row(session, list_sessions)
    if row is not None and agent_acts._alive(row):      # two bodies on one chat is never made
        _write(session, {**base, "phase": UNSAVED, "why": "It is running again already, so it "
                         "was not started a second time."})
        return
    _write(session, {**base, "phase": WAKING})
    try:
        await adapter.resume(repo=before["folder"], session_id=sid, prompt=words)
    except Exception:  # noqa: BLE001 - the program said no: it is stopped, and that is said
        _log.warning("waking %s failed", session, exc_info=True)
        _write(session, {**base, "phase": UNSAVED, "why": "Claude Code did not start it again, "
                         "so its hand-over was not written." + STOPPED})
        return
    if not await _wait_state(session, list_sessions, BACK_WAIT, alive=True):
        _write(session, {**base, "phase": UNSAVED, "why": "It did not start again, so its "
                         "hand-over was not written." + STOPPED})
        return
    wrong = turn_cut.kept(before, turn_cut.options_of(turn_cut.state_of(session)))
    if not wrong:
        wrong = await _mode_after(session, list_sessions, str(base.get("mode_was") or ""))
    if wrong:
        await adapter.stop(session_id=sid)
        _write(session, {**base, "phase": UNSAVED, "why": f"{wrong} It was stopped again, "
                         "and nothing was condensed." + STOPPED})
        return
    if words.startswith("/compact"):
        await _after_asking(pool, session, sid, base, effort, list_sessions, adapter,
                            agent_acts, wake_periods, asked_condense=True)
        return
    _write(session, {**base, "phase": SAVING})
    await _saved_then_condense(pool, session, sid, keep, base, effort, list_sessions, adapter,
                               save_wait, _size(session), agent_acts, wake_periods)


async def _mode_after(session: str, list_sessions: Any, was: str) -> str | None:
    """None when the chat is in a mode that is not looser than it was in before the stop (the
    program writes it into the chat when it starts again, so it is waited for a little); else
    why not, in words."""
    await asyncio.sleep(MODE_SETTLE)
    for _ in range(20):
        row = await _row(session, list_sessions)
        now = turn_cut.chat_mode(turn_cut.state_of(session), row)
        if now is not None and was:
            return "It came back in a looser permission mode." if turn_cut.looser(was, now) else (
                None if now == was else "It came back in another permission mode.")
        await asyncio.sleep(1.0)
    return "Its permission mode cannot be read after the restart."


async def _saved_then_condense(
    pool: Any, session: str, sid: str, keep: str, base: dict[str, Any], effort: str | None,
    list_sessions: Any, adapter: Any, save_wait: float, size: int, agent_acts: Any,
    wake_periods: Any,
) -> None:
    saved = await _wait_saved(session, list_sessions, save_wait, size)
    if saved is None:
        return
    if not saved:           # no hand-over: it is not condensed, it goes on
        told = await adapter.say(session_id=sid, text=WORDS_GO_ON_PLAIN + turn_cut.watch_words(
            base.get("watches") or []))
        _write(session, {**base, "phase": UNSAVED, "why": (
            "It was told to go on, and it was not condensed." if told.get("said")
            else "It could not be told to go on: say it yourself.")})
        return
    await _after_asking(pool, session, sid, base, effort, list_sessions, adapter,
                        agent_acts, wake_periods, keep=keep)


async def _after_asking(
    pool: Any, session: str, sid: str, base: dict[str, Any], effort: str | None,
    list_sessions: Any, adapter: Any, agent_acts: Any, wake_periods: Any, *, keep: str = "",
    asked_condense: bool = False,
) -> None:
    """The hand-over is there: restore how hard it thinks if the restart lost it, ask for the
    condensing (unless it was asked for with the wake-up), then wait for it and say go on."""
    row = await _row(session, list_sessions)
    now = await asyncio.to_thread(_effort_of, session, row)
    if effort and now != effort and adapter.effort_levels() and effort in adapter.effort_levels():
        await adapter.set_effort(session_id=sid, level=effort)
    if asked_condense:
        seat = await agent_acts._seat_of(pool, session)
        if seat is not None:
            await wake_periods.hold(pool, seat)
        _write(session, {**base, "phase": CONDENSING,
                         "condensing_at": datetime.now(UTC).isoformat()})
    else:
        await _condense(pool, session, sid, keep, base, adapter, agent_acts, wake_periods)
        if (read(session) or {}).get("phase") != CONDENSING:
            return
    await _go_on_after(session, sid, list_sessions, adapter)


async def _go_on_after(session: str, sid: str, list_sessions: Any, adapter: Any) -> None:
    """Wait for the condensing to be over (a boundary in the file and the turn over), then tell the
    agent to go on, and let the line go."""
    from src.orchestrator import condensing

    act = read(session) or {}
    asked = _when(act.get("condensing_at") or act.get("since")) or datetime.now(UTC)
    end = time.monotonic() + condensing.LIMIT.total_seconds()
    while time.monotonic() < end:
        await asyncio.sleep(POLL)
        row = await _row(session, list_sessions)
        if row is None:
            _write(session, None)
            return
        if _turn_over(row) and await asyncio.to_thread(_boundary_after, session, asked):
            told = await adapter.say(session_id=sid, text=WORDS_GO_ON + turn_cut.watch_words(
                act.get("watches") or []))
            if told.get("said"):
                _write(session, None)
            else:
                _write(session, {**act, "phase": UNSAVED, "why": "It is condensed, but it could "
                                 "not be told to go on: say it yourself."})
            return
    _write(session, {**act, "phase": UNSAVED, "why": "The condensing did not finish in time."})


def mark_condensing(session: str, by: str = "osiris", keep: str = "") -> None:
    """The condensing was asked for by something other than the button (Osiris's own, at its
    point, after the hand-over): the same line, by whom."""
    now = datetime.now(UTC).isoformat()
    _write(session, {"phase": CONDENSING, "since": now, "condensing_at": now, "by": by,
                     "keep": keep})


async def start(
    pool: Any, session: str, keep: str = "", *, by: str = "you", list_sessions: Any = None,
    adapter: Any = None, save_wait: float = SAVE_WAIT, turn_wait: float = TURN_WAIT,
    cut: bool = False, free_wait: float = FREE_WAIT,
) -> dict[str, Any]:
    """Take the request and begin the act: {ok, detail}. A running turn is not a refusal: the act
    waits for it, or with `cut` (the button) stops it at a free moment and goes on after the
    condensing. Refused in words when the agent is not running, an act is already going, or, with
    `cut`, its settings cannot be read."""
    from src.orchestrator import agent_acts

    adapter = adapter or harness_process.ClaudeAdapter()
    row, refused = await agent_acts._checked(session, list_sessions)
    if row is None:
        return {"ok": False, "detail": refused}
    who = agent_acts._name(row)
    if not agent_acts._alive(row):
        return {"ok": False, "detail": f"{who} is not running. Start it from Home first."}
    keep = " ".join((keep or "").split())[:500]
    mine = read(session)
    running = session[:8] in _TASKS and not _TASKS[session[:8]].done()
    if running or (mine and mine.get("phase") == CONDENSING and not _stale(mine)):
        return {"ok": False, "detail": f"{who} is being condensed already: {line(mine)}"}
    in_turn = agent_acts._alive(row) and not _turn_over(row)
    cutting = cut and in_turn
    if cutting and turn_cut.options_of(turn_cut.state_of(session)) is None:
        return {"ok": False, "detail": f"{who}'s settings (model, permission mode and folder) "
                                       "cannot be read, so nothing was started."}
    if cutting:
        gap = await asyncio.to_thread(
            turn_cut.truth_gap, turn_cut.state_of(session), row,
            turn_cut.options_of(turn_cut.state_of(session)) or {})
        if gap:
            return {"ok": False, "detail": f"{gap} Nothing was started: change it back "
                                           "first, or condense when its turn ends."}
    # a file with no task behind it (the console restarted) is not an act that is going on
    if cutting:
        task = asyncio.create_task(_run_cut(pool, session, keep, by, list_sessions, adapter,
                                            save_wait, turn_wait, free_wait))
    else:
        task = asyncio.create_task(_run(pool, session, keep, by, list_sessions, adapter,
                                        save_wait, turn_wait))
    _TASKS[session[:8]] = task
    await agent_acts._record(pool, "condense", session, row, True, "asked to save and condense")
    if cutting:
        said = (f"{who} is in a turn. It is stopped at the next free moment (nothing running, "
                f"for up to {int(free_wait // 60)} minutes), writes its hand-over, is condensed "
                "and goes on.")
    elif in_turn:
        said = (f"{who} is in a turn. It writes its hand-over if it needs one and is condensed "
                "when the turn ends.")
    elif await asyncio.to_thread(covered, _transcript(session)):
        said = f"{who} is condensed now: its hand-over covers its last work."
    else:
        said = f"{who} writes its hand-over and is condensed after it."
    return {"ok": True, "detail": said}


async def go_on(
    pool: Any, session: str, *, list_sessions: Any = None, adapter: Any = None,
) -> dict[str, Any]:
    """Condense anyway, after the hand-over did not come (the person's word)."""
    from src.orchestrator import agent_acts, wake_periods

    adapter = adapter or harness_process.ClaudeAdapter()
    act = read(session)
    row, refused = await agent_acts._checked(session, list_sessions)
    if row is None:
        return {"ok": False, "detail": refused}
    if act is None or act.get("phase") != UNSAVED:
        return {"ok": False, "detail": "There is nothing waiting for that."}
    who = agent_acts._name(row)
    if not _turn_over(row):
        return {"ok": False, "detail": f"{who} is in the middle of a turn. Wait until that ends."}
    base = {k: act[k] for k in ("since", "by", "keep") if k in act}
    await _condense(pool, session, str(row.get("sessionId") or session), str(act.get("keep") or ""),
                    base, adapter, agent_acts, wake_periods)
    now = read(session)
    ok = bool(now and now.get("phase") == CONDENSING)
    return {"ok": ok, "detail": f"Asked {who} to condense, without a hand-over." if ok
            else str((now or {}).get("why") or "It was not sent.")}


def leave(session: str) -> dict[str, Any]:
    """The person leaves it: the line goes and nothing is condensed."""
    task = _TASKS.pop(session[:8], None)
    if task is not None:
        task.cancel()
    _write(session, None)
    return {"ok": True, "detail": "It is left as it was."}


def _stale(act: dict[str, Any]) -> bool:
    """A condensing that was asked longer ago than the program's own limit is over."""
    from src.orchestrator import condensing

    stamp = _when(act.get("condensing_at") or act.get("since"))
    return stamp is None or datetime.now(UTC) - stamp > condensing.LIMIT


def _when(value: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _boundary_after(session: str, asked: datetime) -> bool:
    """Is a compact_boundary newer than `asked` at the end of the conversation's file? Only the end
    of the file is read."""
    path = _transcript(session)
    if not path:
        return False
    try:
        with open(path, "rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            fh.seek(max(0, size - _TAIL))
            tail = fh.read()
    except OSError:
        return False
    for raw in tail.split(b"\n"):
        if b'"compact_boundary"' not in raw:
            continue
        try:
            at = _when(json.loads(raw).get("timestamp"))
        except ValueError:
            continue
        if at is not None and at > asked:
            return True
    return False


def end_if_over(session: str, condensing_now: bool) -> None:
    """The line goes when the program's own condensing line is not there and the condensing is
    over: the conversation's file holds a compact_boundary newer than the moment condensing was
    ASKED for, or the program's own limit (`condensing.LIMIT`) has passed since."""
    act = read(session)
    if act and act.get("cut") and session[:8] in _TASKS:        # its own task ends it, after it
        return                                                  # has told the agent to go on
    if act and act.get("phase") == CONDENSING and not condensing_now:
        asked = _when(act.get("condensing_at") or act.get("since"))
        if asked is None or _stale(act) or _boundary_after(session, asked):
            _write(session, None)


async def resume_all(
    pool: Any, *, list_sessions: Any = None, adapter: Any = None, save_wait: float = SAVE_WAIT,
    turn_wait: float = TURN_WAIT,
) -> int:
    """At the console's start: go on with every act that was waiting or saving when it stopped
    (its work was a task of the old process); one older than its waits is said to be unsaved, since
    nobody knows what happened to it. Returns how many were taken up."""
    adapter = adapter or harness_process.ClaudeAdapter()
    taken = 0
    try:
        files = sorted(folder().glob("*.json"))
    except OSError:
        return 0
    for path in files:
        session = path.stem
        act = read(session)
        if (not act or session in _TASKS or act.get("phase") not in (
                WAITING, SAVING, FREEING, STOPPING, WAKING, CONDENSING)):
            continue
        if act["phase"] == CONDENSING and not (act.get("cut") and not _stale(act)):
            continue
        began = _when(act.get("since"))
        if began is None or (datetime.now(UTC) - began).total_seconds() > turn_wait + save_wait:
            _write(session, {**act, "phase": UNSAVED, "why": "The console was restarted on the "
                             "way, and too much time has passed to go on."})
            continue
        if act["phase"] == CONDENSING:      # a cut act: go on once its condensing is over
            row = await _row(session, list_sessions)
            if row is None:
                _write(session, None)
                continue
            task = asyncio.create_task(_go_on_after(
                session, str(row.get("sessionId") or session), list_sessions, adapter))
            task.add_done_callback(functools.partial(_forget, session))
        elif act.get("cut"):
            task = asyncio.create_task(_run_cut(
                pool, session, str(act.get("keep") or ""), str(act.get("by") or "you"),
                list_sessions, adapter, save_wait, turn_wait, FREE_WAIT, since=str(act["since"]),
                prior=str(act["phase"]), watches=list(act.get("watches") or []),
                mode_was=str(act.get("mode_was") or "") or None))
        else:
            task = asyncio.create_task(_run(
                pool, session, str(act.get("keep") or ""), str(act.get("by") or "you"),
                list_sessions, adapter, save_wait, turn_wait, since=str(act["since"]),
                asked=act["phase"] == SAVING))
        _TASKS[session] = task
        taken += 1
    return taken
