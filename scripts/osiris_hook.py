#!/usr/bin/env python3
"""Unified Osiris lifecycle hook, one script, one subprocess, zero cold connections.

Replaces 13 separate scripts (osiris_statusline, osiris_stophook, osiris_whisper,
osiris_sessionend, osiris_precompact, osiris_spawn, osiris_mount_anchor, ...) that
each forked a fresh python process importing asyncpg + the full stack. This is
stdlib-only: it reads stdin, POSTs to the MCP server's custom routes, and exits.

USAGE:  osiris_hook.py <subcommand> < hook_event.json

Subcommands:
  statusline     Render Osiris status bar (reads harness chrome JSON)
  stop           Stop hook: mail drain and offload ritual
  whisper        SessionStart auto-mount
  session-end    SessionEnd: release mount row immediately
  precompact     PreCompact cleanup: ring sweep doorbell
  spawn          SubagentStart/SubagentStop
  anchor         PreToolUse stdin filter: inject session_anchor + subagent_id
  read           UserPromptSubmit, the zero-token read hook: a matched bare slash read
                 renders straight to the screen (block+reason), never reaches the model
  settle-gate    PreToolUse, the mechanical settle gate: refuses non-osiris tool calls
                 past context 65% until a complete settle lands; precompact also mints a
                 machine handoff marker as a last resort when one never did

FAIL-OPEN: any error exits 0 silently, so a session is never blocked by a hook glitch.
"""
from __future__ import annotations

import json
import os
import sys
import time

# THE STATUS BAR'S FAST PATH, before any heavy import. The harness runs `statusline` about
# every ten seconds in every live tab, and a full render (resolver imports, a heartbeat POST)
# costs a few tenths of a CPU-second, which across two dozen tabs is a quarter of a core all the
# time. A render is therefore cached per session for `_RENDER_TTL` seconds under
# `_render_dir()`, keyed by everything the line is drawn from (cwd, model, context figures, rate
# limits); a hit is a stat, a small read and a print with the standard library only. It is stale
# when the TTL has passed or when a message was sent since it was written (the mtime of
# `_mail_bump_path()`, touched by mailbox.send_message). Only a LIVE render is cached, never the
# stale-fallback or the no-answer line. The default paths mirror src/orchestrator/mail_bump.py
# (a test pins them); the whole fast path fails open to a normal render on any trouble.
# Longer than the 30 s refresh interval deploy installs (src/orchestrator/statusline_refresh.py;
# a test pins the two): a timer-driven refresh must find the entry still fresh, or only the
# harness's event redraws between ticks could ever hit it.
_RENDER_TTL = 45.0
_STDIN_TEXT: str | None = None
_LIVE_RENDER = False


def _render_dir() -> str:
    return os.path.expanduser(os.environ.get("OSIRIS_STATUSLINE_RENDER_DIR")
                              or "~/.osiris/statusline-render")


def _mail_bump_path() -> str:
    return os.path.expanduser(os.environ.get("OSIRIS_MAIL_BUMP_FILE") or "~/.osiris/mail-bump")


def _render_key(hook: dict[str, Any]) -> tuple[str, str] | None:
    """(session file name, signature of the inputs the line is drawn from); None when there
    is no session to key on."""
    sid = str(hook.get("session_id") or "")
    slug = "".join(c for c in sid if c.isalnum() or c in "-_")[:64]
    if not slug:
        return None
    ws = hook.get("workspace") or {}
    cw = hook.get("context_window") or {}
    rl = hook.get("rate_limits") or {}
    signature = json.dumps(
        [str(ws.get("current_dir") or ws.get("project_dir") or hook.get("cwd") or ""),
         (hook.get("model") or {}).get("id") if isinstance(hook.get("model"), dict) else None,
         cw.get("used_percentage") if isinstance(cw, dict) else None,
         cw.get("context_window_size") if isinstance(cw, dict) else None,
         [(rl.get(k) or {}).get("used_percentage") if isinstance(rl.get(k), dict) else None
          for k in ("five_hour", "seven_day")] if isinstance(rl, dict) else None,
         str(hook.get("transcript_path") or "")], sort_keys=True)
    return f"{slug}.json", signature


def _render_cache_read(hook: dict[str, Any]) -> str | None:
    key = _render_key(hook)
    if key is None:
        return None
    try:
        with open(os.path.join(_render_dir(), key[0])) as handle:
            raw = json.loads(handle.read())
        if raw.get("sig") != key[1] or not isinstance(raw.get("out"), str):
            return None
        written = float(raw.get("ts") or 0)
        if time.time() - written > _RENDER_TTL:
            return None
        try:
            if os.stat(_mail_bump_path()).st_mtime > written:
                return None  # a message was sent since this line was drawn
        except OSError:
            pass  # no bump file yet: nothing has been sent since it existed
        return str(raw["out"])
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _limit_resets(hook: dict[str, Any]) -> dict[str, Any]:
    """When each of the plan's windows starts over, as the status line was given it (None for a
    window or a time the line did not carry). Kept beside the drawn line for the bar at the
    bottom of the console."""
    rl = hook.get("rate_limits")
    out: dict[str, Any] = {}
    for key in ("five_hour", "seven_day"):
        window = rl.get(key) if isinstance(rl, dict) else None
        reset = window.get("resets_at") if isinstance(window, dict) else None
        if isinstance(reset, (int, float)) and not isinstance(reset, bool):
            out[key] = {"resets_at": float(reset)}
    return out


def _render_cache_write(hook: dict[str, Any], out: str) -> None:
    key = _render_key(hook)
    if key is None or not out:
        return
    try:
        directory = _render_dir()
        os.makedirs(directory, exist_ok=True)
        tmp = os.path.join(directory, f"{key[0]}.{os.getpid()}.tmp")
        with open(tmp, "w") as handle:
            handle.write(json.dumps({"ts": time.time(), "sig": key[1], "out": out,
                                     "limits": _limit_resets(hook)}))
        os.replace(tmp, os.path.join(directory, key[0]))
    except OSError:
        pass  # the bar never breaks on a cache write


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "statusline":
    try:
        _STDIN_TEXT = sys.stdin.read()
        _hit = _render_cache_read(json.loads(_STDIN_TEXT))
    except (OSError, ValueError, UnicodeDecodeError):
        _hit = None
    if _hit is not None:
        sys.stdout.write(_hit)
        sys.stdout.flush()
        sys.exit(0)

# the heavier standard-library imports come after the fast path on purpose (urllib alone costs
# tens of milliseconds of CPU on every start). socket, subprocess and urllib are NOT imported
# here at all: each is imported inside the function that uses it, so a hook that never talks to
# the server (the PreToolUse anchor, a pure stdin filter that runs before every osiris tool call)
# never pays for them. tests/test_osiris_hook_imports.py pins it.
import re  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402


def __getattr__(name: str) -> Any:
    """`hook.subprocess`, `hook.socket` and `hook.urllib` still resolve (the tests patch through
    them), importing the module the first time something asks, never at start-up."""
    if name in ("subprocess", "socket"):
        import importlib

        return importlib.import_module(name)
    if name == "urllib":
        import urllib.error
        import urllib.request

        return urllib
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# Single source of truth for the two-tier compaction thresholds
# (src/orchestrator/context_lens.py's own ALARM_PCT/HARD_ALARM_PCT), never a second,
# independently-drifting pair of literals here. context_lens.py is itself stdlib-only
# (json/Path/typing, no asyncpg) so this import stays true to this file's own
# "zero cold connections" rule; the repo-root insert mirrors osiris_stophook.py's own
# established technique for a hook invoked from an arbitrary cwd. Fails open to the
# historically-correct values on any import trouble (a moved repo, a stripped-down
# deploy) rather than ever crashing the hook over a constant.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
_cl_last_usage: Any = None
_cl_occupancy: Any = None
_cl_window_for: Any = None
_cl_levels_at: Any = None
_cl_point_pct: Any = None
try:
    from src.orchestrator.context_lens import ALARM_PCT, HARD_ALARM_PCT
    from src.orchestrator.context_lens import last_usage as _cl_last_usage
    from src.orchestrator.context_lens import levels_at as _cl_levels_at
    from src.orchestrator.context_lens import occupancy as _cl_occupancy
    from src.orchestrator.context_lens import point_pct as _cl_point_pct
    from src.orchestrator.context_lens import window_for as _cl_window_for
except Exception:  # noqa: BLE001, fail-open: a hook must never crash the harness
    ALARM_PCT, HARD_ALARM_PCT = 60, 85
    _cl_levels_at = None
    _cl_point_pct = None


def _levels(session_id: str, transcript: str, pct: int | None) -> dict[str, int]:
    """The lines of the offload ritual for this session: ask, settle, compact, hard, in percent as
    the status line draws it. The person's dial (a point in tokens for this agent or its model) is
    turned into that scale from the session itself; with none set, or on any trouble, they are
    60, 65, 70 and 85 as they always were. Never raises."""
    plain = {"ask": ALARM_PCT, "settle": 65, "compact": 70, "hard": HARD_ALARM_PCT}
    try:
        if _cl_levels_at is None or _cl_point_pct is None or pct is None or not session_id:
            return plain
        used = None
        if _cl_last_usage is not None and _cl_occupancy is not None and transcript:
            usage = _cl_last_usage(Path(transcript))
            used = _cl_occupancy(usage) if usage else None
        got = _cl_levels_at(_cl_point_pct(session_id, used, pct))
        return {k: int(got[k]) for k in plain}
    except Exception:  # noqa: BLE001, a dial never stops the hook
        return plain


_cd_record: Any = None
try:
    from src.orchestrator.context_disagreement import record_if_different as _cd_record
except Exception:  # noqa: BLE001, fail-open: a diagnostic never crashes the hook
    pass

_URLS = {
    "statusline": os.environ.get("OSIRIS_HEARTBEAT_URL", "http://127.0.0.1:8790/heartbeat"),
    "stop": os.environ.get("OSIRIS_STOP_URL", "http://127.0.0.1:8790/stop"),
    "whisper": os.environ.get("OSIRIS_AUTOMOUNT_URL", "http://127.0.0.1:8790/automount"),
    "session-end": os.environ.get("OSIRIS_SESSION_END_URL", "http://127.0.0.1:8790/session-end"),
    "precompact": os.environ.get("OSIRIS_SWEEP_URL", "http://127.0.0.1:8790/sweep"),
    "spawn": os.environ.get("OSIRIS_SPAWN_URL", "http://127.0.0.1:8790/spawn"),
    "succession": os.environ.get("OSIRIS_SUCCESSION_URL", "http://127.0.0.1:8790/succession"),
}

# The status bar's own rendering (ported verbatim from osiris_statusline.py's own `main()`):
# `/heartbeat` (src/mcp_server.py) has only ever returned raw counts (HeartbeatResult.
# _asdict()), never a pre-rendered "status_line" string. The actual two-line rendering
# (colors, the mail/DM/fleet/wakes segments, the budget strip, the model-swap check) has
# always lived in the script's own client-side `main()`, and had no equivalent anywhere in
# this file until now. Without this, a settings.json pointed at the new hook without this
# logic would render a blank status bar on every session.
_CONSOLE = os.environ.get("OSIRIS_CONSOLE_URL", "http://127.0.0.1:8011")
_LINKS = os.environ.get("OSIRIS_STATUSLINE_LINKS", "1") != "0"
_DIM, _RED, _GREEN, _AMBER, _RESET = "\033[2m", "\033[31m", "\033[32m", "\033[33m", "\033[0m"


def _short(model_id: str) -> str:
    return model_id.removeprefix("claude-")


def _link(text: str, anchor: str) -> str:
    """OSC 8 hyperlink into the /membrane lens. Terminals without OSC 8 support render the
    plain text; the escapes are invisible either way."""
    if not _LINKS:
        return text
    return f"\033]8;;{_CONSOLE}/membrane#{anchor}\033\\{text}\033]8;;\033\\"


def _operator_swap(transcript_path: str, session_id: str, model_id: str) -> bool:
    """Was this divergence the user's own /model? Pure/local, no DB: matches
    `_swap_confession`'s own shape, a durable marker under the session's job dir, and a
    transcript-tail scan for the harness's own verbatim `/model` command record."""
    sid = (session_id or "")[:8]
    marker = (Path.home() / ".claude" / "jobs" / sid / ".osiris_model_op") if len(sid) == 8 \
        else None
    try:
        if marker is not None and marker.is_file() and marker.read_text().strip() == model_id:
            return True
    except OSError:
        pass
    try:
        p = Path(transcript_path)
        with p.open("rb") as fh:
            fh.seek(max(0, p.stat().st_size - 262_144))
            tail = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return False
    hit = False
    for ln in tail.splitlines():
        if "<command-name>/model</command-name>" not in ln:
            continue
        try:
            entry = json.loads(ln)
        except ValueError:
            continue
        if entry.get("type") == "user" and not entry.get("isSidechain"):
            hit = True
            break
    if hit and marker is not None:
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(model_id)
        except OSError:
            pass
    return hit

