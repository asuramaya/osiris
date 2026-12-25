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
    assert got["n1"] == 2 and got["strip"].count("<img") == 2 and "Web pages and SVG drawings are not sent" in got["strip"]   # the html file was refused in words
    assert got["none"] == "" and "A picture is over 8 MB." in got["said"] and 'data-paste-job="j1"' in got["strip"]
    assert got["taken"] is True and got["notTaken"] is False
    assert got["out"]["ok"] is True and got["after"] == 0
    assert got["sent"][0][0] == "/sessions/j1/picture" and got["sent"][0][1]["text"] == "{image 1} {image 2} {image 3}\nlook" and len(got["sent"][0][1]["pictures"]) == 3   # the marks first, in the order of the row, then the words


@needs_node
def test_the_row_is_the_list_the_words_hold_no_mark_and_the_marks_go_first_in_the_order_of_the_row() -> None:
    got = _run("""
      const f=(name)=>({name,type:'image/png',size:10});
      global.TALK={drafts:{},about:{id:'j1'},job:'j1',items:[]}; global.talkPicsKnown=()=>({4:'/x'});
      p.pasteAdd([f('a.png'),f('b.png'),f('c.png')],'j2');   // another agent's box
      TALK.job='j3'; TALK.about.id='j3'; global.document={getElementById:()=>null};
      p.pasteAdd([f('d.png')],'j3');                          // the conversation already has image 4
      const drafts={...TALK.drafts}, strip0=p.pasteStripHtml('j2');
      const middle=p.PASTE.by.j2[1].id; p.pasteRemove(middle,'j2');   // take the middle one out
      TALK.drafts.j2='anything the person types, even {image 9} or Image 2 of their own';   // words never take a picture out
      const n=p.pasteCount('j2'), strip=p.pasteStripHtml('j2');
      await p.pasteSend('j2',TALK.drafts.j2);
      return {drafts,n,strip0,strip,numberOfThree:p.PASTE.by.j3[0].n,sent};""")
    assert got["drafts"] == {}                                                       # nothing is written into the words
    assert got["n"] == 2 and "image 1" in got["strip"] and "image 3" in got["strip"] and "image 2" not in got["strip"] and got["numberOfThree"] == 5
    assert "{image" not in got["strip0"] and "<span>image" not in got["strip0"]       # no mark and no caption: thumbnails
    body = got["sent"][0][1]
    assert body["numbers"] == [1, 3] and body["text"] == "{image 1} {image 3}\nanything the person types, even {image 9} or Image 2 of their own"


@needs_node
def test_the_conversation_shows_a_picture_as_a_thumbnail_above_the_words_and_an_agent_naming_it_links_to_it() -> None:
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
    assert got["mine"].startswith('<div class="talk-thumbs">') and got["mine"].endswith("</div>look &lt;b&gt; Image 3 here") and "operator pasted" not in got["mine"]
    assert got["mine"].count("<img") == 1 and "{image 3}" not in got["mine"] and "talk-picref" not in got["mine"]      # a thumbnail above the words, no link and no bracket in them
    assert got["old"].startswith('<div class="talk-thumbs">') and got["old"].endswith("</div>hi") and got["old"].count("<img") == 1
    assert "<img" not in got["fake"] and "/etc/passwd" in got["fake"]
    assert got["agent"].count("talk-picref") == 1 and "{image 9}" in got["agent"] and "<pre>{image 3}</pre>" in got["agent"]


@needs_node
def test_a_picture_added_writes_nothing_into_the_box_and_a_refused_one_says_why() -> None:
    got = _run("""
      const f=(name,type)=>({name,type:type||'image/png',size:10});
      global.TALK={drafts:{j1:'my words'},about:{id:'j1'},job:'j1',items:[]}; global.document={getElementById:()=>null};
      p.pasteAdd([f('a.png'),f('b.zip','application/zip')],'j1');
      return {words:TALK.drafts.j1, n:p.pasteCount('j1'), strip:p.pasteStripHtml('j1')};""")
    assert got["words"] == "my words" and got["n"] == 1 and "Only pictures" in got["strip"] and "talk-mark" not in got["strip"]


