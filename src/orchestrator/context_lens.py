"""The context lens: an agent's view of its own mortality (operator request, 2026-07-09).

Under the house rule that a compaction is a death, the harness gives an agent no
native sense of how close it is: /context is the OPERATOR's tool, invisible from inside the
loop. This reads the harness's own record, the last main-loop usage block in the session
transcript, and answers two askers:

  * the CHROME (statusline): one cheap glance, `ctx 62%`, tail-read only, per render;
  * the AGENT (context_window MCP tool): the full detail, occupancy breakdown, window tier,
    headroom, how many deaths this session has already had, so the agent can decide to write
    back BEFORE the seam instead of trusting the summary to carry it.

Window tiers come from the harness's display id: a bracketed variant (claude-opus-4-8[1m])
is the 1M-context tier of the same weights; the bare id gets the 200k default. The bracket
never reaches identity logic (normalize_model strips it); here it is exactly the signal.

WHICH NUMBER THIS IS, AND WHICH IT IS NOT. Every percentage here (the `context_pct` that
settle() and the other tools report, the chrome glance, `context_window`) is occupancy
computed from the transcript's last main-loop usage block, divided by a window: the
harness's own `context_window_size` when a mount row carries it, else a tier inferred from
the model id (flagged assumed, and never alarmed on). The harness also computes its own
`used_percentage` and hands it to hooks and the status line only; nothing stores it. So two
sources exist for one figure: the status line and the settle gate prefer the harness's, while
settle(), the stop hook's stamped reading and `context_window` use this module's. They share
the input-plus-cache-read-plus-cache-creation formula and the harness's window, and settle()
and `context_window` report the same percentage on the same transcript. This module has since
been compared against the harness's own number on paired readings (`osiris context-pct-log`
keeps the ones that differ): at the 1M window the harness reads about 2 points higher; osiris
counts only the transcript's usage record, and that figure is not adjusted.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

WINDOW_DEFAULT = 200_000
WINDOW_1M = 1_000_000
# occupancy above this is the write-back alarm: compaction can land any turn
ALARM_PCT = 60
# the offload ritual's SECOND tier (moved here from scripts/osiris_stophook.py during the
# hook-migration parity fix): one authority for both, same law as
# ALARM_PCT above, a soft nudge at ALARM_PCT re-arms once more here, never a second
# independently-tuned constant living beside it.
HARD_ALARM_PCT = 85
# SELF-COMPACTION (operator ruling, 2026-09-06): once the offload boxes are ALL
# complete at or past this line, the stop hook asks the body's own daemon job to /compact.
# Settle first, then the seam, never the reverse. Deliberately its own constant even though it
# sits ABOVE ALARM_PCT (95 is dangerous, could trigger on any tick; one long worker turn adds
# 8-10 points and the settle ritual needs one or two more turns, so every line keeps ~20
# points of runway under the harness's own ceiling): the soft nudge starts the ritual at 60,
# the compact is injected at 70 once the boxes are complete, the blocking nudge holds at 85.
SELF_COMPACT_PCT = 70
# THE MECHANICAL SETTLE (operator ruling, 2026-09-17, narrowing the earlier self-compaction
# ruling): settle always runs before the compact injection, not as a discretionary practice
# but as a mechanical mandate. Sits BETWEEN the soft nudge and the self-compact injection, on
# purpose: at ALARM_PCT (60) the agent is only ASKED to write back; at this line every tool
# call except settle/record_decision/open_thread/thread/amend_decision/get_status/
# inbox(peek) is REFUSED by scripts/osiris_hook.py's own PreToolUse gate until settle's own
# boxes read complete, so by the time SELF_COMPACT_PCT (70) would inject /compact, the
# settle the ruling requires has already happened, mechanically, never left to a body's own
# discipline under pressure.
MECHANICAL_SETTLE_PCT = 65


# ── THE POINT WHERE OSIRIS CONDENSES (the dial) ─────────────────────────────────────────────────
# One place says where a chat is asked to hand over and condense: a number of tokens set by the
# person for one agent, else for its model, else 70% of the window (SELF_COMPACT_PCT) as it was
# before there was a dial. The asking begins ten points under it and the blocking nudge stays
# under the program's own window. Pure functions over a small file the console writes whenever a
# point changes, so a hook reads it without a database.
ASK_BEFORE_PCT = 10
ARM_BEFORE_PCT = 5
HARD_ABOVE_PCT = 15
HARD_CEILING_PCT = 95
BELOW_PROGRAM = 0.9          # Osiris's point is at most this share of the program's own window


def points_path() -> Path:
    return Path.home() / ".osiris" / "condense-points.json"


def read_points(path: Path | None = None) -> dict[str, dict[str, int]]:
    """{"agent": {id: tokens}, "model": {model: tokens}, "program": {model: tokens}}; empty
    where the file is missing or unreadable (a hook must never fail on it)."""
    try:
        got = json.loads((path or points_path()).read_text())
    except (OSError, ValueError):
        return {"agent": {}, "model": {}, "program": {}}
    out: dict[str, dict[str, int]] = {}
    for scope in ("agent", "model", "program"):
        raw = got.get(scope) if isinstance(got, dict) else None
        out[scope] = {str(k): int(v) for k, v in (raw or {}).items()
                      if isinstance(v, int) and not isinstance(v, bool) and v > 0}
    return out


def point_for(points: dict[str, dict[str, int]], agent_id: str | None, model: str | None,
              window: int) -> tuple[int, str]:
    """(tokens, where it comes from): this agent's point, else its model's, else the default.
    Never above 90% of the program's own point for that model where that is a number."""
    own = points.get("agent", {}).get(agent_id or "")
    by_model = points.get("model", {}).get(model or "")
    if own:
        tokens, source = own, "agent"
    elif by_model:
        tokens, source = by_model, "model"
    else:
        tokens, source = window * SELF_COMPACT_PCT // 100, "default"
    program = points.get("program", {}).get(model or "")
    if program and tokens > int(program * BELOW_PROGRAM):
        tokens, source = int(program * BELOW_PROGRAM), source + ", kept under the program's own"
    return tokens, source


