# ruff: noqa: E501
"""paste.js, the whole of the pictures in the message box, in the three calls the box makes."""
from __future__ import annotations

import json
import re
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
def test_a_file_has_its_name_in_the_words_which_go_out_as_marks_where_they_stand_and_the_unnamed_go_first() -> None:
    got = _run("""
      const f=(name)=>({name,type:'image/png',size:10});
      global.TALK={drafts:{j2:'see '},about:{id:'j2'},job:'j2',items:[]}; global.talkPicsKnown=()=>TALK.job==="j3"?{4:"/x"}:{}; global.document={getElementById:()=>null};
      p.pasteAdd([f('a.png'),f('b.png'),f('c.png')],'j2');
      const added=TALK.drafts.j2;                                   // typed in at the end, one normal space between and after
      const middle=p.PASTE.by.j2[1].id; p.pasteRemove(middle,'j2');   // the x takes its name out of the words too
      const removed=TALK.drafts.j2, strip=p.pasteStripHtml('j2');
      const mirror=p.pasteMirrorHtml('j2','compare Image 3 with Image 1, Image 2 and Image 9 of my own');
      const names=p.pasteNames('j2','Image 3, an Image 9 and Image 1x and (Image 1)').map(m=>[m.kind,m.n,m.at,m.end]);
      TALK.drafts.j2='compare Image 3 with {image 4} and Image 9 of my own and Image 2';   // Image 1 is in the row but not named
      await p.pasteSend('j2',TALK.drafts.j2);
      TALK.job='j3'; TALK.about.id='j3'; p.pasteAdd([f('d.png')],'j3');   // the conversation already has image 4
      return {added,removed,strip,mirror,names,numberOfThree:p.PASTE.by.j3[0].n,sent};""")
    assert got["added"] == "see Image 1 Image 2 Image 3 " and got["removed"] == "see Image 1 Image 3 "
    assert "image 2" not in got["strip"] and got["numberOfThree"] == 5
    assert got["mirror"] == 'compare <mark class="talk-mark" data-kind="image" data-n="3">Image 3</mark> with <mark class="talk-mark" data-kind="image" data-n="1">Image 1</mark>, Image 2 and Image 9 of my own\u200b'   # only the files in the row are coloured
    assert got["names"] == [["image", "3", 0, 7], ["image", "1", 38, 45]]                 # a name stands apart from other letters, "Image 1x" is not one
    body = got["sent"][0][1]
    assert body["numbers"] == [1, 3] and body["text"] == "{image 1}\ncompare {image 3} with {image 4} and Image 9 of my own and Image 2"   # the unnamed file first; the person's own words never touched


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
    assert got["mine"].startswith('<div class="talk-thumbs">') and "</div>look &lt;b&gt; <button" in got["mine"] and got["mine"].endswith(">Image 3</button> here") and "operator pasted" not in got["mine"]
    assert got["mine"].count("<img") == 1 and "{image 3}" not in got["mine"] and got["mine"].count("talk-picref") == 1      # a thumbnail above the words and the same blue link at its place in them
    assert got["old"].startswith('<div class="talk-thumbs">') and got["old"].endswith("</div>hi") and got["old"].count("<img") == 1
    assert "<img" not in got["fake"] and "/etc/passwd" in got["fake"]
    assert got["agent"].count("talk-picref") == 1 and "{image 9}" in got["agent"] and "<pre>{image 3}</pre>" in got["agent"]


