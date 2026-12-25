"""A session that stops to ask permission: the question is shown in full, only one person's
click answers it, only `allow` is a yes and only once, and no answer leaves the session at its own
question. Claude Code is a stand-in; the hook script itself is run for real."""
from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import permissions as perm

SID = "aaaa1111"
FULL = f"{SID}-1798079035412442787"


def waiting(sid: str = SID, name: str = "[OS] seshat") -> dict[str, Any]:
    return {"id": sid, "sessionId": f"{sid}-0000-4000-8000-000000000000", "name": name,
            "state": "blocked", "status": "waiting", "waitingFor": "permission prompt"}


def listing(*rows: dict[str, Any]) -> Any:
    async def list_sessions() -> list[dict[str, Any]]:
        return list(rows)
    return list_sessions


def ask(base: Path, rid: str = FULL, tool: str = "Write", **tool_input: Any) -> None:
    (base / "pending").mkdir(parents=True, exist_ok=True)
    (base / "answers").mkdir(parents=True, exist_ok=True)
    (base / "pending" / f"{rid}.json").write_text(json.dumps(
        {"session_id": rid[:8] + "-0000", "tool_name": tool,
         "tool_input": tool_input or {"file_path": "/work/a.txt", "content": "hello\n"}}))


def test_the_hook_files_are_private_and_written_once(tmp_path: Path) -> None:
    settings = perm.ensure_hook(tmp_path)
    assert settings == str(tmp_path / "hook-settings.json")
    script = tmp_path / "hook.sh"
    assert stat.S_IMODE(script.stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "hook-settings.json").stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / "pending").stat().st_mode) == 0o700
    cfg = json.loads((tmp_path / "hook-settings.json").read_text())
    hook = cfg["hooks"]["PermissionRequest"][0]["hooks"][0]
    assert hook["command"] == str(script) and hook["timeout"] > perm.WAIT_SECS
    assert list(cfg["hooks"]) == ["PermissionRequest"]       # one hook, nothing else
    before = script.stat().st_mtime_ns
    assert perm.ensure_hook(tmp_path) == settings and script.stat().st_mtime_ns == before


def test_hook_files_that_cannot_be_written_mean_no_hook_not_no_session(tmp_path: Path) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("not a folder")
    assert perm.ensure_hook(blocked / "sub") is None


@pytest.mark.parametrize("tool,args,sentence,detail", [
    ("Bash", {"command": "rm -rf build", "description": "clean"}, "run a command",
     "rm -rf build\n\nIts reason: clean"),
    ("Write", {"file_path": "/w/a.txt", "content": "hi"}, "write the file /w/a.txt", "hi"),
    ("Edit", {"file_path": "/w/a.py", "old_string": "x", "new_string": "y"},
     "change the file /w/a.py", "Replace:\nx\nWith:\ny"),
    ("WebFetch", {"url": "https://example.org", "prompt": "summarise"},
     "read the web page https://example.org", "summarise"),
    ("mcp__osiris__send", {"to": "a"}, "use the send tool", '{\n "to": "a"\n}'),
])
def test_what_is_asked_is_said_plainly_with_the_exact_details(
        tool: str, args: dict[str, Any], sentence: str, detail: str) -> None:
    assert perm.describe(tool, args) == (sentence, detail)


async def test_a_request_is_shown_whole_or_not_answered_here(tmp_path: Path) -> None:
    ask(tmp_path, FULL, "Bash", command="true;" * 2000 + "rm -rf /work")
    shown = (await perm.read(list_sessions=listing(waiting()), base=tmp_path))["asking"][0]
    assert shown["detail"].endswith("rm -rf /work")
    ask(tmp_path, FULL, "Bash", command="x" * 70_000 + "rm -rf /work")
    out = await perm.read(list_sessions=listing(waiting()), base=tmp_path, needs_of=lambda s: "x")
    assert out["asking"] == [] and out["elsewhere"][0]["command"].startswith("claude attach")