@needs_node
def test_a_pdf_and_a_text_file_are_documents_counted_apart_and_a_web_page_is_never_taken() -> None:
    got = _run("""
      const f=(name,type,size)=>({name,type,size:size||2048});
      global.TALK={drafts:{},about:{id:'j1'},job:'j1',items:[]}; global.document={getElementById:()=>null};
      const kinds=['a.png:image/png','r.pdf:application/pdf','n.md:','t.txt:text/plain','x.py:text/x-python','p.html:text/html','l.svg:image/svg+xml','l.xml:application/xml','b.zip:application/zip','m.exe:'].map(s=>{const [n,t]=s.split(':');return p.pasteKindOf(f(n,t));});
      p.pasteAdd([f('a.png','image/png'),f('r.pdf','application/pdf',2048),f('n.md',''),f('b.png','image/png')],'j1');
      const words='', strip=p.pasteStripHtml('j1');
      p.pasteAdd([f('p.html','text/html')],'j1'); const refusedHtml=p.pasteStripHtml('j1');
      p.pasteAdd([f('b.zip','application/zip')],'j1'); const refusedZip=p.pasteStripHtml('j1');
      await p.pasteSend('j1',words);
      return {kinds,words,strip,refusedHtml,refusedZip,sent};""")
    assert got["kinds"] == ["image", "document", "document", "document", "document", "markup", "markup", "markup", "", ""]
    assert got["sent"][0][1]["text"] == "{image 1} {document 1} {document 2} {image 2}"      # pictures and documents are counted apart, in the order of the row
    assert got["strip"].count("<img") == 2 and "r.pdf" in got["strip"] and "PDF · 2 KB" in got["strip"] and "saved to your computer" in got["strip"] and "n.md" in got["strip"] and "MD · 2 KB" in got["strip"]   # a document shows its name and kind
    assert "run code" in got["refusedHtml"] and "Only pictures" in got["refusedZip"]
    body = got["sent"][0][1]
    assert body["kinds"] == ["image", "document", "document", "image"] and body["numbers"] == [1, 1, 2, 2] and body["names"] == ["a.png", "r.pdf", "n.md", "b.png"] and body["allow_keys"] is False


@needs_node
def test_the_conversation_shows_documents_as_thumbnails_and_reads_old_messages_the_same_way() -> None:
    assert _NODE is not None
    pic = "/w/.osiris-pasted/p-" + "a" * 24 + ".png"
    pdf = "/w/.osiris-pasted/d-" + "b" * 24 + ".pdf"
    txt = "/w/.osiris-pasted/d-" + "c" * 24 + ".md"
    script = (f"const c=require({json.dumps(str(_STATIC / 'conversation.js'))});const T=c.TALK;T.job='j1';global.DET={{}};global.detOpenFile=()=>1;"
              "global.document={getElementById:()=>({})};"
              f"const P={json.dumps(pic)},D={json.dumps(pdf)},M={json.dumps(txt)};"
              "const tail='\\n\\nPictures the operator pasted:\\n- {image 1}: '+P+'\\n\\nDocuments the operator attached:\\n- {document 1}: '+D+'\\n- {document 2}: '+M;"
              "const msg='look {image 1}, read {document 1} and {document 2}'+tail;"
              "const mine=c.talkMineHtml(msg), only=c.talkMineHtml('here\\n\\nDocuments the operator attached:\\n- {document 1}: '+M);"
              "const lie=c.talkMineHtml('x\\n\\nDocuments the operator attached:\\n- {document 1}: /etc/passwd');"
              "const wrong=c.talkMineHtml('x\\n\\nDocuments the operator attached:\\n- {image 1}: '+M);"
              "T.pics=c.talkPicsKnown([{kind:'operator',text:msg}]);"
              "const agent=c.talkLinkPaths('<p>in {document 2} and {image 1} and {document 9}</p>');"
              "process.stdout.write(JSON.stringify({mine,only,lie,wrong,known:T.pics,agent,parsed:c.talkPasted(msg)}))")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert got["known"] == {"1": pic, "d1": pdf, "d2": txt}
    assert [(p["kind"], p["n"]) for p in got["parsed"]["pics"]] == [("image", "1"), ("document", "1"), ("document", "2")] and got["parsed"]["text"] == "look {image 1}, read {document 1} and {document 2}"
    mine = got["mine"]
    assert mine.startswith('<div class="talk-thumbs">') and mine.count("<img") == 1 and "operator attached" not in mine and mine.endswith("</div>look Image 1, read Document 1 and Document 2")   # thumbnails above the words; one named inside the sentence keeps its plain name
    assert "download" in mine and "file?download=1" in mine and "<b>PDF</b><span>Document 1</span>" in mine and "A PDF" in mine      # a PDF is only ever saved
    assert f'data-talk-path="{txt}"' in mine and "<b>MD</b><span>Document 2</span>" in mine                                           # a text file opens in the file viewer
    assert "<b>MD</b><span>Document 1</span>" in got["only"] and got["only"].endswith("</div>here")
    assert "/etc/passwd" in got["lie"] and "<button" not in got["lie"] and "<button" not in got["wrong"]        # a path of another kind or place is only words
    assert got["agent"].count("talk-picref") == 2 and "{document 9}" in got["agent"]