@needs_node
def test_a_picture_added_puts_its_name_at_the_caret_and_a_refused_one_says_why() -> None:
    got = _run("""
      const f=(name,type)=>({name,type:type||'image/png',size:10});
      global.TALK={drafts:{j1:'my words'},about:{id:'j1'},job:'j1',items:[]}; global.document={getElementById:()=>null};
      p.pasteAdd([f('a.png'),f('b.zip','application/zip')],'j1');
      return {words:TALK.drafts.j1, n:p.pasteCount('j1'), strip:p.pasteStripHtml('j1')};""")
    assert got["words"] == "my words Image 1 " and got["n"] == 1 and "Only pictures" in got["strip"] and "talk-mark" not in got["strip"]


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
def test_a_document_says_its_number_in_the_words_and_its_real_name_on_the_card() -> None:
    assert _NODE is not None
    pic, pdf, txt = ("/w/.osiris-pasted/" + x for x in ("p-" + "a" * 24 + ".png", "d-" + "b" * 24 + ".pdf", "d-" + "c" * 24 + ".md"))
    text = f"look {{image 1}}, {{document 1}}, {{document 2}}\n\nPictures the operator pasted:\n- {{image 1}}: {pic}\n\nDocuments the operator attached:\n- {{document 1}}: {pdf}\n- {{document 2}}: {txt}"
    long = "minutes of the long meeting about the bridge and the river, final version.pdf"
    script = (f"const c=require({json.dumps(str(_STATIC / 'conversation.js'))});const T=c.TALK;T.job='j1';global.DET={{}};global.detOpenFile=()=>1;global.document={{getElementById:()=>({{}})}};"
              f"const text={json.dumps(text)};"
              f"const items=[{{who:'you',text,names:{json.dumps({pdf: long, txt: '<b>plan</b>.md', pic: 'cat.png'})}}},{{who:'agent',text:'x',names:{{'{txt}':'not this'}}}}];T.pics=c.talkPicsKnown(items);T.names=c.talkNamesKnown(items);"
              "const mine=c.talkMineHtml(text),agent=c.talkLinkPaths('<p>in {document 2} and {image 1}</p>');T.names={};const old=c.talkMineHtml(text);"
              "process.stdout.write(JSON.stringify({mine,agent,old,cut:[c.talkCutName('short.md',20),c.talkCutName('a'.repeat(50)+'.tar.gz',20),c.talkCutName('b'.repeat(50),20),c.talkCutName('\\u{1F600}'.repeat(30)+'.pdf',10)]}))")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    mine = got["mine"]
    assert mine.count(f'title="{long}. A PDF: it is saved to your computer"') == 2
    assert ">Document 1</a>" in mine and ">Document 2</button>" in mine and "document 1" not in mine.replace("(document 1", "")   # the words say "Document 1" as the box did
    words = re.findall(">([^<>]*\u2026[^<>]*[.]pdf)<", mine)
    assert [len(w) for w in words] == [36] and all(w.startswith("minutes") and long.endswith(w.split("\u2026")[1]) for w in words)   # the card beside keeps the real name
    assert mine.count("&lt;b&gt;plan&lt;/b&gt;.md") >= 4 and "<b>plan" not in mine            # a name is text
    assert "cat.png" not in mine and ">Image 1<" in mine                                       # a picture keeps its number
    assert "&lt;b&gt;plan&lt;/b&gt;.md" in got["agent"] and "not this" not in got["agent"] and ">Image 1<" in got["agent"]
    assert "<span>Document 2</span>" in got["old"] and ">Document 1</a>" in got["old"]        # where no name was kept
    assert got["cut"][0] == "short.md" and all(len(c) == 20 for c in got["cut"][1:3]) and got["cut"][1].endswith(".tar.gz") and len(got["cut"][3]) == 10 and got["cut"][3].endswith(".pdf")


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
    assert mine.startswith('<div class="talk-thumbs">') and mine.count("<img") == 1 and "operator attached" not in mine and "</div>look <button" in mine and mine.count("talk-picref") == 3 and "{image" not in mine and "{document" not in mine   # thumbnails above the words and each mark a blue link at its place
    assert "download" in mine and "file?download=1" in mine and "<span>Document 1</span><b>PDF</b>" in mine and "A PDF" in mine      # a PDF is only ever saved
    assert f'data-talk-path="{txt}"' in mine and "<span>Document 2</span><b>MD</b>" in mine                                           # a text file opens in the file viewer
    assert "<span>Document 1</span><b>MD</b>" in got["only"] and got["only"].endswith("</div>here")
    assert "/etc/passwd" in got["lie"] and "<button" not in got["lie"] and "<button" not in got["wrong"]        # a path of another kind or place is only words
    assert got["agent"].count("talk-picref") == 2 and "{document 9}" in got["agent"]


@needs_node
def test_taking_a_file_out_keeps_the_typing_mark_where_it_was() -> None:
    got = _run("""
      const f=(name)=>({name,type:'image/png',size:10});
      const box={value:'',selectionStart:0,selectionEnd:0,focus(){},dispatchEvent(){},
        setSelectionRange(a,b){this.selectionStart=a;this.selectionEnd=b},
        setRangeText(w,a,b){this.value=this.value.slice(0,a)+w+this.value.slice(b);this.selectionStart=this.selectionEnd=a+w.length}};
      global.document={getElementById:(id)=>id==='talk-text'?box:null}; global.TALK={drafts:{},about:{id:'j9'},job:'j9',items:[]};
      p.pasteAdd([f('a.png')],'j9'); box.value=box.value+'between '; box.selectionStart=box.selectionEnd=box.value.length;
      p.pasteAdd([f('b.png')],'j9'); box.value=box.value+'after'; box.selectionStart=box.selectionEnd=box.value.length;
      const before={v:box.value,c:box.selectionStart}; const second=p.PASTE.by.j9[1].id; p.pasteRemove(second,'j9');
      const gone={v:box.value,c:box.selectionStart,end:box.value.length};
      const first=p.PASTE.by.j9[0].id; box.selectionStart=box.selectionEnd=3; p.pasteRemove(first,'j9');
      return {before,gone,later:{v:box.value,c:box.selectionStart}};""")
    assert got["before"]["v"] == "Image 1 between Image 2 after" and got["gone"]["v"] == "Image 1 between after"
    assert got["gone"]["c"] == got["gone"]["end"]     # the mark was at the end of "after": it is still at the end
    assert got["later"]["v"] == "between after" and got["later"]["c"] == 0   # inside the name taken out: it goes to where the name stood


