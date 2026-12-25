# ruff: noqa: E501
"""paste.js, the whole of the pictures in the message box, in the three calls the box makes."""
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


def _run(script: str) -> Any:
    assert _NODE is not None
    pre = ("global.homeText=s=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/\"/g,'&quot;');global.URL.createObjectURL=f=>'blob:'+f.name;global.URL.revokeObjectURL=()=>{};"
           "const sent=[];global.homePost=async(path,body)=>{sent.push([path,body]);return {ok:true,detail:'Delivered.'}};global.FileReader=class{readAsDataURL(f){this.result='data:image/png;base64,'+f.name;setTimeout(()=>this.onload(),0)}};"
           f"const p=require({json.dumps(str(_STATIC / 'paste.js'))});")
    done = subprocess.run([_NODE, "-e", f"{pre}(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_pictures_are_taken_shown_removed_and_sent_with_the_words() -> None:
    got = _run("""
      const f=(name,type,size)=>({name,type,size:size||10});
      p.pasteAdd([f('a.png','image/png'),f('b.html','text/html'),f('c.jpg','image/jpeg')],'j1');
      const strip=p.pasteStripHtml('j1'), n1=p.pasteCount('j1');
      const none=p.pasteStripHtml('other');
      p.pasteAdd([f('big.png','image/png',9*1024*1024)],'j1'); const said=p.pasteStripHtml('j1');
      const taken=p.pasteTake({clipboardData:{files:[f('d.png','image/png')]},preventDefault(){}},'j1'), notTaken=p.pasteTake({clipboardData:{files:[]}},'j1');
      const out=await p.pasteSend('j1','look'); const after=p.pasteCount('j1');
      return {strip,n1,none,said,taken,notTaken,out,after,sent};""")
    assert got["n1"] == 2 and got["strip"].count("<img") == 2 and "Only png, jpeg, gif and webp" in got["strip"]   # the html file was refused in words
    assert got["none"] == "" and "A picture is over 8 MB." in got["said"] and 'data-paste-job="j1"' in got["strip"]
    assert got["taken"] is True and got["notTaken"] is False
    assert got["out"]["ok"] is True and got["after"] == 0
    assert got["sent"][0][0] == "/sessions/j1/picture" and got["sent"][0][1]["text"] == "look" and len(got["sent"][0][1]["pictures"]) == 3


@needs_node
def test_a_picture_is_a_number_in_the_words_and_goes_only_while_the_words_name_it() -> None:
    got = _run("""
      const f=(name)=>({name,type:'image/png',size:10});
      global.TALK={drafts:{},about:{id:'j1'},job:'j1',items:[]}; global.talkPicsKnown=()=>({4:'/x'});
      p.pasteAdd([f('a.png'),f('b.png')],'j2');  // another agent's box: its draft gets the numbers
      TALK.job='j3'; TALK.about.id='j3'; global.document={getElementById:()=>null};
      p.pasteAdd([f('c.png')],'j3');             // the conversation already has image 4
      const drafts={...TALK.drafts}; TALK.drafts.j2='see {image 2} only';
      const n=p.pasteCount('j2'), strip=p.pasteStripHtml('j2');
      TALK.drafts.j2='{image 2} before {image 1}'; const back=p.pasteCount('j2');
      await p.pasteSend('j2',TALK.drafts.j2);
      return {drafts,n,strip,back,sent};""")
    assert got["drafts"] == {"j2": "{image 1} {image 2} ", "j3": "{image 5} "}
    assert got["n"] == 1 and "image 2" in got["strip"] and "image 1" not in got["strip"] and "data-talk-img" in got["strip"]
    assert got["back"] == 2 and got["sent"][0][1]["numbers"] == [2, 1]       # taken back with undo, sent in the order of the words


@needs_node
def test_the_conversation_shows_a_picture_where_it_was_put_and_an_agent_naming_it_links_to_it() -> None:
    assert _NODE is not None
    path = "/w/.osiris-pasted/p-" + "a" * 24 + ".png"
    script = (f"const c=require({json.dumps(str(_STATIC / 'conversation.js'))});const T=c.TALK;T.job='j1';global.DET={{}};global.detOpenFile=()=>1;"
              "global.document={getElementById:()=>({})};"
              f"const P={json.dumps(path)};const tail='\\n\\nPictures the operator pasted:\\n- {{image 3}}: '+P;"
              "const mine=c.talkMineHtml('look <b> {image 3} here'+tail), old=c.talkMineHtml('hi\\n\\nA picture the operator pasted: '+P);"
              "const fake=c.talkMineHtml('x\\n\\nPictures the operator pasted:\\n- {image 1}: /etc/passwd');"
              "T.pics=c.talkPicsKnown([{kind:'operator',text:'a'+tail},{kind:'peer',text:'b\\n\\nPictures the operator pasted:\\n- {image 9}: '+P}]);"
              "const agent=c.talkLinkPaths('<p>in {image 3} and {image 9}</p><pre>{image 3}</pre>');"
              "process.stdout.write(JSON.stringify({mine,old,fake,agent}))")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert got["mine"].startswith("look &lt;b&gt; <button") and got["mine"].endswith("</button> here") and "operator pasted" not in got["mine"]
    assert ">Image 3</button> here" in got["mine"] and "{image 3}" not in got["mine"] and "<img" not in got["mine"]   # a link, not a picture or a bracket
    assert got["old"].startswith("hi<div") and "talk-picref" in got["old"] and "<img" not in got["old"]
    assert "<img" not in got["fake"] and "/etc/passwd" in got["fake"]
    assert got["agent"].count("talk-picref") == 1 and "{image 9}" in got["agent"] and "<pre>{image 3}</pre>" in got["agent"]


@needs_node
def test_while_a_picture_is_named_the_words_are_drawn_as_links_and_the_box_stays_plain() -> None:
    got = _run("""
      const f=(name,type)=>({name,type:type||'image/png',size:10});
      global.TALK={drafts:{},about:{id:'j1'},job:'j1',items:[]}; global.document={getElementById:()=>null};
      p.pasteAdd([f('a.png'),f('b.pdf','application/pdf')],'j1');   // the pdf is refused: only pictures are taken
      const words='see {image 1} and {image 7} <x>\\n';
      const html=p.pasteMirrorHtml('j1',words), marks=p.pasteMarksIn('j1',words);
      // a fake box: the caret never rests inside a mark, a selection takes a mark whole, Enter opens a mark that is selected whole
      const t={value:'a {image 1} b',selectionStart:6,selectionEnd:6,selectionDirection:'none',setSelectionRange(s,e){this.selectionStart=s;this.selectionEnd=e;}};
      p.PASTE.caret=2; p.pasteSnap(t); const forward=t.selectionStart;
      t.selectionStart=t.selectionEnd=6; p.PASTE.caret=12; p.pasteSnap(t); const back=t.selectionStart;
      t.selectionStart=4; t.selectionEnd=8; p.pasteSnap(t); const range=[t.selectionStart,t.selectionEnd];
      let opened=null; global.talkLightbox=(u,alt)=>{opened=[u,alt];};
      t.selectionStart=2; t.selectionEnd=11; const yes=p.pasteOpenSelected(t); t.selectionStart=3; t.selectionEnd=11; const no=p.pasteOpenSelected(t);
      return {html,marks,forward,back,range,opened,yes,no,words:p.pasteMarksIn('j1','{image 1}').length};""")
    assert 'data-label="Image 1">{image 1}</span>' in got["html"] and "{image 7}" in got["html"] and "talk-mark" in got["html"] and got["html"].count("talk-mark") == 1
    assert "&lt;x>" in got["html"] and got["html"].endswith("\u200b")   # the words are the same words, escaped, with a last line of their own
    assert [m["n"] for m in got["marks"]] == ["1"]                          # a number no picture holds is only words
    assert got["forward"] == 11 and got["back"] == 2                         # moving on passes the mark in one step, either way
    assert got["range"] == [2, 11]
    assert got["yes"] is True and got["no"] is False and got["opened"][1] == "image 1"
