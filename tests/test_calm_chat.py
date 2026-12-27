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
    done = subprocess.run([_NODE, "-e", code], capture_output=True, text=True, timeout=30, check=True,
                          cwd=_STATIC)
    return json.loads(done.stdout)


_ITEMS = """
const it=(id,kind,at,extra)=>Object.assign({id,kind,at:'2026-12-24T10:'+at+':00Z',who:kind==='operator'?'you':kind==='step'?'tool':'agent',text:kind+' text',tool:null},extra||{});
const step=(id,at,tool)=>it(id,'step',at,{tool:Object.assign({name:'Command',summary:'run it',ok:true,files:[],detail:''},tool||{})});
const items=[it('1','operator','00'),it('2','note','01'),step('3','02',{files:['/a.py']}),step('4','03',{test:{passed:61,failed:0}}),
  step('5','05',{ok:false}),it('6','automatic','06'),it('7','answer','07'),it('8','operator','08'),step('9','09'),it('10','note','10')];
"""


@needs_node
def test_words_and_steps_stand_in_the_order_they_happened_and_steps_between_two_texts_are_one_block() -> None:
    got = _js(_ITEMS + "const g=t.talkStretches(items.slice(0,7),false); return {kinds:g.map(x=>x.kind), ids:g.flatMap(x=>x.items.map(i=>i.id)), line:t.talkStretchHtml(g[2])};")
    assert got["kinds"] == ["say", "note", "stretch", "say"] and got["ids"] == ["1", "2", "3", "4", "5", "6", "7"]
    line = got["line"].split("</summary>")[0]
    assert "3 commands" in line and "1 file changed" in line and "4 min" in line
    assert "tests passed (61)" in line and "1 failed" in line and "1 automatic message" in line


@needs_node
def test_nothing_is_guessed_no_tests_means_no_test_words_and_no_writes_means_no_files() -> None:
    line = _js(_ITEMS + "const g=t.talkStretches([step('a','00'),step('b','01')],false); return t.talkStretchHtml(g[0]);").split("</summary>")[0]
    assert "2 commands" in line and "file" not in line and "test" not in line


_RUN = _ITEMS + """
const cmd=(id,at,ok,extra)=>step(id,at,Object.assign({ok:ok,ended:ok==null?null:'2026-12-24T10:'+at+':09Z',view:{kind:'command',command:'make '+id,output:ok==null?undefined:'out of '+id}},extra||{}));
const run=[it('1','operator','00'),it('2','note','01')].concat(Array.from({length:9},(_,n)=>cmd('c'+n,'0'+n,true)),[cmd('last','09',null)]);
"""


@needs_node
def test_while_a_block_runs_its_newest_step_is_open_and_older_ones_are_rows() -> None:
    html = _js(_RUN + "const g=t.talkStretches(run,true); return t.talkStretchHtml(g[2]);")
    assert 'class="talk-stretch live"' in html and "Before this: 4 commands" in html
    assert html.count('class="st now"') == 1 and "make last" in html and "running…" in html
    assert "out of c8" not in html                      # a closed step holds no body until it is opened
    # words follow: the same steps, at the same place, on one line
    done = _js(_RUN + "run[run.length-1]=cmd('last','09',true); const g=t.talkStretches(run.concat([it('n','note','10')]),true); return [g.map(x=>x.kind), t.talkStretchHtml(g[2])];")
    assert done[0] == ["say", "note", "stretch", "note"]
    assert done[1].startswith('<details class="talk-stretch"') and "10 commands" in done[1] and "st now" not in done[1]


@needs_node
def test_a_command_of_a_few_very_long_lines_is_shortened_and_a_file_being_read_is_one_row() -> None:
    long = _js("return require('./steps.js').stepsBodyHtml({tool:{ok:null,view:{kind:'command',command:['a'.repeat(500),'b'.repeat(500),'c'.repeat(500)].join('\\n')}}});")
    assert "Show all 3 lines" in long and long.index("st-rest") < long.index("bbb") and long.index("aaa") < long.index("st-rest")
    short = _js("return require('./steps.js').stepsBodyHtml({tool:{ok:null,view:{kind:'command',command:'a\\nb'}}});")
    assert "Show all" not in short
    row = _js(_RUN + "const g=t.talkStretches([it('1','operator','00'),step('r','01',{ok:null,view:{kind:'read',path:'/w/a.py'}})],true); return t.talkStretchHtml(g[1]);")
    assert "st now" not in row and row.count("/w/a.py") == 1


