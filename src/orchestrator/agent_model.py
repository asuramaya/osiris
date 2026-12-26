"""Change the model an agent runs on, from the console.

Two ways, both found by trial on throwaway sessions:

  now   the running session is stopped and its own conversation is continued with `--model`
        (Claude Code has no supported way to switch a background session in place: typing
        `/model` into it asks a question that only a person at its terminal can answer, and
        then saves the choice as the default for every new session on the computer, which is
        never what this means). The session keeps its name and its conversation; for a seat the
        same path as starting a seat again is used, so the seat is held again.
  next  the seat remembers the model (`intended_model`), and the next time the seat is started
        or continued from here it runs on it. Nothing running is touched. A start caused by
        incoming mail uses the computer's default wake model instead; that is said in the answer.

NEVER SEND A SLASH COMMAND INTO A SESSION FROM ANY CODE, here or anywhere. `/model` typed into a
running background session asks a question only a person at its terminal can answer, and then saves
the choice as the default model for every new session on the computer. A test fails if this module
ever uses the daemon's reply channel.

Two things are refused rather than risked: a session that has a working folder of its own (a
worktree), because Claude Code's `rm`, which clearing a stopped session needs, deletes that folder;
and a session that is mid-turn, unless told to interrupt.

Each answer is plain words {ok, detail}; each try is kept in the audit log."""
from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import asyncpg

from src.orchestrator import agent_acts
from src.orchestrator.home import ListSessions

SETTINGS = Path.home() / ".claude" / "settings.json"
ALIASES = ("opus", "sonnet", "haiku")
# A model name is words and digits, never a place for spaces, quotes, newlines or flags: some
# names come from what agents say they run on, and the list must not offer what they typed.
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,79}(\[[0-9a-z]{1,8}\])?$")
OPERATOR = agent_acts.OPERATOR
WHEN = ("now", "next")

Resume = Callable[..., Awaitable[dict[str, Any]]]
Spawn = Callable[..., Awaitable[str | None]]


async def models_offered(
    pool: asyncpg.Pool, settings_file: Path | None = None,
) -> list[dict[str, str]]:
    """The models that can be offered, from what is actually known and never a hand-kept list:
    the aliases Claude Code takes (`opus`, `sonnet`, `haiku`), the models Claude Code has itself
    recorded settings for on this computer, and the models agents here have really run on."""
    found: dict[str, str] = {a: "a name Claude Code accepts" for a in ALIASES}
    try:
        recorded = json.loads((settings_file or SETTINGS).read_text()).get("modelSettings") or {}
        for key in recorded if isinstance(recorded, dict) else []:
            if _NAME.match(str(key)):
                found.setdefault(str(key), "recorded by Claude Code on this computer")
    except (OSError, ValueError):
        pass
    try:
        for r in await pool.fetch(
                "SELECT DISTINCT a.value #>> '{}' AS model FROM current_assertions a "
                "WHERE a.name='source_model' AND a.observed_at > now() - interval '60 days'"):
            if r["model"] and str(r["model"]).startswith("claude-") and _NAME.match(
                    str(r["model"])):
                found.setdefault(str(r["model"]), "an agent here ran on it in the last 60 days")
    except Exception:  # noqa: BLE001 - the list is still useful without the graph's part
        pass
    return [{"id": k, "why": v} for k, v in sorted(found.items())]


# ── Names: what a model is called to a person (the page never parses ids) ───────────────────────
FAMILIES = ("opus", "fable", "sonnet", "haiku")     # the order a menu shows them in
_ID = re.compile(r"^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?(?:\[[0-9a-z]{1,8}\])?$")


def describe(model_id: str | None) -> dict[str, Any]:
    """{id, name, family, version, alias}: 'claude-opus-5-6' is 'Opus 5.6' of the family 'opus',
    version (5, 6). An alias ('opus') says the same as a model and is flagged `alias`; an id that
    does not read as a model keeps itself as its name, in the family 'other'."""
    text = str(model_id or "")
    if text in ALIASES:
        return {"id": text, "name": text.capitalize(), "family": text, "version": [0, 0],
                "alias": True}
    m = _ID.match(text)
    if not m:
        return {"id": text, "name": text, "family": "other", "version": [0, 0], "alias": False}
    major, minor = int(m[2]), int(m[3]) if m[3] else None
    name = f"{m[1].capitalize()} {major}" + (f".{minor}" if minor is not None else "")
    return {"id": text, "name": name,
            "family": m[1], "version": [major, minor or 0], "alias": False}


