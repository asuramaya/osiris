"""The New agent and New project forms: previews write nothing, the writes are the same calls the
commands make (faked here, so no agent or project is ever created), refusals come back as the
server words them, and the routes answer only the console on this machine."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.api.app import create_app
from src.api.deps import get_pool
from src.orchestrator import create_forms


def test_the_agent_preview_names_both_folders_and_writes_nothing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(create_forms, "_home", lambda: tmp_path)
    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(tmp_path / ".osiris" / "seats"))
    plan = create_forms.plan_agent("Henry", None, "shellbiz")
    assert plan["ok"] and plan["folder"] == str(tmp_path / "code" / "henry")
    assert plan["identity_folder"] == str(tmp_path / ".osiris" / "seats" / "henry")
    assert "will be created" in plan["detail"] and "It is not started" in plan["detail"]
    assert list(tmp_path.iterdir()) == []  # a preview creates nothing
    (tmp_path / "code" / "henry").mkdir(parents=True)
    assert "already exists and will be used as it is" in create_forms.plan_agent(
        "henry", None, None)["detail"]
    named = create_forms.plan_agent("henry", "~/elsewhere/thing", None)
    assert named["folder"].endswith("elsewhere/thing")


@pytest.mark.parametrize("handle", ["", "  ", "9lives", "a b", "../up", "x" * 40])
def test_a_bad_agent_name_is_refused_before_the_button(handle: str) -> None:
    out = create_forms.plan_agent(handle, None, None)
    assert out["ok"] is False and out["detail"]


async def test_creating_an_agent_calls_the_same_write_and_shows_its_refusal(
        actions: Actions) -> None:
    seen: list[dict[str, Any]] = []

    async def fake(_actions: Any, **kw: Any) -> dict[str, Any]:
        seen.append(kw)
        return {"error": "'Henry' names a Person record (x), not a seat."}

    out = await create_forms.create_agent(actions.pool, "Henry", None, "shellbiz", found=fake)
    assert out == {"ok": False, "detail": "'Henry' names a Person record (x), not a seat."}
    assert seen[0]["handle"] == "Henry" and seen[0]["actor"] == "console"
    assert seen[0]["project"] == "shellbiz"

    async def good(_a: Any, **kw: Any) -> dict[str, Any]:
        return {"seat_minted": True, "handle": "henry", "seat_id": "s", "project": None}

    done = await create_forms.create_agent(actions.pool, "Henry", None, None, found=good)
    assert done["ok"] and "Added agent Henry" in done["detail"]
    assert "Start it from the list" in done["detail"]


def test_the_project_preview_says_no_folder_and_refuses_bad_input() -> None:
    plan = create_forms.plan_project("newthing", "a standalone repo")
    assert plan["ok"] and plan["folder"] is None and "No folder is created" in plan["detail"]
    assert create_forms.plan_project("", "why")["ok"] is False
    assert "why" in create_forms.plan_project("x", "  ")["detail"]
    refused = create_forms.plan_project("../etc", "because")
    assert refused["ok"] is False and refused["detail"]


async def test_creating_a_project_calls_the_same_write_and_shows_its_refusal(
        actions: Actions) -> None:
    async def refuse(_a: Any, **kw: Any) -> dict[str, Any]:
        return {"error": "a project named 'newthing' already exists (case-insensitive)"}

    out = await create_forms.create_project_form(actions.pool, "newthing", "why", declare=refuse)
    assert out == {"ok": False,
                   "detail": "a project named 'newthing' already exists (case-insensitive)"}
    calls: list[dict[str, Any]] = []

    async def ok(_a: Any, **kw: Any) -> dict[str, Any]:
        calls.append(kw)
        return {"project": "newthing"}

    done = await create_forms.create_project_form(actions.pool, " newthing ", " why ", declare=ok)
    assert done["ok"] and calls == [{"name": "newthing", "because": "why", "actor": "console"}]


async def test_the_routes_answer_only_the_console_on_this_machine(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    made: list[str] = []

    async def fake_agent(
            pool: Any, handle: str, path: Any, project: Any, **kw: Any) -> dict[str, Any]:
        made.append(handle)
        return {"ok": True, "detail": "Added."}

    monkeypatch.setattr("src.orchestrator.create_forms.create_agent", fake_agent)
    typed = {"content-type": "application/json"}

    async def post(path: str, body: dict[str, Any], host: str = "127.0.0.1",
                   **headers: str) -> httpx.Response:
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=(host, 5)),
                base_url="http://127.0.0.1:8011") as c:
            return await c.post(path, content=json.dumps(body), headers={**typed, **headers})

    assert (await post("/home/new/agent", {"name": "Henry"})).status_code == 200
    assert (await post("/home/new/agent", {"name": "Henry"}, host="10.0.0.9")).status_code == 403
    assert (await post("/home/new/agent", {"name": "Henry"},
                       origin="https://evil.example")).status_code == 403
    assert (await post("/home/new/agent", {"name": "Henry"},
                       **{"content-type": "text/plain"})).status_code in (403, 422)
    assert made == ["Henry"]
    for path, body in (("/home/new/agent/preview", {"name": "Henry"}),
                       ("/home/new/project/preview", {"name": "x", "because": "y"})):
        assert (await post(path, body)).json()["ok"] is True
        assert (await post(path, body, host="10.0.0.9")).status_code == 403


_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"


def _node(script: str) -> Any:
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30,
                          check=True, cwd=_STATIC)
    return json.loads(done.stdout)


def test_the_forms_show_the_folder_before_the_button_and_the_server_refusal_as_said() -> None:
    out = _node("""