def levels_at(own: int, program_pct: int | None = None) -> dict[str, int]:
    """The lines for a point that is already a percent on the scale the status line draws. With
    70 these are 60, 65, 70 and 85. The blocking nudge stays above the point and under the
    program's own point (`program_pct`, 100 on the status line's own scale)."""
    own = max(1, min(99, int(own)))
    hard = min(max(HARD_ALARM_PCT, own + HARD_ABOVE_PCT), HARD_CEILING_PCT)
    if program_pct:
        hard = min(hard, max(own + 1, int(program_pct) - 1))
    return {"ask": max(1, own - ASK_BEFORE_PCT), "settle": max(1, own - ARM_BEFORE_PCT),
            "compact": own, "hard": hard}


def point_pct(session_id: str | None, used: int | None, shown_pct: int | float | None,
              points: dict[str, Any] | None = None) -> int:
    """The point for this session as a percent ON THE SCALE THE STATUS LINE DRAWS, for a hook
    that compares that percent: 70 where nothing is set, where the session is not known, where
    the numbers to find the scale are missing or on any trouble. The scale is found from the
    session itself (tokens held over the percent shown), because the program compacts near
    its own point, not at the window a model reports. Never raises."""
    try:
        got = points if points is not None else read_points_raw()
        tokens = (got.get("session") or {}).get((session_id or "")[:8])
        if not isinstance(tokens, int) or isinstance(tokens, bool) or tokens <= 0:
            return SELF_COMPACT_PCT
        if not used or not shown_pct or used <= 0 or shown_pct <= 0:
            return SELF_COMPACT_PCT
        return max(1, min(99, round(tokens * shown_pct / used)))
    except Exception:  # noqa: BLE001 - a hook never fails on the dial
        return SELF_COMPACT_PCT