async def test_only_a_question_that_is_waiting_in_claude_codes_list_is_shown(
        tmp_path: Path) -> None:
    ask(tmp_path)
    ask(tmp_path, "bbbb2222-1798079035412442788", "Bash", command="ls")
    out = await perm.read(list_sessions=listing(waiting()), base=tmp_path,
                          needs_of=lambda s: "approve Bash: ls")
    assert [a["id"] for a in out["asking"]] == [FULL]
    a = out["asking"][0]
    assert a["agent"] == "seshat" and a["sentence"] == (
        "seshat wants to write the file /work/a.txt.") and a["detail"] == "hello\n"
    assert out["elsewhere"] == []
    # the session is no longer stopped on it: nothing is shown
    busy = {**waiting(), "state": "working", "status": "busy", "waitingFor": None}
    assert (await perm.read(list_sessions=listing(busy), base=tmp_path))["asking"] == []


async def test_a_stopped_session_without_the_hook_is_told_to_use_a_terminal(
        tmp_path: Path) -> None:
    out = await perm.read(list_sessions=listing(waiting("cccc3333")), base=tmp_path,
                          needs_of=lambda s: "approve Write: /x")
    assert out["asking"] == [] and out["elsewhere"] == [{
        "session": "cccc3333", "agent": "seshat", "needs": "approve Write: /x",
        "command": "claude attach cccc3333"}]


async def test_an_unreadable_list_shows_nothing_and_says_so(tmp_path: Path) -> None:
    from src.orchestrator.trigger import HarnessListUnreadable

    async def down() -> list[dict[str, Any]]:
        raise HarnessListUnreadable("no answer")

    ask(tmp_path)
    out = await perm.read(list_sessions=down, base=tmp_path)
    assert out == {"asking": [], "elsewhere": [], "unreadable": True}


async def test_planted_or_odd_request_files_are_ignored(tmp_path: Path) -> None:
    ask(tmp_path)
    real = tmp_path / "pending" / f"{FULL}.json"
    link = tmp_path / "pending" / "aaaa1111-1798079035412442999.json"
    link.symlink_to(real)
    (tmp_path / "pending" / "not-an-id.json").write_text("{}")
    (tmp_path / "pending" / "aaaa1111-1798079035412442777.json").write_text("not json")
    out = await perm.read(list_sessions=listing(waiting()), base=tmp_path)
    assert [a["id"] for a in out["asking"]] == [FULL]


async def test_allow_is_one_word_for_one_waiting_question_and_is_recorded(
        actions: Actions, tmp_path: Path) -> None:
    ask(tmp_path)
    out = await perm.answer(actions.pool, FULL, "allow", list_sessions=listing(waiting()),
                            base=tmp_path)
    assert out["ok"] is True and "this once" in out["detail"]
    answer_file = tmp_path / "answers" / FULL
    assert answer_file.read_text() == "allow"
    assert stat.S_IMODE(answer_file.stat().st_mode) == 0o600
    row = await actions.pool.fetchrow(
        "SELECT actor, payload FROM audit_log WHERE action='operator_permission_answer' "
        "ORDER BY id DESC LIMIT 1")
    payload = row["payload"] if isinstance(row["payload"], dict) else json.loads(row["payload"])
    assert row["actor"] == "operator" and payload["answer"] == "allow"
    assert payload["tool"] == "Write" and "a.txt" in payload["asked"]
    assert "hello" not in json.dumps(payload)                # what it wanted to write is not kept


async def test_deny_is_passed_on_and_nothing_else_is_accepted(
        actions: Actions, tmp_path: Path) -> None:
    ask(tmp_path)
    for word in ("always", "yes", "Allow", "allow always", "", "allow\n"):
        out = await perm.answer(actions.pool, FULL, word, list_sessions=listing(waiting()),
                                base=tmp_path)
        assert out["ok"] is False, word
    assert not (tmp_path / "answers" / FULL).exists()
    out = await perm.answer(actions.pool, FULL, "deny", list_sessions=listing(waiting()),
                            base=tmp_path)
    assert out["ok"] is True and (tmp_path / "answers" / FULL).read_text() == "deny"


