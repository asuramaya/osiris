"""The page side of the folded rows: what opens in place, the scopes, and the person's clicks."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(_NODE is None, reason="node is not installed")

NOTES = {"source": "notes", "id": "notes", "title": "2 notes to file", "folded": True,
         "children": [
             {"source": "note", "id": "proposal:aaa",
              "title": "File practice “Run tests” under the project osiris, because it was "
                       "written in nine threads.",
              "stands": "It stands for 3 more days.", "project": "osiris"},
             {"source": "note", "id": "proposal:bbb", "title": "<img src=x onerror=alert(1)>",
              "stands": "It stands for 1 more day.", "project": "monsterhouse"}]}
DUPS = {"source": "duplicates", "id": "duplicates", "title": "2 possible duplicates",
        "folded": True, "children": [
            {"source": "duplicate", "id": "7", "candidate": 7, "person": False, "project": None,
             "plain": "Both have almost the same name.",
             "a": {"id": "a1", "kind": "practice", "label": "Run tests"},
             "b": {"id": "b1", "kind": "practice", "label": "Run the tests"}},
            {"source": "duplicate", "id": "8", "candidate": 8, "person": True, "project": None,
             "plain": "Same name.", "a": {"id": "a2", "kind": "person", "label": "Ada"},
             "b": {"id": "b2", "kind": "person", "label": "A. Lovelace"}}]}
OTHER = {"source": "request", "id": "5", "title": "Which colour?"}


def js(expression: str, **given: Any) -> Any:
    assert _NODE is not None
    args = "".join(f"const {k}={json.dumps(v)};" for k, v in given.items())
    script = ("global.HOME_DATA=null;"
              f"const c=require({json.dumps(str(_STATIC / 'suggestions.js'))});{args}"
              f"process.stdout.write(JSON.stringify({expression}))")
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30,
                          check=True)
    return json.loads(done.stdout)


def test_the_folded_titles_count_in_plain_words() -> None:
    assert js("[c.sugFoldedTitle('notes',1),c.sugFoldedTitle('notes',14),"
              "c.sugFoldedTitle('duplicates',1),c.sugFoldedTitle('duplicates',3)]") == [
        "1 note to file", "14 notes to file", "1 possible duplicate", "3 possible duplicates"]


def test_the_scope_decides_which_folded_rows_and_how_many_children_remain() -> None:
    allrows = [OTHER, NOTES, DUPS]
    assert js("c.sugScoped(r,{kind:'global'})", r=allrows) == allrows
    proj = js("c.sugScoped(r,{kind:'project',id:'Osiris'})", r=allrows)
    assert [x["source"] for x in proj] == ["request", "notes"]       # no duplicate has a project
    assert proj[1]["title"] == "1 note to file" and len(proj[1]["children"]) == 1
    assert js("c.sugScoped(r,{kind:'project',id:'nothing'})", r=allrows) == [OTHER]
    assert js("c.sugScoped(r,{kind:'agent',id:'j'})", r=allrows) == [OTHER]


def test_a_note_opens_in_place_with_yes_no_later_and_ticking_and_its_words_are_escaped() -> None:
    html = js("c.sugLowerHtml({raw:n})", n=NOTES)
    for words in ("2 notes to file", "Select all", "File practice “Run tests” under the project "
                  "osiris", "It stands for 3 more days.", 'data-sug-one="yes:proposal:aaa"',
                  'data-sug-one="no:proposal:aaa"', 'data-sug-one="later:proposal:aaa"',
                  'data-sug-tick="proposal:bbb"', 'data-sug-bulk="yes"', 'data-sug-bulk="later"'):
        assert words in html, words
    assert "<img" not in html and "&lt;img" in html
    assert html.count("disabled") == 3                 # nothing ticked: the three bulk acts wait


def test_ticking_enables_the_bulk_acts_and_says_how_many() -> None:
    html = js("(()=>{c.sugLowerHtml({raw:n});c.SUG.ticked.add('proposal:aaa');"
              "c.SUG.ticked.add('proposal:bbb');return c.sugLowerHtml({raw:n})})()", n=NOTES)
    assert "disabled" not in html and "2 ticked" in html
    assert "data-sug-all checked" in html and 'data-sug-tick="proposal:aaa" checked' in html


def test_later_asks_when_and_a_no_offers_undo() -> None:
    asking = js("(()=>{c.sugLowerHtml({raw:n});c.SUG.laterFor=['proposal:aaa'];"
                "return c.sugLowerHtml({raw:n})})()", n=NOTES)
    for w in ("This evening", "Tomorrow morning", "Next week", "When it changes", "Not now"):
        assert w in asking
    said = js("(()=>{c.SUG.said={ok:true,text:'Left out 1.'};c.SUG.undo=['proposal:aaa'];"
              "return c.sugSaidHtml()})()")
    assert "Left out 1." in said and 'data-sug-undo="1"' in said and 'role="status"' in said
    assert js("(()=>{c.SUG.said={ok:false,text:'No.'};c.SUG.undo=[];return c.sugSaidHtml()})()"
              ).count("Undo") == 0


def test_a_duplicate_shows_both_records_in_words_and_never_offers_a_merge_for_people() -> None:
    html = js("c.sugLowerHtml({raw:d})", d=DUPS)
    assert "Run tests" in html and "Run the tests" in html and "practice" in html
    assert "Both have almost the same name." in html
    assert 'data-sug-same="7"' in html and 'data-sug-same="8"' in html       # Not the same
    assert 'data-sug-merge="a1:b1:7"' in html and "Compare and merge" in html
    assert 'data-sug-merge="a2:b2:8"' not in html                              # people: never
    assert "A person is never merged from here." in html
    assert 'id="det-merge"' in html                                            # merge.js lands here
    assert "Yes" not in html.replace("Yes files", "")                          # no Yes/No on pairs


def test_details_uses_the_three_hooks_and_the_script_is_loaded_before_it() -> None:
    details = (_STATIC / "details.js").read_text()
    assert "sugScoped(needs, scope)" in details and "sugLowerHtml(r)" in details
    assert "rank: n.folded ? 4" in details              # last in the list, never first
    page = (_STATIC / "index.html").read_text()
    assert page.index("/ui/suggestions.js") < page.index("/ui/details.js")


def test_what_was_said_in_one_list_does_not_follow_into_the_other() -> None:
    html = js("(()=>{c.sugLowerHtml({raw:n});"
              "c.SUG.said={ok:false,text:'That could not be done.'};"
              "c.SUG.ticked.add('proposal:aaa');return c.sugLowerHtml({raw:d})})()",
              n=NOTES, d=DUPS)
    assert "That could not be done." not in html
    again = js("(()=>{c.sugLowerHtml({raw:n});c.SUG.said={ok:true,text:'Filed 1.'};"
               "return c.sugLowerHtml({raw:n})})()", n=NOTES)
    assert "Filed 1." in again                         # the same list keeps its own answer
