"""A sleeping session is continued by its own record; its files are never lost on the way."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from src.actions.core import Actions
from src.orchestrator import session_record as sr
from src.orchestrator import trigger

SID = "abcd1234-0000-4000-8000-000000000001"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def record(home: Path, model: str | None = "claude-opus-5-6", sid: str = SID) -> Path:
    job = home / ".claude" / "jobs" / SID[:8]
    (job / "tmp" / "hand").mkdir(parents=True)
    (job / "tmp" / "hand" / "a.patch").write_text("work")
    (job / "notes.md").write_text("mine")
    flags = ["-n", "x", *(["--model", model] if model else []), "--settings", "/s.json"]
    (job / "state.json").write_text(json.dumps({"sessionId": sid, "respawnFlags": flags}))
    return job


def test_a_session_with_a_record_is_continued_by_it_unless_its_model_must_change(
        home: Path) -> None:
    assert not sr.continues_in_place(SID)                       # no record at all
    record(home)
    assert sr.continues_in_place(SID) and sr.continues_in_place(SID[:8])
    assert sr.continues_in_place(SID, "claude-opus-5-6") and sr.continues_in_place(SID, "opus")
    assert not sr.continues_in_place(SID, "claude-sonnet-5-6")
    assert not sr.continues_in_place("abcd1234-9999-4000-8000-000000000001")   # another session
    assert not sr.continues_in_place("../../etc")


async def test_clearing_a_record_keeps_every_file_the_agent_left(home: Path) -> None:
    job = record(home)

    async def rm(key: str) -> bool:                             # what `claude rm` does
        import shutil

        assert key == SID[:8] and not (job / "tmp").exists()    # nothing of the agent's is there
        shutil.rmtree(job)
        return True

    assert await sr.clear_keeping_files(SID[:8], remove=rm)
    assert (job / "tmp" / "hand" / "a.patch").read_text() == "work"
    assert (job / "notes.md").read_text() == "mine" and not (job / "state.json").exists()
    assert not (sr.kept_root() / SID[:8]).exists()


async def test_the_files_come_back_when_the_removal_fails_or_is_cut_short(home: Path) -> None:
    job = record(home)

    async def refuses(key: str) -> bool:
        return False

    async def hangs(key: str) -> bool:
        await asyncio.sleep(60)
        return True

    assert not await sr.clear_keeping_files(SID[:8], remove=refuses)
    assert (job / "tmp" / "hand" / "a.patch").exists() and (job / "state.json").exists()
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(sr.clear_keeping_files(SID[:8], remove=hangs), 0.1)
    assert (job / "tmp" / "hand" / "a.patch").exists()


async def test_a_folder_whose_files_cannot_be_set_aside_is_not_cleared(
        home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    job, asked = record(home), []

    async def rm(key: str) -> bool:
        asked.append(key)
        return True

    real = sr.os.rename

    def other_disk(a: object, b: object) -> None:
        if str(a).endswith("tmp") and "session-files" in str(b):
            raise OSError(18, "Invalid cross-device link")
        real(a, b)  # type: ignore[arg-type]

    monkeypatch.setattr(sr.os, "rename", other_disk)
    assert not await sr.clear_keeping_files(SID[:8], remove=rm)
    assert asked == [] and (job / "tmp" / "hand" / "a.patch").exists()
    assert (job / "notes.md").exists()


async def test_what_an_interrupted_attempt_left_is_joined_and_never_overwritten(
        home: Path) -> None:
    job = record(home)
    old = sr.kept_root() / SID[:8] / "tmp" / "hand"
    old.mkdir(parents=True)
    (old / "a.patch").write_text("older")
    (old / "b.patch").write_text("only there")

    async def rm(key: str) -> bool:
        return True

    assert await sr.clear_keeping_files(SID[:8], remove=rm)
    hand = job / "tmp" / "hand"
    assert {p.name: p.read_text() for p in hand.iterdir()} == {
        "a.patch": "work", "a.patch.before-1": "older", "b.patch": "only there"}


async def test_a_retired_agents_files_stay_where_they_were_set_aside(home: Path) -> None:
    record(home)

    async def rm(key: str) -> bool:
        return True

    assert await sr.clear_keeping_files(SID[:8], remove=rm, put_back=False)
    assert (sr.kept_root() / SID[:8] / "tmp" / "hand" / "a.patch").exists()


class _Proc:
    returncode = 0
    pid = 1

    async def communicate(self) -> tuple[bytes, None]:
        return b"backgrounded \xc2\xb7 abcd1234 \xc2\xb7 x\n", None

    async def wait(self) -> int:
        return 0


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []

    async def run(*cmd: str, **_: object) -> _Proc:
        calls.append(list(cmd[cmd.index("claude"):]))
        return _Proc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", run)
    return calls


async def test_the_command_that_continues_a_session_carries_no_option(
        home: Path, ran: list[list[str]]) -> None:
    record(home)
    got = await trigger._spawn_claude_bg(
        str(home), name="n", model="opus", allowed_tools="mcp__osiris", prompt="read your mail",
        resume_session=SID)
    assert got == "abcd1234"
    assert ran == [["claude", "--bg", "--resume", SID, "--", "read your mail"]]


async def test_mail_wakes_a_listed_session_in_the_list_and_another_by_one_turn(
        home: Path, ran: list[list[str]]) -> None:
    await trigger._spawn_claude(str(home), "mail", resume_session=SID, model="haiku")
    assert ran[-1][:2] == ["claude", "-p"]                      # no record: as before
    record(home)
    await trigger._spawn_claude(str(home), "mail", resume_session=SID, model="haiku")
    assert ran[-1] == ["claude", "--bg", "--resume", SID, "--", "mail"]


async def test_a_stop_keeps_the_record_and_the_files(home: Path, ran: list[list[str]]) -> None:
    job = record(home)
    await trigger._real_kill_pid(999999, SID[:8])
    assert ran == [["claude", "stop", SID[:8]]]
    assert (job / "state.json").exists() and (job / "tmp" / "hand" / "a.patch").exists()


async def test_the_sweep_takes_the_newest_ask_and_never_waits_behind_settled_ones(
        actions: Actions) -> None:
    pool = actions.pool

    async def ask(text: str, mode: str | None, ago: int) -> int:
        return int(await pool.fetchval(
            "INSERT INTO fleet_messages (from_agent, to_agent, body, grade, dispatch_mode, "
            "created_at) VALUES ('agent:a-g1', 'agent:sweep-g1', $1, 'ask', $2, "
            "now() - make_interval(mins => $3)) RETURNING id", text, mode, ago))

    for i in range(5):
        await ask(f"settled {i}", "settled", 60 + i)
    old = await ask("old and never settled", "trigger-dark", 50)
    new = await ask("just sent", "handed-to-service", 0)
    rows = [r for r in await trigger._dms_with_unread(pool, 900) if r[0] == "agent:sweep-g1"]
    assert [r[1] for r in rows] == [new]
    rows = [r for r in await trigger._dms_with_unread(pool, 900, [new])
            if r[0] == "agent:sweep-g1"]
    assert [r[1] for r in rows] == [old]


def hold(home: Path, held: bool) -> None:
    import os

    roster = home / ".claude" / "daemon" / "roster.json"
    roster.parent.mkdir(parents=True, exist_ok=True)
    roster.write_text(json.dumps({"supervisorPid": os.getpid(),
                                  "workers": {SID[:8]: {}} if held else {}}))


async def test_a_session_just_stopped_is_waited_for_and_then_continued(
        home: Path, ran: list[list[str]]) -> None:
    record(home)
    hold(home, True)
    going = asyncio.create_task(
        trigger._spawn_claude_bg(str(home), prompt="mail", resume_session=SID))
    await asyncio.sleep(0.3)
    assert ran == []                                            # it would have been a copy
    hold(home, False)
    assert await going == "abcd1234" and ran[0][:4] == ["claude", "--bg", "--resume", SID]


async def test_a_running_session_is_given_the_words_and_never_copied(
        home: Path, ran: list[list[str]], monkeypatch: pytest.MonkeyPatch) -> None:
    from src.ingest.harness import claude_daemon

    record(home)
    hold(home, True)
    said: list[str] = []
    takes = True

    async def job_for(ids: set[str]) -> dict[str, str]:
        return {"short": SID[:8]}

    async def reply(job: object, text: str, **_: object) -> bool:
        said.append(text)
        return takes

    async def running(*_: object, **__: object) -> bool:
        return False

    monkeypatch.setattr(claude_daemon, "job_for", job_for)
    monkeypatch.setattr(claude_daemon, "reply", reply)
    monkeypatch.setattr(sr, "let_go", running)
    assert await trigger._spawn_claude_bg(str(home), prompt="mail", resume_session=SID)
    takes = False
    with pytest.raises(trigger.SpawnRefused):
        await trigger._spawn_claude_bg(str(home), prompt="again", resume_session=SID)
    await trigger._spawn_claude(str(home), "third", resume_session=SID)
    assert said == ["mail", "again", "third"] and ran == []     # and no second process either


def test_a_roster_of_a_service_that_is_gone_holds_nothing(home: Path) -> None:
    hold(home, True)
    assert sr.is_held(SID)
    roster = home / ".claude" / "daemon" / "roster.json"
    roster.write_text(json.dumps({"supervisorPid": 2**22 + 7, "workers": {SID[:8]: {}}}))
    assert not sr.is_held(SID)