_TIMEOUTS: dict[str, int] = {
    # the greeting tells a session who it is, once: a cold server can need several seconds
    "statusline": 3, "stop": 3, "whisper": 8, "session-end": 2,
    "precompact": 2, "spawn": 2, "anchor": 5, "stop_stage_a": 2,
    "settle_gate": 3,
}

# The statusline needs to self-heal across a restart: everything here should keep working
# through a server restart without manual intervention. It was `1` second, one shot, no
# cache, and `osiris deploy` restarts osiris-mcp on every merge, so every deploy painted
# every live agent's bar with a false alarm that blamed the wrong subsystem. Measured
# before changing it: /heartbeat answers in 70-100ms across 12 consecutive probes under a
# live 15-agent fleet, so 3s is about 30x the observed cost, not a guess. The budget was
# never the problem; the absence of a second chance was.
_STATUSLINE_RETRIES = 1          # one retry: a restart window is ~seconds, not minutes
_STATUSLINE_CACHE_MAX_AGE = 600  # 10 min, past this, say so rather than render fiction


def _statusline_cache_path(project: str) -> Path:
    slug = "".join(c if (c.isalnum() or c in "-_") else "_" for c in (project or "_"))[:64]
    return Path.home() / ".osiris" / "statusline-cache" / f"{slug}.json"


def _statusline_cache_read(project: str) -> tuple[dict[str, Any] | None, int]:
    """Last good /heartbeat payload for this project, plus its age in seconds.

    Returns (None, 0) when there is no readable cache. A caller must never treat a
    missing cache as zeroed counts, since that would render a confident, wrong 'owe 0'."""
    try:
        raw = json.loads(_statusline_cache_path(project).read_text())
        payload, ts = raw.get("payload"), float(raw.get("ts") or 0)
        if not isinstance(payload, dict) or ts <= 0:
            return None, 0
        age = max(0, int(time.time() - ts))
        return (payload, age) if age <= _STATUSLINE_CACHE_MAX_AGE else (None, age)
    except (OSError, ValueError, TypeError):
        return None, 0


def _statusline_cache_write(project: str, payload: dict[str, Any]) -> None:
    """Atomic (tmp + replace): 15 agents write this every 10s, and a torn read would put
    a half-written line in front of the user."""
    path = _statusline_cache_path(project)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"ts": time.time(), "payload": payload}))
        os.replace(tmp, path)
    except OSError:
        pass  # the status bar never breaks on a cache write


# Reboot survival: a past reboot left the chrome reading a bare "graph: no answer" with
# no statement of which unit was actually down. Postgres up, MCP dead is indistinguishable
# from every unit dead, and a remedy that cannot tell two states apart repeats every time
# this line renders with zero diagnosis value. Dependency order: Postgres first (everything
# else depends on it), then the MCP server (the statusline's own real target), then the
# console. The first one that refuses a bare TCP connect is named; all three answering
# means genuinely "no answer for some other reason" (a slow query, a transient blip),
# which stays the honest bare message.
_PORT_PROBES: tuple[tuple[str, int], ...] = (("pg", 5601), ("mcp", 8790), ("console", 8011))


def _first_dead_unit(*, timeout: float = 0.3) -> str | None:
    """A bare TCP connect to each of pg/mcp/console in turn: never more than a socket
    open+close, no protocol spoken, so this never itself becomes a source of hangs on a
    chrome render. Returns the first unreachable `name:port`, or None when all three
    accept a connection (the failure is something else, a slow query, a transient
    blip, never fabricated as a dead unit that answered fine)."""
    import socket

    for name, port in _PORT_PROBES:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=timeout):
                continue
        except OSError:
            return f"{name}:{port}"
    return None


