# ruff: noqa: E501
"""The condense dial: one key of the program's settings file changes, nothing else; Osiris's point
stays under the program's; a point of one agent beats one of its model; with nothing set the lines
are the ones there were before."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from src.orchestrator import condense_points as cp
from src.orchestrator import context_lens as cl
from src.orchestrator import harness_process as hp


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv(hp.CONDENSE_ENV, raising=False)
    (tmp_path / ".claude").mkdir()
    return tmp_path


def _file(home: Path, content: Any) -> Path:
    path = home / ".claude" / "settings.json"
    path.write_text(content if isinstance(content, str) else json.dumps(content, indent=2))
    return path


def test_the_lines_with_nothing_set_are_the_old_ones() -> None:
    tokens, source = cl.point_for(cl.read_points(), "agent:a", "m", 1_000_000)
    assert (tokens, source) == (700_000, "default")
    assert cl.levels(tokens, 1_000_000) == {"ask": 60, "settle": 65, "compact": 70, "hard": 85}


def test_an_agent_beats_its_model_and_the_program_caps_both() -> None:
    pts = {"agent": {"a": 400_000}, "model": {"m": 600_000}, "program": {"m": 1_000_000}}
    assert cl.point_for(pts, "a", "m", 1_000_000)[0] == 400_000
    assert cl.point_for(pts, "b", "m", 1_000_000)[0] == 600_000
    capped = cl.point_for({"model": {"m": 990_000}, "program": {"m": 1_000_000}}, "b", "m", 1_000_000)
    assert capped[0] == 900_000 and "program" in capped[1]
    low = cl.levels(900_000, 1_000_000, 950_000)
    assert low["compact"] == 90 and low["compact"] < low["hard"] <= 94


def test_a_missing_or_broken_points_file_gives_the_default(_home: Path) -> None:
    assert cl.read_points() == {"agent": {}, "model": {}, "program": {}}
    path = cl.points_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json")
    assert cl.read_points()["model"] == {}


def test_the_settings_edit_changes_one_key_keeps_the_rest_and_the_old_file(_home: Path) -> None:
    path = _file(_home, {"theme": "dark", "modelSettings": {"m": {"autoCompactWindow": 1_000_000, "other": 1}, "n": {"x": 2}}, "z": [1]})
    path.chmod(0o640)
    got = hp.set_condense_window_of("m", 700_000)
    assert got["changed"] and got["before"] == 1_000_000 and got["after"] == 700_000
    now = json.loads(path.read_text())
    assert now["modelSettings"]["m"] == {"autoCompactWindow": 700_000, "other": 1}
    assert now["modelSettings"]["n"] == {"x": 2} and now["theme"] == "dark" and list(now) == ["theme", "modelSettings", "z"]
    assert (path.stat().st_mode & 0o777) == 0o640
    kept = path.with_name("settings.json.osiris-before")
    assert json.loads(kept.read_text())["modelSettings"]["m"]["autoCompactWindow"] == 1_000_000
    assert (kept.stat().st_mode & 0o777) == 0o600
    assert hp.set_condense_window_of("m", 700_000)["unchanged"] is True
    assert hp.undo_condense_window_of()["changed"] is True
    assert json.loads(path.read_text())["modelSettings"]["m"]["autoCompactWindow"] == 1_000_000
    assert not kept.exists() and hp.undo_condense_window_of()["changed"] is False


def test_a_file_that_is_not_json_is_never_touched_and_bad_values_are_refused(_home: Path) -> None:
    path = _file(_home, "{ nope")
    got = hp.set_condense_window_of("m", 700_000)
    assert got["changed"] is False and "not valid JSON" in got["why"] and path.read_text() == "{ nope"
    _file(_home, {})
    assert hp.set_condense_window_of("m", 50_000)["changed"] is False
    assert hp.set_condense_window_of("m", True)["changed"] is False  # type: ignore[arg-type]
    assert hp.set_condense_window_of("m", "auto")["changed"] is True
    assert hp.condense_window_of("m") == {"known": True, "tokens": "auto", "from": "model setting", "env": None, "env_wins": False, "why": ""}


def test_what_the_program_does_is_read_with_the_environment_noted(_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _file(_home, {"autoCompactWindow": 500_000, "modelSettings": {"m": {"autoCompactWindow": 800_000}}})
    assert hp.condense_window_of("m")["tokens"] == 800_000
    assert hp.condense_window_of("other")["from"] == "top-level setting"
    monkeypatch.setenv(hp.CONDENSE_ENV, "300000")
    assert hp.condense_window_of("m")["env_wins"] is True
    _file(_home, "")
    assert hp.condense_window_of("m")["from"] == "default"


async def _mount(pool: Any, agent: str, model: str) -> None:
    await pool.execute(
        "INSERT INTO agent_mounts (job_dir, cwd, project, agent_id, model, last_seen) VALUES ($1, '/w', 'osiris', $2, $3, now())",
        f"/home/x/.claude/jobs/{agent[-8:]}", agent, model)


async def test_a_point_is_set_checked_kept_and_written_for_the_hooks(actions: Any, _home: Path) -> None:
    _file(_home, {"modelSettings": {"claude-sonnet-5-5": {"autoCompactWindow": 1_000_000}}})
    await _mount(actions.pool, "agent:aaaa1111", "claude-sonnet-5-5")
    pool = actions.pool
    assert (await cp.set_point(pool, scope="model", key="claude-sonnet-5-5", tokens=50_000))["ok"] is False
    over = await cp.set_point(pool, scope="model", key="claude-sonnet-5-5", tokens=950_000)
    assert over["ok"] is False and "hand-over comes first" in over["detail"]
    ok = await cp.set_point(pool, scope="model", key="claude-sonnet-5-5", tokens=700_000)
    assert ok["ok"] and ok["detail"] == "Now 700k."
    mine = await cp.set_point(pool, scope="agent", key="agent:aaaa1111", tokens=300_000, held=640_000)
    assert mine["ok"] and "not now" in mine["detail"]
    pts = cl.read_points()
    assert pts["model"] == {"claude-sonnet-5-5": 700_000} and pts["agent"] == {"agent:aaaa1111": 300_000} and pts["program"] == {"claude-sonnet-5-5": 1_000_000}
    view = await cp.view(pool)
    row = view["models"][0]
    assert cp.the_line(row) == "Osiris condenses at 700k after a hand-over; the program by itself at 1M."
    assert (await cp.set_point(pool, scope="model", key="claude-sonnet-5-5", tokens="auto"))["ok"]
    assert cl.read_points()["model"] == {}


async def test_the_program_may_not_come_before_osiris_and_can_be_put_back(actions: Any, _home: Path) -> None:
    path = _file(_home, {"modelSettings": {"claude-sonnet-5-5": {"autoCompactWindow": 1_000_000}}})
    await _mount(actions.pool, "agent:aaaa1111", "claude-sonnet-5-5")
    pool = actions.pool
    refused = await cp.set_program_point(pool, model="claude-sonnet-5-5", tokens=500_000)
    assert refused["ok"] is False and "come first" in refused["detail"]
    done = await cp.set_program_point(pool, model="claude-sonnet-5-5", tokens=900_000)
    assert done["ok"] and json.loads(path.read_text())["modelSettings"]["claude-sonnet-5-5"]["autoCompactWindow"] == 900_000
    assert (await cp.undo_program_point(pool))["ok"] is True
    assert json.loads(path.read_text())["modelSettings"]["claude-sonnet-5-5"]["autoCompactWindow"] == 1_000_000


async def test_the_routes_answer_this_console_only(actions: Any, _home: Path) -> None:
    import httpx
    from src.api.app import create_app, get_pool

    _file(_home, {"modelSettings": {"claude-sonnet-5-5": {"autoCompactWindow": 1_000_000}}})
    await _mount(actions.pool, "agent:aaaa1111", "claude-sonnet-5-5")
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool

    async def call(method: str, path: str, host: str = "127.0.0.1", **kw: Any) -> Any:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 5)), base_url="http://127.0.0.1:8011") as c:
            return await c.request(method, path, **kw)

    listed = (await call("GET", "/condense/points")).json()
    assert [m["model"] for m in listed["models"]] == ["claude-sonnet-5-5"] and listed["models"][0]["osiris"] == 700_000
    assert (await call("POST", "/condense/points", json={"scope": "model", "key": "claude-sonnet-5-5", "tokens": 400_000})).json()["ok"] is True
    assert (await call("POST", "/condense/program", json={"model": "claude-sonnet-5-5", "tokens": 900_000})).json()["ok"] is True
    assert (await call("POST", "/condense/program/undo", json={})).json()["ok"] is True
    for method, path, kw in (("GET", "/condense/points", {}), ("POST", "/condense/points", {"json": {"key": "m", "tokens": 400_000}}),
                             ("POST", "/condense/program", {"json": {"model": "m", "tokens": 900_000}}), ("POST", "/condense/program/undo", {"json": {}})):
        assert (await call(method, path, host="10.0.0.9", **kw)).status_code == 403


def test_the_point_on_the_status_lines_scale_comes_from_the_session_itself() -> None:
    pts = {"session": {"abcd1234": 250_000}}
    # 250k tokens held, shown as 68%: a point of 250k is 68 on that scale, not 25
    assert cl.point_pct("abcd1234-0000", 250_000, 68, pts) == 68
    assert cl.point_pct("abcd1234-0000", 500_000, 68, {"session": {"abcd1234": 250_000}}) == 34
    for bad in (cl.point_pct("other000", 250_000, 68, pts), cl.point_pct("abcd1234", None, 68, pts),
                cl.point_pct("abcd1234", 250_000, 0, pts), cl.point_pct(None, 1, 1, pts),
                cl.point_pct("abcd1234", 1, 1, {"session": "broken"})):
        assert bad == 70
    assert cl.levels_at(70) == {"ask": 60, "settle": 65, "compact": 70, "hard": 85}
    assert cl.levels_at(90)["hard"] == 95 and cl.levels_at(30) == {"ask": 20, "settle": 25, "compact": 30, "hard": 85}


async def test_the_file_names_the_point_of_each_running_session(actions: Any, _home: Path) -> None:
    _file(_home, {"modelSettings": {"claude-sonnet-5-5": {"autoCompactWindow": 1_000_000}}})
    await _mount(actions.pool, "agent:aaaa1111", "claude-sonnet-5-5")
    await cp.refresh_file(actions.pool)
    assert cl.read_points_raw()["session"] == {}
    await cp.set_point(actions.pool, scope="agent", key="agent:aaaa1111", tokens=400_000)
    assert cl.read_points_raw()["session"] == {"aaaa1111": 400_000}


async def test_this_chat_shows_its_own_point_and_sets_it_by_its_session(actions: Any, _home: Path) -> None:
    _file(_home, {"modelSettings": {"claude-sonnet-5-5": {"autoCompactWindow": 1_000_000}}})
    await _mount(actions.pool, "agent:aaaa1111", "claude-sonnet-5-5")
    seen = await cp.chat_view(actions.pool, "aaaa1111-0000")
    assert seen["known"] and seen["tokens"] is None and seen["osiris"] == 700_000
    assert seen["line"] == "Osiris condenses at 700k after a hand-over; the program by itself at 1M."
    assert seen["choices"][0] == 100_000 and seen["choices"][-1] == 1_000_000
    assert (await cp.set_point(actions.pool, scope="chat", key="aaaa1111-0000", tokens=500_000))["ok"]
    assert (await cp.chat_view(actions.pool, "aaaa1111"))["tokens"] == 500_000
    assert (await cp.chat_view(actions.pool, "zzzzzzzz"))["known"] is False


from tests.node_page import NODE, js  # noqa: E402


@pytest.mark.skipif(NODE is None, reason="node not available in this environment")
def test_the_row_in_this_chat_says_where_it_condenses_and_stands_only_for_a_known_chat() -> None:
    def shown(expression: str) -> Any:
        return js("harness.js", f"(globalThis.netNow=()=>1, {expression})")

    ada = "{id:'j1',name:'Ada',can:['send']}"
    assert shown(f"h.dialRowHtml({ada})") == ""
    view = ("(h.DIAL.view.j1={known:true,tokens:500000,osiris:500000,choices:[200000,500000,1000000],"
            "line:'Osiris condenses at 500k after a hand-over; the program by itself at 1M.',"
            "per_model_note:'Only Osiris point can be this chat.',env_wins:false}, ")
    html = shown(view + f"h.dialRowHtml({ada}))")
    assert 'data-dial="set"' in html and '<option value="500000" selected>500k</option>' in html
    assert "Osiris condenses at 500k after a hand-over; the program by itself at 1M." in html
    assert "Automatic (500k)" in html and ">1M</option>" in html


def _transcript(path: Path, tokens: int) -> str:
    line = {"type": "assistant", "message": {"usage": {"input_tokens": 1, "cache_read_input_tokens": tokens - 1,
                                                       "cache_creation_input_tokens": 0, "output_tokens": 5}}}
    path.write_text(json.dumps(line) + "\n")
    return str(path)


def test_the_hook_takes_its_lines_from_the_dial_on_the_scale_of_the_status_line(_home: Path, tmp_path: Path) -> None:
    import scripts.osiris_hook as hook

    transcript = _transcript(tmp_path / "t.jsonl", 250_000)
    # nothing set: the lines there always were
    assert hook._levels("abcd1234-0000", transcript, 68) == {"ask": 60, "settle": 65, "compact": 70, "hard": 85}
    cl.points_path().parent.mkdir(parents=True, exist_ok=True)
    cl.points_path().write_text(json.dumps({"session": {"abcd1234": 125_000}}))
    # 250k held is shown as 68%, so a point of 125k is 34 on that scale
    assert hook._levels("abcd1234-0000", transcript, 68) == {"ask": 24, "settle": 29, "compact": 34, "hard": 85}
    assert hook._levels("other000-0000", transcript, 68)["compact"] == 70
    assert hook._levels("abcd1234-0000", transcript, None)["compact"] == 70
    assert hook._levels("abcd1234-0000", str(tmp_path / "missing"), 68)["compact"] == 70


@pytest.mark.skipif(NODE is None, reason="node not available in this environment")
def test_settings_shows_one_row_for_each_model_with_both_points() -> None:
    def shown(expression: str) -> Any:
        return js("settings.js", expression)

    assert shown("h.setDialHtml(null)") == "" and shown("h.setDialHtml({models: []})") == ""
    got = shown("h.setDialHtml({kept: true, models: [{model: 'm1', tokens: 500000, osiris: 500000, osiris_text: '500k', program: 1000000, program_text: '1M', maximum: 1000000, env_wins: false}, {model: 'm2', tokens: null, osiris: 140000, osiris_text: '140k', program: null, program_text: 'its own', maximum: 200000, env_wins: true}]})")
    assert 'data-dial-model="m1"' in got and '<option value="500000" selected>500k</option>' in got
    assert 'data-dial-prog="m1"' in got and 'data-dial-prog="m2"' not in got and "wins over its settings file" in got
    assert "Automatic (140k)" in got and 'data-set-do="dial-undo"' in got and "nothing is condensed by changing it" in got


def test_a_chat_with_a_point_gets_its_place_on_the_bar_and_others_nothing(_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.orchestrator import conversation

    transcript = Path(_transcript(tmp_path / "t.jsonl", 250_000))
    monkeypatch.setattr(conversation, "find_job", lambda sid: {"sessionId": sid})
    monkeypatch.setattr(conversation, "find_transcript", lambda state, *a, **k: transcript)
    cl.points_path().parent.mkdir(parents=True, exist_ok=True)
    cl.points_path().write_text(json.dumps({"session": {"abcd1234": 125_000}}))
    sessions: dict[str, Any] = {"abcd1234": {"status": {"context": 68}}, "ffff0000": {"status": {"context": 50}}, "eeee1111": {"status": None}}
    cp.marks_for(sessions)
    assert sessions["abcd1234"]["status"]["condense_mark"] == 34
    assert "condense_mark" not in sessions["ffff0000"]["status"] and sessions["eeee1111"]["status"] is None


@pytest.mark.skipif(NODE is None, reason="node not available in this environment")
def test_continue_from_here_stands_on_every_kind_of_message_not_only_on_named_answers() -> None:
    import subprocess

    from tests.node_page import STATIC

    script = (
        f"const hs=require({json.dumps(str(STATIC / 'harness.js'))}); const sd=require({json.dumps(str(STATIC / 'said.js'))});"
        "globalThis.harnessForkLinkHtml=hs.harnessForkLinkHtml; globalThis.harnessForkBoxHtml=hs.harnessForkBoxHtml;"
        "globalThis.TALK={job:'j1',about:{id:'j1',name:'Ada',can:['send']}};"
        "const mk=(kind,extra)=>Object.assign({id:'100.0',kind,at:'2026-12-29T06:00:00Z',text:'ok',to:'Ada',from:'Bo'},extra||{});"
        "process.stdout.write(JSON.stringify({sent:sd.saidHtml(mk('sent')),peer:sd.saidHtml(mk('peer',{text:'ok\\nmore words here'})),plain:sd.saidHtml(mk('plain'))}))")
    got = json.loads(subprocess.run([NODE or "node", "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    for kind in ("sent", "peer", "plain"):
        assert 'data-fork="open" data-at="100.0"' in got[kind], kind
