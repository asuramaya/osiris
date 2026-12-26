# ruff: noqa: E501
"""The Global page and a project's page (overview.js): what counts as a question, the plain sentences made from
real counts, one question at a time that is never drawn away from under a half-typed answer, and the layout that
puts the page in the middle with Details beside it."""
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

_PRE = """
global.homeText=s=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/"/g,'&quot;');
global.homeAgo=(iso)=>'1 day ago'; global.pctHtml=(p,c)=>'<span class="pct '+(c||'')+'">'+p+'%</span>';
const o=require(@@);
const need=(source,id,title,project,extra)=>Object.assign({source,id,title,project,who:'Ada',since:'2026-12-20T00:00:00Z',acts:['answer'],label:'Waiting on you'},extra||{});
"""


def _run(script: str) -> Any:
    assert _NODE is not None
    pre = _PRE.replace("@@", json.dumps(str(_STATIC / "overview.js")))
    done = subprocess.run([_NODE, "-e", f"{pre}(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"],
                          capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_only_what_an_agent_asked_is_a_question() -> None:
    got = _run("""
      const items=[
        need('session','s1','Ra needs your input','osiris',{session:'s1',acts:['send']}),
        need('request','5','A mailed request','osiris'),
        need('thread','t1','Waiting on you','monsterhouse'),
        need('thread','t2','Yours only because nobody else owns it','osiris',{default_owner:true}),
        need('notes','n','4 notes to file','osiris',{folded:true}),
        need('duplicates','d','63 possible duplicates','osiris',{folded:true}),
        need('failure','f1','A job failed','osiris',{acts:[]}),
      ];
      const all=o.ovQuestions(items,{kind:'global'}), here=o.ovQuestions(items,{kind:'project',id:'osiris'});
      return {all:all.map(n=>n.id), here:here.map(n=>n.id), gone:o.ovQuestions(items,{kind:'global'},{'request:5':1}).map(n=>n.id)};""")
    # a running agent first, then what was mailed or waits, then a failure; notes and "yours by default" are no questions
    assert got["all"] == ["s1", "5", "t1", "f1"] or got["all"] == ["s1", "t1", "5", "f1"]
    assert got["here"] == ["s1", "5", "f1"] and "5" not in got["gone"]
    assert "t2" not in got["all"] and "n" not in got["all"] and "d" not in got["all"]


@needs_node
def test_a_running_agents_own_words_are_the_question_and_a_long_text_is_cut() -> None:
    got = _run("""
      const run=o.ovWords(need('session','s1','Cupid needs your input','network',{text:'Is the power light on hyper-home lit? If it is, take a photo of the screen first.'}));
      const mail=o.ovWords(need('request','5','cupid: the servers went dark again','network',{text:'The servers went dark at 9:53. '+'x'.repeat(700)}));
      const thread=o.ovWords(need('thread','t','Operator word on the timer','osiris'),'The whole text of it');
      const same=o.ovWords(need('thread','t','Only a title','osiris',{text:'Only a title'}));
      return {run,mail:{title:mail.title,len:mail.body.length,more:mail.more},thread,same};""")
    assert got["run"]["title"] == "Is the power light on hyper-home lit?" and got["run"]["body"].startswith("If it is")
    assert got["mail"]["title"] == "Cupid: the servers went dark again" and got["mail"]["more"] is True and got["mail"]["len"] <= 521
    assert got["thread"] == {"title": "Operator word on the timer", "body": "The whole text of it", "more": False}
    assert got["same"]["body"] == ""


@needs_node
def test_the_answer_goes_to_the_route_of_its_kind_and_a_refusal_is_said_and_keeps_the_words() -> None:
    got = _run("""
      const posts=[]; let reply={ok:false,detail:'The agent is not running any more.'};
      global.homePost=async(p,b)=>{posts.push([p,b]); return reply;};
      const ta={value:'It is lit.',dataset:{key:'session:s1'}}, said={innerHTML:''}, els={'ov-answer':ta,'ov-qsaid':said};
      global.document={getElementById:(i)=>els[i]||null,addEventListener(){},hidden:false}; global.TALK={project:'*'}; global.CREW={who:false};
      global.netJson=async()=>({items:o.OV.needs.slice()}); global.matchMedia=()=>({matches:false});
      const q=need('session','s1','Cupid needs your input','network',{session:'s1',acts:['send']});
      o.OV.needs=[q]; o.OV.cur='session:s1';
      await o.ovAnswer();
      const refused={posts:posts.slice(), text:ta.value, said:o.OV.said['session:s1'], gone:Object.keys(o.OV.gone)};
      reply={ok:true}; posts.length=0;
      const r=need('request','5','mailed','network',{acts:['answer']}); o.OV.needs=[r]; o.OV.cur='request:5'; ta.value='Yes'; ta.dataset.key='request:5';
      await o.ovAnswer(); const req=posts.slice(), goneReq=Object.keys(o.OV.gone); posts.length=0;
      const t=need('thread','tid','a thread','network',{acts:['answer']}); o.OV.needs=[t]; o.OV.cur='thread:tid'; ta.value='Fine'; reply={ok:true,done:['tid']};
      await o.ovAnswer(); const thr=posts.slice();
      return {refused,req,goneReq,thr,after:{gone:Object.keys(o.OV.gone), drafts:o.OV.drafts}};""")
    assert got["refused"]["posts"] == [["/home/send", {"session": "s1", "text": "It is lit."}]]
    assert got["refused"]["text"] == "It is lit." and got["refused"]["said"] == {"ok": False, "text": "The agent is not running any more."} and got["refused"]["gone"] == []
    assert got["req"] == [["/home/answer", {"request": 5, "text": "Yes"}]]
    assert got["thr"] == [["/work/act", {"ids": ["tid"], "act": "answer", "text": "Fine"}]]
    assert got["goneReq"] == ["request:5"] and got["after"]["gone"] == ["thread:tid"]       # an answered one leaves the list at once


@needs_node
def test_global_and_a_project_keep_their_own_page_beside_details_and_one_agents_open_work_still_fills_the_page() -> None:
    assert _NODE is not None
    script = (f"const c=require({json.dumps(str(_STATIC / 'conversation.js'))});global.CREW={{who:false}};"
              "global.homeText=s=>String(s);"
              "c.TALK.project='osiris'; const page=c.talkHeadHtml({name:'osiris',project:''},null,Date.now(),{});"
              "CREW.who=true; const who=c.talkHeadHtml({name:'Open work of Ada',project:''},null,Date.now(),{});"
              "const here=c.TALK; process.stdout.write(JSON.stringify({page,who}))")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert "data-det-toggle" in got["page"] and "det-more" not in got["page"]        # Details beside the page, and no menu of an agent's acts
    assert "data-det-toggle" not in got["who"]                                      # the open work of one agent is Details alone, as it was
    src = (_STATIC / "conversation.js").read_text()
    assert "var wide = !!TALK.project && !!CREW.who;" in src                        # only that one is the wide page


@needs_node
def test_a_short_question_without_a_full_stop_is_not_broken_off() -> None:
    got = _run("""const n={source:'session',id:'s',title:'Ra needs your input',text:'Should we keep only the people who come up in more than one stream, and delete the notes about all the others from your box and from the backups as well…'};
      const long=o.ovWords(Object.assign({},n,{text:'word '.repeat(80)})); return {w:o.ovWords(n), whole:(long.title+' '+long.body).toLowerCase()===('word '.repeat(80)).trim()};""")
    assert got["w"]["title"].endswith("as well…") and got["w"]["body"] == "" and got["whole"] is True


@needs_node
def test_the_writers_own_sentence_is_the_question_and_a_programs_note_is_none() -> None:
    got = _run("""const n={source:'thread',id:'t',title:'CODES 1a2b',headline:'May the old copy be deleted?',text:'CODES 1a2b and more'};
      return {w:o.ovWords(n), q:[o.ovIsQuestion(n), o.ovIsQuestion(Object.assign({},n,{automatic:true}))]};""")
    assert got["w"]["title"] == "May the old copy be deleted?" and got["w"]["body"] == "CODES 1a2b and more"
    assert got["q"] == [True, False]


@needs_node
def test_a_list_mark_and_an_operator_label_are_not_part_of_the_question_and_the_text_is_not_said_twice() -> None:
    got = _run("""
      const w=(title,text,extra)=>o.ovWords(need('thread','t',title,'osiris',Object.assign({text},extra||{})));
      return {dash:w('- the stove needs a decision','OPERATOR DECISION: - the stove needs a decision: now or later'), op:w('Operator: which flour do we keep?','Operator: which flour do we keep? The offers differ.'),
              plain:o.ovPlain('  - * Why?'), same:w('Only a title','Only a title'), said:w('Ignored', 'The plain sentence. More.', {headline:'The plain sentence.'}), lower:w('operator: pick a date','')};""")
    assert got["dash"] == {"title": "The stove needs a decision", "body": "now or later", "more": False}
    assert got["op"] == {"title": "Which flour do we keep?", "body": "The offers differ.", "more": False}
    assert got["plain"] == "Why?" and got["same"]["body"] == "" and got["said"] == {"title": "", "body": "The plain sentence. More.", "more": False} and got["lower"]["title"] == "Pick a date"


@needs_node
def test_an_answer_that_would_be_a_command_to_a_waiting_agent_is_led_by_answer_and_nothing_else_is_changed() -> None:
    got = _run("""
      const s=need('session','s1','x','p',{}), r=need('request','5','x','p'), t=need('thread','t','x','p');
      return {slash:o.ovWords2(s,'/clear'), bang:o.ovWords2(s,'!rm x'), hash:o.ovWords2(s,'# remember'), plain:o.ovWords2(s,'Yes'), mid:o.ovWords2(s,'a /b'), request:o.ovWords2(r,'/clear'), thread:o.ovWords2(t,'/clear')};""")
    assert got == {"slash": "Answer: /clear", "bang": "Answer: !rm x", "hash": "Answer: # remember", "plain": "Yes", "mid": "a /b", "request": "/clear", "thread": "/clear"}


@needs_node
def test_a_done_piece_of_work_can_be_reopened_a_put_off_brought_back_and_a_note_the_server_made_is_said() -> None:
    got = _run("""
      const posts=[]; let reply={ok:true,done:['t1']};
      global.homePost=async(p,b)=>{posts.push([p,b]); return reply;};
      const ta={value:'Fine',dataset:{key:'thread:t1'}}, els={'ov-answer':ta}; global.document={getElementById:(i)=>els[i]||null,addEventListener(){},hidden:false};
      global.TALK={project:'*'}; global.CREW={who:false}; global.matchMedia=()=>({matches:false});
      const t=need('thread','t1','a thread','p',{acts:['answer','close']}); o.OV.needs=[t]; o.OV.cur='thread:t1';
      global.netJson=async()=>({items:o.OV.needs.slice()});
      reply={ok:true,done:['t1']}; await o.ovDone(); const done=o.OV.flash; const sent=posts.slice(); posts.length=0;
      await o.ovUndo(); const undo=posts.slice(); const after={flash:o.OV.flash, gone:Object.keys(o.OV.gone), cur:o.OV.cur}; posts.length=0;
      reply={ok:true,done:['t1'],notes:{t1:'Noted, but nobody could be told.'}}; o.OV.gone={}; await o.ovAnswer(); const answered=o.OV.flash;
      reply={ok:true,done:['thread:t1'],words:'until tomorrow 9:00'}; o.OV.gone={}; o.OV.later=true; await o.ovLater('tomorrow'); const later=o.OV.flash; posts.length=0;
      await o.ovUndo(); const back=posts.slice();
      return {done,sent,undo,after,answered,later,back};""")
    assert got["done"] == {"text": "Closed.", "undo": {"kind": "close", "id": "t1", "key": "thread:t1"}}
    assert got["sent"] == [["/work/act", {"ids": ["t1"], "act": "close"}]] and got["undo"] == [["/work/act", {"ids": ["t1"], "act": "reopen"}]]
    assert got["after"]["flash"] is None and got["after"]["gone"] == [] and got["after"]["cur"] == "thread:t1"
    assert got["answered"]["text"] == "Answered. Noted, but nobody could be told."
    assert got["later"]["text"] == "Put off until tomorrow 9:00." and got["later"]["undo"]["kind"] == "later" and got["back"] == [["/needs/later/undo", {"keys": ["thread:t1"]}]]


@needs_node
def test_a_question_answered_somewhere_else_is_not_answered_again_and_the_words_are_kept() -> None:
    got = _run("""
      const posts=[]; global.homePost=async(p,b)=>{posts.push([p,b]); return {ok:true};};
      const ta={value:'My answer',dataset:{key:'session:s1'}}, els={'ov-answer':ta}; global.document={getElementById:(i)=>els[i]||null,addEventListener(){},hidden:false};
      global.TALK={project:'*'}; global.CREW={who:false}; global.matchMedia=()=>({matches:false});
      const r=need('session','s1','Ra needs your input','p',{session:'s1',acts:['send']}); o.OV.needs=[r]; o.OV.cur='session:s1'; o.OV.drafts['session:s1']='My answer';
      global.netJson=async()=>({items:[]});          // the next reading no longer has it: it was answered in another window
      await o.ovAnswer();
      return {posts, text:ta.value, drafts:o.OV.drafts, busy:o.OV.busy};""")
    assert got["posts"] == [] and got["text"] == "My answer" and got["drafts"] == {"session:s1": "My answer"} and got["busy"] is False


@needs_node
def test_a_mailed_request_goes_to_the_server_which_gives_the_first_answer_back_in_plain_sight() -> None:
    got = _run("""
      const posts=[]; global.homePost=async(p,b)=>{posts.push([p,b]); return {ok:false,detail:'It was already answered: Yes, keep the stall.'};};
      const ta={value:'No, drop the stall.',dataset:{key:'request:5'}}, els={'ov-answer':ta}; global.document={getElementById:(i)=>els[i]||null,addEventListener(){},hidden:false};
      global.TALK={project:'*'}; global.CREW={who:false}; global.matchMedia=()=>({matches:false});
      const r=need('request','5','mailed','p'); o.OV.needs=[]; o.OV.seen['request:5']=r; o.OV.cur='request:5'; o.OV.drafts['request:5']='No, drop the stall.';   // gone from the list: answered in another window
      global.netJson=async()=>({items:[]});
      await o.ovAnswer();
      return {posts, said:o.OV.said['request:5'], text:ta.value};""")
    assert got["posts"] == [["/home/answer", {"request": 5, "text": "No, drop the stall."}]]
    assert got["said"] == {"ok": False, "text": "It was already answered: Yes, keep the stall."} and got["text"] == "No, drop the stall."


@needs_node
def test_a_console_that_did_not_answer_is_said_in_plain_words() -> None:
    got = _run("""return {down:o.ovWhy({ok:false,detail:'Could not reach the console: Failed to fetch.'},'x'), refused:o.ovWhy({ok:false,detail:'That session is not running.'},'x'), why:o.ovWhy({failed:[{why:'There is no such thread.'}]},'x'), none:o.ovWhy(null,'It was refused.')};""")
    assert got == {"down": "The console did not answer, so nothing was sent. What you wrote is kept.", "refused": "That session is not running.", "why": "There is no such thread.", "none": "It was refused."}


def test_the_right_side_drops_a_list_mark_before_a_question_and_keeps_its_parts_on_one_line() -> None:
    side = (_STATIC / "side.js").read_text()
    css = (_STATIC / "osiris.css").read_text()
    assert "replace(/^\\s*(?:[-*\\u2022\\u2013\\u2014]\\s+)+/, '')" in side
    assert ".sd-part { padding: 2px 0; border: 0; background: none; color: var(--muted); cursor: pointer; white-space: nowrap; }" in css


_PAGE = """global.TALK={project:'*'}; global.CREW={who:false}; global.netNow=()=>Date.parse('2026-12-25T12:00:00Z');
const sess=[{id:'s1',name:'Ada',project:'osiris'}];"""


@needs_node
def test_what_needs_you_stands_as_messages_the_oldest_first_and_a_headline_that_repeats_the_text_is_not_shown_beside_it() -> None:
    got = _run(_PAGE + """
      const a=need('thread','a','Look at the table of the many things that were found in the old box and so on…','osiris',{text:'Look at the table of the many things that were found in the old box and so on and then decide what to do about them.',who:'Ada',since:'2026-12-20T00:00:00Z',acts:['answer','close']});
      const b=need('session','s1','Ada needs your input','osiris',{session:'s1',text:'May I go on?',since:'2026-12-24T00:00:00Z',acts:['send']});
      const order=o.ovAsc([b,a]).map(n=>n.id);
      o.OV.cur='session:s1';
      return {order, one:o.ovMsgHtml(a,{kind:'project',id:'osiris'},sess,Date.now()), two:o.ovMsgHtml(b,{kind:'global'},sess,Date.now())};""")
    assert got["order"] == ["a", "s1"]                                                # newest at the foot
    one, two = got["one"], got["two"]
    assert 'class="ov-t"' not in one and one.count("Look at the table") == 1            # the same sentence does not stand twice
    assert "talk-turn agent question" in one and ">Later<" in one and ">It is done<" in one and "1 day ago" not in one.split("<header>")[0]
    assert "<header>Ada <span" in two and "osiris · " in two and " picked" in two and 'aria-current="true"' in two and ">It is done<" not in two
    assert "1 of" not in one and "ov-card" not in one


@needs_node
def test_pressing_a_message_picks_it_and_the_box_says_who_is_answered() -> None:
    got = _run(_PAGE + """
      const host={dataset:{},innerHTML:'',querySelector:()=>({hidden:true})}, ta={value:'',dataset:{},focus(){},setSelectionRange(){}}; let after=false;
      global.matchMedia=()=>({matches:false});
      global.document={getElementById:(i)=>i==='talk-box'?host:i==='ov-answer'?(host.innerHTML?ta:null):null,querySelector:()=>({hidden:true}),addEventListener(){},activeElement:null};
      const n=need('session','s1','Ada needs your input','osiris',{session:'s1',text:'May I go on?',acts:['send']});
      o.ovBoxPaint({kind:'project',id:'osiris'},null,sess); const none=host.innerHTML;
      o.ovBoxPaint({kind:'project',id:'osiris'},n,sess); const picked=host.innerHTML;
      o.ovBoxPaint({kind:'global'},null,sess); const wide=host.innerHTML;
      return {none,picked,wide};""")
    assert 'placeholder="Message osiris"' in got["none"] and "Answering" not in got["none"] and "talk-input" in got["none"] and "talk-form" in got["none"]
    assert "Answering <b>Ada</b>" in got["picked"] and 'aria-label="Stop answering Ada"' in got["picked"] and 'placeholder="Answer Ada"' in got["picked"]
    assert "@name" in got["wide"]


@needs_node
def test_when_nothing_waits_the_flow_shows_the_newest_conversations_and_programs_notices_are_no_content() -> None:
    got = _run(_PAGE + """
      const at=(m)=>'2026-12-25T11:'+m+':00Z';
      const C=(id,x)=>Object.assign({id,title:'',kind:'private',project:'osiris',people:['Ada','Bo'],count:3,events:0,last:{from:'Ada',text:'Is the tea ready?',at:at('40')}},x);
      const items=[C(11,{last:{from:'Bo',text:'Second one.',at:at('50')}}), C(7,{title:'About tea'}),   // as the server gives them: the newest first
        
        C(8,{kind:'project',count:4,events:4,last:{from:'cron',text:'retention: nothing removed',at:at('41'),event:true}}),   // the project's own conversation holds only program notices
        C(9,{kind:'notices'}), C(10,{count:2,events:2,last:{from:'Bo',text:'a stop notice',at:at('42')}})];
      const recent=o.ovRecentHtml(items,Date.now()), none=o.ovRecentHtml([C(8,{kind:'project',count:4,events:4,last:{from:'cron',text:'x',at:at('41'),event:true}})],Date.now());
      return {recent,none,kept:o.ovContent(items).map(c=>c.id)};""")
    assert got["kept"] == [11, 7] and got["recent"].count("<article") == 2 and 'data-convo="7"' in got["recent"] and "Is the tea ready?" in got["recent"]
    assert got["recent"].index("Is the tea ready?") < got["recent"].index("Second one.")      # the newest at the foot
    assert "retention" not in got["recent"] and "stop notice" not in got["recent"] and got["none"] == ""
    src = (_STATIC / "overview.js").read_text()
    assert src.index("ovRecentHtml(talk.list, now)") < src.index("Nothing waits for you here.")   # the small line stands at the foot, under them