def menu(offered: list[dict[str, str]], current: str | None = None) -> dict[str, Any]:
    """The models in the order a person wants them: `in_use` (the one running, if known), then
    `newest` (one per family, by FAMILIES order, the highest version) and `older` (the rest,
    family order then newest first). No alias is a row of its own; `id` stays as the tooltip."""
    rows = [{**describe(m["id"]), "why": m["why"]} for m in offered]
    named = [r for r in rows if not r["alias"]]
    best: dict[str, dict[str, Any]] = {}
    for r in named:
        if r["family"] not in best or r["version"] > best[r["family"]]["version"]:
            best[r["family"]] = r
    order = {f: i for i, f in enumerate(FAMILIES)}
    newest = sorted(best.values(), key=lambda r: order.get(r["family"], 99))
    ids = {r["id"] for r in newest}
    older = sorted((r for r in named if r["id"] not in ids),
                   key=lambda r: (order.get(r["family"], 99), [-v for v in r["version"]], r["id"]))
    return {"in_use": describe(current) if current else None, "newest": newest, "older": older}


async def _seat_object(pool: asyncpg.Pool, seat: str) -> str | None:
    found = await pool.fetchval(
        "SELECT id::text FROM objects WHERE type='Seat' AND status='active' AND canonical=$1",
        seat)
    return str(found) if found else None


async def change(
    pool: asyncpg.Pool, *, model: str, when: str, session: str | None = None,
    seat: str | None = None, interrupt: bool = False, settings_file: Path | None = None,
    list_sessions: ListSessions | None = None, run: agent_acts.Run | None = None,
    attached: agent_acts.Attached | None = None, resume: Resume | None = None,
    spawn: Spawn | None = None, wait: float = agent_acts._SETTLE_WAIT,
) -> dict[str, Any]:
    """Change the model of one session or one seat. Refuses, in plain words, an unknown model,
    a session that is mid-turn (unless `interrupt`), and anything it cannot do."""
    run = run or agent_acts._run
    attached = attached or agent_acts._someone_attached
    model = (model or "").strip()
    if when not in WHEN:
        return {"ok": False, "detail": "Choose now or next time it starts."}
    if model not in {m["id"] for m in await models_offered(pool, settings_file)}:
        return {"ok": False, "detail": f"{model!r} is not a model this computer has used. "
                                       "Choose one from the list."}
    row: dict[str, Any] | None = None
    if session:
        row, refused = await agent_acts._checked(session, list_sessions)
        if row is None:
            return {"ok": False, "detail": refused}
        seat = seat or await agent_acts._seat_of(pool, session)
    if not session and not seat:
        return {"ok": False, "detail": "Say which agent: a session or a seat."}
    who = agent_acts._name(row) if row else str(seat)
    if when == "next":
        out = await _next(pool, seat, who, model)
    else:
        out = await _now(pool, row, seat, who, model, interrupt, list_sessions, run, attached,
                         resume, spawn, wait)
    await agent_acts._record(pool, "model", session or str(seat), row or {"name": who},
                             bool(out["ok"]), f"{when}: {model}: {out['detail']}")
    return out


async def _next(pool: asyncpg.Pool, seat: str | None, who: str, model: str) -> dict[str, Any]:
    import uuid
    from datetime import UTC, datetime

    from src.actions.core import Actions

    if not seat or (obj := await _seat_object(pool, seat)) is None:
        return {"ok": False, "detail": f"{who} has no seat, and only a seat remembers a model "
                                       "for its next start. Change it now instead."}
    from src.orchestrator.capture import _CONF, _EC

    await Actions(pool).assert_property(
        uuid.UUID(obj), "intended_model", model, "analyst:operator", datetime.now(UTC), _CONF,
        evidence_class=_EC)
    return {"ok": True, "detail": (
        f"Next time {who} is started or continued from here, it runs on {model}. It keeps its "
        "current model until then, also when mail wakes it.")}


