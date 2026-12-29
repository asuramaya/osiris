"""The condense dial: where a chat is asked to hand over and condense, for one agent or one model.

The person sets a number of tokens (100k up to what the model holds) or Automatic. Osiris keeps it
in `condense_points` and writes the same facts to a small file, `~/.osiris/condense-points.json`,
which the hooks of a running agent read without a database (`context_lens.read_points`). Where
nothing is set the point stays 70% of the window, as before there was a dial.

The program has a point of its own, per model, kept in its own settings file. Two rules keep the
two apart: Osiris's point lies at most 90% under the program's, so the hand-over always comes
first, and the program's file changes only on the person's click, one key, with the old file kept
beside it for Undo. This module never changes a running chat and never condenses anything: a lower
point says that a chat above it condenses at its next hand-over."""
from __future__ import annotations

import json
import os
import tempfile
from typing import Any

import asyncpg

from src.orchestrator import context_lens
from src.orchestrator.harness_process import CONDENSE_LOWEST, ClaudeAdapter

OPERATOR = "operator"
SCOPES = ("model", "agent")


def fmt(tokens: int | None) -> str:
    """700000 -> 700k, 1000000 -> 1M, None -> Automatic."""
    if not tokens:
        return "Automatic"
    if tokens % 1_000_000 == 0:
        return f"{tokens // 1_000_000}M"
    if tokens >= 1_000_000:
        return f"{tokens / 1_000_000:.1f}M"
    return f"{round(tokens / 1000)}k"


def model_maximum(model: str, program: dict[str, Any]) -> int:
    """The most a point can be for this model: what the context bar takes for its window, and
    never less than what the program is set to (a program set to 1M runs a 1M window)."""
    window, _assumed = context_lens.window_for(model)
    set_to = program.get("tokens") if program.get("known") else None
    return max(window, set_to if isinstance(set_to, int) else 0)


async def stored(pool: asyncpg.Pool) -> dict[str, dict[str, int | None]]:
    rows = await pool.fetch("SELECT scope, key, tokens FROM condense_points")
    out: dict[str, dict[str, int | None]] = {"model": {}, "agent": {}}
    for r in rows:
        out[r["scope"]][r["key"]] = r["tokens"]
    return out


async def models_in_use(pool: asyncpg.Pool) -> list[str]:
    rows = await pool.fetch(
        "SELECT DISTINCT model FROM agent_mounts WHERE model IS NOT NULL AND model <> '' "
        "AND last_seen > now() - interval '7 days' ORDER BY 1")
    return [str(r["model"]) for r in rows]


def _program_points(models: list[str], adapter: ClaudeAdapter) -> dict[str, int]:
    out: dict[str, int] = {}
    for model in models:
        got = adapter.condense_window(model)
        if got.get("known") and isinstance(got.get("tokens"), int):
            out[model] = got["tokens"]
    return out


def write_points_file(rows: dict[str, dict[str, int | None]], program: dict[str, int],
                      session: dict[str, int] | None = None) -> None:
    """The file the hooks read: only real numbers (Automatic is the absence of one), written
    whole in one step so a reader never sees half of it. `session` holds the point of each
    running session by the first eight letters of its id, for a hook that knows only that."""
    path = context_lens.points_path()
    body = {"agent": {k: v for k, v in rows["agent"].items() if v},
            "model": {k: v for k, v in rows["model"].items() if v},
            "program": program, "session": session or {}}
    try:
        if json.loads(path.read_text()) == body:
            return
    except (OSError, ValueError):
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=path.name + ".", delete=False)
    with tmp:
        json.dump(body, tmp)
    os.chmod(tmp.name, 0o644)
    os.replace(tmp.name, path)


async def refresh_file(pool: asyncpg.Pool, adapter: ClaudeAdapter | None = None) -> None:
    adapter = adapter or ClaudeAdapter()
    rows = await stored(pool)
    models = sorted({*rows["model"], *await models_in_use(pool)})
    program = _program_points(models, adapter)
    sessions: dict[str, int] = {}
    if rows["agent"] or rows["model"]:
        mounts = await pool.fetch(
            "SELECT job_dir, agent_id, model FROM agent_mounts WHERE job_dir IS NOT NULL "
            "AND last_seen > now() - interval '3 days'")
        for m in mounts:
            model = str(m["model"] or "")
            window = model_maximum(model, adapter.condense_window(model))
            tokens, source = context_lens.point_for(
                {**rows, "program": program}, m["agent_id"], m["model"], window)  # type: ignore[dict-item]
            short = str(m["job_dir"]).rstrip("/").rsplit("/", 1)[-1][:8]
            if source != "default" and short:
                sessions[short] = tokens
    write_points_file(rows, program, sessions)


