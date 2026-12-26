# ruff: noqa: E501
"""The one search (src/ui/static/search.js): how names and words match, and how the groups are put
together. The page itself (keys, opening each hit, the phone screen) is tried in test_navigation_ui.py."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")


def _js(expression: str) -> Any:
    assert _NODE is not None
    script = (f"const s=require({json.dumps(str(_STATIC / 'search.js'))});"
              f"process.stdout.write(JSON.stringify({expression}))")
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_an_agent_is_found_by_a_few_letters_and_a_plain_piece_ranks_first() -> None:
    assert _js("s.searchName('Nebbercracker', 'neb')") == 0
    assert _js("s.searchName('Nebbercracker', 'crack')") == 1
    assert _js("s.searchName('Nebbercracker', 'nbc')") == 2
    assert _js("s.searchName('Nebbercracker', 'z')") == -1
    assert _js("s.searchName('Ada', 'x a')") == -1        # a stray letter never matches by luck
    assert _js("s.searchName('Ada', '')") == -1


@needs_node
def test_every_word_of_the_query_has_to_be_there() -> None:
    assert _js("s.searchHas('Backups at night, when idle', s.searchWords('backups NIGHT'))") is True
    assert _js("s.searchHas('Backups at night', s.searchWords('backups morning'))") is False
    assert _js("s.searchHas('anything', s.searchWords('   '))") is False


@needs_node
def test_a_hit_inside_a_line_shows_the_place_it_matched() -> None:
    long_line = "x" * 80 + " the zebra fence " + "y" * 80
    snip = _js(f"s.searchSnippet({json.dumps(long_line)}, ['zebra'], 60)")
    assert "zebra" in snip and snip.startswith("…") and snip.endswith("…") and len(snip) < 70


@needs_node
def test_mail_is_narrowed_to_the_open_scope() -> None:
    rows = [{"id": 1, "project": "a", "people": ["Ada"]}, {"id": 2, "project": "b", "people": ["Bo"]}]
    r = json.dumps(rows)
    assert len(_js(f"s.searchMailInScope({r}, {{kind: 'global'}})")) == 2
    assert [m["id"] for m in _js(f"s.searchMailInScope({r}, {{kind: 'project', id: 'b'}})")] == [2]
    assert [m["id"] for m in _js(f"s.searchMailInScope({r}, {{kind: 'agent', id: 'j', name: 'ada'}})")] == [1]


@needs_node
def test_the_server_group_leaves_out_mail_already_shown_and_orders_threads_open_first() -> None:
    found = {"threads": [{"id": "t1", "title": "Old", "state": "closed", "project": "p"},
                         {"id": "t2", "title": "Live", "state": "open", "project": "p"}],
             "decisions": [{"id": "d1", "title": "Keep logs", "project": "p"}],
             "messages": [{"id": 1, "text": "shown above", "people": []}, {"id": 2, "text": "new here", "people": []}]}
    got = _js(f"s.searchEverything({json.dumps(found)}, [{{mailId: 1}}]).map(i => [i.cat, i.label, i.hint])")
    assert [g[1] for g in got] == ["Live", "Old", "Keep logs", "new here"]
    assert {g[0] for g in got} == {"Everything"}
    assert got[0][2].startswith("Thread · open") and got[1][2].startswith("Thread · closed") and got[2][2].startswith("Decision")


def test_the_search_opens_no_stream_and_the_old_boxes_are_gone_from_the_source() -> None:
    assert "EventSource" not in (_STATIC / "search.js").read_text()
    assert 'id="mail-find"' not in (_STATIC / "mail.js").read_text() and "Find in messages" not in (_STATIC / "mail.js").read_text()
    assert "Find a setting" not in (_STATIC / "settings.js").read_text()
    for name in ("agentlist.js", "crew.js", "details.js"):
        assert "Find an agent" not in (_STATIC / name).read_text(), name
    page = (_STATIC / "index.html").read_text()
    assert page.count('<script src="/ui/search.js">') == 1 and "Search agents, work, mail, settings, commands" in page


@needs_node
def test_a_hit_in_a_helpers_lines_names_the_helper_as_the_page_reads_it() -> None:
    setup = ("global.TALK={job:'j1',project:null,about:{name:'Ada'},sub:{kind:'helper',id:'h9'},"
             "items:[{id:'4.1',who:'agent',text:'the zebra fence moved'}]};"
             "global.talkAddressHere=()=>({open:'agent:j1'});"
             "const calls=[]; global.openAddress=(a)=>{calls.push(a)};")
    got = _js(f"(()=>{{{setup}const r=s.searchInstant('zebra',null).open; r[0].run(); "
              "global.TALK.sub={kind:'shell',id:'c2'}; s.searchInstant('zebra',null).open[0].run(); "
              "global.TALK.sub=null; s.searchInstant('zebra',null).open[0].run(); return calls})()")
    assert [(c["open"], c["v"], c["at"], c["sub"]) for c in got] == [
        ("agent:j1", "chat", "4.1", "helper:h9"), ("agent:j1", "chat", "4.1", "shell:c2"),
        ("agent:j1", "chat", "4.1", None)]


@needs_node
def test_words_an_agent_sent_are_found_in_the_open_chat_and_a_step_is_still_a_step() -> None:
    got = _js("(()=>{global.TALK={job:'j1',project:null,about:{name:'Ada'},sub:null,items:["
              "{id:'t1',who:'tool',out:'sent',to:'Bo',text:'the zebra fence moved',tool:{name:'Send',summary:'a note'}},"
              "{id:'t2',who:'tool',text:'',tool:{name:'Run',summary:'count zebra'}}]};"
              "global.talkAddressHere=()=>({open:'agent:j1'});"
              "return s.searchInstant('zebra',null).open.map(r=>[r.label,r.hint])})()")
    assert [h for _, h in got] == ["A step", "Ada"] and "the zebra fence moved" in got[1][0]


@needs_node
def test_a_graph_hit_says_what_it_is_in_our_words() -> None:
    hits = [{"type": "Commit", "canonical": "commit:7cd078d16a85", "snippet": "Fix the fence\n\nbody"},
            {"type": "File", "canonical": "file:src/a/b.py", "snippet": "x"},
            {"type": "Decision", "canonical": "decision:ab12cd34", "snippet": "We keep logs"},
            {"type": "SoftwareProject", "canonical": "repo:osiris", "snippet": ""}]
    got = _js(f"{json.dumps(hits)}.map(h => s.searchGraphHit(h)).map(g => [g.label, g.kind])")
    assert got == [["Fix the fence", "Commit"], ["src/a/b.py", "File"], ["We keep logs", "Decision"],
                   ["osiris", "Project"]]
    assert _js("s.searchDate('2026-12-20T10:00:00Z')") != "" and _js("s.searchDate('nope')") == ""


@needs_node
def test_a_query_matches_on_every_word_in_any_order() -> None:
    text = "Keep weekly backups for"
    assert _js(f"s.searchHas({json.dumps(text)}, s.searchWords('weekly backups'))") is True
    assert _js(f"s.searchHas({json.dumps(text)}, s.searchWords('BACKUPS weekly'))") is True
    assert _js(f"s.searchHas({json.dumps(text)}, s.searchWords('weekly zzqq'))") is False


def test_a_hit_shows_its_title_and_never_the_search_markup() -> None:
    import json
    import shutil
    import subprocess
    from pathlib import Path

    import pytest

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    js = Path(__file__).resolve().parents[1] / "src/ui/static/search.js"
    hits = [{"type": "Decision", "canonical": "decision:ab12cd34", "label": "Keep all history",
             "label_source": "chain", "snippet": "into the <b>backup</b>, then"},
            {"type": "Commit", "canonical": "commit:7cd078d16a85", "label": "commit:7cd078d16a85",
             "label_source": "canonical", "snippet": "The <b>weekly</b> run"}]
    code = (f"const m = require({json.dumps(str(js))});"
            f"const rows = {json.dumps(hits + hits[1:])}.map(h => {{"
            "const g = m.searchGraphHit(h); return {label: g.label, hint: g.kind}; });"
            "console.log(JSON.stringify(rows.filter(m.searchOnce()).map(r => r.label)))")
    got = subprocess.run([node, "-e", code], capture_output=True, text=True, timeout=20, check=True)
    assert json.loads(got.stdout) == ["Keep all history", "The weekly run"]