def _post(url: str, data: dict[str, Any], *, timeout: int = 3) -> Any | None:
    import urllib.error
    import urllib.request

    try:
        req = urllib.request.Request(url, data=json.dumps(data).encode(),
                                     headers={"Content-Type": "application/json"},
                                     method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except (OSError, urllib.error.URLError, ValueError, TimeoutError):
        return None


def _pin_value(cwd: str | None, key: str) -> str | None:
    """One key of the repo's `.osiris` pin (TOML), climbing from `cwd` to the true repo root,
    standard library only. It mirrors src.orchestrator.agents._read_osiris_key (a test pins the
    two together) without importing it: that module pulls in the whole ingest and settings
    stack, which was most of what a status bar refresh cost. Same rules: `cwd` must exist; a
    file that lacks the key does not stop the climb; a real `.git` directory (a worktree's
    gitlink file does not) is the root; any read or parse error reads as no value."""
    if not cwd:
        return None
    start = Path(cwd)
    if not start.is_dir():
        return None
    import tomllib

    for directory in (start, *start.parents):
        pin = directory / ".osiris"
        try:
            if pin.is_file():
                value = tomllib.loads(pin.read_text()).get(key)
                if value:
                    return str(value).strip()
        except (OSError, ValueError):
            return None
        if (directory / ".git").is_dir():
            break
    return None


def _cmd_statusline(hook: dict[str, Any]) -> int:
    global _LIVE_RENDER
    """Render the two-line Osiris chrome (ported from osiris_statusline.py's own `main()`):
    resolve project/model intent locally (pure filesystem pin-climb, no DB), POST the
    resolved fields to /heartbeat for the shared counts, then render exactly as the old
    script did. /heartbeat returns raw counts only (HeartbeatResult._asdict()), never a
    pre-rendered line: the rendering has always been, and remains, this caller's job."""
    ws = hook.get("workspace") or {}
    cwd = str(ws.get("current_dir") or ws.get("project_dir") or hook.get("cwd") or "")
    try:
        project_hint = _pin_value(cwd, "project")
        intent_hint = _pin_value(cwd, "model")
    except Exception:  # noqa: BLE001, the chrome never breaks on a pin read
        project_hint = intent_hint = None
    model_raw = str((hook.get("model") or {}).get("id") or "")
    model_id = model_raw.split("[", 1)[0].strip()
    session_id = str(hook.get("session_id") or "")
    transcript = str(hook.get("transcript_path") or "")
    if not transcript and session_id:
        transcript = str(Path.home() / ".claude" / "projects" / cwd.replace("/", "-")
                         / f"{session_id}.jsonl")
    cw = hook.get("context_window") or {}
    ctx_pct = cw.get("used_percentage") if isinstance(cw, dict) else None
    ctx_pct = round(ctx_pct) if isinstance(ctx_pct, (int, float)) else None
    window_size = cw.get("context_window_size") if isinstance(cw, dict) else None
    window_size = int(window_size) if isinstance(window_size, (int, float)) else None

    resolved_intent = intent_hint
    body = {
        "project_hint": project_hint or "", "session_id": session_id, "model_id": model_id,
        "model_raw": model_raw, "window_size": window_size, "intent_hint": intent_hint,
        "cwd": cwd,
    }
    resp = None
    for attempt in range(_STATUSLINE_RETRIES + 1):
        resp = _post(_URLS["statusline"], body, timeout=_TIMEOUTS["statusline"])
        if resp is not None and not resp.get("error"):
            break
        if attempt < _STATUSLINE_RETRIES:
            time.sleep(0.2)  # a restarting server is usually back within one tick

    # Three states, never collapsed (the old osiris_statusline.py had this and the hook
    # migration dropped it for a while). LIVE: fresh counts. STALE: the probe missed but
    # there is a recent good answer, so render it, marked, because last-known-good beats
    # a false alarm.
    # SILENT: no answer and no usable cache, so say only what is actually known, which is
    # that the probe got nothing. It is not evidence the graph is down: Postgres stayed
    # up through a past outage where this line still pointed the user at `docker ps`,
    # sending them after a container that never moved, a remedy that cannot tell two
    # states apart and confidently prescribes one.
    stale_age, from_cache = 0, False
    # No pin, but a session: key the cache on THIS session, never the shared "_" bucket.
    # A session-scoped file has exactly one writer and one reader, so nothing can leak
    # across sessions, and it is what lets a seat-office-root tab (its container pin is
    # deliberately `kind = "container"`, never a project) survive a deploy restart with
    # `handle·osiris ⋯7s ago` instead of `? graph: no answer`.
    session_scoped = project_hint is None and bool(session_id)
    cache_key = project_hint or (f"session-{session_id}" if session_scoped else None)
    r: dict[str, Any] | None = None
    if resp is not None and not resp.get("error"):
        r = resp.get("result") or resp
        _LIVE_RENDER = True  # a render drawn from fresh counts may be cached for the TTL
        # A bucket keyed on ignorance has no shared identity to hold, and a live specimen
        # showed exactly that: a bar that rendered a stale agent's name it had no business
        # wearing. `cache_key is None` means `project_hint` never resolved locally (any
        # bare seat-office container, any unpinned repo), so every such session collapsed
        # into the same "_" file, meaning an unrelated session's counts (not just its
        # label) leaked in on the next fallback read. Never write, and below, never read,
        # that bucket at all: an unresolved session stays live-only, same as a genuinely
        # offline `/heartbeat`.
        if isinstance(r, dict) and cache_key is not None:
            # A session-scoped file is the caller's own: its resolved identity is safe to
            # keep (and is exactly what the fallback bar needs instead of a bare `?`).
            # Cache only the project-scoped counts in the shared, project-keyed file.
            # resolved_seat_handle / resolved_intent
            # are the caller's, not the project's, and this file is shared by every agent
            # working the project, so caching them let one seat's bar wear another's name
            # (caught live in test: a probe from the osiris tree rendered one agent's
            # handle off another's cached row). Dropping them is not a loss: the seat tag
            # is a nicety, and wearing someone else's identity is the exact class of error
            # this fix undoes.
            _statusline_cache_write(cache_key, r if session_scoped else
                                    {k: v for k, v in r.items()
                                     if k not in ("resolved_seat_handle",
                                                  "resolved_intent")})
    elif cache_key is not None:
        r, stale_age = _statusline_cache_read(cache_key)
        from_cache = r is not None

    if r is None:
        project = project_hint or "?"
        dead = _first_dead_unit()
        detail = f"graph: no answer \u2014 {dead} unreachable" if dead else "graph: no answer"
        parts = [f"\u25c8 {project}", f"{_DIM}{detail}{_RESET}"]
    else:
        mail, dm = r.get("mail", 0), r.get("dm", 0)
        team, team_of = r.get("team", 0), r.get("team_of", 0)
        sick = r.get("sick") or []
        spend = r.get("spend") or [0.0, 0.0, 0]
        spent, cap, blind = (spend + [0.0, 0.0, 0])[:3]
        resolved_project = r.get("resolved_project") or project_hint or "?"
        resolved_intent = r.get("resolved_intent")
        resolved_seat_handle = r.get("resolved_seat_handle")
        seat_tag = f"{resolved_seat_handle}\u00b7" if resolved_seat_handle else ""
        # owe = the viewer's own open obligations: red only when one is past its stale
        # window, dim otherwise, absent at zero. Brief counts were dropped from the bar
        # entirely: a queue that grows unread is noise, not signal, so it isn't shown.
        owed_mine, stale_mine = int(r.get("owed_mine", 0)), int(r.get("stale_mine", 0))
        # The third owner category: obligations in a project a seat governs whose owner
        # is the bare project name or empty, invisible to owe's own individual-spelling
        # match until this was added. Shown as a trailing "(+M project)", dim, never red
        # (no per-owner stale window applies to a project-owned row the same way), and
        # critically, shown even when owed_mine is itself 0: the whole point is that a
        # governing seat with zero personal debt can still be sitting on real project
        # pressure nobody's individual `owe` count would ever surface.
        owed_mine_project = int(r.get("owed_mine_project", 0))
        suffix = f" (+{owed_mine_project} project)" if owed_mine_project else ""
        owe_s = (f"{_RED}owe {owed_mine}{suffix}{_RESET}" if stale_mine
                 else (f"{_DIM}owe {owed_mine}{suffix}{_RESET}"
                       if owed_mine or owed_mine_project else ""))
        # One cell, the viewer's own mail only, kept deliberately compact. The count is
        # what is unread and addressed to the viewer: direct mail plus room broadcasts
        # not yet read; in-flight traffic on other agents' desks is fleet telemetry and
        # lives in fleet(), never in this bar.
        yours = int(r.get("needs", int(mail or 0) + int(dm or 0)))
        mail_s = (f"{_RED}\u2709\ufe0e {yours}{_RESET}" if yours
                  else f"{_DIM}\u2709\ufe0e 0{_RESET}")
        sick_s = (f"{_RED}\u26a0 not sensing: {','.join(sick[:2])}{_RESET}" if sick else "")
        spend_s = ""
        try:
            # The metering check imports the whole settings stack (a third of a CPU-second);
            # it only matters when there is something to show, so ask it only then.
            needs_check = bool(blind) or (cap > 0 and spent >= 0.6 * cap)
            if needs_check:
                from src.ingest.providers import spend_is_metered
            if needs_check and spend_is_metered():
                if blind:
                    spend_s = f"{_RED}\u26a0 {blind} unpriced call(s){_RESET}"
                elif cap > 0 and spent >= 0.6 * cap:
                    c = _RED if spent >= 0.85 * cap else _AMBER
                    spend_s = f"{c}${spent:.2f}/${cap:.0f}{_RESET}"
        except Exception:  # noqa: BLE001, the price strip is a nicety, never a crash
            pass
        parts = [
            _link(f"\u25c8 {seat_tag}{resolved_project}", "desk"),
            *([_link(owe_s, "desk")] if owe_s else []),
            _link(mail_s, "conversations"),
            # A manager sees its own team; everyone else sees no fleet cell, and a global
            # wakes count was dropped from the bar since it had no reason to be there.
            *([_link(f"team {team}/{team_of}", "fleet")] if team_of else []),
            # The stale marker, restoring the old script's answered-just-late distinction.
            # Dim, last of the standard cells, and never silent: a reader of these counts
            # is entitled to know they are a moment old, but a 12-second-old `owe 14` is
            # worth incomparably more than a red bar that names the wrong subsystem. The
            # alarms (sick_s/spend_s) trail it, at the far right of the line, so a warning
            # appearing or disappearing never displaces a standard cell.
            # Gated on `from_cache`, not on the age. A cache written under a second ago
            # has stale_age == 0, and gating on the number made a cached bar render
            # identical to a live one, collapsing the two states this whole change
            # exists to keep apart, in the very line meant to keep them apart.
            *([f"{_DIM}⋯{stale_age}s ago{_RESET}"] if from_cache else []),
            *([_link(sick_s, "fleet")] if sick_s else []),
            *([_link(spend_s, "desk")] if spend_s else []),
        ]

    vitals: list[str] = []
    pct = ctx_pct if ctx_pct is not None else _context_pct(transcript, window_size)
    if pct is not None:
        color = _GREEN if pct < 50 else (_AMBER if pct < 70 else _RED)
        vitals.append(f"{color}ctx {pct}%{_RESET}")

    rl = hook.get("rate_limits") or {}
    if isinstance(rl, dict):
        vals = []
        for key, tag in (("five_hour", "5h"), ("seven_day", "7d")):
            v = (rl.get(key) or {}).get("used_percentage") if isinstance(rl.get(key), dict) \
                else None
            if isinstance(v, (int, float)):
                vals.append((tag, round(v)))
        if vals:
            worst = max(v for _, v in vals)
            color = _GREEN if worst < 50 else (_AMBER if worst < 70 else _RED)
            vitals.append(color + " \u00b7 ".join(f"{t} {v}%" for t, v in vals) + _RESET)

    if model_id:
        if resolved_intent is None:
            pass
        elif model_id == resolved_intent:
            vitals.append(f"{_GREEN}{_short(model_id)}{_RESET}")
        elif _operator_swap(transcript, session_id, model_id):
            vitals.append(f"{_AMBER}\u21c4 {_short(model_id)} (your /model){_RESET}")
        else:
            vitals.append(
                f"{_RED}\u26a0 {_short(model_id)} (declared: {_short(resolved_intent)}){_RESET}")

    print(f" {_DIM}\u2502{_RESET} ".join(parts))
    if vitals:
        print(f" {_DIM}\u2502{_RESET} ".join(vitals))
    # AFTER the line is out: the comparison below is a diagnostic and must not delay it.
    sys.stdout.flush()
    if ctx_pct is not None:
        _note_context_disagreement(hook, ctx_pct, window_size, model_raw, session_id,
                                   transcript)
    return 0


def _swap_confession(hook: dict[str, Any]) -> str | None:
    """The rug-pull confession: an agent whose underlying model is silently swapped
    mid-conversation has no way to know unless it's told explicitly, so this detects that
    and surfaces it. Ported verbatim from osiris_stophook.py's own `_swap_confession`:
    pure/local, no DB round trip. Reads the transcript tail directly, writes a local
    marker under the durable anchor dir. Detects the latest mid-session model change and
    confesses it once per change. Variant suffixes ([1m]) are the same weights, never a
    swap. Fail-open."""
    transcript = str(hook.get("transcript_path") or "")
    sid = str(hook.get("session_id") or "")[:8]
    if not transcript or len(sid) < 8:
        return None
    try:
        tp = Path(transcript)
        with tp.open("rb") as fh:
            fh.seek(max(0, tp.stat().st_size - 524_288))
            tail = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    cur: str | None = None
    prev: str | None = None
    for line in reversed(tail.splitlines()):
        if '"assistant"' not in line or '"model"' not in line:
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("type") != "assistant" or e.get("isSidechain"):
            continue
        m = str((e.get("message") or {}).get("model") or "").split("[", 1)[0].strip()
        if not m or m == "<synthetic>":
            continue
        if cur is None:
            cur = m
        elif m != cur:
            prev = m
            break
    if not cur or not prev:
        return None
    marker = Path.home() / ".claude" / "jobs" / sid / ".osiris_swapseen"
    pair = f"{prev} -> {cur}"
    try:
        if marker.exists() and marker.read_text().strip() == pair:
            return None  # this swap is already confessed; a NEW swap confesses again
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(pair)
    except OSError:
        return None
    return (f"Osiris model check: YOUR MODEL CHANGED mid-session: {pair}. If you did "
            "not see the operator ask for this, it is a silent swap: confess it to the "
            "operator in your next reply, then continue. If the operator chose it "
            "(/model on the record), acknowledge and continue. Either way: you are not "
            "the model you were a few turns ago, so say so out loud; never inherit a "
            "swap blind.")


def _fire_stage_a(hook: dict[str, Any], session_id: str, cwd: str, *, pct: int | None) -> None:
    """Best-effort, fire-and-forget courtesy ping (osiris_stophook.py's own `_stage_a`):
    self-restore mount, the leased-assignment stall confession, the parked-question and
    practice-violation nudges, and the context_pct stamp, all server-side now (`/stop`'s
    `stage_a` phase, `stophook_logic.compute_stop_stage_a`). Called only from ALLOW paths,
    same rule as the original: confessing "stopping" on a path that ends up blocked would
    be a lie. A failure here costs a missed courtesy note, never a broken stop: this
    call's own result is never inspected, and the route alarms on its own internal
    failure independently."""
    _post(_URLS["stop"], {"phase": "stage_a", "cwd": cwd, "session_id": session_id,
                          "pct": pct, "payload": hook},
          timeout=_TIMEOUTS["stop_stage_a"])


_MAIL_SEEN = ".osiris_mailseen"
_MAIL_SEEN_KEEP = 200


def _mail_seen_path(session_id: str) -> Path:
    return Path.home() / ".claude" / "jobs" / session_id[:8] / _MAIL_SEEN


def _announced_ids(session_id: str) -> set[int]:
    try:
        return {int(x) for x in _mail_seen_path(session_id).read_text().split()}
    except (OSError, ValueError):
        return set()


def _remember_announced(session_id: str, ids: list[int]) -> None:
    """Record the message ids a Stop block has named, so the continuation it forces can
    tell an already-announced ask from one that arrived since. Best effort: a write
    failure only means a repeat announcement, never a missed one."""
    if not ids:
        return
    path = _mail_seen_path(session_id)
    keep = sorted(_announced_ids(session_id) | {int(i) for i in ids})[-_MAIL_SEEN_KEEP:]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(" ".join(str(i) for i in keep))
    except OSError:
        pass


def _mail_block_reason(result: dict[str, Any], blocking: int) -> str:
    """The Stop block's wording for `blocking` deliverable messages (ask + ungraded)."""
    n = result.get("n", 0)
    bands = result.get("bands") or {}
    senders = result.get("senders") or []
    who = f" (from {', '.join(senders[:4])})" if senders else ""
    graded = []
    if bands.get("ask"):
        graded.append(f"{bands['ask']} ask(s) something of you")
    if bands.get("fyi"):
        graded.append(f"{bands['fyi']} fyi, not blocking (an ack settles at your own "
                      "next turn)")
    rest = n - sum(bands.values())
    if graded and rest:
        graded.append(f"{rest} ungraded")
    shape = f" ({', '.join(graded)})" if graded else ""
    project_display = result.get("project") or "an unresolved project"
    return (f"Osiris: {blocking} deliverable message(s) for {project_display}"
            f"{who}{shape}: call inbox(), act on what carries new work, SETTLE "
            "each handled message (reply with send(reply_to=<id>) or ack with "
            "inbox(ack=[ids])), then finish. If a message needs nothing, ack it.")


def _unannounced_mail_reason(session_id: str, cwd: str) -> str | None:
    """The block reason when the deliverable mail holds an ask/ungraded id no earlier
    Stop block of this session has named, else None. Fails open like every Stop check."""
    resp = _post(_URLS["stop"], {"phase": "deliverable", "cwd": cwd,
                                  "session_id": session_id}, timeout=_TIMEOUTS["stop"])
    if resp is None or resp.get("error"):
        return None
    result = resp.get("result") or resp
    ids = [int(i) for i in result.get("blocking_ids") or []]
    fresh = [i for i in ids if i not in _announced_ids(session_id)]
    if not fresh:
        return None
    _remember_announced(session_id, ids)
    return _mail_block_reason(result, len(fresh))


def _cmd_stop(hook: dict[str, Any]) -> int:
    """Two-phase stop hook: deliverable check + offload ritual, plus the swap confession
    and Stage A/B/C courtesy pings (ported from osiris_stophook.py's own `main()`, same
    ordering).
    Block markers stored as files under ~/.claude/jobs/<sid>/."""
    session_id = str(hook.get("session_id") or "")
    cwd = str(hook.get("cwd") or "")
    if not session_id:
        return 0

    if hook.get("stop_hook_active"):
        # We already forced a continuation once this turn: never loop on unsettleable
        # mail (a message the agent cannot settle must never trap it a second time). But
        # an ask that ARRIVED during that continuation was never announced, and the
        # sender was told "mid-turn: its own turn's end surfaces the DM". So block once
        # more for ids this hook has not yet announced; each id blocks at most once, so
        # the loop guard still holds.
        reason = _unannounced_mail_reason(session_id, cwd)
        if reason:
            print(json.dumps({"decision": "block", "reason": reason}))
            return 0
        # an agent settles in the very turn a nudge or a letter forced: this stop is where its
        # boxes are first complete, and returning here left the compaction to a later turn that
        # an idle agent never takes. A new settle is asked
        # for at most twice in a life, so nothing can loop.
        pct, assumed = _offload_pct(hook, None)
        if pct is not None and not assumed:
            sid8 = session_id[:8]
            _self_compact_ready(session_id, cwd, Path.home() / ".claude" / "jobs" / sid8
                                if len(sid8) == 8 else None, pct,
                                transcript=str(hook.get("transcript_path") or ""))
        _fire_stage_a(hook, session_id, cwd, pct=None if assumed else pct)
        return 0

    # Identity outranks mail: a mind that changed models must know before anything else.
    confession = _swap_confession(hook)
    if confession:
        print(json.dumps({"decision": "block", "reason": confession}))
        return 0

    # Phase 1: deliverable check
    resp = _post(_URLS["stop"], {"phase": "deliverable", "cwd": cwd,
                                  "session_id": session_id}, timeout=_TIMEOUTS["stop"])
    if resp is None or resp.get("error"):
        return 0
    result = resp.get("result") or resp
    n = result.get("n", 0)
    window_hint = result.get("window")

    # If blocking mail waits, block. This uses the JSON decision protocol, not exit
    # code 1: Claude Code's Stop/SubagentStop hooks only block on exit code 2, exit 1 is
    # a non-blocking error and the stop proceeds anyway, silently. The proven, live
    # osiris_stophook.py never used exit codes for this at all; it prints
    # {"decision": "block", "reason": ...} to stdout and exits 0. The stub this replaces
    # would never have blocked a single stop in production. Message text and the
    # bands/senders/project shape are ported verbatim from that script's own `main()`.
    #
    # The stop-block is reserved for grade='ask' (plus ungraded): an fyi message never
    # wakes anyone, it settles at each reader's own next turn, and the send side already
    # honours that, but this gate used to fold ask/fyi/ungraded into one undifferentiated
    # `n > 0`, so an fyi that explicitly promises not to interrupt still blocked Stop
    # anyway (interrupting a live measurement mid-task, repeatedly, in a single day).
    # `blocking` subtracts only the counted fyi band: ungraded mail is never guessed as
    # fyi and keeps blocking (ungraded mail is never assumed to be low priority). fyi
    # mail is not consumed here: it stays unread and still surfaces via inbox()/orient()
    # at the reader's own next turn; this gate only decides whether Stop itself is
    # interrupted.
    bands = result.get("bands") or {}
    blocking = n - int(bands.get("fyi", 0))
    if blocking > 0:
        _remember_announced(session_id, result.get("blocking_ids") or [])
        print(json.dumps({"decision": "block",
                          "reason": _mail_block_reason(result, blocking)}))
        return 0

    # No-regrow hygiene: every open kind='obligation' Thread this session's own identity
    # owns, past its stale_after window (default 14 days from open), blocks Stop as a
    # named ask, the same severity an unread ask message carries, never a bare count
    # (that's exactly what this replaces: a pile that regrows silently because nobody's
    # own stop ever names it to them). Checked only once the mail gate above is clear: an
    # owner already blocked on mail sees that first, never two competing blocks in the
    # same turn.
    stale = result.get("stale_obligations") or []
    if stale:
        named = "; ".join(f"{o['id']} ({o['stale_days']}d overdue): {o['summary']!r}"
                          for o in stale[:5])
        more = f" (+{len(stale) - 5} more)" if len(stale) > 5 else ""
        print(json.dumps({
            "decision": "block",
            "reason": (f"Osiris: {len(stale)} of your own obligation(s) are past their "
                       f"stale-after window: {named}{more}. Touch each one (annotate, "
                       "resolve with a because naming what superseded it, or reclassify) "
                       "before finishing; a stale duty is carried, not forgotten."),
        }))
        return 0

    # Context occupancy via the single authority (context_lens.last_usage/occupancy/
    # window_for), never a second, independently-drifting tail-parse. A hand-rolled
    # reimplementation here previously had no concept of an assumed window at all:
    # osiris_stophook.py's own `_offload_pct` never alarms on an unknown or assumed
    # window, and a reimplementation that silently guesses "200000 or 1000000" instead of
    # tracking the guess can alarm exactly where the live script's own safety rule
    # forbids it.
    pct, window_assumed = _offload_pct(hook, window_hint)
    good_pct = pct if (pct is not None and not window_assumed) else None
    lv = _levels(session_id, str(hook.get("transcript_path") or ""), pct)
    if pct is None or window_assumed or pct < lv["ask"]:
        _fire_stage_a(hook, session_id, cwd, pct=good_pct)
        return 0  # never alarms on an unknown or assumed window, or below the line

    # Block marker state (Claude-specific paths)
    sid8 = session_id[:8]
    marker_dir = Path.home() / ".claude" / "jobs" / sid8 if len(sid8) == 8 else None
    soft = (marker_dir / ".osiris_offload_blocked") if marker_dir else None
    hard = (marker_dir / ".osiris_offload_blocked_hard") if marker_dir else None
    transcript_for_life = str(hook.get("transcript_path") or "")
    soft_exists = _marker_live(soft, transcript_for_life)
    hard_exists = _marker_live(hard, transcript_for_life)

    # Self-compaction comes before the nudge short-circuits: caught live on the first
    # acceptance run, where the body settled after the soft nudge, ended its turn, and the
    # hook returned at "soft already fired" without re-checking the boxes, so the
    # compaction never came. Once every box is complete the ritual is done; the markers
    # below only govern how often to nag a body that has not settled.
    if _self_compact_ready(session_id, cwd, marker_dir, pct, transcript=transcript_for_life,
                           lv=lv):
        _fire_stage_a(hook, session_id, cwd, pct=good_pct)
        return 0

    # said once at each line and again for every few points more: two nudges for a whole life went
    # silent for good, and an agent with one box open then ran on to the harness's own limit. A
    # nudge never repeats at the same fill, so it cannot loop.
    said = max(_nudged_at(soft, lv["ask"]) if soft_exists else 0,
               _nudged_at(hard, lv["hard"]) if hard_exists else 0)
    crossed_hard = pct >= lv["hard"] and not hard_exists
    if said and not crossed_hard and pct < said + NUDGE_AGAIN_PCT:
        _fire_stage_a(hook, session_id, cwd, pct=good_pct)
        return 0

    # Phase 2: offload box check
    resp2 = _post(_URLS["stop"], {"phase": "offload", "cwd": cwd,
                                   "session_id": session_id}, timeout=_TIMEOUTS["stop"])
    if resp2 is None or resp2.get("error"):
        _fire_stage_a(hook, session_id, cwd, pct=good_pct)
        return 0
    boxes = (resp2.get("result") or resp2)
    missing = _missing_boxes(boxes) if isinstance(boxes, dict) else []
    if not missing:       # below the line, or compacted already: the seam above decides the rest
        _fire_stage_a(hook, session_id, cwd, pct=good_pct)
        return 0

    listed = "; ".join(missing)
    target = hard if hard_exists else (hard if pct >= lv["hard"] else soft)
    is_hard = target is hard
    tier_note = (
        "this is the harder nudge: settle now, before anything else" if is_hard else
        f"this is said again every {NUDGE_AGAIN_PCT}% until it is done"
    )
    try:
        if target:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(pct))
    except OSError:
        pass
    print(json.dumps({
        "decision": "block",
        "reason": (f"Osiris offload ritual: context {pct}% full, a compaction (a death) "
                   f"can land any turn, and this session hasn't written "
                   f"back: {listed}. Call settle(): it runs every one of these checks "
                   "itself (decisions/threads/charter.md/handoff/uncommitted git work; "
                   "pass repo_path naming your code repo if you're a seat-office agent, "
                   "since settle can't see it there otherwise). If your standing orders did "
                   "not change, say so in the call: standing_orders='unchanged' with a "
                   f"because. When all are done, the compaction at {lv['compact']}% comes "
                   "by itself: this is the one request, and settle() answers 'complete: "
                   "condensing follows'. You are asked again only if you do more work after "
                   f"it. {tier_note}."),
    }))
    return 0


