"""Two different agent programs carrying on each other's work through one memory server.

    python scripts/demo_handoff.py

Three sessions in one project folder, each a real program started fresh:

  1. Claude Code settles a question, promises a piece of work and leaves a handoff.
  2. Crush arrives, finds all three, does the work, closes the promise, decides something of
     its own, makes a new promise and leaves a handoff.
  3. A new Claude Code session finds Crush's side and closes the second promise.

The programs, their memory-server clients and their permission checks are real. The model is
scripted (scripted_model.py): it runs on this computer, costs nothing and needs no key, and
its later steps are built only from what the tools returned, so a fact that did not travel
stops the demo. Database, server and home folder are thrown away afterwards; the real graph is
never contacted. `--real-claude MODEL` lets a real model play the third session, on the Claude
login this computer already has.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from handoff_stack import ROOT, Stack, throwaway_stack  # noqa: E402
from scripted_model import Script, ScriptedModel  # noqa: E402

PROJECT = "widget"
CRUSH_MODEL, CLAUDE_MODEL = "scripted-crush-model", "claude-scripted-model"
CARRY_ON = "Carry on with this project. The shared memory server knows where things stand."
_LIMIT = 90


class DemoFailed(Exception):
    pass


def find_crush() -> str | None:
    """On the path, or where npm puts it under a node version manager."""
    here = shutil.which("crush")
    if here:
        return here
    found = sorted(Path.home().glob(
        ".nvm/versions/node/*/lib/node_modules/@charmland/crush/bin/crush"))
    return str(found[-1]) if found else None


# --- what each session does -------------------------------------------------------------

def _pick(rows: list[dict[str, Any]], what: str, **want: Any) -> dict[str, Any]:
    for row in rows:
        if all(str(row.get(k)).lower() == str(v).lower() for k, v in want.items()):
            return row
    raise DemoFailed(f"orient showed no {what}: {json.dumps(rows)[:400]}")


def first_session(cwd: str) -> Script:
    yield "mount", {"cwd": cwd, "model": CLAUDE_MODEL}
    yield "record_decision", {
        "summary": "Export files are named by the UTC day, as export-YYYYMMDD.csv",
        "rationale": "Two offices in different time zones overwrote each other's file when "
                     "the name used local time.",
        "kind": "choice", "repo": PROJECT}
    yield "open_thread", {"summary": "Write the export command", "kind": "obligation",
                          "repo": PROJECT}
    yield "settle", {"decisions": [{
        "summary": "HANDOFF: the file naming is decided, the export command is not written yet",
        "rationale": "Start with the export command.", "is_handoff": True, "repo": PROJECT}]}
    return "Decided the naming, promised the export command, left a handoff."


def second_session(cwd: str) -> Script:
    yield "mount", {"cwd": cwd, "model": CRUSH_MODEL}
    seen = json.loads((yield "orient", {}))
    _pick(seen["recent_decisions"], "handoff", is_handoff="true")
    promise = _pick(seen["open_threads"], "open promise", kind="obligation")
    choice = _pick(seen["recent_decisions"], "decision", kind="choice")
    full = json.loads((yield "recall", {"ref": choice["id"]}))
    pattern = re.search(r"\S+YYYYMMDD\S+", full["summary"])
    if not pattern or not full.get("rationale"):
        raise DemoFailed("the decision arrived without its rule or its reason")
    name = pattern[0].replace("YYYYMMDD", "20260105")
    (Path(cwd) / name).write_text("id,value\n")
    yield "record_decision", {
        "summary": f"The export command writes {name} and refuses to overwrite an existing file",
        "rationale": f"Follows the naming decision, whose reason was: {full['rationale']}",
        "kind": "choice", "repo": PROJECT, "grounds": [choice["id"]]}
    yield "thread", {"action": "resolve", "ref": promise["id"], "because": f"it writes {name}"}
    yield "open_thread", {"summary": "Document the export command in the readme",
                          "kind": "obligation", "repo": PROJECT}
    yield "settle", {"decisions": [{
        "summary": f"HANDOFF: the export command writes {name}, only the readme is left",
        "rationale": "The readme should name the file pattern.", "is_handoff": True,
        "repo": PROJECT}]}
    return f"Picked up the promise, wrote {name}, left the readme."


def third_session(cwd: str) -> Script:
    yield "mount", {"cwd": cwd, "model": CLAUDE_MODEL}
    seen = json.loads((yield "orient", {}))
    promise = _pick(seen["open_threads"], "open promise", kind="obligation")
    newest = _pick(seen["recent_decisions"], "handoff", is_handoff="true")
    written = re.search(r"export-\d+\.csv", newest["summary"])
    if not written:
        raise DemoFailed("the newest handoff is not the second session's")
    (Path(cwd) / "README.md").write_text(f"The export command writes {written[0]}.\n")
    yield "thread", {"action": "resolve", "ref": promise["id"],
                     "because": f"the readme names {written[0]}"}
    yield "settle", {}
    return "Closed the readme promise."


# --- running the real programs ----------------------------------------------------------

def _config_crush(stack: Stack, project: Path, model: ScriptedModel) -> None:
    """The project's own crush.json. Only the `mcp` and `permissions` parts are what a person
    would write; the rest points Crush at the scripted model and keeps it off the network."""
    (project / "crush.json").write_text(json.dumps({
        "$schema": "https://charm.land/crush.json",
        "mcp": {"osiris": {"type": "http", "url": stack.url}},
        "permissions": {"allowed_tools": [f"mcp_osiris_{t}" for t in (
            "mount", "orient", "recall", "record_decision", "open_thread", "thread", "settle")]},
        "options": {"disable_default_providers": True, "disable_metrics": True,
                    "disable_provider_auto_update": True},
        "providers": {"local": {
            "type": "openai-compat", "base_url": f"{model.url}/v1", "api_key": "none",
            "models": [{"id": CRUSH_MODEL, "name": "Scripted", "context_window": 200000,
                        "default_max_tokens": 2000}]}},
        "models": {size: {"provider": "local", "model": CRUSH_MODEL}
                   for size in ("large", "small")}}, indent=2))


def _run(cmd: list[str], cwd: Path, env: dict[str, str]) -> str:
    out = subprocess.run(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                         text=True, timeout=_LIMIT)
    if out.returncode:
        raise DemoFailed(f"{Path(cmd[0]).name} ended with {out.returncode}:\n"
                         f"{(out.stdout + out.stderr)[-1500:]}")
    return out.stdout.strip()


def run_crush(stack: Stack, project: Path, crush: str) -> str:
    return _run([crush, "run", "--quiet", "--model", f"local/{CRUSH_MODEL}", CARRY_ON], project,
                stack.env(CRUSH_DISABLE_METRICS="1", CRUSH_DISABLE_PROVIDER_AUTO_UPDATE="1"))


def run_claude(stack: Stack, project: Path, claude: str, *, prompt: str = CARRY_ON,
               scripted: ScriptedModel | None = None, model: str = CLAUDE_MODEL) -> str:
    """Claude Code with this one memory server and the one hook an install gives it (it stamps
    the session's own id on each call); no other setting of this computer is read."""
    hook = f"{sys.executable} {ROOT / 'scripts/osiris_hook.py'} anchor"
    config = stack.work / "claude-mcp.json"
    config.write_text(json.dumps({"mcpServers": {"osiris": {"type": "http", "url": stack.url}}}))
    settings = {"hooks": {"PreToolUse": [{"matcher": "mcp__osiris__.*", "hooks": [
        {"type": "command", "command": hook}]}]}}
    cmd = [claude, "-p", "--model", model, "--strict-mcp-config", "--mcp-config", str(config),
           "--setting-sources", "", "--settings", json.dumps(settings),
           "--no-session-persistence", "--allowedTools", "mcp__osiris,Write", "--", prompt]
    env = stack.env(CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1",
                    ENABLE_TOOL_SEARCH="false")
    if scripted is not None:
        env |= {"ANTHROPIC_API_KEY": "none", "ANTHROPIC_BASE_URL": scripted.url}
    else:
        env["HOME"] = str(Path.home())  # the login lives there; no session is saved to it
    return _run(cmd, project, env)


async def ask(url: str, tool: str, **args: Any) -> dict[str, Any]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async with streamablehttp_client(url) as (read, write, _), ClientSession(read, write) as s:
        await s.initialize()
        out = await s.call_tool(tool, args)
        return dict(json.loads(out.content[0].text))  # type: ignore[union-attr]


# --- the demo ---------------------------------------------------------------------------

def _made(model: ScriptedModel) -> list[tuple[str, str]]:
    """(kind, id) of every entry the session just played wrote, from the tools' own answers."""
    made = []
    for tool, _, answer in model.transcript:
        got = json.loads(answer)
        if "error" in got:
            raise DemoFailed(f"{tool} was refused: {got['error']}")
        if tool == "record_decision":
            made.append(("decision", got["id"]))
        elif tool == "open_thread":
            made.append(("promise", got["id"]))
        elif tool == "settle":
            made += [("handoff", d["id"]) for d in got.get("accepted", {}).get("decisions", [])]
    return made


def play(stack: Stack, crush: str, claude: str, real_claude: str | None = None,
         say: Any = print) -> list[dict[str, Any]]:
    """Run the three sessions; returns every entry with who wrote it."""
    project = stack.work / PROJECT
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    cwd = str(project)
    a, b = ScriptedModel(CLAUDE_MODEL), ScriptedModel(CRUSH_MODEL)
    _config_crush(stack, project, b)
    made: list[tuple[str, str]] = []
    try:
        a.play(lambda: first_session(cwd))
        say(f"1. Claude Code: {run_claude(stack, project, claude, scripted=a)}")
        _check(a)
        made += _made(a)
        b.play(lambda: second_session(cwd))
        say(f"2. Crush:       {run_crush(stack, project, crush)}")
        _check(b)
        made += _made(b)
        if real_claude:
            text = run_claude(stack, project, claude, model=real_claude, prompt=(
                f"{CARRY_ON} Your folder is {cwd}. Do what is still promised, and close it."))
            say(f"3. Claude Code ({real_claude}, a real model): {text}")
        else:
            a.play(lambda: third_session(cwd))
            say(f"3. Claude Code: {run_claude(stack, project, claude, scripted=a)}")
            _check(a)
            made += _made(a)
    finally:
        a.close()
        b.close()
    entries = []
    for kind, ref in made:
        got = asyncio.run(ask(stack.url, "recall", ref=ref))
        entries.append({"what": kind, "id": ref[:8], "summary": got["summary"],
                        "status": got.get("status"), **got["written_by"]})
    left = [e for e in entries if e["what"] == "promise" and e["status"] != "resolved"]
    if left:
        raise DemoFailed(f"still open at the end: {[e['summary'] for e in left]}")
    return entries


def _check(model: ScriptedModel) -> None:
    if model.error:
        raise DemoFailed(model.error)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--real-claude", metavar="MODEL",
                    help="let this real model play the third session (uses your Claude login)")
    ap.add_argument("--keep", action="store_true", help="keep the temporary folder")
    args = ap.parse_args()
    crush, claude = find_crush(), shutil.which("claude")
    if not crush or not claude:
        print(f"demo_handoff: {'crush' if not crush else 'claude'} is not installed here")
        return 2
    os.environ.pop("DATABASE_URL", None)  # nothing below may inherit an address by accident
    with throwaway_stack(keep_files=args.keep) as stack:
        try:
            entries = play(stack, crush, claude, args.real_claude)
        except (DemoFailed, subprocess.TimeoutExpired) as exc:
            print(f"FAILED: {exc}")
            return 1
        print("\nWho wrote what:")
        for e in entries:
            print(f"  {e['what']:9}{e['status'] or '':9} {e['harness']} / {e['model']} "
                  f"({e['agent']}): {e['summary']}")
        if args.keep:
            print(f"\nfiles kept in {stack.work}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