def test_the_name_of_a_file_is_the_same_in_the_box_and_in_the_chat() -> None:
    css = (_STATIC / "osiris.css").read_text()
    mark = next(line for line in css.splitlines() if line.startswith(".talk-mark {"))
    ref = next(line for line in css.splitlines() if line.startswith(".talk-picref {"))
    for rule in (mark, ref):
        assert "color: var(--blue)" in rule and "-webkit-text-stroke: .45px" in rule and "text-decoration: underline" in rule
        assert "text-underline-offset: 2px" in rule and "font: inherit" in rule
    assert "cursor: zoom-in" in ref and "'zoom-in'" in (_STATIC / "paste.js").read_text()   # the same pointer over both


def test_the_row_of_files_above_a_message_has_the_sizes_of_the_strip_above_the_box() -> None:
    chat = (_STATIC / "osiris.css").read_text()
    strip = (_STATIC / "paste.css").read_text()

    def rule(css: str, start: str) -> str:
        return next(line for line in css.splitlines() if line.startswith(start))

    for part in ("gap: 8px", ):
        assert part in rule(chat, ".talk-thumbs {") and part in rule(strip, ".paste-pics {")
    for part in ("height: 56px", "min-width: 56px", "max-width: 160px"):
        assert part in rule(chat, ".talk-thumb img {") and part in rule(strip, ".paste-pic img {")
    for part in ("height: 56px", "min-width: 120px", "max-width: 220px", "padding: 0 10px"):
        assert part in rule(chat, ".talk-thumbdoc {") and part in rule(strip, ".paste-doc .paste-open {")


@needs_node
def test_a_text_over_the_limit_is_never_refused_it_goes_as_attached_documents_with_its_first_lines() -> None:
    got = _run("""
      global.TALK={drafts:{},about:{id:'j9'},job:'j9',items:[]}; global.talkPicsKnown=()=>({}); global.document={getElementById:()=>null};
      const text=Array.from({length:60000},(_,i)=>'line '+i+': some words that make a long pasted log').join('\\n');   // about 3 MB
      const small=p.pasteBigText('j9','a short message');
      const big=p.pasteBigText('j9',text);
      const files=p.PASTE.by.j9.map(x=>[x.kind,x.name,x.size]);
      const out=await p.pasteSend('j9',big.words);
      return {bytes:new Blob([text]).size, small, words:big.words, line:big.line, files, ok:out.ok, body:sent[0][1], path:sent[0][0], after:p.pasteCount('j9')};""")
    assert got["small"] is None and got["bytes"] > 2_900_000
    assert [f[0] for f in got["files"]] == ["document"] and got["files"][0][1] == "pasted-text.txt"      # 3 MB: one document
    assert got["words"].startswith("line 0: some words") and "line 11:" in got["words"] and "line 12:" not in got["words"]
    assert got["body"]["text"].startswith("{document 1}\n" + got["words"][:30]) and len(got["body"]["pictures"]) == 1
    assert "went as an attached document" in got["line"] and "first lines" in got["line"] and got["after"] == 0


@needs_node
def test_a_text_over_seven_megabytes_goes_in_parts_cut_at_line_ends_and_one_over_the_most_says_so() -> None:
    got = _run("""
      global.TALK={drafts:{},about:{id:'j8'},job:'j8',items:[]}; global.talkPicsKnown=()=>({}); global.document={getElementById:()=>null};
      const line='x'.repeat(99)+'\\n';
      const big=p.pasteBigText('j8',line.repeat(80000));          // 8 MB
      const parts=p.PASTE.by.j8.map(x=>[x.name,x.size]);
      const edges=p.PASTE.by.j8.map(x=>x.size>0);
      p.pasteClear('j8');
      const huge=p.pasteBigText('j8',line.repeat(1000000));       // 100 MB: more than ten files can carry
      return {parts:parts.length, names:parts.map(x=>x[0]), under:parts.every(x=>x[1]<8*1024*1024), line:big.line, huge};""")
    assert got["parts"] >= 2 and got["names"][0] == "pasted-text-1.txt" and got["under"] and "attached documents" in got["line"]
    assert "refused" in got["huge"] and "Send it in parts" in got["huge"]["refused"]