@needs_node
def test_one_line_at_the_end_says_it_is_working_and_nothing_does_when_it_is_not() -> None:
    got = _js(_RUN + "globalThis.netNow=()=>Date.parse('2026-12-24T10:15:00Z');"
              "const at=(state,items)=>t.talkWorkingLine({items,about:{state},sub:null},'Ada');"
              "return [at('working',run),at('idle',run),at('working',[it('1','operator','00'),it('q','question','01')])];")
    assert "Ada is working" in got[0] and 'data-since="2026-12-24T10:00:00Z"' in got[0] and got[1] == "" and got[2] == ""


@needs_node
def test_a_record_that_says_working_but_did_nothing_for_hours_says_when_it_last_did_something() -> None:
    got = _js(_RUN + "globalThis.homeAgo=(iso,now)=>Math.round((now-Date.parse(iso))/3600000)+' hours ago';"
              "const line=(now,aboutAt)=>{globalThis.netNow=()=>Date.parse(now); return t.talkWorkingLine({items:run,about:{state:'working',at:aboutAt},sub:null},'Metron');};"
              "return {hours:line('2026-12-24T13:25:00Z',null), fresh:line('2026-12-24T10:20:00Z',null), liveRecord:line('2026-12-24T13:25:00Z','2026-12-24T13:20:00Z')};")
    assert "Metron last did something 3 hours ago" in got["hours"] and "is working" not in got["hours"] and "st-tick" not in got["hours"]
    assert "Metron is working" in got["fresh"]                              # a few minutes without a new line is still work
    assert "Metron is working" in got["liveRecord"]                         # the session's own record moved a moment ago: it is at work


@needs_node
def test_a_result_is_laid_over_the_call_it_belongs_to() -> None:
    got = _js(_RUN + "const m=t.talkMerge([cmd('x','01',null)],[{id:'x',tool:{ok:true,view:{output:'done'}}}])[0].tool; return m;")
    assert got["view"] == {"kind": "command", "command": "make x", "output": "done"} and got["ok"] is True


@needs_node
def test_a_change_is_drawn_with_its_line_numbers_and_what_is_not_shown_is_said() -> None:
    html = _js("const s=require('./steps.js'); return s.stepsDiffHtml({path:'/home/x/code/app/<b>.py',added:1,removed:1,more:7,hunks:[{old:10,new:10,lines:[' same','-a < b','+a > b']}]});")
    assert 'data-line="11"' in html and "<b>" not in html and "a &lt; b" in html and "7 more lines" in html
    assert html.count('class="df-l add"') == 1 and html.count('class="df-l del"') == 1
    hidden = _js("const s=require('./steps.js'); return s.stepsDiffHtml({path:'/x/.env',added:2,removed:0,hunks:[],why:'Its name says it holds a key.'});")
    assert "not shown here" in hidden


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
    assert "Trying again in ' + wait + ' s." in details and "Math.min(10, 2 * Math.pow(2" in details


def test_the_memory_bar_is_the_bottom_edge_of_the_message_box_and_the_percent_stands_in_it() -> None:
    talk = (_STATIC / "conversation.js").read_text()
    foot = talk.split('<div id="talk-box"', 1)[1].split('<aside id="det-side"', 1)[0]
    assert foot.index('id="talk-tools"') < foot.index('id="talk-ctx"')   # inside the chat column, not under the details
    assert "det-ctx-label" not in talk                              # no number inside the bar
    tools = talk.split("function talkToolsHtml(", 1)[1].split("function talkBoxHtml(", 1)[0]
    head = talk.split("function talkHeadHtml(", 1)[1].split("function talkToolsHtml(", 1)[0]
    assert "'det-pct'" in tools and "'det-pct'" not in head
    assert "pctLevel(pct)" in talk and "lineageNumber(line.generation)" in head


def test_the_lineage_filter_and_the_generation_number_are_wired_in() -> None:
    assert '<script src="/ui/lineage.js"></script>' in (_STATIC.parent / "static" / "index.html").read_text()
    details = (_STATIC / "details.js").read_text()
    assert "lineageRows(st.data.lineage)" in details and "detLineageMore(" in (_STATIC / "side.js").read_text()
