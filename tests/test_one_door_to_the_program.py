"""Claude Code is asked and started through one door, src/orchestrator/harness_process.py.

No other file builds a command line of the program or reads the folder it keeps for its
sessions: they take the words from the adapter. The files that still do stand in
STILL_OUTSIDE, and the list only gets shorter: a file that stopped is to be taken off it.
A made-up second program answers the same five questions the adapter does (who runs, start,
stop and restart, where, reachable), so that nothing above the adapter has to know which
program it is."""
from __future__ import annotations

import ast
import asyncio
import inspect
from pathlib import Path
from typing import Any

import pytest
from src.orchestrator import harness_process as hp

SRC = Path(__file__).resolve().parent.parent / "src"
DOOR = "orchestrator/harness_process.py"
_EXEC = {"create_subprocess_exec", "Popen", "run", "start", "check_output", "check_call",
         "call", "execute", "_run_bg"}

# Each of these sets up the program's own list of tools for the person (`mcp add`, `mcp remove`):
# configuration of the program, not a session of it. They stay outside until the connector's
# second step gives that its own question.
STILL_OUTSIDE = {
    "installer.py": "adds Osiris to the program's list of tools",
    "installer_boot.py": "takes Osiris from the program's list of tools",
    "orchestrator/harness_panel.py": "reads the program's own task files for the panel of mode "
                                     "and model, which the adapter's `panel` asks of it",
}


def _is_program(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value == hp.PROGRAM


def _name(func: ast.expr) -> str:
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")


def _outside_the_door(root: Path = SRC) -> dict[str, list[str]]:
    """{file: ["line: what"]} for every place that starts the program or reads its folder."""
    found: dict[str, list[str]] = {}
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel == DOOR:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            what = None
            if isinstance(node, ast.List) and len(node.elts) > 1 and _is_program(node.elts[0]):
                what = "a command line of the program"
            elif isinstance(node, ast.Call) and _name(node.func) in _EXEC \
                    and any(_is_program(a) for a in node.args):
                what = "a start of the program"
            elif (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)
                  and isinstance(node.right, ast.Constant)
                  and node.right.value in ("jobs", "tasks")
                  and isinstance(node.left, ast.BinOp)
                  and isinstance(node.left.right, ast.Constant)
                  and node.left.right.value == ".claude"):
                what = "the program's folder of sessions"
            elif (isinstance(node, (ast.Import, ast.ImportFrom))
                  and "claude_daemon" in ast.dump(node)
                  and not rel.startswith("ingest/harness/")):
                what = "the program's daemon, spoken to directly"
            if what:
                found.setdefault(rel, []).append(f"{node.lineno}: {what}")
    return found


def test_no_file_but_the_adapter_starts_the_program_or_reads_its_folder() -> None:
    found = _outside_the_door()
    new = {f: w for f, w in found.items() if f not in STILL_OUTSIDE}
    assert not new, ("these files start Claude Code or read its folder of sessions themselves; "
                     f"ask harness_process instead: {new}")
    stale = sorted(set(STILL_OUTSIDE) - set(found))
    assert not stale, f"these stopped doing it; take them off STILL_OUTSIDE: {stale}"


def test_the_scan_sees_each_kind_of_place(tmp_path: Path) -> None:
    """The scan is not blind: a made-up file with each of the three shapes is found, and the
    adapter's own file is left alone."""
    (tmp_path / "somewhere.py").write_text(
        'import asyncio\nfrom pathlib import Path\n'
        'a = ["claude", "stop", "x"]\n'
        'b = Path.home() / ".claude" / "jobs" / "x"\n'
        'from src.ingest.harness import claude_daemon\n'
        'async def f():\n    await asyncio.create_subprocess_exec("claude", "rm")\n')
    (tmp_path / "orchestrator").mkdir()
    (tmp_path / DOOR).write_text('a = ["claude", "stop", "x"]\n')
    got = _outside_the_door(tmp_path)
    assert list(got) == ["somewhere.py"]
    assert len(got["somewhere.py"]) == 4
    assert {w.split(": ", 1)[1] for w in got["somewhere.py"]} == {
        "a command line of the program", "the program's folder of sessions",
        "a start of the program", "the program's daemon, spoken to directly"}