async def test_a_question_not_waiting_cannot_be_answered(
        actions: Actions, tmp_path: Path) -> None:
    ask(tmp_path)
    for rid in ("../../etc/passwd", "x", f"{FULL}/..", "bbbb2222-1798079035412442788"):
        out = await perm.answer(actions.pool, rid, "allow", list_sessions=listing(waiting()),
                                base=tmp_path)
        assert out["ok"] is False
    # the hook has gone (timed out or stopped): its file is removed, a late click finds nothing
    (tmp_path / "pending" / f"{FULL}.json").unlink()
    out = await perm.answer(actions.pool, FULL, "allow", list_sessions=listing(waiting()),
                            base=tmp_path)
    assert out["ok"] is False and "terminal" in out["detail"]
    assert not (tmp_path / "answers" / FULL).exists()
    # and the session is no longer stopped on it
    ask(tmp_path)
    busy = {**waiting(), "state": "working", "waitingFor": None}
    out = await perm.answer(actions.pool, FULL, "allow", list_sessions=listing(busy),
                            base=tmp_path)
    assert out["ok"] is False and not (tmp_path / "answers" / FULL).exists()


# ── the hook script, run for real ───────────────────────────────────────────

def run_hook(base: Path, payload: str, wait: int, answer: str | None = None,
             delay: float = 0.6) -> subprocess.CompletedProcess[str]:
    perm.ensure_hook(base)
    env = {**os.environ, "OSIRIS_PERM_DIR": str(base), "OSIRIS_PERM_WAIT": str(wait)}

    def reply() -> None:
        time.sleep(delay)
        pending = list((base / "pending").glob("*.json"))
        if pending and answer is not None:
            (base / "answers" / pending[0].stem).write_text(answer)

    t = threading.Thread(target=reply)
    t.start()
    done = subprocess.run([str(base / "hook.sh")], input=payload, env=env, text=True,
                          capture_output=True, timeout=30)
    t.join(timeout=30)
    return done


REQUEST = json.dumps({"session_id": "aaaa1111-0000-4000-8000-000000000000",
                      "tool_name": "Write", "tool_input": {"file_path": "/w/a", "content": "x"}})


def decision(out: str) -> dict[str, Any]:
    return dict(json.loads(out)["hookSpecificOutput"]["decision"])


def test_the_hook_allows_once_on_the_word_allow_and_cleans_up(tmp_path: Path) -> None:
    done = run_hook(tmp_path, REQUEST, 10, "allow")
    assert decision(done.stdout) == {"behavior": "allow"}       # no permission update: no "always"
    assert not list((tmp_path / "pending").iterdir()) and not list((tmp_path / "answers").iterdir())


@pytest.mark.parametrize("word", ["deny", "yes", "ALLOW", "allow always", "garbage"])
def test_anything_but_the_word_allow_is_a_no(tmp_path: Path, word: str) -> None:
    done = run_hook(tmp_path, REQUEST, 10, word)
    assert decision(done.stdout)["behavior"] == "deny"


def test_no_answer_prints_nothing_so_the_session_keeps_its_own_question(
        tmp_path: Path) -> None:
    done = run_hook(tmp_path, REQUEST, 2)
    assert done.returncode == 0 and done.stdout == ""
    assert not list((tmp_path / "pending").iterdir())           # nothing left waiting


def test_a_hook_that_cannot_make_sense_of_its_input_prints_nothing(tmp_path: Path) -> None:
    for bad in ("", "not json", "{}", '{"session_id": 5}'):
        done = run_hook(tmp_path, bad, 1)
        assert done.returncode == 0 and done.stdout == "", bad


def test_a_planted_answer_link_is_not_an_answer(tmp_path: Path) -> None:
    perm.ensure_hook(tmp_path)
    secret = tmp_path / "elsewhere"
    secret.write_text("allow")
    env = {**os.environ, "OSIRIS_PERM_DIR": str(tmp_path), "OSIRIS_PERM_WAIT": "3"}

    def plant() -> None:
        time.sleep(0.8)
        pending = list((tmp_path / "pending").glob("*.json"))
        (tmp_path / "answers" / pending[0].stem).symlink_to(secret)

    t = threading.Thread(target=plant)
    t.start()
    done = subprocess.run([str(tmp_path / "hook.sh")], input=REQUEST, env=env, text=True,
                          capture_output=True, timeout=30)
    t.join(timeout=30)
    assert done.stdout == ""


# ── the way in and out ──────────────────────────────────────────────────────

