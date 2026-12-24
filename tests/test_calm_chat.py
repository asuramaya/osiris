# ruff: noqa: E501
"""The calmer chat: a stretch between two real messages is one quiet line, and what matters never folds."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from src.actions.core import Actions
from src.api import looked
from src.api.app import create_app

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node is not installed")


def _js(script: str) -> Any:
    assert _NODE is not None
    code = (f"const t=require({json.dumps(str(_STATIC / 'conversation.js'))});"
            f"globalThis.marked=require({json.dumps(str(_STATIC / 'vendor' / 'marked.min.js'))});"
            f"(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))")
    done = subprocess.run([_NODE, "-e", code], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


_ITEMS = """
const it=(id,kind,at,extra)=>Object.assign({id,kind,at:'2026-12-24T10:'+at+':00Z',who:kind==='operator'?'you':kind==='step'?'tool':'agent',text:kind+' text',tool:null},extra||{});
const step=(id,at,tool)=>it(id,'step',at,{tool:Object.assign({name:'Command',summary:'run it',ok:true,files:[],detail:''},tool||{})});
const items=[it('1','operator','00'),it('2','note','01'),step('3','02',{files:['/a.py']}),step('4','03',{test:{passed:61,failed:0}}),
  step('5','05',{ok:false}),it('6','automatic','06'),it('7','answer','07'),it('8','operator','08'),step('9','09'),it('10','note','10')];
"""


@needs_node
def test_everything_between_two_real_messages_is_one_line_with_only_proven_numbers() -> None:
    got = _js(_ITEMS + "const g=t.talkStretches(items.slice(0,7),false); return {kinds:g.map(x=>x.kind), line:t.talkStretchHtml(g[1],Date.now())};")
    assert got["kinds"] == ["say", "stretch", "say"]   # operator, one stretch, the answer
    line = got["line"]
    assert "Worked 5 min" in line and "3 steps" in line and "1 file changed" in line
    assert "tests passed (61)" in line and "1 failed" in line and "1 automatic message" in line
    assert "note text" not in line.split("</summary>")[0]


@needs_node
def test_nothing_is_guessed_no_tests_means_no_test_words_and_no_writes_means_no_files() -> None:
    line = _js(_ITEMS + "const g=t.talkStretches([step('a','00'),step('b','01')],false); return t.talkStretchHtml(g[0],Date.now());")
    assert "2 steps" in line and "file" not in line.split("</summary>")[0] and "test" not in line.split("</summary>")[0]


@needs_node
def test_working_words_show_only_while_the_turn_runs_and_the_line_says_what_it_does_now() -> None:
    got = _js(_ITEMS + "const g=t.talkStretches(items.slice(7),true); return t.talkStretchHtml(g[1],Date.now());")
    assert "Now: Command run it" in got and "note text" in got   # the note is shown while it works
    done = _js(_ITEMS + "const g=t.talkStretches(items.slice(7).concat([it('11','answer','11')]),false); return g.map(x=>x.kind)+'|'+t.talkStretchHtml(g[1],Date.now());")
    assert done.startswith("say,stretch,say|") and "talk-working" in done.split("</summary>")[1] and "Now:" not in done


@needs_node
def test_what_matters_is_never_folded_and_a_failure_or_question_stands_alone() -> None:
    got = _js(_ITEMS + "const x=[it('1','operator','00'),step('2','01'),it('3','question','02',{who:'tool',tool:{name:'Ask',summary:'Which one?',detail:'',ok:null}}),step('4','03'),it('5','failure','04')];"
              "return t.talkStretches(x,false).map(g=>g.kind);")
    assert got == ["say", "stretch", "say", "stretch", "say"]


@needs_node
def test_a_step_after_the_last_word_makes_it_a_note_as_items_stream_in() -> None:
    got = _js(_ITEMS + "const a=[it('1','operator','00'),it('2','answer','01')]; return t.talkMerge(a,[step('3','02')]).map(x=>x.kind);")
    assert got == ["operator", "note", "step"]


@needs_node
def test_the_new_since_line_goes_before_the_first_newer_item() -> None:
    got = _js(_ITEMS + "return [t.talkNewLine(items,'2026-12-24T10:06:30Z'), t.talkNewLine(items,'2026-12-24T11:00:00Z'), t.talkNewLine(items,null)];")
    assert got == [6, -1, -1]


@pytest_asyncio.fixture
async def client(actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(looked, "FILE", tmp_path / "looked.json")   # never the real home
    app = create_app(actions.pool)
    app.state.pool = actions.pool
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)),
                                 base_url="http://127.0.0.1",
                                 headers={"origin": "http://127.0.0.1", "sec-fetch-site": "same-origin"}) as c:
        yield c


async def test_where_you_last_looked_is_kept_per_session_on_the_console_computer(client: httpx.AsyncClient) -> None:
    assert (await client.get("/sessions/abc123/looked")).json() == {"at": None}
    done = await client.post("/sessions/abc123/looked", json={})
    assert done.status_code == 200
    assert (await client.get("/sessions/abc123/looked")).json()["at"] == done.json()["at"]
    assert (await client.get("/sessions/other/looked")).json() == {"at": None}
    assert (await client.get("/sessions/..%2Fx/looked")).status_code in (404, 422)
    foreign = await client.post("/sessions/abc123/looked", json={}, headers={"origin": "http://evil.example", "sec-fetch-site": "cross-site"})
    assert foreign.status_code == 403


def test_the_first_draw_waits_for_its_parts_a_failed_read_retries_and_a_phone_opens_on_the_list() -> None:
    talk = (_STATIC / "conversation.js").read_text()
    assert "function talkWhenReady()" in talk and "await talkWhenReady()" in talk
    assert "await talkRender(turn)" in talk and "This page could not be drawn" in talk   # one broken part never leaves it empty
    assert "Trying again in ' + wait + ' s." in talk.split("async function talkOpen(", 1)[1].split("async function talkOlder", 1)[0] or "Trying again in" in talk
    assert "a phone opens on the list" in talk
    details = (_STATIC / "details.js").read_text()
    assert "Trying again in ' + wait + ' s." in details and "Math.min(60, 2 * Math.pow(2" in details


def test_the_context_bar_spans_only_the_chat_and_the_percent_stands_in_the_header() -> None:
    talk = (_STATIC / "conversation.js").read_text()
    chat = talk.split('<div class="talk-chat">', 1)[1].split('<div id="talk-body"', 1)[0]
    assert 'id="talk-ctx"' in chat                                  # inside the chat column, not above the details
    assert "det-ctx-label" not in talk                              # no number inside the bar
    head = talk.split("function talkHeadHtml(", 1)[1].split("function talkBoxHtml(", 1)[0]
    assert "det-pct" in head and "'red' :" in head and "'amber' :" in head and "Generation ' + line.generation.number" in head


def test_the_lineage_filter_and_the_generation_number_are_wired_in() -> None:
    assert '<script src="/ui/lineage.js"></script>' in (_STATIC.parent / "static" / "index.html").read_text()
    details = (_STATIC / "details.js").read_text()
    assert "detFiltersOf(" in details and "lineageRows(st.data.lineage)" in details and "data-lineage-more" in details