async def view(pool: asyncpg.Pool, adapter: ClaudeAdapter | None = None) -> dict[str, Any]:
    """Everything the page needs: for each model in use its Osiris point, the program's point,
    what is set for single agents, the highest a point can be, and the words of the one rule."""
    adapter = adapter or ClaudeAdapter()
    rows = await stored(pool)
    models = sorted({*rows["model"], *await models_in_use(pool)})
    out_models = []
    for model in models:
        program = adapter.condense_window(model)
        window, assumed = context_lens.window_for(model)
        maximum = model_maximum(model, program)
        mine = rows["model"].get(model)
        osiris = mine or maximum * context_lens.SELF_COMPACT_PCT // 100
        out_models.append({
            "model": model, "tokens": mine, "automatic": not mine,
            "osiris": osiris, "osiris_text": fmt(osiris),
            "program": program.get("tokens") if program.get("known") else None,
            "program_text": fmt(program["tokens"]) if program.get("known")
            and isinstance(program.get("tokens"), int) else
            ("its own" if program.get("known") else None),
            "program_from": program.get("from"), "env_wins": bool(program.get("env_wins")),
            "maximum": maximum, "minimum": CONDENSE_LOWEST, "window_assumed": assumed})
    return {"models": out_models, "agents": rows["agent"],
            "kept": _kept_exists(adapter)}


def _kept_exists(adapter: ClaudeAdapter) -> bool:
    from src.orchestrator import harness_process
    path = harness_process.settings_file()
    return path.with_name(path.name + ".osiris-before").is_file()


def the_line(model_row: dict[str, Any]) -> str:
    """One line for the box: 'Osiris condenses at 700k after a hand-over; the program by itself
    at 1M.'"""
    program = model_row.get("program_text")
    if not program:
        return f"Osiris condenses at {model_row['osiris_text']} after a hand-over."
    return (f"Osiris condenses at {model_row['osiris_text']} after a hand-over; "
            f"the program by itself at {program}.")


async def set_point(
    pool: asyncpg.Pool, *, scope: str, key: str, tokens: int | str | None, by: str = OPERATOR,
    adapter: ClaudeAdapter | None = None, held: int | None = None,
) -> dict[str, Any]:
    """Set Osiris's point for one model or one agent (None or "auto" is Automatic). Refused in
    words below 100k, above what the model holds, or above 90% of the program's own point.
    `held` is what the chat in question holds now: only to say, in the answer, that nothing is
    condensed by this."""
    adapter = adapter or ClaudeAdapter()
    if scope == "chat":
        found = await _agent_of_chat(pool, key)
        if found is None:
            return {"ok": False, "detail": "This chat is not one of an agent."}
        scope, key = "agent", found[0]
    if scope not in SCOPES or not key:
        return {"ok": False, "detail": "That is not something a point can be set for."}
    value: int | None
    if tokens is None or tokens == "auto":
        value = None
    elif isinstance(tokens, int) and not isinstance(tokens, bool):
        value = tokens
    else:
        return {"ok": False, "detail": "A point is a number of tokens, or Automatic."}
    if value is not None:
        if value < CONDENSE_LOWEST:
            return {"ok": False,
                    "detail": f"A point is {fmt(CONDENSE_LOWEST)} or more, or Automatic."}
        model = key if scope == "model" else await _model_of_agent(pool, key)
        if model:
            program = adapter.condense_window(model)
            maximum = model_maximum(model, program)
            if value > maximum:
                return {"ok": False, "detail":
                        f"{model} holds {fmt(maximum)}; a point above that is never reached."}
            theirs = program.get("tokens") if program.get("known") else None
            if isinstance(theirs, int) and value > int(theirs * context_lens.BELOW_PROGRAM):
                return {"ok": False, "detail":
                        f"The program condenses by itself at {fmt(theirs)}. A point of Osiris "
                        "above "
                        f"{fmt(int(theirs * context_lens.BELOW_PROGRAM))} would come after it, "
                        "and the hand-over comes first. Lower this one, or the program's."}
    await pool.execute(
        "INSERT INTO condense_points (scope, key, tokens, set_by) VALUES ($1, $2, $3, $4) "
        "ON CONFLICT (scope, key) DO UPDATE SET tokens = $3, set_by = $4, set_at = now()",
        scope, key, value, by)
    await refresh_file(pool, adapter)
    out: dict[str, Any] = {"ok": True, "tokens": value, "detail": f"Now {fmt(value)}."}
    if value and held and held > value:
        out["detail"] += (f" This chat holds {fmt(held)}; it condenses at its next hand-over, "
                          "not now.")
    return out


async def _model_of_agent(pool: asyncpg.Pool, agent: str) -> str | None:
    row = await pool.fetchrow(
        "SELECT model FROM agent_mounts WHERE agent_id = $1 AND model IS NOT NULL "
        "ORDER BY last_seen DESC LIMIT 1", agent)
    return str(row["model"]) if row else None