class PocketAdapter:
    """A made-up second program, 'pocket'. It runs its sessions in a folder of its own and
    answers the five questions in its own way."""

    name = "pocket"

    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}
        self.said: list[tuple[str, str]] = []

    def capabilities(self) -> frozenset[str]:
        return frozenset({"spawn", "resume", "list_sessions", "stop"})

    def available(self) -> bool:
        return True

    async def spawn(self, *, repo: str, prompt: str | None = None, job_dir: str | None = None,
                    model: str | None = None, allowed_tools: str | None = None,
                    name: str | None = None) -> dict[str, Any]:
        self.sessions[name or "p1"] = {"id": name or "p1", "cwd": repo, "state": "working"}
        return {"spawned": True, "repo": repo, "name": name}

    async def resume(self, *, repo: str, session_id: str, prompt: str | None = None,
                     model: str | None = None, allowed_tools: str | None = None) -> dict[str, Any]:
        self.sessions[session_id] = {"id": session_id, "cwd": repo, "state": "working"}
        return {"resumed": True, "repo": repo, "session_id": session_id}

    async def reply(self, **kw: Any) -> dict[str, Any]:
        return {"error": "adapter 'pocket' does not support 'reply'"}

    async def list_sessions(self, *, cwd: str | None = None,
                            include_completed: bool = False) -> list[dict[str, Any]]:
        return [s for s in self.sessions.values() if cwd in (None, s["cwd"])]

    async def stop(self, *, session_id: str | None = None,
                   pid: int | None = None) -> dict[str, Any]:
        self.sessions.pop(session_id or "", None)
        return {"stopped": True, "session_id": session_id}

    async def materialize(self, **kw: Any) -> dict[str, Any]:
        return {"error": "adapter 'pocket' does not support 'materialize'"}

    async def who_runs(self, *, session_id: str | None = None, cwd: str | None = None,
                       include_completed: bool = False,
                       strict: bool = True) -> list[dict[str, Any]]:
        rows = await self.list_sessions(cwd=cwd)
        return rows if session_id is None else [r for r in rows if r["id"] == session_id]

    async def restart(self, *, session_id: str) -> dict[str, Any]:
        return {"restarted": session_id in self.sessions, "why": ""}

    def where(self, session_id: str) -> dict[str, str]:
        return {"folder": f"/pocket/sessions/{session_id}", "attach": f"pocket open {session_id}"}

    async def reachable(self) -> dict[str, Any]:
        return {"reachable": True, "why": ""}

    async def say(self, *, session_id: str, text: str) -> dict[str, Any]:
        self.said.append((session_id, text))
        return {"said": session_id in self.sessions, "why": ""}

    def waiting(self, session_id: str) -> dict[str, Any]:
        return {"needs": "a tool it may not use" if session_id == "ada-1" else None}

    def answer(self, *, base: Path, request_id: str, decision: str,
               token: str) -> dict[str, Any]:
        return {"passed": True, "how": "passed", "said": ""}

    def waiting_questions(self, session_id: str) -> dict[str, Any] | None:
        return None

    async def answer_questions(self, *, session_id: str, id: str, answers: dict[str, str],
                               plan: str | None = None) -> dict[str, Any]:
        return {"ok": False, "detail": "pocket asks no such questions"}

    def panel(self, state: dict[str, Any], row: dict[str, Any] | None) -> dict[str, Any]:
        return {"mode": {"id": "ask", "name": "Ask first"}, "model": "pocket-small"}

    async def change_mode(self, pool: Any, session: str, mode: str,
                          **how: Any) -> dict[str, Any]:
        return {"ok": True, "detail": f"{session} is now in {mode}", "mode": mode}

    async def is_attended(self, row: dict[str, Any]) -> bool:
        return False

    def commands(self, cwd: str | None) -> list[dict[str, str]]:
        return [{"name": "tidy", "about": "Tidy the pocket", "of": "Pocket"}]

    async def cost(self, *, session_id: str, cwd: str | None = None) -> dict[str, Any]:
        return {"priced": True, "cost_usd": 0.5}

    def limits(self, *, renders: Path | None = None, now: float | None = None,
               absent_ok: bool = False) -> dict[str, Any]:
        return {"known": True, "why": "", "per_day": 10}

    async def login(self) -> dict[str, Any]:
        return {"known": True, "logged_in": True, "expires": None, "why": ""}

    async def version(self, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return {"known": True, "current": "1.0", "newest": "1.0", "older": [], "why": ""}

    async def update_attempt(self) -> dict[str, str] | None:
        return None

    async def newest_release(self) -> dict[str, str] | None:
        return None

    async def compact(self, *, session_id: str, keep: str = "") -> dict[str, Any]:
        return {"said": session_id in self.sessions, "why": ""}

    def effort_levels(self) -> list[str]:
        return []

    async def set_effort(self, *, session_id: str, level: str) -> dict[str, Any]:
        return {"said": False, "why": ""}

    async def connected(self, cwd: str | None = None) -> dict[str, Any]:
        return {"known": False, "why": ""}

    def condense_window(self, model: str) -> dict[str, Any]:
        return {"known": False, "why": ""}

    def set_condense_window(self, model: str, tokens: int | str | None) -> dict[str, Any]:
        return {"changed": False, "why": ""}

    def undo_condense_window(self) -> dict[str, Any]:
        return {"changed": False, "why": ""}

    async def fork_plan(self, *, session_id: str, at: str) -> dict[str, Any]:
        return {"possible": True, "ended_at": None, "inside_turn": False}

    async def fork(self, *, session_id: str, at: str, repo: str, notice: str = "",
                   model: str | None = None) -> dict[str, Any]:
        copy = f"{session_id}-copy"
        self.sessions[copy] = {"id": copy, "cwd": repo, "state": "working"}
        return {"forked": True, "session_id": copy, "inside_turn": False, "ended_at": None,
                "lines": 1}


async def _answers_step_two(adapter: Any, session: str) -> None:
    """Say, waiting, answer, mode and model, attended, commands, cost and limits: each answers
    in a dict or a list of its own shape, whatever the program is."""
    said = await adapter.say(session_id=session, text="Hello.")
    assert isinstance(said["said"], bool) and "why" in said
    assert "needs" in adapter.waiting(session)
    got = adapter.answer(base=Path("/nowhere"), request_id="r1", decision="allow", token="t")
    assert "passed" in got
    assert isinstance(adapter.panel({}, None), dict)
    assert "ok" in await adapter.change_mode(None, session, "ask")
    assert isinstance(await adapter.is_attended({"id": session}), bool)
    assert all({"name", "about", "of"} <= set(c) for c in adapter.commands(None))
    cost = await adapter.cost(session_id=session)
    assert isinstance(cost["priced"], bool)
    limits = adapter.limits()
    assert isinstance(limits["known"], bool) and "why" in limits
    assert isinstance((await adapter.login())["known"], bool)
    assert isinstance((await adapter.version())["known"], bool)
    assert isinstance((await adapter.compact(session_id=session, keep="the plan"))["said"], bool)
    forked = await adapter.fork(session_id=session, at="0.0", repo="/work/ada")
    assert isinstance(forked["forked"], bool) and ("session_id" in forked or "why" in forked)
    attempt = await adapter.update_attempt()
    assert attempt is None or {"result", "on"} <= set(attempt)
    release = await adapter.newest_release()
    assert release is None or {"version", "channel"} <= set(release)


async def _answers_the_five(adapter: Any, repo: str) -> None:
    """The same questions of any program, and the same shape of answer."""
    # start
    started = await adapter.spawn(repo=repo, name="ada-1")
    assert isinstance(started, dict) and "error" not in started
    # who runs
    rows = await adapter.who_runs()
    assert isinstance(rows, list)
    # where
    where = adapter.where("ada-1")
    assert set(where) >= {"folder", "attach"} and "ada-1" in where["attach"]
    # reachable
    reach = await adapter.reachable()
    assert reach["reachable"] is True and reach["why"] == ""
    # restart and stop
    assert isinstance(await adapter.restart(session_id="ada-1"), dict)
    assert isinstance(await adapter.stop(session_id="ada-1"), dict)


def test_every_adapter_has_every_question_the_protocol_names() -> None:
    names = {n for n, _ in inspect.getmembers(hp.ProcessAdapter) if not n.startswith("_")}
    assert {"who_runs", "restart", "where", "reachable", "spawn", "resume", "stop", "say",
            "waiting", "answer", "panel", "change_mode", "is_attended", "commands", "cost",
            "limits", "login", "version", "update_attempt", "compact", "fork", "fork_plan",
            "condense_window", "set_condense_window", "undo_condense_window", "effort_levels",
            "set_effort", "connected", "newest_release"} <= names
    for cls in (hp.ClaudeAdapter, hp.DshAdapter, hp.CrushAdapter, hp.CursorAdapter, PocketAdapter):
        assert not names - {n for n, _ in inspect.getmembers(cls)}, cls


def test_a_made_up_second_program_answers_the_same_questions() -> None:
    pocket = PocketAdapter()
    asyncio.run(_answers_the_five(pocket, "/work/ada"))
    assert pocket.sessions == {}      # stopped at the end
    asyncio.run(pocket.spawn(repo="/work/ada", name="ada-1"))
    asyncio.run(_answers_step_two(pocket, "ada-1"))
    assert pocket.said == [("ada-1", "Hello.")]


def test_a_program_that_cannot_be_asked_answers_in_words_and_never_makes_up_a_number() -> None:
    for cls in (hp.DshAdapter, hp.CrushAdapter, hp.CursorAdapter):
        adapter = cls()
        asyncio.run(_answers_step_two(adapter, "x"))
        assert adapter.limits()["known"] is False
        assert asyncio.run(adapter.cost(session_id="x"))["priced"] is False
        assert asyncio.run(adapter.say(session_id="x", text="hi"))["said"] is False


def test_claude_answers_what_it_has_and_says_so_when_it_has_not(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.orchestrator import trigger

    adapter = hp.ClaudeAdapter()
    # waiting: from the session's own state file
    monkeypatch.setattr(hp, "jobs_root", lambda: tmp_path)
    (tmp_path / "ada-1-00").mkdir()
    (tmp_path / "ada-1-00" / "state.json").write_text('{"needs": "to run a command"}')
    assert adapter.waiting("ada-1-00") == {"needs": "to run a command"}
    assert adapter.waiting("nobody") == {"needs": None}
    # answer: the first one stands
    (tmp_path / "answers").mkdir()
    one = adapter.answer(base=tmp_path, request_id="r1", decision="allow", token="a")
    two = adapter.answer(base=tmp_path, request_id="r1", decision="deny", token="b")
    assert one["passed"] is True and two == {"passed": False, "how": "already", "said": "allow"}
    # cost: unpriced and honest, a real number passed on when it appears
    rows = [{"id": "ada-1-00", "sessionId": "ada-1-0000", "state": "idle"}]

    async def roster(**kw: Any) -> list[dict[str, Any]]:
        return rows

    monkeypatch.setattr(trigger, "_claude_agents_json", roster)
    assert asyncio.run(adapter.cost(session_id="ada-1-0000"))["priced"] is False
    rows[0]["cost_usd"] = 1.25
    assert asyncio.run(adapter.cost(session_id="ada-1-0000")) == {"priced": True, "cost_usd": 1.25}
    assert asyncio.run(adapter.cost(session_id="missing"))["priced"] is False
    # limits: from the plan's own reports; none there, none made up, and said in words which way
    none = adapter.limits(renders=tmp_path / "no-reports", absent_ok=True)
    assert none["known"] is False and none["state"] == "absent"
    lost = adapter.limits(renders=tmp_path / "no-reports")
    assert lost["known"] is False and lost["state"] == "unreadable"
    assert "No session has reported" in lost["why"]
    # commands: the program's own come first, with whose they are
    names = {c["name"]: c["of"] for c in adapter.commands(None)}
    assert names.get("compact") == "Claude Code"


def test_the_adapter_of_claude_answers_them_too(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.orchestrator import trigger

    spawned: list[dict[str, Any]] = []
    row = {"id": "ada-1", "sessionId": "ada-1-0000-0000", "cwd": "/work/ada", "state": "idle"}

    async def fake_spawn(repo: str, **kw: Any) -> str | None:
        spawned.append({"repo": repo, **kw})
        return "ada-1"

    async def fake_roster(**kw: Any) -> list[dict[str, Any]]:
        return [row]

    async def fake_kill(pid: int, session_id: str | None) -> None:
        return None

    async def fake_exec(*argv: str, **kw: Any) -> Any:
        raise OSError("no program here")

    monkeypatch.setattr(trigger, "_spawn_claude_bg", fake_spawn)
    monkeypatch.setattr(trigger, "_claude_agents_json_strict", fake_roster)
    monkeypatch.setattr(trigger, "_real_kill_pid", fake_kill)
    monkeypatch.setattr(hp.ClaudeAdapter, "_available", True)
    adapter = hp.ClaudeAdapter()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    async def go() -> None:
        started = await adapter.spawn(repo="/work/ada", name="ada-1")
        assert started == {"spawned": True, "repo": "/work/ada", "name": "ada-1"}
        assert await adapter.who_runs() == [row]
        assert await adapter.who_runs(session_id="ada-1-0000-0000") == [row]
        assert await adapter.who_runs(session_id="zzzzzzzz") == []
        where = adapter.where("ada-1-0000-0000")
        assert where["folder"].endswith("/.claude/jobs/ada-1-00")
        assert where["attach"] == "claude attach ada-1-0000-0000"
        assert (await adapter.reachable()) == {"reachable": True, "why": ""}
        restarted = await adapter.restart(session_id="ada-1")      # no program: in words
        assert restarted["restarted"] is False and "no program here" in restarted["why"]
        assert (await adapter.stop(session_id="ada-1", pid=4242))["stopped"] is True

    asyncio.run(go())
    assert [s["repo"] for s in spawned] == ["/work/ada"]


def test_the_adapter_says_why_it_cannot_be_reached(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.orchestrator import trigger

    async def unreadable(**kw: Any) -> list[dict[str, Any]]:
        raise trigger.HarnessListUnreadable("claude agents --json timed out")

    monkeypatch.setattr(trigger, "_claude_agents_json_strict", unreadable)
    monkeypatch.setattr(hp.ClaudeAdapter, "_available", True)
    got = asyncio.run(hp.ClaudeAdapter().reachable())
    assert got["reachable"] is False and "timed out" in got["why"]
    monkeypatch.setattr(hp.ClaudeAdapter, "_available", False)
    got = asyncio.run(hp.ClaudeAdapter().reachable())
    assert got["reachable"] is False and "not installed" in got["why"]