def read_points_raw(path: Path | None = None) -> dict[str, Any]:
    try:
        got = json.loads((path or points_path()).read_text())
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def levels(tokens: int, window: int, program: int | None = None) -> dict[str, int]:
    """The lines of the offload ritual in percent of the window for a point of `tokens`: the
    soft ask ten points under it, the mechanical settle five under, the compact at it, and the
    blocking nudge above it but under the program's own point. With the default point these are
    60, 65, 70 and 85, as the constants above say."""
    window = max(window, 1)
    own = max(1, min(99, round(100 * tokens / window)))
    hard = min(max(HARD_ALARM_PCT, own + HARD_ABOVE_PCT), HARD_CEILING_PCT)
    if program:
        hard = min(hard, max(own + 1, round(100 * program / window) - 1))
    return {"ask": max(1, own - ASK_BEFORE_PCT), "settle": max(1, own - ARM_BEFORE_PCT),
            "compact": own, "hard": hard}


def window_for(raw_model: str | None, used: int | None = None) -> tuple[int, bool]:
    """(window tokens, assumed): the tier of this tab's context window. Signals, strongest
    first: the OSIRIS_CONTEXT_WINDOW env override (the operator's word); a `[1m]` display id
    (the harness marks the 1M tier); the SELF-CORRECTION, an occupancy already past 200k on
    a live session proves the 200k default wrong (fable tabs report a bare id but run 1M on
    this box); else the 200k default, flagged assumed. Erring low is safe: the alarm fires
    early, never late."""
    import os
    env = os.environ.get("OSIRIS_CONTEXT_WINDOW")
    if env and env.isdigit():
        return int(env), False
    if raw_model and "[1m]" in raw_model:
        return WINDOW_1M, False
    if used is not None and used > WINDOW_DEFAULT:
        return WINDOW_1M, True
    return WINDOW_DEFAULT, True


def _usage_of(entry: dict[str, Any]) -> dict[str, int] | None:
    """The context-occupancy numbers of one main-loop assistant entry, or None."""
    if entry.get("type") != "assistant" or entry.get("isSidechain"):
        return None
    u = (entry.get("message") or {}).get("usage")
    if not isinstance(u, dict) or "input_tokens" not in u:
        return None
    return {
        "input": int(u.get("input_tokens") or 0),
        "cache_read": int(u.get("cache_read_input_tokens") or 0),
        "cache_creation": int(u.get("cache_creation_input_tokens") or 0),
        "output_last_turn": int(u.get("output_tokens") or 0),
    }


def last_usage(path: Path, *, tail_bytes: int = 262_144) -> dict[str, int] | None:
    """The MOST RECENT main-loop usage block, read from the transcript's tail only: the
    chrome calls this per render, so it must never scan an 84MB file. None when the tail
    holds no usage (a brand-new session, or a tail full of tool results)."""
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            fh.seek(max(0, size - tail_bytes))
            tail = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    for line in reversed(tail.splitlines()):
        if '"usage"' not in line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:  # the seek landed mid-line, expected for the first line
            continue
        u = _usage_of(entry)
        if u is not None:
            return u
    return None


def occupancy(usage: dict[str, int]) -> int:
    """Context tokens occupied at that turn: everything the model was fed (fresh + cached).
    The turn's own output joins the NEXT turn's input, so it is reported but not summed."""
    return usage["input"] + usage["cache_read"] + usage["cache_creation"]


def _usage_from_store(row: dict[str, int | None]) -> dict[str, int] | None:
    """Adapt a store last_usage row (keys may be None) to the {input,cache_*} shape
    occupancy()/glance_from_usage() expect, or None when the row has no input token count."""
    inp = row.get("input")
    if inp is None:
        return None
    return {
        "input": int(inp),
        "cache_read": int(row.get("cache_read") or 0),
        "cache_creation": int(row.get("cache_creation") or 0),
        "output_last_turn": int(row.get("output") or 0),
    }


def glance_from_usage(
    usage: dict[str, int], raw_model: str | None,
) -> dict[str, Any]:
    """The chrome one-liner off any usage dict (store-sourced or file-sourced).
    Same shape as glance(), minus the file read: callers pick the source."""
    used = occupancy(usage)
    window, assumed = window_for(raw_model, used)
    return {"used": used, "window": window, "pct": round(100 * used / window),
            "assumed": assumed}