async def _now(
    pool: asyncpg.Pool, row: dict[str, Any] | None, seat: str | None, who: str, model: str,
    interrupt: bool, list_sessions: ListSessions | None, run: agent_acts.Run,
    attached: agent_acts.Attached, resume: Resume | None, spawn: Spawn | None, wait: float,
) -> dict[str, Any]:
    if row is None:
        return {"ok": False, "detail": f"{who} is not a running session. Pick it from the list, "
                                       "or choose next time it starts."}
    if not agent_acts._alive(row):
        return {"ok": False, "detail": f"{who} is not running, so there is nothing to change "
                                       "now. Choose next time it starts, or start it from Home."}
    if agent_acts._busy(row) and not interrupt:
        return {"ok": False, "running": True, "detail": (
            f"{who} is in the middle of a turn. Changing its model stops it and would cut that "
            "turn off. Wait for it to finish, or change it anyway on purpose.")}
    folder = _own_folder(sid_of(row))
    if folder:
        return {"ok": False, "own_folder": True, "detail": (
            f"{who} works in a folder of its own ({folder}). Changing its model has to clear the "
            "stopped session first, and clearing it deletes that folder. Nothing was changed. "
            "Choose next time it starts, or finish and remove it from Home first.")}
    sid = str(row.get("id"))
    ok, said = await agent_acts._stop_one(pool, sid, row, list_sessions, run, attached, None, wait)
    if not ok:
        return {"ok": False, "detail": said}
    if seat is not None:
        return await _continue_seat(pool, seat, who, model, resume)
    from src.orchestrator.session_record import clear_keeping_files

    said = ""

    async def rm(key: str) -> bool:
        nonlocal said
        code, said = await run(["rm", key])
        return code == 0

    # another model is another saved option, so the record goes; the agent's files stay
    if not await clear_keeping_files(sid, remove=rm):
        return {"ok": False, "stopped": True, "detail": (
            f"{who} is now STOPPED: Claude Code would not clear it to continue "
            f"({said or 'it gave no reason'}). Its conversation is kept. Start it again from "
            "Home (Start); it will carry on from where it stopped.")}
    from src.orchestrator.trigger import _spawn_claude_bg

    try:
        await (spawn or _spawn_claude_bg)(
            str(row.get("cwd") or ""), name=str(row.get("name") or "") or None, model=model,
            resume_session=str(row.get("sessionId") or ""), prompt=_CARRY_ON)
    except Exception as exc:  # noqa: BLE001 - say it plainly, the conversation is kept
        return {"ok": False, "stopped": True, "detail": (
            f"{who} is now STOPPED: it could not be continued ({exc}). Its conversation is "
            "kept. Start it again from Home (Start); it will carry on from where it stopped.")}
    return {"ok": True, "detail": f"{who} now runs on {model}, with its conversation carried on."}


def sid_of(row: dict[str, Any]) -> str:
    return str(row.get("id") or "")


def _own_folder(sid: str) -> str | None:
    """The working folder of its own (a worktree) the session has, from its job's state file,
    or None. Read from Claude Code's own record of the session."""
    from src.orchestrator import conversation

    state = conversation.find_job(sid) or {}
    return str(state.get("worktreePath") or "") or None


_CARRY_ON = ("Your model was changed by the operator. Carry on from where you stopped; "
             "nothing else has changed.")


async def _continue_seat(
    pool: asyncpg.Pool, seat: str, who: str, model: str, resume: Resume | None,
) -> dict[str, Any]:
    from src.actions.core import Actions
    from src.orchestrator.home_start import _handle_of, _resume_bg
    from src.orchestrator.trigger import resume_seat

    handle = await _handle_of(pool, seat)
    if handle is None:
        return {"ok": False, "stopped": True, "detail": (
            f"{who} is now STOPPED and its seat could not be found. Its conversation is kept. "
            "Start it again from Home (Start).")}
    out = await (resume or resume_seat)(
        Actions(pool), caller=OPERATOR, target=handle, model=model, operator_authorized=True,
        resume_spawn=_resume_bg)
    if out.get("status") == "launched":
        return {"ok": True, "detail": f"{who} now runs on {model}, in the same seat, with its "
                                      "conversation carried on."}
    return {"ok": False, "stopped": True, "detail": (
        f"{who} is now STOPPED: it could not be continued "
        f"({out.get('detail') or out.get('status')}). "
        "Its conversation is kept. Start it again from Home (Start); it will carry on from "
        "where it stopped.")}