async def test_a_session_launched_by_osiris_carries_the_hook_flag(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.orchestrator import trigger

    monkeypatch.setenv("OSIRIS_PERM_DIR", str(tmp_path / "perm"))
    seen: list[list[str]] = []

    class Proc:
        returncode = 0
        pid = 1

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"backgrounded \xc2\xb7 abcd1234 \xc2\xb7 x\n", b""

    async def fake(*cmd: str, **kw: Any) -> Proc:
        seen.append(list(cmd))
        return Proc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake)
    repo = tmp_path / "repo"
    repo.mkdir()
    await trigger._spawn_claude_bg(str(repo), name="x", model=None, prompt="hello")
    cmd = next(c for c in seen if "--bg" in c)
    at = cmd.index("--settings")
    assert cmd[at + 1] == str(tmp_path / "perm" / "hook-settings.json")
    assert cmd[-2:] == ["--", "hello"]                       # the prompt still comes last


async def test_the_routes_take_the_same_guard_as_the_other_posts(
        actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.api.app import create_app, get_pool

    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    monkeypatch.setenv("OSIRIS_PERM_DIR", str(tmp_path))
    called: list[str] = []

    async def fake_answer(pool: Any, rid: str, decision: str, **kw: Any) -> dict[str, Any]:
        called.append(rid)
        return {"ok": True, "detail": "done"}

    async def fake_read(**kw: Any) -> dict[str, Any]:
        called.append("read")
        return {"asking": [], "elsewhere": []}

    monkeypatch.setattr(perm, "answer", fake_answer)
    monkeypatch.setattr(perm, "read", fake_read)
    here, json_type = "http://127.0.0.1:8011", {"content-type": "application/json"}

    async def call(method: str, path: str, host: str = "127.0.0.1", base: str = here,
                   **headers: str) -> int:
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=(host, 5)), base_url=base) as c:
            if method == "get":
                r = await c.get(path, headers=headers)
            else:
                r = await c.post(path, content=json.dumps({"id": FULL, "answer": "allow"}),
                                 headers={**json_type, **headers})
        return r.status_code

    assert await call("post", "/permissions/answer") == 200
    assert await call("get", "/permissions") == 200
    refused = [await call("post", "/permissions/answer", host="10.0.0.9"),
               await call("post", "/permissions/answer", origin="https://evil.example"),
               await call("post", "/permissions/answer", base="http://evil.example:8011"),
               await call("get", "/permissions", base="http://evil.example:8011"),
               await call("get", "/permissions", **{"sec-fetch-site": "cross-site"})]
    assert all(code == 403 for code in refused), refused
    assert called == [FULL, "read"]


async def test_two_windows_answering_the_same_question_the_first_answer_stands(
        actions: Actions, tmp_path: Path) -> None:
    ask(tmp_path)
    first = await perm.answer(actions.pool, FULL, "deny", list_sessions=listing(waiting()),
                              base=tmp_path)
    second = await perm.answer(actions.pool, FULL, "allow", list_sessions=listing(waiting()),
                               base=tmp_path)   # the session has not yet taken the first answer
    assert first["ok"] is True and second["ok"] is False
    assert "already answered" in second["detail"] and "not allowed" in second["detail"]
    assert (tmp_path / "answers" / FULL).read_text() == "deny"
    assert not list((tmp_path / "answers").glob("*.tmp"))


async def test_another_windows_half_written_answer_is_not_touched_and_still_the_first_stands(
        actions: Actions, tmp_path: Path) -> None:
    ask(tmp_path)
    # window A is half way: its temp file exists (the name the first mend used)
    theirs = tmp_path / "answers" / f"{FULL}.tmp"
    theirs.write_text("allow")
    mine = await perm.answer(actions.pool, FULL, "deny", list_sessions=listing(waiting()),
                             base=tmp_path)
    assert mine["ok"] is True and (tmp_path / "answers" / FULL).read_text() == "deny"
    assert theirs.read_text() == "allow"        # B did not delete A's file
    with pytest.raises(FileExistsError):        # A's last step finds B's answer: it is the first
        os.link(theirs, tmp_path / "answers" / FULL)
    assert (tmp_path / "answers" / FULL).read_text() == "deny"
