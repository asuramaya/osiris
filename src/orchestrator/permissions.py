"""A background session that stops to ask permission: show it, pass on one person's answer.

Claude Code runs a hook when a session in manual permission mode would ask. The sessions Osiris
launches or resumes carry one such hook, from a settings file Osiris owns and hands to Claude Code
on that session's own command line (`--settings`); nothing in the operator's own Claude settings is
touched. The hook (`HOOK_SCRIPT` below) writes the full request to a private file and waits for an
answer file. This module reads the requests for the console and writes the answers.

THE RULES, which the hook and this module hold together:
- Only the word `allow` from the console is a yes, and it is a yes for that one request. The reply
  carries no permission update, so nothing is remembered and there is no "always".
- One request, one answer: the hook removes both files when it is done, so a second click finds
  nothing waiting.
- No answer in time is not a no said for the operator. The hook prints nothing, and the session
  stays at its own question, which can still be answered in a terminal. The same when the hook or
  this console fails.
- The console answers only a request that is waiting right now, and only while Claude Code's own
  list still shows that session stopped on a permission question."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

import asyncpg

from src.orchestrator import harness_process
from src.orchestrator.home import ListSessions

_log = logging.getLogger(__name__)
OPERATOR = "operator"
WAIT_SECS = 900
# Claude Code stops waiting for a hook after this; it must be longer than the hook's own wait.
HOOK_TIMEOUT_SECS = 1800
_ID = re.compile(r"^[0-9a-f]{8}-[0-9]{10,25}$")
# Nothing is ever shown cut short: a request longer than this is answered in a terminal instead.
_SHOWN = 60_000


def _decision(behavior: str, message: str = "") -> str:
    inner: dict[str, Any] = {"behavior": behavior}
    if message:
        inner["message"] = message
    return json.dumps({"hookSpecificOutput": {
        "hookEventName": "PermissionRequest", "decision": inner}})


_PRINT_ID = ('import sys,json,time;d=json.load(sys.stdin);'
             'print(d["session_id"][:8]+"-"+str(time.time_ns()))')
HOOK_SCRIPT = f"""#!/bin/bash
# Osiris permission hook: shows one request to a person and passes on that person's one answer.
# Written by Osiris (src/orchestrator/permissions.py). Prints a decision only for a clicked answer;
# on no answer, or any failure, it prints nothing and the session stays at its own question.
set -u
umask 077
BASE="${{OSIRIS_PERM_DIR:-$HOME/.osiris/permission}}"; WAIT="${{OSIRIS_PERM_WAIT:-{WAIT_SECS}}}"
mkdir -p "$BASE/pending" "$BASE/answers" || exit 0
IN="$(cat)"
ID="$(printf '%s' "$IN" | python3 -c '{_PRINT_ID}')" || exit 0
printf '%s' "$IN" > "$BASE/pending/$ID.json" || exit 0
trap 'rm -f "$BASE/pending/$ID.json" "$BASE/answers/$ID"' EXIT
for _ in $(seq 1 "$WAIT"); do
  F="$BASE/answers/$ID"
  if [ -f "$F" ] && [ ! -L "$F" ] && [ -O "$F" ]; then
    A="$(head -c 16 "$F")"
    if [ "$A" = "allow" ]; then
      printf '%s\\n' '{_decision("allow")}'
    else
      printf '%s\\n' '{_decision("deny", "The operator did not allow this.")}'
    fi
    exit 0
  fi
  sleep 1
