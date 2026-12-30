# ruff: noqa: E501
"""A question with choices, or a plan, that an agent puts to a person through its program: it is read
whole wherever the program holds it, only the person's press answers it, once, and the answer goes
back the way that session takes. Claude Code is a stand-in; our hook is run for real."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import (
    asked,
    conversation,
    harness_process,
    home,
    permissions,
    question_way,
    questions,
)

_SID = "abcd1234-0000-4000-8000-000000000000"
_JOB = "abcd1234"
_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_THREE = {"questions": [
    {"question": "Which colour?", "header": "Colour", "multiSelect": False, "options": [
        {"label": "Red (Recommended)", "description": "warm"}, {"label": "Blue", "description": "cool", "preview": "~~~"}]},
    {"question": "Which sizes?", "header": "Size", "multiSelect": True, "options": [{"label": "S"}, {"label": "L"}]},
    {"question": "Which name?", "header": "Name", "options": [{"label": "Ann"}, {"label": "Bob"}]}]}
_ANSWERS = {"Which colour?": "Blue", "Which sizes?": ["S", "L"], "Which name?": "Zoe, my own"}
_FLAT = {"Which colour?": "Blue", "Which sizes?": "S, L", "Which name?": "Zoe, my own"}


class _Session:
    """One session on disk as the program keeps it: its record, its state file, our hook's folder."""

    def __init__(self, tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.base, self.jobs = tmp / "perm", tmp / "jobs"
        self.record = tmp / "projects" / "-x" / f"{_SID}.jsonl"
        self.record.parent.mkdir(parents=True)
        self.typed: list[str] = []
        monkeypatch.setattr(home, "JOBS", self.jobs)
        monkeypatch.setattr(harness_process, "jobs_root", lambda: self.jobs)
        monkeypatch.setattr(conversation, "PROJECTS", tmp / "projects")
        monkeypatch.setattr(permissions, "perm_dir", lambda: self.base)
        monkeypatch.setattr(question_way, "_given", {})
        monkeypatch.setattr(question_way, "TAKEN_WITHIN", 3.0)
        monkeypatch.setattr(harness_process, "find_job", self._find)
        from src.ingest.harness import claude_daemon

        monkeypatch.setattr(claude_daemon, "reply", self._reply)
        self.state()
        self.say("user", "go")

    async def _find(self, _ids: set[str]) -> dict[str, Any]:
        return {"short": _JOB, "sessionId": _SID}

    async def _reply(self, _job: dict[str, Any], text: str, **_: Any) -> bool:
        self.typed.append(text)
        self.result(tool_use_result={"answers": {"Which colour?": text}})
        return True

    def state(self, block: Any = None) -> None:
        (self.jobs / _JOB).mkdir(parents=True, exist_ok=True)
        (self.jobs / _JOB / "state.json").write_text(json.dumps({"state": "blocked", "sessionId": _SID, "block": block}))

    def _line(self, kind: str, content: Any, **more: Any) -> None:
        with self.record.open("a") as fh:
            fh.write(json.dumps({"type": kind, "timestamp": datetime.now(UTC).isoformat(), "message": {"content": content}, **more}) + "\n")

    def say(self, kind: str, words: str) -> None:
        self._line(kind, [{"type": "text", "text": words}])

    def call(self, tool: str, args: dict[str, Any]) -> None:
        self._line("assistant", [{"type": "tool_use", "id": "call1", "name": tool, "input": args}])

    def result(self, words: str = "answered", tool_use_result: Any = None, bad: bool = False) -> None:
        self._line("user", [{"type": "tool_result", "tool_use_id": "call1", "content": words, "is_error": bad}], toolUseResult=tool_use_result)
        self.state()

    def hook(self, tool: str, args: dict[str, Any]) -> subprocess.Popen[str]:
        permissions.ensure_hook(self.base)
        p = subprocess.Popen(["bash", str(self.base / "hook.sh")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                             env={**os.environ, "OSIRIS_PERM_DIR": str(self.base), "OSIRIS_PERM_WAIT": "20"})
        assert p.stdin is not None
        p.stdin.write(json.dumps({"session_id": _SID, "tool_name": tool, "tool_input": args}))
        p.stdin.close()
        p.stdin = None      # so that communicate() only reads
        for _ in range(100):
            if list((self.base / "pending").glob("*.says")):
                break
            time.sleep(0.05)
        return p


@pytest.fixture
def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Session:
    return _Session(tmp_path, monkeypatch)


def test_a_call_becomes_plain_questions_and_what_cannot_be_read_whole_stays_text() -> None:
    ask = asked.ask_of("AskUserQuestion", _THREE)
    assert ask is not None
    first = ask["questions"][0]
    assert (first["title"], first["many"], ask["questions"][1]["many"]) == ("Colour", False, True)
    assert first["options"][0] == {"label": "Red", "value": "Red (Recommended)", "description": "warm", "recommended": True}
    assert first["options"][1]["preview"] == "~~~"
    for odd in ({}, {"questions": "x"}, {"questions": []}, {"questions": [{"question": " "}]}, {"questions": [{"question": "a", "options": [{}]}]}, None):
        assert asked.ask_of("AskUserQuestion", odd) is None
    assert asked.ask_of("Bash", _THREE) is None


def test_the_answers_come_from_the_programs_record_of_the_call() -> None:
    assert asked.answered({"answers": {"a": "x", "b": ["y", "z"]}}, "", True) == {"answered": {"a": "x", "b": "y, z"}}
    assert asked.answered("Error", "<tool_use_error>InputValidationError", False) == {"refused": True}
    assert asked.answered({"plan": "# Do it"}, "", True) == {"approved": "# Do it"}
    assert asked.answered(None, 'The user answered: "a"="x"', True) == {}      # its sentence is never read


def test_a_question_is_found_in_the_record_in_the_hooks_request_or_in_the_state_file(session: _Session) -> None:
    assert question_way.waiting(_JOB) is None
    session.state(_THREE)                       # not written down yet, no hook: what the state file holds
    got = question_way.waiting(_JOB)
    assert got is not None and got["way"] == "text" and all(q["many"] and q["unsure"] for q in got["ask"]["questions"])
    session.call("AskUserQuestion", _THREE)
    whole = question_way.waiting(_JOB)
    assert whole is not None and whole["id"] == got["id"] and [q["many"] for q in whole["ask"]["questions"]] == [False, True, False]
    session.result()
    assert question_way.waiting(_JOB) is None


async def test_with_the_hook_every_answer_goes_to_its_own_question(session: _Session, actions: Actions) -> None:
    session.state(_THREE)
    hook = session.hook("AskUserQuestion", _THREE)
    now = (await questions.waiting(_JOB))["waiting"]
    assert now["way"] == "whole" and now["ask"]["questions"][0]["title"] == "Colour"      # though the record has nothing yet

    async def program() -> dict[str, Any]:
        out, _ = await asyncio.to_thread(hook.communicate)
        session.call("AskUserQuestion", _THREE)
        session.result()
        return json.loads(out)["hookSpecificOutput"]["decision"]

    said, got = await asyncio.gather(program(), questions.answer(actions.pool, _JOB, now["id"], _ANSWERS))
    assert said == {"behavior": "allow", "updatedInput": {**_THREE, "answers": _FLAT}} and got["ok"], got
    assert session.typed == [] and not list((session.base / "pending").iterdir()) and not list((session.base / "answers").iterdir())
    row = await actions.pool.fetchrow("SELECT actor, payload FROM audit_log WHERE action='operator_question_answer'")
    assert row["actor"] == "operator"
    again = await questions.answer(actions.pool, _JOB, now["id"], _ANSWERS)
    assert not again["ok"] and "not waiting any more" in again["detail"]


async def test_without_the_hook_all_answers_go_as_one_text_question_by_question(session: _Session, actions: Actions) -> None:
    session.state(_THREE)
    session.call("AskUserQuestion", _THREE)
    now = (await questions.waiting(_JOB))["waiting"]
    got = await questions.answer(actions.pool, _JOB, now["id"], _ANSWERS)
    assert got["ok"] and session.typed == ["1. Which colour?\n   Blue\n2. Which sizes?\n   S, L\n3. Which name?\n   Zoe, my own"]


@pytest.mark.parametrize(("answers", "words"), [
    ({**_ANSWERS, "Which name?": " "}, "Every question"), ({"Which colour?": "Blue"}, "Every question"),
    ({**_ANSWERS, "Which colour?": ["Blue", "Red"]}, "Every question"), ({**_ANSWERS, "Another?": "x"}, "changed since"),
    ({**_ANSWERS, "Which name?": "x" * 9000}, "characters")])
async def test_half_an_answer_is_never_sent(session: _Session, actions: Actions, answers: dict[str, Any], words: str) -> None:
    session.state(_THREE)
    session.call("AskUserQuestion", _THREE)
    now = (await questions.waiting(_JOB))["waiting"]
    got = await questions.answer(actions.pool, _JOB, now["id"], answers)
    assert not got["ok"] and words in got["detail"] and session.typed == []
    other = await questions.answer(actions.pool, _JOB, "ask-other", _ANSWERS)
    assert not other["ok"] and session.typed == []


@pytest.mark.parametrize("word", ["", "Call it c.txt."])
async def test_a_plan_is_the_one_handed_in_now_and_not_the_one_in_the_record(session: _Session, actions: Actions, word: str) -> None:
    new = {"plan": "# Rename to c.txt\n", "planFilePath": "/x.md"}
    session.call("ExitPlanMode", {"plan": "# Rename to b.txt\n", "planFilePath": "/x.md"})
    hook = session.hook("ExitPlanMode", new)
    now = (await questions.waiting(_JOB))["waiting"]
    assert now["way"] == "whole" and now["ask"]["plan"] == "# Rename to c.txt"

    async def program() -> dict[str, Any]:
        out, _ = await asyncio.to_thread(hook.communicate)
        session.result(bad=bool(word))
        return json.loads(out)["hookSpecificOutput"]["decision"]

    said, got = await asyncio.gather(program(), questions.answer(actions.pool, _JOB, now["id"], {}, word))
    assert got["ok"] and said == ({"behavior": "deny", "message": word} if word else {"behavior": "allow", "updatedInput": new})


async def test_a_plan_without_the_hook_is_answered_in_a_terminal_only(session: _Session, actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / ".claude" / "plans").mkdir(parents=True)
    kept = tmp_path / ".claude" / "plans" / "p.md"
    kept.write_text("# The newest words")
    session.call("ExitPlanMode", {"plan": "# Old words", "planFilePath": str(kept)})
    now = (await questions.waiting(_JOB))["waiting"]
    assert (now["way"], now["ask"]["plan"]) == ("terminal", "# The newest words") and _JOB in now["command"]
    got = await questions.answer(actions.pool, _JOB, now["id"], {}, "")
    assert not got["ok"] and "terminal" in got["detail"] and session.typed == []
    assert harness_process.plan_words(str(tmp_path / "secret.md")) == ""


async def test_a_question_is_no_permission_and_a_program_without_questions_says_nothing(session: _Session) -> None:
    hook = session.hook("AskUserQuestion", _THREE)

    async def listed() -> list[dict[str, Any]]:
        return [{"id": _JOB, "name": "Ada", "waitingFor": "permission prompt"}]

    assert (await permissions.read(list_sessions=listed, base=session.base, needs_of=lambda _s: None))["asking"] == []
    hook.kill()
    hook.wait()
    crush = harness_process.CrushAdapter()
    assert (await questions.waiting(_JOB, crush)) == {"waiting": None}
    assert not (await crush.answer_questions(session_id=_JOB, id="x", answers={}))["ok"]


async def test_only_this_console_on_this_machine_answers(actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.api.app import create_app

    monkeypatch.setattr(questions, "answer", None)      # never reached
    app = create_app(pool=actions.pool)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("203.0.113.9", 5)), base_url="http://127.0.0.1:8011") as c:
        r = await c.post(f"/sessions/{_JOB}/question", json={"id": "x", "answers": {}})
    assert r.status_code == 403


def test_one_line_says_the_question_and_how_many_more() -> None:
    assert asked.title({"questions": _THREE["questions"]}) == "Which colour? (and 2 more questions)"
    assert asked.title({"questions": _THREE["questions"][:1]}) == "Which colour?" and asked.title(None) == ""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_card_chooses_nothing_beforehand_and_is_quiet_lines_once_answered() -> None:
    ask = asked.ask_of("AskUserQuestion", _THREE)
    flat = asked.plain_answers(ask or {}, _FLAT)
    js = ("const c=require('./askcard.js');const ask=" + json.dumps(ask) + ",flat=" + json.dumps(flat) + ";const st=c.askState(ask.key),out={};"
          "out.empty=c.askCardHtml(ask.key,ask);out.left=c.askFootWords(ask,st);"
          "c.askPick(ask.key,0,1,true,false);c.askPick(ask.key,1,0,true,true);c.askPick(ask.key,1,1,true,true);c.askPick(ask.key,2,'own',true,false);out.half=c.askFootWords(ask,st);"
          "st.own[2]=' Zoe, my own ';out.full=c.askFootWords(ask,st);out.answers=c.askAnswers(ask,st);out.card=c.askCardHtml(ask.key,ask);"
          "const it=(v,ok)=>({id:'i',who:'tool',kind:'question',at:'2026-12-29T07:00:00Z',tool:{ok:ok,view:Object.assign({ask:ask},v)}});"
          "out.done=c.askHtml(it({answered:{'Which colour?':flat}},true),'Ada',Date.parse('2026-12-29T08:00:00Z'));out.refused=c.askHtml(it({refused:true},false),'Ada',Date.parse('2026-12-29T08:00:00Z'));"
          "out.open=c.askHtml(it({},null),'Ada',Date.parse('2026-12-29T08:00:00Z'));out.plan=c.askCardHtml('p',{key:'p',plan:'Do <it>'});console.log(JSON.stringify(out))")
    ran = subprocess.run(["node", "-e", js], cwd=_STATIC, capture_output=True, text=True, timeout=30, check=False)
    assert ran.returncode == 0, ran.stderr
    got = json.loads(ran.stdout)
    assert " checked" not in got["empty"] and "disabled" in got["empty"] and got["left"] == "0 of 3 answered"
    assert got["half"] == "2 of 3 answered" and got["full"] == "" and got["answers"] == _ANSWERS and "disabled" not in got["card"]
    assert got["empty"].count("Something else") == 3 and got["empty"].count("Recommended") == 1 and "~~~" in got["empty"]
    assert [x in got["done"] for x in (">Blue<", ">S, L<", ">Zoe, my own<", "ask-card")] == [True, True, True, False]
    assert "refused its form" in got["refused"] and "Questions for you" in got["open"] and "data-ask-slot" in got["open"]
    assert "Go ahead" in got["plan"] and "Change it" in got["plan"] and "Do &lt;it&gt;" in got["plan"]