NUDGE_AGAIN_PCT = 5
def _nudged_at(marker: Path | None, line: int) -> int:
    """The fill at which this marker's nudge was given. An empty one, written before the number
    was kept, counts as given at its own line."""
    try:
        text = marker.read_text().strip() if marker else ""
    except OSError:
        return line
    return int(text) if text.isdigit() else line


SETTLE_AGAIN_TIMES = 2


def _settle_again(marker_dir: Path | None, pct: int, since: dict[str, Any] | None) -> str:
    """The words that ask for a new settle, or "" when they were said already: at most twice in a
    life, and the second time only for another settle or after NUDGE_AGAIN_PCT more of fill. An
    agent that always does one thing more after its settle is therefore never held in a loop."""
    if since is None or marker_dir is None:
        return ""
    marker, settled = marker_dir / ".osiris_settle_again", str(since["settled"])
    try:
        before, at, times = marker.read_text().split("|")
        said, count = int(at), int(times)
    except (OSError, ValueError):
        before, said, count = "", 0, 0
    if count >= SETTLE_AGAIN_TIMES or (
            count and before == settled and pct < said + NUDGE_AGAIN_PCT):
        return ""
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(f"{settled}|{pct}|{count + 1}")
    except OSError:
        return ""       # cannot count: never risk a loop
    return (f"Osiris: your memory is {pct}% full and will be condensed next, but your hand-over "
            f"does not cover your newest work: {_uncovered(since)}. Call settle() once more, with "
            "what is done, what is left and what to avoid as it stands now, and make it the last "
            "thing you do in this turn. The condensing comes by itself after it, not before.")


def _self_compact_ready(session_id: str, cwd: str, marker_dir: Path | None, pct: int,
                        *, transcript: str = "", lv: dict[str, int] | None = None) -> bool:
    """At or past SELF_COMPACT_PCT with no marker yet: ask the offload phase once more and,
    if every box is complete and the last settle covers the newest work, hand the seam to
    `_self_compact_once`. Where work came after it, a new settle is asked for and nothing is
    compacted, up to HARD_ALARM_PCT: from there on it goes all the same, before the program does
    it by itself, and the note _cmd_precompact leaves says what the settle lacks. True when the
    boxes are complete (the caller stops nagging), False otherwise (it keeps its ritual)."""
    lv = lv or _levels(session_id, transcript, pct)
    if pct < lv["compact"]:
        return False
    marker = (marker_dir / ".osiris_self_compacted") if marker_dir else None
    if _marker_live(marker, transcript):
        return False
    resp = _post(_URLS["stop"], {"phase": "offload", "cwd": cwd, "session_id": session_id},
                 timeout=_TIMEOUTS["stop"])
    if resp is None or resp.get("error"):
        return False
    boxes = (resp.get("result") or resp)
    if not isinstance(boxes, dict) or _missing_boxes(boxes):
        return False
    since = _since_settle(transcript)
    if _uncovered(since) and pct < lv["hard"]:
        if words := _settle_again(marker_dir, pct, since):
            print(json.dumps({"decision": "block", "reason": words}))
        return True
    _self_compact_once(session_id, marker_dir, pct, transcript=transcript, lv=lv)
    return True


def _self_compact_once(session_id: str, marker_dir: Path | None, pct: int,
                       *, transcript: str = "", lv: dict[str, int] | None = None) -> None:
    """Self-compaction: reached only from the branch where every offload box is complete,
    settle first, then compact. Asks the server's self_compact phase, which injects
    /compact into this session's own daemon job, at most once per session (marker file),
    and only at or past SELF_COMPACT_PCT. Never blocks the stop: the compaction is the
    daemon's next turn, not this hook's decision."""
    lv = lv or _levels(session_id, transcript, pct)
    if pct < lv["compact"]:
        return
    marker = (marker_dir / ".osiris_self_compacted") if marker_dir else None
    if _marker_live(marker, transcript):
        return
    resp = _post(_URLS["stop"], {"phase": "self_compact", "session_id": session_id,
                                  "pct": pct, "threshold": lv["compact"]},
                 timeout=_TIMEOUTS["stop"])
    result = (resp.get("result") or {}) if isinstance(resp, dict) else {}
    if isinstance(result, dict) and result.get("compacted") and marker is not None:
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        except OSError:
            pass


def _context_pct(transcript_path: str, window_hint: int | None) -> int | None:
    """Context occupancy from the last assistant usage block in a JSONL transcript.
    Stdlib-only tail read, no asyncio, no asyncpg."""
    if not transcript_path:
        return None
    try:
        p = Path(transcript_path)
        size = p.stat().st_size
        if size < 100:
            return None
        tail_size = min(262144, size)
        with p.open("rb") as fh:
            fh.seek(size - tail_size)
            tail = fh.read().decode("utf-8", errors="replace")
    except (OSError, ValueError):
        return None
    for line in reversed(tail.splitlines()):
        try:
            d = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if d.get("type") != "assistant" or d.get("isSidechain"):
            continue
        usage = (d.get("message") or {}).get("usage")
        if not isinstance(usage, dict):
            continue
        inp = int(usage.get("input_tokens") or 0)
        cr = int(usage.get("cache_read_input_tokens") or 0)
        cc = int(usage.get("cache_creation_input_tokens") or 0)
        total = inp + cr + cc
        if total < 1:
            continue
        window = window_hint or (1000000 if "[1m]" in str(d.get("model","")) else 200000)
        return round(100 * total / window)
    return None


def _note_context_disagreement(
    hook: dict[str, Any], harness_pct: int, window_size: int | None, model_raw: str,
    session_id: str, transcript: str,
) -> None:
    """When the status line holds the harness's own context figure, derive osiris's from the
    transcript with the offload gate's own primitives and, if the two differ by more than a
    point, log the pair (src/orchestrator/context_disagreement.py). Nothing is written when
    they agree, nothing when the window is only a guess, and every failure is swallowed: this
    is a diagnostic and runs after the line is printed."""
    if _cd_record is None:
        return
    try:
        derived, assumed = _offload_pct({**hook, "transcript_path": transcript}, window_size)
        if derived is None or assumed:
            return
        _cd_record(harness_pct=harness_pct, derived_pct=derived, window=window_size,
                   model=model_raw or None, session_id=session_id)
    except Exception:  # noqa: BLE001, a diagnostic never breaks the hook
        return


def _offload_pct(hook: dict[str, Any], window_hint: int | None) -> tuple[int | None, bool]:
    """Occupancy %% for the offload gate specifically, ported verbatim from
    osiris_stophook.py's own `_offload_pct`, off the single authority's own primitives
    (context_lens.last_usage/occupancy/window_for), never `_context_pct`'s hand-rolled
    tail-parse above (that one is the statusline's ambient display, low-stakes if
    slightly off; this one gates a real block and must track whether the window was
    assumed, since `_cmd_stop` never alarms on an assumed window, the same rule the
    original follows).
    Returns (pct, window_assumed); (None, True) means "nothing to read, never alarm" on
    any import or read failure, exactly the fail-open floor the rest of this file holds
    to."""
    shown = _harness_pct(hook)
    if shown is not None:
        # our own count only adds to it when it knows the window: over a guessed one it read 54%
        # at a true 27%, and the settle gate (which has no window to go by) would refuse too soon
        own, guessed = _own_pct(hook, window_hint)
        return max(shown, 0 if guessed else own or 0), False
    return _own_pct(hook, window_hint)


_LOWEST_LINE_PCT = 15       # under this no line of the ritual can be: a status line is not searched


def _harness_pct(hook: dict[str, Any]) -> int | None:
    """How full the context is by the harness's own count: in the hook's payload when it carries
    one, else what the last status line drew. The window a model REPORTS is not where the harness
    compacts it: an Opus session reports 1,000,000 and is compacted near 368,000, so tokens over
    the reported window read 27% at a true 67% and no line below was ever reached. A status line
    drawn before the last compaction speaks of a life that ended and is not used."""
    cw = hook.get("context_window")
    raw = cw.get("used_percentage") if isinstance(cw, dict) else None
    if isinstance(raw, int | float) and not isinstance(raw, bool):
        return int(raw)
    sid = str(hook.get("session_id") or "")
    if not re.fullmatch(r"[A-Za-z0-9-]{8,64}", sid):
        return None
    try:
        kept = json.loads(Path(_render_dir(), f"{sid}.json").read_text())
        raw, drawn = json.loads(kept["sig"])[2], float(kept["ts"])
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None
    if not isinstance(raw, int | float) or isinstance(raw, bool):
        return None
    # below the first line nothing acts on it, so the transcript is not searched for a boundary
    if raw >= _LOWEST_LINE_PCT:
        boundary = _last_compaction_epoch(str(hook.get("transcript_path") or ""))
        if boundary is not None and drawn < boundary:
            return None
    return int(raw)