done
exit 0
"""


def perm_dir() -> Path:
    return Path(os.environ.get("OSIRIS_PERM_DIR") or Path.home() / ".osiris" / "permission")


def ensure_hook(base: Path | None = None) -> str | None:
    """Write the hook and the settings file that names it, if they are not already there as they
    should be, and return the settings path for `claude --settings`. None when that cannot be
    done: a session is then started without the hook, never refused."""
    try:
        base = base or perm_dir()
        for sub in ("", "pending", "answers"):
            (base / sub).mkdir(mode=0o700, parents=True, exist_ok=True)
        script, settings = base / "hook.sh", base / "hook-settings.json"
        wanted = json.dumps({"hooks": {"PermissionRequest": [{"hooks": [{
            "type": "command", "command": str(script), "timeout": HOOK_TIMEOUT_SECS}]}]}},
            indent=1) + "\n"
        for path, text, mode in ((script, HOOK_SCRIPT, 0o700), (settings, wanted, 0o600)):
            if not path.exists() or path.read_text() != text:
                tmp = path.with_suffix(path.suffix + ".tmp")
                tmp.write_text(text)
                tmp.chmod(mode)
                tmp.replace(path)
        return str(settings)
    except OSError:
        _log.warning("permission hook files could not be written; starting without it",
                     exc_info=True)
        return None


# ── What is asked ───────────────────────────────────────────────────────────


def describe(tool: str, args: Any) -> tuple[str, str]:
    """(what it wants to do, in plain words; the exact details to read before answering)."""
    args = args if isinstance(args, dict) else {}
    path = str(args.get("file_path") or args.get("path") or args.get("notebook_path") or "")
    if tool == "Bash":
        why = str(args.get("description") or "").strip()
        return "run a command", str(args.get("command") or "") + (
            f"\n\nIts reason: {why}" if why else "")
    if tool == "Write":
        return f"write the file {path}", str(args.get("content") or "")
    if tool in ("Edit", "MultiEdit", "NotebookEdit"):
        if tool == "MultiEdit":
            body = "\n\n".join(
                f"Replace:\n{e.get('old_string', '')}\nWith:\n{e.get('new_string', '')}"
                for e in (args.get("edits") or []) if isinstance(e, dict))
        else:
            body = f"Replace:\n{args.get('old_string', '')}\nWith:\n{args.get('new_string', '')}"
        return f"change the file {path}", body
    if tool == "WebFetch":
        return f"read the web page {args.get('url', '')}", str(args.get("prompt") or "")
    if tool == "WebSearch":
        return "search the web", str(args.get("query") or "")
    name = re.sub(r"[_\s]+", " ", tool.split("__")[-1]).strip() or "a tool"
    try:
        shown = json.dumps(args, ensure_ascii=False, indent=1)
    except (TypeError, ValueError):
        shown = str(args)
    return f"use the {name} tool", shown


def _agent_name(row: dict[str, Any]) -> str:
    return re.sub(r"^\[[^\]]*\]\s*", "", str(row.get("name") or "")).strip() or str(row.get("id"))


def _waiting(row: dict[str, Any]) -> bool:
    return str(row.get("waitingFor") or "").lower() == "permission prompt"


async def _live(list_sessions: ListSessions | None) -> list[dict[str, Any]] | None:
    from src.orchestrator.harness_process import roster_strict
    from src.orchestrator.trigger import HarnessListUnreadable

    try:
        return await (list_sessions or roster_strict)()
    except HarnessListUnreadable:
        return None


def _own(path: Path) -> bool:
    """A regular file this user owns: nothing planted by a link or another account."""
    try:
        st = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()


def _requests(base: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path in sorted((base / "pending").glob("*.json")):
        rid = path.stem
        if not _ID.match(rid) or not _own(path):
            continue
        try:
            raw = json.loads(path.read_text())
            at = path.stat().st_mtime
        except (OSError, ValueError):
            continue
        if isinstance(raw, dict):
            out.append({"id": rid, "session": rid[:8], "tool": str(raw.get("tool_name") or ""),
                        "input": raw.get("tool_input"), "at": at})
    return out


async def read(
    *, list_sessions: ListSessions | None = None, base: Path | None = None,
    needs_of: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """{asking: [questions that can be answered here], elsewhere: [sessions stopped on a
    question that cannot]}. A question counts only while Claude Code's list still shows its
    session stopped on a permission prompt."""
    base = base or perm_dir()
    rows = await _live(list_sessions)
    if rows is None:
        return {"asking": [], "elsewhere": [], "unreadable": True}
    waiting = {str(r.get("id")): r for r in rows if _waiting(r)}
    asking, covered = [], set()
    for req in await asyncio.to_thread(_requests, base):
        row = waiting.get(req["session"])
        if row is None:
            continue
        what, detail = describe(req["tool"], req["input"])
        if len(detail) > _SHOWN:
            continue  # nobody can say yes here to something they were not shown in full
        agent = _agent_name(row)
        asking.append({"id": req["id"], "session": req["session"], "agent": agent,
                       "sentence": f"{agent} wants to {what}.", "detail": detail,
                       "tool": req["tool"], "at": req["at"]})
        covered.add(req["session"])
    needs = needs_of or _needs_of
    elsewhere = [{"session": sid, "agent": _agent_name(r), "needs": needs(sid),
                  "command": harness_process.attach_command(sid)}
                 for sid, r in waiting.items() if sid not in covered]
    return {"asking": asking, "elsewhere": elsewhere}


def _needs_of(session: str) -> str | None:
    """What Claude Code says it needs, from the job's own state file (one line, no details)."""
    try:
        state = json.loads((harness_process.job_folder(session) / "state.json").read_text())
    except (OSError, ValueError):
        return None
    said = state.get("needs")
    return str(said)[:300] if said else None