const f=require('./newforms.js');
const w=(s)=>JSON.stringify(s);
process.stdout.write(JSON.stringify({
  agent:f.newFormHtml('agent'), project:f.newFormHtml('project'),
  ok:f.newFormPlanHtml({ok:true,folder:'/h/code/henry',detail:'This adds an agent.'}),
  no:f.newFormPlanHtml({ok:false,detail:"'x' names a Person record <b>"}),
  why:f.newFormPlanHtml({ok:false,detail:'Say why this project is being added, in a sentence.'}),
  body:f.newFormBody('agent',{name:'henry',folder:'',project:''}),
  pbody:f.newFormBody('project',{name:'n',because:'b'}),
  nobody:f.newFormBody('project',{name:'n',because:'  '})}));
""")
    assert "Add agent" in out["agent"] and 'disabled>Add agent' in out["agent"]  # off until a plan
    assert out["agent"].index("newform-plan") < out["agent"].index("newform-go")
    # the page writes the reason the server's rule asks for
    assert out["nobody"] == {"name": "n", "because": "Added from the console"}
    # a missing reason is said quietly, not as a refusal
    assert "bad" not in out["why"] and "Say why this project" in out["why"]
    assert "Folder it will create" in out["ok"] and "/h/code/henry" in out["ok"]
    assert "home-result bad" in out["no"] and "&lt;b&gt;" in out["no"]  # the words, escaped
    assert out["body"] == {"name": "henry", "folder": None, "project": None}
    assert out["pbody"] == {"name": "n", "because": "b"}
    assert "Why add it" in out["project"]


def test_the_list_offers_both_forms_and_the_page_loads_the_script() -> None:
    # the "+" menu of the agent list (agentlist.js) opens both
    bar = (_STATIC / "agentlist.js").read_text()
    assert 'data-newform-open="agent">New agent' in bar
    assert 'data-newform-open="project">New project' in bar
    assert '<script src="/ui/newforms.js"></script>' in (_STATIC / "index.html").read_text()


async def test_a_real_new_agent_gets_the_folder_shown_and_a_taken_name_is_refused(
        actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(tmp_path / "seats"))
    plan = await create_forms.check_agent(actions.pool, "Scout", None, None)
    assert plan["ok"] and not Path(plan["folder"]).exists()
    done = await create_forms.create_agent(actions.pool, "Scout", None, None)
    assert done["ok"] and done["folder"] == plan["folder"] and Path(plan["folder"]).is_dir()
    assert Path(plan["identity_folder"]).is_dir()

    async def never(*a: Any, **kw: Any) -> dict[str, Any]:
        raise AssertionError("an agent that exists is never changed by this form")

    again = await create_forms.create_agent(actions.pool, "scout", "/tmp/other", None, found=never)
    assert again == {"ok": False, "detail": "There is already an agent with that name."}


@pytest.mark.parametrize("folder", ["scout", "./scout", "~/code/../../x"])
def test_a_work_folder_is_given_in_full(folder: str) -> None:
    assert "in full" in create_forms.plan_agent("scout", folder, None)["detail"]