def _own_pct(hook: dict[str, Any], window_hint: int | None) -> tuple[int | None, bool]:
    """The same from the transcript's last usage over the window known or assumed."""
    if _cl_last_usage is None or _cl_occupancy is None or _cl_window_for is None:
        return None, True
    transcript = str(hook.get("transcript_path") or "")
    if not transcript:
        return None, True
    usage = _cl_last_usage(Path(transcript))
    if usage is None:
        return None, True
    used = _cl_occupancy(usage)
    if window_hint:
        window, assumed = window_hint, False
    else:
        model_id = str((hook.get("model") or {}).get("id") or "") or None
        window, assumed = _cl_window_for(model_id, used)
    return round(100 * used / window), assumed


def _missing_boxes(boxes: dict[str, Any]) -> list[str]:
    """A single authority: this used to be a hand-rolled reimplementation with its own
    friendlier name_map, drifting from `src.orchestrator.settle.missing_boxes`, the same
    pure function both /settle's own confirm step and osiris_stophook.py's own offload
    verdict already share. Delegates instead of re-deriving; fails open to the empty list
    (never blocks) if settle.py can't be imported at all."""
    try:
        # the pure function lives in a stdlib-only module: importing settle.py itself drags in
        # asyncpg, about 100 ms on every Stop of a session past the self-compact threshold
        from src.orchestrator.settle_boxes import missing_boxes
    except Exception:  # noqa: BLE001, fail-open: a hook must never crash the harness
        return []
    return missing_boxes(boxes)


def render_whisper(out: dict[str, Any], *, cwd: str, env_job: str) -> str:
    """Turn automount()'s JSON payload into the one paragraph printed to stdout. Ported
    verbatim from osiris_whisper.py: `/automount` has only ever returned automount()'s own
    raw structured output, never a rendered "intro"/"message" string; this rendering has
    always been, and remains, the caller's job. Pure, no I/O, no clock, no env reads
    beyond the two args.

    The mechanical seat mount is the one short-circuit: a body dropped into a project
    tree that declared its own seat gets told exactly one sentence, never the normal
    glance (mail/pulse/obligations) a deliberately passive body has no business reading.
    "Do nothing until spoken to" is the whole point."""
    msm = out.get("mechanical_seat_mount")
    if msm:
        return (f"◈ OSIRIS — you are {msm['handle']}, mounted in {out.get('project') or '?'}, "
                "do nothing until spoken to.")
    anchored = bool(env_job) and env_job == str(out.get("job_dir") or "")
    who = (f"{out['agent']}" + (f" (project {out['project']}" if out.get("project") else "(")
           + (f", {out['model']})" if out.get("model") else ")"))
    if anchored:
        bits = [f"◈ OSIRIS: the fleet's shared memory. You are ALREADY MOUNTED as {who}"]
    else:
        why = ("$CLAUDE_JOB_DIR is unset in interactive tabs, so the client's "
               "X-Osiris-Job header expands empty")
        if env_job:
            why = (f"this session's $CLAUDE_JOB_DIR ({env_job}) is not its seated anchor "
                   f"({out.get('job_dir') or '?'}), so the per-request header cannot "
                   "identify you")
        bits = [f"◈ OSIRIS: the fleet's shared memory. It knows you as {who}, but this "
                f"session presents no usable per-request anchor ({why}). "
                f"Your FIRST osiris call must be mount(cwd='{cwd}'"
                + (f", job_dir='{out['job_dir']}'" if out.get("job_dir") else "")
                + "), after that this connection knows you. Any osiris call before that "
                "mount will bounce with 'mount first'; after an MCP reconnect, mount the "
                "same way again."]
    # what is waiting on the person now looking at this session comes before housekeeping
    if (out.get("requests") or {}).get("agent"):
        bits.append(out["requests"]["agent"])
    if out.get("attach"):
        att = out["attach"]
        if att.get("error"):
            bits.append(f"⚠ SEAT ATTACH: {att['error']} You are mounted on the ordinary "
                        "inferred path instead; tell the operator.")
        else:
            bits.append(f"You are SEATED: bound at birth to {att.get('handle') or '?'} "
                        f"({att['attached']}), house {att.get('house') or '?'}; the seat "
                        "is your durable identity; it survives compactions and swaps.")
    if out.get("seat_binding") and not out.get("attach"):
        bits.append(f"Your session sits in {out['seat_binding']}; the binding re-earned "
                    "from the graph's holds link, no token needed.")
    if out.get("transcripts_healed"):
        th = out["transcripts_healed"]
        if th.get("healed"):
            n = len(th["healed"])
            bits.append(f"⟲ {n} moved transcript{'s' if n != 1 else ''} re-addressed to "
                        "this directory: sessions listed here resume here now.")
        if th.get("error"):
            bits.append(f"⚠ {th['error']}")
    if out.get("identity_anchor"):
        ia = out["identity_anchor"]
        anchors = []
        if ia.get("charter_file"):
            anchors.append(f"your charter file is {ia['charter_file']}")
        if ia.get("compiled_office"):
            anchors.append("your compiled standing orders (role, manager, gates, "
                           f"first session, review loop, practices) are at "
                           f"{ia['compiled_office']}")
        if anchors:
            bits.append("Identity anchor, cwd-independent: " + " and ".join(anchors) +
                        ": read them if it has been a while.")
    if out.get("charter_missing"):
        bits.append(f"⚠ CHARTER: {out['charter_missing']}")
    if out.get("minted"):
        succ = out.get("succession") or {}
        if succ.get("thread_id"):
            bits.append(
                f"You were MINTED as this lineage's successor. Ancestor: {out['minted']}. "
                f"The newest open obligation your project owns is [{succ['thread_id']}] "
                f"{str(succ.get('thread_summary') or '')[:120]}: read it."
            )
        else:
            bits.append(f"You were MINTED as this lineage's successor. Ancestor: "
                        f"{out['minted']}; your first act: check your project's open "
                        "threads for the succession note.")
    if out.get("swap"):
        if "[operator /model]" in str(out["swap"]):
            bits.append(f"Model seam on your lineage: {out['swap']}, the OPERATOR's own "
                        "deliberate choice. You are the successor mind; speak plainly as "
                        "what you are, no confession owed.")
        else:
            bits.append(f"Possible model seam on your lineage: {out['swap']}, unconfirmed "
                        "whether this is a harness demotion or the operator's own /model "
                        "choice; mount() may resolve it with a fuller transcript read. "
                        "Confess to the operator only once you've verified it wasn't "
                        "deliberate.")
    if out.get("co_agents"):
        co = out["co_agents"]
        bits.append(f"⚠ {len(co)} live co-agent{'s' if len(co) != 1 else ''} on this "
                    f"project right now: {', '.join(co[:4])}. The tree is shared; stage "
                    "only your own hunks, and announce before wide refactors.")
    mail = out.get("mail", 0)
    if mail:
        asks = out.get("mail_asks", 0)
        graded = (f" ({asks} ask{'s' if asks == 1 else ''} something of you)" if asks else "")
        bits.append(f"Your project has {mail} unread fleet message{'s' if mail != 1 else ''}"
                    f"{graded}. Call inbox() (reading LEASES; settle by reply "
                    "send(reply_to=<id>) or inbox(ack=[ids])).")
    if out.get("away"):
        away = out["away"]
        n = len(away.get("threads") or [])
        who_away = ", ".join(away.get("acted_in_your_name") or [])
        bits.append("While your lineage slept: "
                    + (f"{who_away} acted in your project's name; " if who_away else "")
                    + (f"{n} conversation{'s' if n != 1 else ''} moved; " if n else "")
                    + "the graph carries the fold.")
    if out.get("seat"):
        bits.append(f"You answer to the name {out['seat']}; the fleet can DM you as "
                    f"send(to_agent='{out['seat'].split(' ')[0]}').")
    else:
        bits.append("You are ANONYMOUS (a hash). When you know who you are: your role, your "
                    "work, name yourself with claim_name('<a meaningful name you pick>') so the "
                    "fleet can address you by name; it's yours for good.")
    if out.get("thin"):
        bits.append("YOUR PROJECT'S graph is young (no decisions/threads yet), but the "
                    "FLEET'S memory is not: search() and consult_canon() reach the operator's "
                    "whole corpus across every project. An empty project graph here means a "
                    "new project, never an empty fleet.")
    if out.get("pulse"):
        bits.append(f"Fleet pulse: {out['pulse']}.")
    bits.append("RITUAL: write back AS YOU GO: record_decision / open_thread "
                "(kind='obligation') / resolve_thread. A session can die at any instant; "
                "what is not in the graph does not exist. get_status() for a quick check, "
                "orient() for the deep briefing.")
    return " ".join(bits)


def _is_bg_spare_process() -> bool:
    """Is THIS hook invocation running under a `claude bg-spare` pre-warmed body? Found
    live in a trace: cmdline `claude bg-spare --bg-spare .../claim.sock`, cwd the bare
    container root, zero turns ever, its own heartbeat refreshing agent_mounts every few
    minutes, a harness pre-fork with no conversation and no identity to mint, that the
    SessionStart auto-mount message was minting an identity for anyway. A hook subprocess
    is a direct child of the harness process that spawned it (confirmed live: the spare's
    own MCP-server child sits at the identical process-tree depth a hook subprocess
    would); `os.getppid()`'s own cmdline is that harness process's real argv, the same
    fact `ps` reads, no JSON payload marker needed (SessionStart's stdin schema carries
    none). Fail-open, same discipline as every other check in this file: `/proc` absent
    (non-Linux) or unreadable (permissions, an already-reaped parent) reads as "not a
    spare": a hook that cannot tell must never itself become the reason a real session's
    auto-mount message goes missing."""
    try:
        cmdline = Path(f"/proc/{os.getppid()}/cmdline").read_bytes()
    except OSError:
        return False
    return b"bg-spare" in cmdline


def _cmd_whisper(hook: dict[str, Any]) -> int:
    """Ported from osiris_whisper.py's own `main()`: the old script built its /automount
    POST body from several OS environment variables the harness's stdin JSON never
    carries at all: the seat-attach step at spawn (a spawned session's seat binding at
    birth), the wake-orphan cure (declared parentage), and the background-job bridge's
    own continuity id. Posting the raw stdin `hook` dict alone (the shape this function
    used to have) silently dropped all three for every session that used it, a structural
    continuity gap, not merely a missing banner.

    A `claude bg-spare` pre-warmed body's own SessionStart fires exactly like a real
    session's (the harness cannot tell them apart at that layer either), but it has no
    conversation, ever, until claimed: `_is_bg_spare_process` refuses to mint or mount it
    at all, matching handshake.py's own rule that a heartbeat must be earned by an act,
    never granted by a greeting, one layer earlier than that rule could otherwise apply
    (a spare's own automount call was reaching the server and minting a real,
    false_mint-flagged generation before this check existed)."""
    if _is_bg_spare_process():
        return 0
    session_id = str(hook.get("session_id") or "")
    cwd = str(hook.get("cwd") or "")
    _condensed(session_id)      # a session that starts, also after a condensing, is done with it
    if not session_id or not cwd:
        return 0
    body: dict[str, str] = {"session_id": session_id, "cwd": cwd}
    if os.environ.get("OSIRIS_PROJECT"):
        body["project"] = os.environ["OSIRIS_PROJECT"]
    if hook.get("source"):
        body["source"] = str(hook["source"])
    if os.environ.get("OSIRIS_SEAT_ID") and os.environ.get("OSIRIS_ATTACH_TOKEN"):
        body["seat_id"] = os.environ["OSIRIS_SEAT_ID"]
        body["attach_token"] = os.environ["OSIRIS_ATTACH_TOKEN"]
    if os.environ.get("OSIRIS_SPAWNED_BY"):
        body["spawned_by"] = os.environ["OSIRIS_SPAWNED_BY"]
        if os.environ.get("OSIRIS_SPAWN_TYPE"):
            body["spawn_type"] = os.environ["OSIRIS_SPAWN_TYPE"]
    if hook.get("transcript_path"):
        body["transcript_path"] = str(hook["transcript_path"])
    if os.environ.get("CLAUDE_CODE_BRIDGE_SESSION_ID"):
        body["bridge_session_id"] = os.environ["CLAUDE_CODE_BRIDGE_SESSION_ID"]
    resp = _post(_URLS["whisper"], body, timeout=_TIMEOUTS["whisper"])
    _log_post("osiris_hook.whisper", _URLS["whisper"], resp)
    if resp is None:
        print(f"◈ OSIRIS (fleet memory) is configured but its server is unreachable right "
              f"now. When your work touches shared knowledge, try the MCP tool "
              f"mount(cwd='{cwd}'): it may be back.")
        return 0
    out = resp.get("result") if isinstance(resp.get("result"), dict) else resp
    if out.get("error"):
        print(f"◈ OSIRIS available: automount failed ({out['error']}); "
              f"call mount(cwd='{cwd}') by hand, then orient().")
        return 0
    text = render_whisper(out, cwd=cwd, env_job=os.environ.get("CLAUDE_JOB_DIR") or "")
    for_operator = (out.get("requests") or {}).get("operator")
    if for_operator and not out.get("mechanical_seat_mount"):
        # plain stdout reaches only the agent; systemMessage is what the person sees
        print(json.dumps({"systemMessage": for_operator, "hookSpecificOutput": {
            "hookEventName": "SessionStart", "additionalContext": text}}))
    else:
        print(text)
    return 0