async def set_program_point(
    pool: asyncpg.Pool, *, model: str, tokens: int | str | None,
    adapter: ClaudeAdapter | None = None,
) -> dict[str, Any]:
    """Change the program's own point for a model: the person's click only. Refused where it
    would come before Osiris's own (the hand-over comes first); writes one key of the program's
    settings file with the old file kept beside it."""
    adapter = adapter or ClaudeAdapter()
    rows = await stored(pool)
    mine = rows["model"].get(model)
    window = model_maximum(model, adapter.condense_window(model))
    osiris = mine or window * context_lens.SELF_COMPACT_PCT // 100
    if isinstance(tokens, int) and not isinstance(tokens, bool) \
            and int(tokens * context_lens.BELOW_PROGRAM) < osiris:
        return {"ok": False, "detail":
                f"Osiris condenses at {fmt(osiris)}. The program by itself at {fmt(tokens)} would "
                "come first. Set Osiris's point lower first, or this one higher."}
    got = adapter.set_condense_window(model, tokens)
    if not got.get("changed"):
        return {"ok": bool(got.get("unchanged")), "detail": got.get("why") or "Nothing changed."}
    await refresh_file(pool, adapter)
    now = fmt(got["after"]) if isinstance(got["after"], int) else "Automatic"
    return {"ok": True, "detail": f"The program's point for {model} is now {now}.",
            "before": got.get("before"), "after": got.get("after"),
            "from_its_next_start": True}


async def undo_program_point(
    pool: asyncpg.Pool, adapter: ClaudeAdapter | None = None,
) -> dict[str, Any]:
    adapter = adapter or ClaudeAdapter()
    got = adapter.undo_condense_window()
    if got.get("changed"):
        await refresh_file(pool, adapter)
    return {"ok": bool(got.get("changed")),
            "detail": "The settings file is back as it was." if got.get("changed") else got["why"]}


async def _agent_of_chat(pool: asyncpg.Pool, session: str) -> tuple[str, str | None] | None:
    """(agent id, model) of the chat whose session starts with these letters."""
    short = (session or "")[:8]
    if len(short) < 4:
        return None
    row = await pool.fetchrow(
        "SELECT agent_id, model FROM agent_mounts WHERE agent_id IS NOT NULL "
        "AND split_part(rtrim(job_dir, '/'), '/', -1) LIKE $1 ORDER BY last_seen DESC LIMIT 1",
        short + "%")
    return (str(row["agent_id"]), row["model"]) if row else None


STEPS = (100_000, 150_000, 200_000, 300_000, 400_000, 500_000, 700_000, 1_000_000)


def _choices(maximum: int) -> list[int]:
    """The values offered: 100k to what the model holds (any other number is typed)."""
    return [t for t in STEPS if t <= maximum]


async def chat_view(pool: asyncpg.Pool, session: str,
                    adapter: ClaudeAdapter | None = None) -> dict[str, Any]:
    """What the row 'Condense at' in This chat shows for one chat: its point (Automatic where
    none is set for it), the line that says where Osiris and the program condense, and the
    values to choose from."""
    adapter = adapter or ClaudeAdapter()
    found = await _agent_of_chat(pool, session)
    if found is None:
        return {"known": False, "detail": "This chat is not one of an agent."}
    agent, model = found
    rows = await stored(pool)
    program = adapter.condense_window(model or "")
    maximum = model_maximum(model or "", program)
    own = rows["agent"].get(agent)
    by_model = rows["model"].get(model or "")
    osiris = own or by_model or maximum * context_lens.SELF_COMPACT_PCT // 100
    theirs = program.get("tokens") if program.get("known") else None
    line = the_line({"osiris_text": fmt(osiris),
                     "program_text": fmt(theirs) if isinstance(theirs, int)
                     else ("its own" if program.get("known") else None)})
    return {"known": True, "agent": agent, "model": model, "tokens": own,
            "osiris": osiris, "line": line, "choices": _choices(maximum),
            "per_model_note": "The program's own point is one for the whole model; "
                              "only Osiris's point can be this chat's own.",
            "env_wins": bool(program.get("env_wins"))}


def marks_for(sessions: dict[str, dict[str, Any]]) -> None:
    """For each session that has a point of its own set (this agent or its model), the place of
    that point on the bar the person sees: `condense_mark` in percent on the status line's scale,
    from the chat's own file. Sessions with nothing set get nothing, so nothing is read for them."""
    from src.orchestrator import conversation

    points = context_lens.read_points_raw()
    mine = points.get("session") or {}
    for job, row in sessions.items():
        line = row.get("status") if isinstance(row, dict) else None
        if (job or "")[:8] not in mine or not isinstance(line, dict):
            continue
        shown = line.get("context")
        state = conversation.find_job(job[:8])
        path = conversation.find_transcript(state) if state else None
        usage = context_lens.last_usage(path) if path else None
        used = context_lens.occupancy(usage) if usage else None
        if shown and used:
            line["condense_mark"] = context_lens.point_pct(job, used, shown, points)