# ── The answer ──────────────────────────────────────────────────────────────


async def answer(
    pool: asyncpg.Pool, rid: str, decision: str, *, list_sessions: ListSessions | None = None,
    base: Path | None = None,
) -> dict[str, Any]:
    """Pass on one answer, `allow` or `deny`, to the one question waiting under `rid`."""
    base = base or perm_dir()
    if decision not in ("allow", "deny"):
        return {"ok": False, "detail": "The answer has to be allow or do not allow."}
    if not _ID.match(rid or ""):
        return {"ok": False, "detail": "That is not a question that is waiting."}
    now = await read(list_sessions=list_sessions, base=base, needs_of=lambda _s: None)
    if now.get("unreadable"):
        return {"ok": False, "detail": "Claude Code's list of sessions could not be read. "
                                       "Nothing was answered."}
    ask = next((a for a in now["asking"] if a["id"] == rid), None)
    if ask is None:
        return {"ok": False, "detail": "That question is not waiting any more. If the session "
                                       "is still stopped on it, answer it in a terminal."}
    target = base / "answers" / rid
    # a file of its own: a second window never touches it
    tmp = base / "answers" / f"{rid}.{os.getpid()}.{secrets.token_hex(6)}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(decision)
        try:
            os.link(tmp, target)   # the first answer stands: a second window cannot change it
        except FileExistsError:
            tmp.unlink(missing_ok=True)
            try:
                first = target.read_text().strip()
            except OSError:   # the session already took it
                first = decision
            return {"ok": False, "detail": "That was already answered in another window: "
                    + ("allowed" if first == "allow" else "not allowed")
                    + ". Nothing more was passed on."}
        tmp.unlink(missing_ok=True)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        return {"ok": False, "detail": f"The answer could not be passed on ({exc}). The "
                                       "session is still waiting."}
    try:
        await pool.execute(
            "INSERT INTO audit_log (action, actor, payload) VALUES ($1,$2,$3)",
            "operator_permission_answer", OPERATOR,
            {"session": ask["session"], "agent": ask["agent"], "tool": ask["tool"],
             "answer": decision, "asked": ask["sentence"][:200]})
    except Exception:  # noqa: BLE001 - a log hiccup must not undo an answer already passed on
        _log.warning("could not record the operator's answer to %s", rid, exc_info=True)
    if decision == "allow":
        return {"ok": True, "detail": f"Allowed, this once. {ask['agent']} goes ahead."}
    return {"ok": True, "detail": f"Not allowed. {ask['agent']} was told no."}