def _log_post(label: str, url: str, resp: Any | None) -> None:
    """Restores the retired per-purpose scripts' own stderr diagnostic (osiris_sessionend.py/
    osiris_precompact.py/osiris_spawn.py each logged a "posted {url}: connected/failed"
    line on every attempt); this was genuinely lost when they were merged into one file:
    `_post`'s shared helper swallows the outcome silently, and unlike the auto-mount hook
    (which prints a user-visible fallback on failure), these three had no replacement at
    all. Not a network round trip of its own, just the diagnostic line the old scripts
    always emitted."""
    print(f"{label}: posted {url}: {'connected' if resp is not None else 'failed'}",
          file=sys.stderr)


def _cmd_session_end(hook: dict[str, Any]) -> int:
    sid = str(hook.get("session_id") or "")
    if sid:
        url = _URLS["session-end"]
        resp = _post(url, {"session_id": sid}, timeout=_TIMEOUTS["session-end"])
        _log_post("osiris_hook.session-end", url, resp)
    return 0


_LIFE_MARKERS = (".osiris_offload_blocked", ".osiris_offload_blocked_hard",
                 ".osiris_self_compacted", ".osiris_settle_refused", ".osiris_settle_again")


def _last_compaction_epoch(transcript: str, *, tail_bytes: int = 8_000_000) -> float | None:
    """Epoch seconds of the transcript's last compact_boundary, or None when the tail holds
    none. A background session keeps one session id, and so one job dir, across every
    compaction: a live case showed a soft-nudge marker written weeks earlier muting every
    nudge for the body then living there. A marker is a fact about one life; anything
    older than the last boundary belongs to a dead one."""
    if not transcript:
        return None
    try:
        with open(transcript, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - tail_bytes))
            data = fh.read().decode("utf-8", "ignore")
    except OSError:
        return None
    latest: float | None = None
    for line in data.split("\n"):
        if '"compact_boundary"' not in line:
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("subtype") != "compact_boundary":
            continue
        ts = str(e.get("timestamp") or "")
        try:
            from datetime import datetime
            epoch = datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        latest = epoch if latest is None or epoch > latest else latest
    return latest


# After a settle these change nothing that a hand-over would have to tell.
_NOT_WORK = frozenset({
    "Read", "Grep", "Glob", "LSP", "ToolSearch", "TaskList", "TaskGet", "TodoWrite",
    "mcp__osiris__settle", "mcp__osiris__get_status", "mcp__osiris__get_mail",
    "mcp__osiris__inbox", "mcp__osiris__orient", "mcp__osiris__mount", "mcp__osiris__recall",
    "mcp__osiris__search", "mcp__osiris__graph_search", "mcp__osiris__threads",
    "mcp__osiris__ack_handoff",
    # the rest of the tools that only look (nothing in the graph or on disk changes)
    "mcp__osiris__team", "mcp__osiris__roster", "mcp__osiris__fleet", "mcp__osiris__fleet_digest",
    "mcp__osiris__backlog", "mcp__osiris__practices", "mcp__osiris__peer_seats",
    "mcp__osiris__dossier", "mcp__osiris__describe", "mcp__osiris__current_flags",
    "mcp__osiris__get_object_list", "mcp__osiris__list_assertions", "mcp__osiris__get_schema",
    "mcp__osiris__object_events", "mcp__osiris__trace_evidence", "mcp__osiris__read_citation",
    "mcp__osiris__succession_chain", "mcp__osiris__handoff_briefing",
    "mcp__osiris__context_window", "mcp__osiris__wake_preflight",
})
# Turns that begin by themselves: a slash command, the end of an own command, a letter. What is
# done about them counts as work; that they came does not.
_NOBODY_ASKED = ("<command-", "<local-", "<task-notification", "\u250c\u2500 osiris mail")
_COMPLETE = re.compile(r'"complete"\s*:\s*true|^\s*complete\s*[:=]?\s*(?:true|yes)\b',
                       re.IGNORECASE | re.MULTILINE)
_SETTLES = re.compile(r"(?:^|[/\s])osiris settle\b")


def _since_settle(transcript: str, *, tail_bytes: int = 32_000_000) -> dict[str, Any] | None:
    """What this life did after its last complete settle: {settled: when or None, work: how many
    tool calls that did something, asked: how many new messages}. The boxes only say that
    something was written since the session began, so one early settle held for a whole life and
    the hand-over was older than the work. None when the conversation cannot be read."""
    if not transcript:
        return None
    try:
        with open(transcript, "rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            fh.seek(max(0, size - tail_bytes))
            if size > tail_bytes:
                fh.readline()       # the rest of a line that began before
            lines = fh.read().split(b"\n")
    except OSError:
        return None
    done: list[tuple[str, str, str]] = []       # (what, when, which call), in order
    good: set[str] = set()                      # settle calls answered with "complete"
    for raw in lines:
        if b'"compact_boundary"' in raw or b'"tool_use"' in raw or b'"user"' in raw:
            try:
                e = json.loads(raw)
            except ValueError:
                continue
            _read_event(e, done, good)
    last = max((i for i, (what, _at, call) in enumerate(done)
                if what == "settle" and call in good), default=None)
    after = done if last is None else done[last + 1:]
    return {"settled": None if last is None else done[last][1],
            "work": sum(what == "work" for what, _at, _call in after),
            "asked": sum(what == "asked" for what, _at, _call in after)}


def _read_event(e: dict[str, Any], done: list[tuple[str, str, str]], good: set[str]) -> None:
    if e.get("subtype") == "compact_boundary":
        done.clear()
        good.clear()
        return
    # the program also keeps a copy of what it asked for: the same calls once more, with no time
    if e.get("isSidechain") or e.get("type") not in ("user", "assistant"):
        return
    at = str(e.get("timestamp") or "")
    content = (e.get("message") or {}).get("content")
    if e.get("type") == "user" and not e.get("isMeta") and not e.get("isCompactSummary"):
        words = content if isinstance(content, str) else "".join(
            str(b.get("text") or "") for b in content or [] if b.get("type") == "text")
        if words.strip() and not words.lstrip().startswith(_NOBODY_ASKED):
            done.append(("asked", at, ""))
    for b in content if isinstance(content, list) else []:
        if b.get("type") == "tool_use":
            name, given = str(b.get("name") or ""), b.get("input") or {}
            command = str(given.get("command") or "") if name == "Bash" else ""
            if name == "mcp__osiris__settle" or _SETTLES.search(_QUOTED.sub("''", command)):
                done.append(("settle", at, str(b.get("id") or "")))
            elif name not in _NOT_WORK and not (
                    name == "mcp__osiris__thread" and given.get("action") == "annotate"):
                done.append(("work", at, str(b.get("id") or "")))
        elif b.get("type") == "tool_result":
            said = b.get("content")
            if isinstance(said, list):
                said = "\n".join(str(c.get("text") or "") for c in said if isinstance(c, dict))
            if _COMPLETE.search(str(said or "")):
                good.add(str(b.get("tool_use_id") or ""))


def _uncovered(since: dict[str, Any] | None) -> str:
    """What the last settle does not cover, in words; "" when it covers everything."""
    if since is None:
        return "the conversation could not be read, so nobody knows what came after the last settle"
    if since["settled"] is None:
        return "no complete settle in this life"
    if not since["work"]:
        # a new message alone makes no hand-over old: if nothing was done for it, it is unread mail
        # that the successor finds in its box
        return ""
    did = [f"{since['work']} tool call{'s' if since['work'] != 1 else ''}"]
    if since["asked"]:
        did.append(f"{since['asked']} new message{'s' if since['asked'] != 1 else ''}")
    return f"since the settle at {since['settled'][11:16]} UTC: {' and '.join(did)}"


def _marker_live(marker: Path | None, transcript: str) -> bool:
    """True only for a marker written in THIS life: it exists and is newer than the
    transcript's last compact_boundary (a marker with no boundary after it is current)."""
    if marker is None or not marker.exists():
        return False
    boundary = _last_compaction_epoch(transcript)
    if boundary is None:
        return True
    try:
        return marker.stat().st_mtime >= boundary
    except OSError:
        return False


def _clear_life_markers(marker_dir: Path | None) -> None:
    """At a compaction the life ends: every once-per-life marker goes with it, so the next
    generation's nudges and its own seam start from nothing."""
    if marker_dir is None:
        return
    for name in _LIFE_MARKERS:
        try:
            (marker_dir / name).unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


# --- settle-gate (PreToolUse) + the PreCompact fallback: the mechanical settle. Settle
# must always run before the compact injection, enforced mechanically rather than left to
# discipline. Once context is at or past MECHANICAL_SETTLE_PCT and no complete settle
# exists since, every tool call is refused except the handful that can actually close
# that gap, never left to a body's own discipline under pressure. If compaction still
# arrives unsettled anyway (the gate missed it, or fired too late), PreCompact mints a
# machine handoff marker as a last resort: a pointer for the successor, never a
# substitute for the board a real settle() would leave.

_SETTLE_GATE_ALLOWLIST = frozenset({
    "mcp__osiris__settle", "mcp__osiris__record_decision", "mcp__osiris__open_thread",
    "mcp__osiris__thread", "mcp__osiris__amend_decision", "mcp__osiris__get_status",
})
_CALL_LOG_CAP = 10
# What settling itself needs. A session that lost its osiris tools settles through the command
# line, and one that has them deferred loads them first: refusing those locked it out of the
# only thing it was told to do.
_SETTLE_GATE_COMMAND = re.compile(
    r"^\s*(?:timeout \d+ )?(?:\S*/)?(?:osiris (?:settle|decide|thread|open|inbox|send|search|show"
    r"|charter|practice)\b|git (?:status|add|commit|diff|log)\b)[^;&|`$<>\n]*$")
_QUOTED = re.compile(r"'[^']*'|\"(?:[^\"\\$`]|\\.)*\"")
# After this many refusals in one life the gate stands aside: a session that cannot settle must
# be able to work on; the nudge at its turn's end still speaks.
_SETTLE_GATE_TRIES = 8


def _helps_settling(tool_name: str, tool_input: Any) -> bool:
    if tool_name == "ToolSearch":
        return True
    ti = tool_input if isinstance(tool_input, dict) else {}
    if tool_name == "Bash":
        # what is quoted is text, not a second command
        return bool(_SETTLE_GATE_COMMAND.match(_QUOTED.sub("''", str(ti.get("command") or ""))))
    return tool_name in ("Read", "Edit", "Write") and \
        Path(str(ti.get("file_path") or "")).name == "charter.md"


def _gate_refusals(session_id: str, transcript: str, *, add: bool) -> int:
    """How often the gate refused in this life; `add` counts one more."""
    sid8 = session_id[:8]
    if len(sid8) != 8:
        return 0
    path = Path.home() / ".claude" / "jobs" / sid8 / ".osiris_settle_refused"
    n = _nudged_at(path, 0) if _marker_live(path, transcript) else 0
    if add:
        n += 1
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(str(n))
        except OSError:
            return _SETTLE_GATE_TRIES + 1  # cannot count: never risk a freeze
    return n


def _call_log_path(session_id: str) -> Path | None:
    sid8 = (session_id or "")[:8]
    return (Path.home() / ".claude" / "jobs" / sid8 / ".osiris_call_log") \
        if len(sid8) == 8 else None


def _append_call_log(session_id: str, tool_name: str) -> None:
    """Every PreToolUse fire, allow or refuse, gate crossed or not: the PreCompact
    fallback below needs the session's real recent activity, not just what happened
    after the line was crossed. Best-effort: never blocks a tool call over a log write."""
    path = _call_log_path(session_id)
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = path.read_text().splitlines() if path.exists() else []
        lines.append(tool_name)
        path.write_text("\n".join(lines[-_CALL_LOG_CAP:]) + "\n")
    except OSError:
        pass


def _read_call_log(session_id: str) -> list[str]:
    path = _call_log_path(session_id)
    if path is None or not path.exists():
        return []
    try:
        return path.read_text().splitlines()[-_CALL_LOG_CAP:]
    except OSError:
        return []


def _settle_boxes_now(cwd: str, session_id: str) -> dict[str, Any] | None:
    """The same `/stop` `phase='offload'` round trip `_self_compact_ready` already POSTs
    (settle_boxes under the hood): no new server route, no persisted flag. A settle is
    "complete" exactly when its own boxes read empty right now, the live definition
    settle() itself uses, never a second, independently-drifting notion of "settled".
    None on any probe trouble; the caller decides how to fail, never guessed here."""
    resp = _post(_URLS["stop"], {"phase": "offload", "cwd": cwd, "session_id": session_id},
                 timeout=_TIMEOUTS["settle_gate"])
    if resp is None or resp.get("error"):
        return None
    boxes = resp.get("result") if isinstance(resp.get("result"), dict) else resp
    return boxes if isinstance(boxes, dict) else None


def _gate_context_pct(hook: dict[str, Any]) -> int | None:
    """Prefer the harness's own figure when PreToolUse carries one (unconfirmed whether
    it always does, so this tries that first rather than relying on it exclusively,
    covering either case); else derive the same way `_cmd_stop`'s own alarm gate does, via
    context_lens's own primitives, never alarming on an assumed window (a guessed window
    is not a real measurement to hard-block a whole session over)."""
    cw = hook.get("context_window")
    if isinstance(cw, dict):
        raw = cw.get("used_percentage")
        if isinstance(raw, (int, float)):
            return int(raw)
    pct, assumed = _offload_pct(hook, None)
    return None if assumed else pct


def _cmd_settle_gate(hook: dict[str, Any]) -> int:
    """PreToolUse filter. Logs every call, allow or refuse; refuses non-allowlisted tools
    once past MECHANICAL_SETTLE_PCT with no complete settle since. Fails open on every
    kind of trouble (no tool name, no import, a probe failure, an unmeasurable context):
    a missed refusal costs nothing new; a wrong one would freeze a session on a hook
    glitch, exactly the failure this whole file's own module docstring forbids."""
    tool_name = str(hook.get("tool_name") or "")
    session_id = str(hook.get("session_id") or "")
    if tool_name:
        _append_call_log(session_id, tool_name)
    if not tool_name or tool_name in _SETTLE_GATE_ALLOWLIST:
        return 0
    if tool_name == "mcp__osiris__inbox":
        ti = hook.get("tool_input")
        if isinstance(ti, dict) and ti.get("peek"):
            return 0
    if _helps_settling(tool_name, hook.get("tool_input")):
        return 0
    pct = _gate_context_pct(hook)
    settle_at = _levels(session_id, str(hook.get("transcript_path") or ""), pct)["settle"]
    if pct is None or pct < settle_at:
        return 0
    boxes = _settle_boxes_now(str(hook.get("cwd") or ""), session_id)
    if boxes is None or not _missing_boxes(boxes):
        return 0  # settled, or unmeasurable, same fail-open floor `_missing_boxes` holds
    if _gate_refusals(session_id, str(hook.get("transcript_path") or ""),
                      add=True) > _SETTLE_GATE_TRIES:
        return 0
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": (
            f"settle first: context {pct}% ≥ {settle_at}% and not written back yet: "
            f"{'; '.join(_missing_boxes(boxes))}. Call settle() (or `osiris settle` on the "
            "command line if the tool is gone; standing_orders='unchanged' with a because when "
            "they did not change), then go on with your work"),
    }}))
    return 0


