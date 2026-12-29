# ruff: noqa: E501
"""The story page (story.js): a thing asked, answered after how long, changed, with the conversation then beside it; a part nothing
records is said plainly; a thing of another kind has the same place; and what opens it stands in the lists."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")
_PRE = """global.homeText=s=>String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/"/g,'&quot;');
global.homeAgo=(iso)=>'2 hours ago'; const s=require(@@);"""


def _run(script: str) -> Any:
    assert _NODE is not None
    pre = _PRE.replace("@@", json.dumps(str(_STATIC / "story.js")))
    done = subprocess.run([_NODE, "-e", f"{pre}(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"],
                          capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 0, done.stderr[-600:]
    return json.loads(done.stdout)


@needs_node
def test_a_story_says_asked_answered_after_how_long_changed_and_shows_the_conversation_then() -> None:
    got = _run("""
      const d={ref:'message:2',kind:'mail',project:'shed',asked:{kind:'mail',ref:'message:1',who:'agent:b-i',name:'Bo',at:'2026-12-20T10:00:00Z',text:'Please make the lamp bright.'},
        answered:{kind:'reply',ref:'message:2',who:'agent:a-i',name:'Ada',at:'2026-12-20T10:40:00Z',text:'Done in aaaa.'},
        changed:[{hash:'aaaaaaaa',title:'Make the lamp bright',by_name:'Ada',files:[{status:'M',path:'src/lamp.py'}],files_n:1},{hash:'bbbbbbbb',title:'Tidy the yard',files:null,files_n:3}],
        took:{ask_to_answer_s:2400},around:{agent:'agent:a-i',name:'Ada',before:[{ref:'message:0',words:'Looked at the wiring',at:'2026-12-20T09:00:00Z'}],after:[]},
        exchange:[{ref:'message:1',who:'agent:b-i',at:'2026-12-20T10:00:00Z',text:'Please make the lamp bright.'},{ref:'message:2',who:'agent:a-i',at:'2026-12-20T10:40:00Z',text:'Done in aaaa.'}]};
      return {html:s.storyHtml(d), long:[s.storyLong(2400),s.storyLong(9000),s.storyLong(200000)]};""")
    html = got["html"]
    assert "Asked" in html and "Bo" in html and "Please make the lamp bright." in html
    assert "Answered" in html and "40 min later" in html and "Changed" in html and "Make the lamp bright" in html and "3 files changed" in html
    assert 'sty-fn">lamp.py<' in html and 'sty-fd">src<' in html and ">edited<" in html and "M src/lamp.py" not in html     # name first, folder quiet behind it, a word for the mark
    assert "2 hours ago \u00b7 " in html                                                             # the clock and the day beside the "ago"
    assert html.index("Asked") < html.index("Answered") < html.index("Changed") and "sty-cols" in html
    assert "The mails then" in html and html.count("sty-say") >= 2 and 'data-story="message:0"' in html and "Before this, Ada" in html
    assert got["long"] == ["40 min", "3 h", "2 days"]


@needs_node
def test_a_part_nothing_records_is_said_plainly_and_never_filled_with_a_guess() -> None:
    got = _run("""
      const bare={ref:'decision:x',kind:'decision',project:null,asked:null,answered:{kind:'decision',ref:'decision:x',who:'agent:a-i',text:'Use the felt.',why:''},changed:[],took:{},around:null,exchange:null};
      return {bare:s.storyHtml(bare), none:s.storyHtml({ref:'thread:y',kind:'work item',asked:{who:'agent:a',text:'Do it'},answered:null,changed:[],exchange:null})};""")
    assert "Nothing recorded shows who asked for this." in got["bare"] and "Nothing recorded shows a change or a reason." in got["bare"]
    assert "No conversation is recorded" not in got["bare"] and "sty-alone" in got["bare"] and "sty-side" not in got["bare"] and "after" not in got["bare"].split("Decided")[1][:12]
    assert "Nothing recorded shows that this was answered." in got["none"]


@needs_node
def test_a_thing_of_another_kind_has_the_same_place_with_what_is_known_and_what_is_not() -> None:
    got = _run("""
      const full={ref:'ref:g',kind:'reference',project:'shed',thing:{title:'How to mend a roof',text:'Beams first.',fields:[{label:'from',value:'the yard office'}],made_by:'ref:yard',made_by_name:'Yard',made_at:'2026-12-20T10:00:00Z',changed_at:'2026-12-21T10:00:00Z'},
        links:[{direction:'out',type:'informs',n:2,words:'informs: 2 decisions',kinds:[{kind:'Decision',n:2}],sampled:false,last:'2026-12-20T10:00:00Z',examples:[{ref:'decision:aa',kind:'Decision',text:'Use felt',at:'2026-12-20T10:00:00Z'}]},
               {direction:'in',type:'cites',n:412,words:'cited by: 412 people',kinds:[{kind:'Person',n:300},{kind:'Agent',n:112}],sampled:true,last:'2026-12-20T10:00:00Z',examples:[]}],links_total:414};
      const empty={ref:'blindspot:z',kind:'blind spot',thing:{title:'z',text:null,fields:[],made_by:null,made_at:null,changed_at:null},links:[],links_total:0};
      return {full:s.storyHtml(full), empty:s.storyHtml(empty)};""")
    assert "How to mend a roof" in got["full"] and "Beams first." in got["full"] and "Made by Yard" in got["full"] and "ref:yard" not in got["full"] and "the yard office" in got["full"]
    assert 'data-story="decision:aa"' in got["full"] and "used by 2 decisions" in got["full"] and "informs" not in got["full"]
    assert "cited by 412: about 300 people, 112 agents" in got["full"] and "Person" not in got["full"] and "Agent" not in got["full"]
    assert "Linked with (414)" in got["full"] and "Last changed" in got["full"]
    assert "Nothing written is recorded for this." in got["empty"] and "Nothing recorded shows who made this" in got["empty"]
    assert "Nothing is recorded as linked with this." in got["empty"]


def test_what_opens_a_story_stands_in_the_lists_and_the_look_has_no_bar_and_no_small_text() -> None:
    page = (_STATIC / "projectpage.js").read_text()
    assert 'data-story="message:' in page
    assert 'data-story="' in (_STATIC / "console.js").read_text() and 'data-story="' in (_STATIC / "side.js").read_text()
    index = (_STATIC / "index.html").read_text()
    assert '<script src="/ui/story.js"></script>' in index and '/ui/story.css' in index
    css = (_STATIC / "story.css").read_text()
    import re
    assert not re.search(r"border-left:\s*[2-9]px", css) and "inset 3px" not in css                  # only a thin grey divider, no bar
    assert "font-size: 10px" not in css and "font-size: 9px" not in css
    assert not re.search(r"\d+ more\b", (_STATIC / "story.js").read_text())


@needs_node
def test_the_story_is_called_by_its_commits_title_or_its_decision_or_what_was_asked_and_a_long_text_opens_on_a_press() -> None:
    got = _run("""
      const long='word '.repeat(150);
      return {commit:s.storyTitle({kind:'commit',changed:[{title:'Make the lamp bright'}],answered:{text:'two hashes on the lamp.'}}),
              decision:s.storyTitle({kind:'decision',answered:{text:'Use felt on the north shed. More.'}}),
              mail:s.storyTitle({kind:'mail',asked:{text:'Bo: please look at the roof.\\nMore words.'}}),
              thing:s.storyTitle({thing:{title:'A roof'},ref:'x'}), card:s.storyCard({who:'agent:a',text:long},'none')};""")
    assert got["commit"] == "Make the lamp bright" and got["decision"].startswith("Use felt on the north shed") and "please look at the roof" in got["mail"] and got["thing"] == "A roof"
    assert 'sty-clamp' in got["card"] and "data-story-all" in got["card"] and "Read all" in got["card"]


@needs_node
def test_files_are_a_name_with_a_quiet_folder_more_than_eight_fold_by_folder_and_a_press_opens_the_change() -> None:
    got = _run("""
      const f=(p,st)=>({path:p,status:st||'M'}), few=[f('src/ui/static/story.js'),f('tests/test_story_page.py','A')];
      const many=[]; for(let i=0;i<6;i++) many.push(f('src/ui/static/part'+i+'.js')); for(let i=0;i<4;i++) many.push(f('tests/t'+i+'.py','A'));
      return {few:s.storyFiles(few,'abcd1234','job1'), many:s.storyFiles(many,'abcd1234','job1'), none:s.storyFiles(few,'abcd1234',''),
              mid:[s.storyMid('src/ui/static/very/long/folder/of/the/yard/office',24), s.storyMid('src/ui',24)]};""")
    assert got["few"].count("<button") == 2 and 'data-story-file="src/ui/static/story.js"' in got["few"] and 'data-story-commit="abcd1234"' in got["few"]
    assert got["few"].index('sty-fn">story.js') < got["few"].index('sty-fd">src/ui/static') and ">new<" in got["few"] and 'title="This file was added"' in got["few"]
    assert got["many"].count("<details") == 2 and "6 files" in got["many"] and "4 files" in got["many"]
    assert "<button" not in got["none"]                                                                # without the agent's place nothing is offered that cannot open
    assert got["mid"][1] == "src/ui" and "\u2026" in got["mid"][0] and len(got["mid"][0]) <= 24 and got["mid"][0].startswith("src/")


@needs_node
def test_the_kinds_have_their_plain_names_and_the_same_agents_neighbours_are_one_step_away() -> None:
    got = _run("""
      const d={ref:'decision:x',kind:'decision',asked:null,answered:{kind:'decision',who:'agent:a',text:'Use felt.'},changed:[],
        around:{agent:'agent:a',name:'Ada',before:[{ref:'message:1',words:'a'},{ref:'decision:near',words:'b'}],after:[{ref:'message:9',words:'c'},{ref:'message:10',words:'d'}]}};
      return {names:[s.storyKindName('Person',300),s.storyKindName('SoftwareProject',1),s.storyKindName('BlindSpot',2),s.storyKindName('Odd',1)],
              near:s.storyNeighbours(d), none:s.storyNeighbours({}), html:s.storyHtml(d), clock:s.storyClock('2026-12-20T10:40:00Z')};""")
    assert got["names"] == ["people", "project", "blind spots", "odd"]
    assert got["near"] == {"prev": "decision:near", "next": "message:9"} and got["none"] == {}
    assert 'data-story="decision:near"' in got["html"] and 'data-story="message:9"' in got["html"]
    assert got["clock"] and ":" in got["clock"]


def test_the_moment_is_drawn_by_the_chat_and_opens_in_the_chat() -> None:
    js = (_STATIC / "story.js").read_text()
    assert "talkGroups(" in js and "talkGroupHtml(" in js and "Open in the chat" in js and "openAddress(" in js and "sty-here" in js
    assert "ArrowLeft" in js and "ArrowRight" in js and "fileOpen(" in js
    assert "var(--panel2)" in (_STATIC / "story.css").read_text()


@needs_node
def test_the_bold_line_is_the_servers_own_the_reason_stands_once_and_a_moment_not_yet_known_says_nothing() -> None:
    got = _run("""
      const d={ref:'decision:x',kind:'decision',asked:{who:'agent:b',at:'2026-12-20T10:00:00Z',text:'Please look at the roof. It leaks.',line:'Please look at the roof'},
        answered:{kind:'decision',who:'agent:a',text:'Use felt.',why:'It is cheapest.',line:'Use felt'},changed:[],took:{},exchange:[{ref:'message:1',who:'agent:b',text:'x'}],moment:null,moment_pending:true};
      const own={ref:'decision:y',kind:'decision',asked:{who:'agent:b',text:'very good, above all the cross'},answered:{kind:'decision',text:'Use felt.'},changed:[],exchange:[]};
      const md=s.storyTitle({ref:'reference:r',kind:'reference',thing:{title:'# Notion \u2014 views The model **behind** it',text:'x',fields:[{label:'name',value:'Notion \u2014 databases & views'}]}});
      return {pending:s.storyHtml(d), own:s.storyHtml(own), md, path:s.storyTitle({ref:'file:x',thing:{title:'.github/ISSUE_TEMPLATE/bug_report.md',fields:[]}})};""")
    assert got["pending"].count("It is cheapest.") == 1 and "<h4>Changed</h4>" not in got["pending"]                  # the reason once, in its card
    assert 'class="sty-line">Please look at the roof<' in got["pending"] and "It leaks." in got["pending"]            # the line in bold, then the rest: the same words are not said twice
    assert got["pending"].count("Please look at the roof") == 1
    assert "data-moment-wait" in got["pending"] and "The mails then" not in got["pending"] and "Opening the conversation" not in got["pending"] and "No conversation is recorded" not in got["pending"]
    assert "sty-line" not in got["own"] and "Nobody is named" in got["own"]                                           # no line of its own where the server sent none
    assert got["path"] == ".github/ISSUE_TEMPLATE/bug_report.md"                                                    # underscores of a name stay
    assert got["md"] == "Notion \u2014 databases & views" and "#" not in got["md"] and "**" not in got["md"]


def test_the_conversation_at_the_side_stands_in_one_column() -> None:
    css = (_STATIC / "story.css").read_text()
    assert ".talk.sty-talk { display: block;" in css


@needs_node
def test_before_and_after_leave_what_a_machine_wrote_and_take_the_nearest_real_thing() -> None:
    got = _run("""
      const d={ref:'decision:x',kind:'decision',around:{agent:'agent:a',name:'Ada',
        before:[{kind:'mail',ref:'message:1',words:'Looked at the wiring'},{kind:'mail',ref:'message:2',words:'Ada just compaction, new generation agent:a-g9. the daemon'}],
        after:[{kind:'mail',ref:'message:3',words:'stopping; assignment finished'},{kind:'decision',ref:'decision:n',words:'Use felt'},{kind:'mail',ref:'message:4',words:'Checked the lamp'}]}};
      return {near:s.storyNeighbours(d), html:s.storyAround(d.around), only:s.storyAround({agent:'a',before:[{kind:'mail',ref:'m:1',words:'just compaction'}],after:[]})};""")
    assert got["near"] == {"prev": "message:1", "next": "decision:n"}
    assert "Looked at the wiring" in got["html"] and "Use felt" in got["html"] and "compaction" not in got["html"] and "stopping" not in got["html"]
    assert got["only"] == ""


def test_the_map_names_open_the_story_without_a_button_and_the_moment_stands_out_without_a_bar() -> None:
    console = (_STATIC / "console.js").read_text()
    assert 'class="sty-name" data-story=' in console and 'class="sty-open"' not in console
    css = (_STATIC / "story.css").read_text()
    assert ".sty-turn.sty-here { background: var(--panel2); box-shadow: 0 0 0 1px var(--border2); }" in css and ".talk.sty-talk { display: block;" in css
    assert "x.open = true" in (_STATIC / "story.js").read_text()


@needs_node
def test_a_commit_only_named_in_the_words_stands_apart_from_what_changed() -> None:
    got = _run("""
      const d={ref:'message:2',kind:'mail',project:'shed',asked:{kind:'mail',ref:'message:1',who:'agent:b-i',name:'Bo',text:'Look.'},asked_by:null,answered:null,changed:[],
        names:[{hash:'aaaaaaaa',title:'Make the lamp bright',by_name:'Ada',at:'2026-12-20T10:00:00Z'},{hash:'bbbbbbbb',title:'Not in yet',from_git:true}],took:{},around:null,exchange:[]};
      const w=Object.assign({},d,{names:[],asked_by:{ref:'message:1',relation:'made while working on'}});
      return {named:s.storyHtml(d), while_:s.storyHtml(w)};""")
    assert "Named in the words" in got["named"] and 'data-story="aaaaaaaa"' in got["named"] and "Ada, 2 hours ago" in got["named"]
    assert "Not in yet" in got["named"] and "bbbbbbbb" not in got["named"]      # no story to open, so no button
    assert "<h4>Changed</h4>" not in got["named"]
    assert "Made while working on" in got["while_"] and "<h4>Asked</h4>" not in got["while_"]


@needs_node
def test_a_commit_is_named_as_one_the_mails_have_names_and_the_head_takes_the_servers_line() -> None:
    got = _run("""
      const d={ref:'decision:x',kind:'decision',asked:null,answered:{kind:'decision',who:'agent:a',text:'STATE OF THE BOARD, ada, 2026-12-26 about 23:25 local, replaces a510fbfc.',line:'State of the work: replaced by a newer one'},
        changed:[{hash:'aaaaaaaa',title:'Make the lamp bright',files:null,files_n:2}],
        exchange:[{ref:'message:1',who:'agent:aa11bb22-g85',name:'Ada',text:'Hello',at:'2026-12-20T10:00:00Z'},{ref:'message:2',who:'cron:undelivered',name:'a notice of the system',text:'Not delivered',at:'2026-12-20T10:01:00Z'}]};
      return {head:s.storyTitle(d), html:s.storyHtml(d)};""")
    assert got["head"] == "State of the work: replaced by a newer one"
    assert "Commit aaaaaaaa" in got["html"] and "<b>Ada " in got["html"] and "a notice of the system" in got["html"] and "aa11bb22" not in got["html"]


def test_asked_and_answered_stand_on_one_soft_ground_and_the_marks_of_a_file_are_twelve_pixels() -> None:
    css = (_STATIC / "story.css").read_text()
    assert ".sty-say.at { background: var(--chip); }" in css and "outline: 2px solid var(--blue)" not in css
    assert ".sty-fm { flex: none; width: 56px; font-size: 12px; color: var(--text); }" in css


@needs_node
def test_a_question_that_says_what_is_recommended_and_what_changes_shows_both_under_it() -> None:
    got = _run("""
      const ask='Which drive should the photos go to? Recommended: the big one, it has room. What changes: the photos move tonight and the small drive is free.';
      const a=s.storyAdvice(ask), none=s.storyAdvice('Which drive should the photos go to?'), one=s.storyAdvice('Which drive? What changes: nothing is moved.');
      const html=s.storyCard({text:ask,who:'Ada',at:'2026-12-23T12:00:00+00:00'},'none');
      const plain=s.storyCard({text:'Which drive should the photos go to?',who:'Ada'},'none');
      return {a,none,one,html,plain};""")
    assert got["a"] == {"ask": "Which drive should the photos go to?", "recommended": "the big one, it has room.",
                        "changes": "the photos move tonight and the small drive is free."}
    assert got["none"]["recommended"] == "" and got["none"]["changes"] == "" and got["none"]["ask"].startswith("Which drive")
    assert got["one"]["changes"] == "nothing is moved." and got["one"]["recommended"] == ""
    assert got["html"].count('class="sty-advice"') == 2 and "<b>Recommended</b>" in got["html"] and "<b>What changes</b>" in got["html"]
    assert "Recommended:" not in got["html"] and "sty-advice" not in got["plain"]     # said once, under the question