def glance(path: Path, raw_model: str | None) -> dict[str, Any] | None:
    """The chrome's one-liner: {used, window, pct, assumed}. None when unreadable: the
    statusline omits the segment rather than lying."""
    u = last_usage(path)
    if u is None:
        return None
    return glance_from_usage(u, raw_model)


def detail(path: Path, raw_model: str | None,
           window_hint: int | None = None) -> dict[str, Any]:
    """The agent's full self-knowledge: occupancy breakdown, window tier, headroom, and this
    session's death toll (compact boundaries, each one counted as a death under house rule).
    One full scan; an agent asks rarely, so the cost is honest. `window_hint` is the harness's
    own context_window_size (stamped on the mount row by the chrome heartbeat); when
    present it IS the window, no inference."""
    compactions = 0
    last_compaction_at: str | None = None
    last: dict[str, int] | None = None
    turns = 0
    try:
        with path.open() as fh:
            for line in fh:
                if '"compact_boundary"' in line:
                    try:
                        e = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if e.get("subtype") == "compact_boundary":
                        compactions += 1
                        last_compaction_at = e.get("timestamp") or last_compaction_at
                    continue
                if '"usage"' not in line:
                    continue
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                u = _usage_of(e)
                if u is not None:
                    last, turns = u, turns + 1
    except OSError:
        return {"error": "transcript unreadable, no self-knowledge without the record"}
    if last is None:
        return {"error": "no usage recorded yet, too young to measure"}
    used = occupancy(last)
    if window_hint:
        window, assumed = window_hint, False
    else:
        window, assumed = window_for(raw_model, used)
    pct = round(100 * used / window)
    out: dict[str, Any] = {
        "used": used, "window": window, "window_assumed": assumed, "pct": pct,
        "remaining": max(0, window - used),
        "breakdown": last,
        "assistant_turns": turns,
        "compactions_this_session": compactions,
        "last_compaction_at": last_compaction_at,
    }
    if pct >= ALARM_PCT and not assumed:
        # the alarm fires on a KNOWN window only: a death notice built on a guessed
        # denominator erodes the trust the rite runs on.
        out["warning"] = (
            f"context {pct}% full: a compaction (a DEATH) can land any "
            "turn. Write back NOW: record_decision / resolve_thread anything still only in "
            "your head; what is not in the graph does not exist for your heir.")
    elif assumed:
        out["note"] = ("window is ASSUMED (no harness stamp), pct is a guess; trust the "
                       "chrome's ctx% or the operator's /context over this")
    return out


def detail_from_usage(
    usage: dict[str, int], raw_model: str | None,
    window_hint: int | None = None,
    *,
    assistant_turns: int | None = None,
    compactions: int = 0,
    last_compaction_at: str | None = None,
) -> dict[str, Any]:
    """The agent's full self-knowledge off a store-sourced usage row.

    Same shape as detail(), but the inputs are pure data: a usage dict (from
    TranscriptStore.last_usage_of_session) and optional counts the caller has separately.
    Compaction tracking is Claude-specific (the harness's compact_boundary markers are not
    per-turn rows in the store); non-Claude harnesses pass compactions=0 and the alarm
    logic stays the same."""
    used = occupancy(usage)
    if window_hint:
        window, assumed = window_hint, False
    else:
        window, assumed = window_for(raw_model, used)
    pct = round(100 * used / window)
    out: dict[str, Any] = {
        "used": used, "window": window, "window_assumed": assumed, "pct": pct,
        "remaining": max(0, window - used),
        "breakdown": usage,
        "compactions_this_session": compactions,
        "last_compaction_at": last_compaction_at,
    }
    if assistant_turns is not None:
        out["assistant_turns"] = assistant_turns
    if pct >= ALARM_PCT and not assumed:
        out["warning"] = (
            f"context {pct}% full: a compaction (a DEATH) can land any "
            "turn. Write back NOW: record_decision / resolve_thread anything still only in "
            "your head; what is not in the graph does not exist for your heir.")
    elif assumed:
        out["note"] = ("window is ASSUMED (no harness stamp), pct is a guess; trust the "
                       "chrome's ctx% or the operator's /context over this")
    return out