def _git_status_porcelain(repo_dir: str, *, timeout_s: float = 2.0) -> str:
    """Same subprocess shape as `src.orchestrator.settle.uncommitted_git_work`, a
    direct call here rather than importing that DB-flavored module into a stdlib-only
    script for one subprocess line. Empty string on any trouble (not a git repo, no
    such path, a timeout); the fallback marker still mints without it."""
    if not repo_dir:
        return ""
    import subprocess

    try:
        proc = subprocess.run(["git", "-C", repo_dir, "status", "--porcelain"],
                              capture_output=True, text=True, timeout=timeout_s,
                              check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout if proc.returncode == 0 else ""


def _mint_machine_handoff(hook: dict[str, Any], boxes: dict[str, Any],
                          since: dict[str, Any] | None = None) -> None:
    """The last resort: compaction is about to destroy this session's own context and no
    complete settle happened first, so mint a pointer for the successor anyway, tagged
    plainly as machine-assembled so nobody mistakes it for a mind's own judgment. Built
    from what a stdlib-only script can actually see without a DB/MCP client: which boxes
    are still missing, `git status --porcelain` of the governed repo, and the session's
    own last 10 tool calls (`_append_call_log`'s own log), never a re-listing of this
    session's decisions/threads verbatim, which would need the graph itself. Best-effort
    throughout: a failure here costs a missing pointer, never a crashed hook."""
    session_id = str(hook.get("session_id") or "")
    cwd = str(hook.get("cwd") or "")
    missing = _missing_boxes(boxes)
    calls = _read_call_log(session_id)
    git_status = _git_status_porcelain(cwd)
    # which session, and when: the same words are the same decision, so one fixed sentence made
    # each such handoff write its reason over the last one's, already picked up or not
    at = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    settled = since["settled"] if since is not None else None
    # an agent's own hand-over exists and comes first; this one says only what it does not cover
    what = (f"work after the last settle ({settled[11:16]} UTC) is in no hand-over" if settled
            else "no complete settle before compaction")
    summary = (f"MACHINE-MINTED FALLBACK HANDOFF: {what} "
               f"(session {session_id[:8] or 'unknown'}, {at})")
    lead = (f"The hand-over of {settled[11:16]} UTC stands: read it first. Not covered, "
            f"{_uncovered(since)}; look at the last messages before the compaction. " if settled
            else f"{_uncovered(since).capitalize()}. " if since is not None else "")
    rationale = lead + (
        f"Assembled by scripts/osiris_hook.py's own PreCompact fallback, not judged by "
        f"a mind, a pointer only, never a full record. Missing settle box(es): "
        f"{', '.join(missing) if missing else '(none)' if boxes else '(unknown)'}. "
        f"Last {len(calls)} tool call(s), oldest first: "
        f"{', '.join(calls) if calls else '(none logged)'}. "
        f"git status --porcelain at {cwd!r}: "
        f"{git_status.strip() if git_status.strip() else '(clean, or unavailable)'}"
    )
    decisions = json.dumps([{
        "summary": summary, "kind": "choice", "rationale": rationale,
        "is_handoff": True,
    }])
    import subprocess

    try:
        subprocess.run([_OSIRIS_BIN, "settle", "--decisions", decisions],
                       capture_output=True, text=True, timeout=8, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _condensing_file(session_id: str) -> Path | None:
    """The record that this session's memory is being condensed; read by the console
    (src/orchestrator/condensing.py)."""
    if not re.fullmatch(r"[0-9A-Za-z-]{8,64}", session_id):
        return None
    where = os.environ.get("OSIRIS_CONDENSING_DIR") or "~/.local/state/osiris/condensing"
    return Path(where).expanduser() / f"{session_id}.json"


def _say_condensing(hook: dict[str, Any]) -> None:
    """Which session, since when, who asked, and where its conversation ended: never its words."""
    record = _condensing_file(str(hook.get("session_id") or ""))
    if record is None:
        return
    transcript = str(hook.get("transcript_path") or "")
    asked = re.match(r"\s*osiris self-compaction at (\d{1,3})%",
                     str(hook.get("custom_instructions") or ""))
    said = {"since": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
            "by": "osiris" if asked else "you" if hook.get("trigger") == "manual" else "itself",
            "at": int(asked.group(1)) if asked else None, "transcript": transcript}
    try:
        said["size"] = os.stat(transcript).st_size if transcript else 0
        record.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = record.with_suffix(f".{os.getpid()}")
        tmp.write_text(json.dumps(said))
        tmp.replace(record)
    except OSError:
        pass        # the console then says what it said before; condensing goes on


def _condensed(session_id: str) -> None:
    record = _condensing_file(session_id)
    try:
        if record is not None:
            record.unlink(missing_ok=True)
    except OSError:
        pass


def _cmd_precompact(hook: dict[str, Any]) -> int:
    _say_condensing(hook)
    transcript = str(hook.get("transcript_path") or "")
    sid8 = str(hook.get("session_id") or "")[:8]
    _clear_life_markers(Path.home() / ".claude" / "jobs" / sid8 if len(sid8) == 8 else None)
    if transcript.startswith("/"):
        url = _URLS["precompact"]
        resp = _post(url, {"transcript_path": transcript,
                           "session_id": str(hook.get("session_id") or ""),
                           "trigger": str(hook.get("trigger") or "")},
                     timeout=_TIMEOUTS["precompact"])
        _log_post("osiris_hook.precompact", url, resp)
    # The fallback: if a complete settle never happened this session, mint the machine
    # handoff before the compaction that's about to destroy this context. A probe
    # failure (boxes is None) is treated as "cannot confirm settled", so mint anyway,
    # since staying silent on an unmeasurable state is exactly the gap this fallback
    # exists to close, and a redundant handoff costs nothing a real one wouldn't have
    # superseded.
    boxes = _settle_boxes_now(str(hook.get("cwd") or ""), str(hook.get("session_id") or ""))
    # A settle that work came after is not enough either: the note says since when, and how much.
    since = _since_settle(transcript)
    gap = _uncovered(since) if since is not None else ""
    if boxes is None or _missing_boxes(boxes) or gap:
        _mint_machine_handoff(hook, boxes or {}, since)
    return 0


def _cmd_spawn(hook: dict[str, Any]) -> int:
    agent_id = str(hook.get("agent_id") or "")
    if not agent_id:
        return 0
    is_start = hook.get("hook_event_name") != "SubagentStop"
    body: dict[str, Any] = {
        "session_id": str(hook.get("session_id") or ""),
        "agent_id": agent_id,
        "agent_type": str(hook.get("agent_type") or ""),
        "phase": "start" if is_start else "stop",
    }
    tp = str(hook.get("agent_transcript_path") or "")
    if tp:
        body["agent_transcript_path"] = tp
    url = _URLS["spawn"]
    resp = _post(url, body, timeout=_TIMEOUTS["spawn"])
    _log_post("osiris_hook.spawn", url, resp)
    # Tell the fork at spawn: SubagentStart is not in Claude Code's plain-stdout-as-context
    # exception list (that's SessionStart/UserPromptSubmit/UserPromptExpansion/
    # PostModelSwitch only), so a fork only ever sees this if it's shaped as the
    # documented hookSpecificOutput.additionalContext JSON. This is the one place in the
    # whole client that emits that shape rather than plain text.
    if is_start and resp is not None:
        out = resp.get("result") if isinstance(resp.get("result"), dict) else resp
        ctx = out.get("fork_orientation") if isinstance(out, dict) else None
        if ctx:
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "SubagentStart", "additionalContext": ctx}}))
    return 0


# tools whose server signature accepts the spawn stamp, kept in lockstep with mcp_server.
# Ported verbatim from osiris_mount_anchor.py (the anchor channel check): the retired
# script's own tests/test_anchor.py AST-scan guard still enforces this set against
# mcp_server.py's real `_actor_for` call sites.
_SPAWN_AWARE = {
    "mcp__osiris__mount", "mcp__osiris__orient", "mcp__osiris__record_decision",
    "mcp__osiris__open_thread", "mcp__osiris__resolve_thread", "mcp__osiris__hold_tension",
    "mcp__osiris__send", "mcp__osiris__inbox", "mcp__osiris__ingest_reference",
    "mcp__osiris__reclassify_thread", "mcp__osiris__wake", "mcp__osiris__launch",
    "mcp__osiris__lift", "mcp__osiris__record_practice", "mcp__osiris__acquire_lease",
    "mcp__osiris__release_lease", "mcp__osiris__settle", "mcp__osiris__register_blind_spot",
    "mcp__osiris__hold_memory", "mcp__osiris__annotate_thread", "mcp__osiris__amend_decision",
    "mcp__osiris__amend_practice", "mcp__osiris__ack_handoff",
    "mcp__osiris__correct_thread_summary", "mcp__osiris__stop",
    # the consolidated tools that replaced several of the names above: a spawn writing
    # through them was attributed to its parent because only the old names were stamped
    "mcp__osiris__thread", "mcp__osiris__practice", "mcp__osiris__lease",
    "mcp__osiris__record_artifact", "mcp__osiris__record_evaluation",
    "mcp__osiris__cite_transcript", "mcp__osiris__read_citation",
    # a spawn asking who it is must not be told its parent's name
    "mcp__osiris__get_status",
    # a spawn setting its own wake period is not its parent
    "mcp__osiris__wake_every",
}

# tools whose server signature accepts `session_anchor`, ported verbatim, same source.
_ANCHOR_AWARE = {
    "mcp__osiris__orient", "mcp__osiris__inbox", "mcp__osiris__send",
    "mcp__osiris__record_decision", "mcp__osiris__open_thread", "mcp__osiris__resolve_thread",
    "mcp__osiris__ack_handoff",
}


def _cmd_anchor(hook: dict[str, Any]) -> int:
    """PreToolUse stdin filter: inject session_anchor and spawn stamps.
    This is a filter: reads stdin, modifies tool_input, writes to stdout.

    Ported verbatim from osiris_mount_anchor.py (the anchor channel check): the original
    stub here only stamped a raw session_id onto every osiris call, unconditionally and
    ungated. It was missing the job_dir derivation (the actual fix for the most commonly
    reported bug across the fleet), the ANCHOR_AWARE/SPAWN_AWARE gating (an ungated stamp
    onto a tool whose schema doesn't accept the field fails validation louder than the bug
    it fixes), the main-session strip (nobody masquerades down as a spawn), the tab-view
    and bridge inputs (transcript_path, CLAUDE_CODE_BRIDGE_SESSION_ID, a live env read the
    old stub dropped entirely, the same class of gap already found in the auto-mount and
    statusline hooks), and the foreign-anchor respect (session_anchor, not job_dir clobber,
    when the agent already supplied its own valid job_dir).
    """
    tool = str(hook.get("tool_name") or "")
    if not tool.startswith("mcp__osiris__"):
        return 0
    ti = dict(hook.get("tool_input") or {})
    changed = False
    child = str(hook.get("agent_id") or "")

    if tool in _SPAWN_AWARE:
        if child:
            ti["subagent_id"] = child
            agent_type = str(hook.get("agent_type") or "")
            if agent_type:
                ti["subagent_type"] = agent_type
            if tool == "mcp__osiris__mount":
                ti.pop("job_dir", None)
                ti.pop("session_anchor", None)
                tp = str(hook.get("transcript_path") or "")
                if tp.endswith(".jsonl"):
                    handle = child.removeprefix("agent-")
                    ti["subagent_transcript"] = f"{tp[:-6]}/subagents/agent-{handle}.jsonl"
            changed = True
        else:
            for key in ("subagent_id", "subagent_type", "subagent_transcript"):
                if key in ti:
                    ti.pop(key)
                    changed = True

    sid = str(hook.get("session_id") or "")
    derived = str(Path.home() / ".claude" / "jobs" / sid[:8]) if len(sid) >= 8 else ""

    if tool == "mcp__osiris__mount" and not child:
        if derived:
            existing = str(ti.get("job_dir") or "")
            if existing.startswith("/") and "$" not in existing:
                if existing.rstrip("/") != derived:
                    ti["session_anchor"] = derived
                    changed = True
            else:
                ti["job_dir"] = derived
                changed = True
        tp = str(hook.get("transcript_path") or "")
        if tp.endswith(".jsonl") and not ti.get("transcript_path"):
            ti["transcript_path"] = tp
            changed = True
        bridge_id = os.environ.get("CLAUDE_CODE_BRIDGE_SESSION_ID") or ""
        if bridge_id and not ti.get("bridge_session_id"):
            ti["bridge_session_id"] = bridge_id
            changed = True

    if derived and not child and tool in _ANCHOR_AWARE and not ti.get("session_anchor"):
        ti["session_anchor"] = derived
        changed = True

    if changed:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "updatedInput": ti,
        }}))
    return 0


# --- read (UserPromptSubmit): the zero-token read hook. Some slash commands are pure
# reads and don't need to go through the model at all when they can just be rendered
# straight to the screen. A bare slash command that only ever reads gets rendered here,
# server-rendered text, and never reaches the model at all: `decision: block` (the same
# JSON protocol `_cmd_stop` already uses) with the rendered text as the `reason` shows it
# on screen and costs zero tokens. Anything else (an argument that implies an act, an
# unmatched verb, a CLI door that doesn't exist yet on this machine, any subprocess
# trouble) falls through silently, returning 0 with no output, exactly the same as no
# hook fired at all, so the model handles it the ordinary way.
#
# Shells out to the already-installed `osiris` console script rather than importing the
# MCP client here: this file is deliberately stdlib-only (module docstring, "zero cold
# connections") and `call_mcp_tool` needs the `mcp` package plus an event loop, the exact
# weight the whole hook-unification effort exists to avoid paying on every keystroke.
# `osiris <verb> --text` is a separate, already-venv'd process (the same pattern the
# statusline hook uses elsewhere), cheap relative to a model turn, not free, which is why
# the matcher below refuses anything that isn't a bare, unambiguous read before ever
# spawning it.

_OSIRIS_BIN = os.environ.get("OSIRIS_CLI_BIN", "osiris")

# The one served-read output shape Claude Code offers that skips the model is a
# `decision: block`, and it labels that "operation blocked by hook" itself, which reads as
# a failure. The reason text is the only part we control, so its first line says what
# actually happened: osiris answered the read. `suppressOriginalPrompt` drops the "Original
# prompt" line, which made it look like a prompt that had been thrown away.
_ANSWERED_BY_OSIRIS = "/{verb} worked. Osiris answered it directly, without using Claude:"

# verb -> (cli subcommand, needs_project). needs_project verbs read `OSIRIS_HOOK_PROJECT`
# from the environment (baked into the wired hook command at onboarding time, `merge_
# settings(..., reads=True, project=<name>)`, since a per-repo settings.json is tied to
# one project by definition, so this is resolved once, not guessed per-invocation) and
# fall through when it's unset, rather than ever guessing a project from cwd.
# `mail` is the one session-scoped read: it names the caller's own session (the hook's
# own `session_id`) so the server answers with that session's own mailbox, and treats the
# baked project only as a fallback when the session's identity does not resolve.
_READ_HOOK_VERBS: dict[str, tuple[str, bool]] = {
    # `/osiris` (commands/osiris.md), the board glance; never `/status`, which is a
    # Claude Code built-in (commands/RESERVED_NAMES.txt). The CLI subcommand stays `status`.
    "osiris": ("status", False),
    "backlog": ("backlog", False),
    "threads": ("threads", False),
    "roster": ("roster", False),
    "team": ("team", False),
    "search": ("search", False),
    "recall": ("show", False),
    # `osiris inspect` is served off the real fan-out aggregator now (dossier plus
    # whatever --events/--chain/--candidates flags the caller's own args ask for would
    # need, but this hook is bare-ref-only like every other ref-taking door below, so it
    # always serves the dossier-only form; a flagged inspect falls through to the model
    # same as any other unrecognized arg, per the bare-only discipline in `_cmd_read`).
    "inspect": ("inspect", False),
    "digest": ("digest", False),
    "mail": ("inbox", False),
    "desk": ("desk", False),
    # `osiris practices` is served here on the same basis as `inspect` above: a
    # subprocess call to an unrecognized subcommand exits nonzero, which `_cmd_read`
    # already treats as a clean fall-through (see below), so this keeps working whether
    # or not the CLI subcommand exists yet on a given machine, with no further change
    # needed here.
    "practices": ("practices", False),
}

# arguments that imply an act rather than a read, never served by the hook, always falls
# through to the model. Deliberately generous (a false positive here just costs one
# ordinary model turn; a false negative would silently hide a real mutation from view).
_ACT_WORDS = frozenset({
    "settle", "clear", "ack", "mark_seen", "mark-seen", "seen", "resolve", "write",
    "set", "annotate",
})


def _parse_slash_read(prompt: str) -> tuple[str, list[str]] | None:
    """`/verb rest...` -> (verb, [args]) iff verb is one this hook serves; else None. Only
    ever the prompt's own FIRST line, first word -- a slash command mid-paragraph, or
    trailing prose after it, is never a real invocation of it."""
    text = prompt.strip()
    if not text.startswith("/"):
        return None
    first_line = text.splitlines()[0]
    parts = first_line[1:].split()
    if not parts:
        return None
    verb = parts[0].lower()
    if verb not in _READ_HOOK_VERBS:
        return None
    return verb, parts[1:]


def _implies_an_act(args: list[str]) -> bool:
    return any(a.lower().strip("-") in _ACT_WORDS for a in args)


_MAIL_CONTEXT_CHARS = 9000   # Claude Code moves a hook's text over 10,000 characters to a file
_MAIL_BODY_CHARS = 700


def _mail_context(raw: str) -> str | None:
    """The mailbox as text for Claude to answer from, or None when the CLI's answer is unreadable.
    Every message is listed; long ones are cut and say so."""
    try:
        messages = json.loads(raw)["messages"]
        rows = [(f"message {m['id']} ({m.get('grade') or 'ungraded'}) from {m.get('from')}, "
                 f"{m.get('when')}", str(m.get("body") or "")) for m in messages]
    except (ValueError, KeyError, TypeError):
        return None
    head = (f"The mailbox was just read (nothing was marked as read): {len(rows)} waiting."
            " Answer /mail from this; no tool call is needed.")
    room = max(80, min(_MAIL_BODY_CHARS, _MAIL_CONTEXT_CHARS // max(1, len(rows)) - 120))
    parts = [f"{title}\n{body if len(body) <= room else body[:room] + '… (cut)'}"
             for title, body in rows]
    text = "\n\n".join([head, *parts])
    if len(text) <= _MAIL_CONTEXT_CHARS:
        return text
    return text[:_MAIL_CONTEXT_CHARS] + "\n… (more: read the rest with the inbox tool)"


def _cmd_read(hook: dict[str, Any]) -> int:
    """UserPromptSubmit filter. Never raises past `main`'s own fail-open wrapper; every
    branch below that isn't a clean serve returns 0 with no output, the same as if this
    hook never fired -- a miss here costs nothing, a wrong serve would hide a real act."""
    prompt = str(hook.get("prompt") or "")
    parsed = _parse_slash_read(prompt)
    if parsed is None:
        return 0
    verb, args = parsed
    if _implies_an_act(args):
        return 0
    subcmd, needs_project = _READ_HOOK_VERBS[verb]
    cli_args = [_OSIRIS_BIN, subcmd]
    if verb == "mail":
        session_id = str(hook.get("session_id") or "")
        project = os.environ.get("OSIRIS_HOOK_PROJECT", "")
        if len(session_id) >= 8:
            cli_args += ["--session", session_id]
        if project:
            cli_args += ["--project", project]
        if len(cli_args) == 2:
            return 0  # no session to read for and no project baked in: nothing to scope to
    elif needs_project:
        project = os.environ.get("OSIRIS_HOOK_PROJECT", "")
        if not project:
            return 0  # no project baked into this seat's own wired hook command
        cli_args += ["--project", project]
    if subcmd in ("dossier", "show", "inspect"):
        if not args:
            return 0  # a ref-taking door with no ref -- nothing to render
        cli_args.append(args[0])
    elif subcmd == "search":
        if not args:
            return 0
        cli_args.append(" ".join(args))
    elif subcmd == "practices":
        if args and args != ["list"]:
            return 0  # only the bare form or an explicit `list` -- never `show <ref>`
        if args == ["list"]:
            cli_args.append("list")
    elif args:
        # every other served door here is BARE-ONLY -- a flag like `--repo`/`--seat`/
        # `--project` this hook does not itself know how to pass through would otherwise
        # get silently dropped, serving the UNSCOPED bare form as if it were what was
        # asked for. Falling through to the model (which reads the real flag correctly)
        # is the safe failure; guessing at a scope is not.
        return 0
    cli_args.append("--json" if verb == "mail" else "--text")
    import subprocess

    try:
        proc = subprocess.run(cli_args, capture_output=True, text=True, timeout=8,
                              check=False)
    except (OSError, subprocess.TimeoutExpired):
        return 0
    if proc.returncode != 0:
        return 0  # includes an unrecognized subcommand -- a door not yet on this machine
    rendered = proc.stdout.strip()
    if not rendered:
        return 0
    if verb == "mail":
        # Mail is for reading, and Claude Code prints "operation blocked by hook" over anything a
        # hook answers itself: so the mailbox goes along with the prompt and Claude answers it.
        context = _mail_context(rendered)
        if context is not None:
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit", "additionalContext": context}}))
        return 0
    header = _ANSWERED_BY_OSIRIS.format(verb=verb)
    print(json.dumps({"decision": "block", "reason": f"{header}\n{rendered}",
                      "suppressOriginalPrompt": True,
                      "hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                             "suppressOriginalPrompt": True}}))
    return 0


_CMDS = {
    "statusline": _cmd_statusline, "stop": _cmd_stop, "whisper": _cmd_whisper,
    "session-end": _cmd_session_end, "precompact": _cmd_precompact,
    "spawn": _cmd_spawn, "anchor": _cmd_anchor, "read": _cmd_read,
    "settle-gate": _cmd_settle_gate,
}


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: osiris_hook.py <subcommand>", file=sys.stderr)
        return 1
    handler = _CMDS.get(sys.argv[1])
    if handler is None:
        return 1
    try:
        hook = json.loads(_STDIN_TEXT) if _STDIN_TEXT is not None else json.load(sys.stdin)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return 0
    if sys.argv[1] == "statusline" and isinstance(hook, dict):
        return _run_statusline_cached(handler, hook)
    try:
        return handler(hook)
    except Exception:  # noqa: BLE001, fail-open
        return 0


def _run_statusline_cached(handler: Any, hook: dict[str, Any]) -> int:
    """Run the render, keeping a copy of what it printed; a render drawn from live counts is
    cached for the next refreshes of this session (see the fast path at the top)."""
    import io

    real = sys.stdout
    buf = io.StringIO()
    sys.stdout = buf
    try:
        code = handler(hook)
    except Exception:  # noqa: BLE001, fail-open
        code = 0
    finally:
        sys.stdout = real
    text = buf.getvalue()
    real.write(text)
    real.flush()
    if code == 0 and _LIVE_RENDER:
        _render_cache_write(hook, text)
    return int(code)


if __name__ == "__main__":
    sys.exit(main())
