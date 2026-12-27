# ruff: noqa: E501
"""The Copy button says so when the line could not be copied, never silence."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_copy_is_true_only_when_the_text_reached_the_clipboard_by_one_way_or_the_other() -> None:
    script = (
        "const f=require('./src/ui/static/firstday.js');(async()=>{const out=[];"
        "out.push(await f.firstdayCopy('x',{writeText:()=>Promise.resolve()},()=>false));"           # the clipboard took it
        "out.push(await f.firstdayCopy('x',{writeText:()=>Promise.reject(new Error('no'))},()=>true));"  # refused, the selection worked
        "out.push(await f.firstdayCopy('x',{writeText:()=>Promise.reject(new Error('no'))},()=>false));"  # nothing worked
        "out.push(await f.firstdayCopy('x',undefined,()=>false));"                                   # no clipboard at all
        "out.push(f.FIRSTDAY_NO_COPY);console.log(JSON.stringify(out));})()")
    got = json.loads(subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True,
                                    timeout=30, check=True).stdout)
    assert got[:4] == [True, True, False, False] and "Could not copy" in got[4]


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_history_of_a_record_says_only_what_exists() -> None:
    script = (
        "const f=require('./src/ui/static/firstday.js');"
        "const full={program:'Crush',model:'m1',at:'2026-12-25T10:00:00+00:00',why:'It is simpler',"
        "replaced:[{uuid:'u1',summary:'Old way'}],replaced_by:[],kept:{how:'it writes the file',evidence_text:'commit abc',evidence:[]},"
        "picked_up:{by:'Claude Code',at:'2026-12-25T11:00:00+00:00'},based_on:[]};"
        "const bare={program:'Crush',model:null,at:null,why:null,replaced:[],replaced_by:[],kept:null,picked_up:null,based_on:[]};"
        "console.log(JSON.stringify([f.firstdayHistoryHtml(full),f.firstdayHistoryHtml(bare),f.firstdayHistoryHtml({error:'x'})]));")
    full, bare, err = json.loads(subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=30, check=True).stdout)
    for word in ("Written by", "Replaces", "Old way", "Kept", "it writes the file", "Evidence", "commit abc", "Picked up by", "Claude Code"):
        assert word in full, word
    assert "Replaced by" not in full                                       # what does not exist is not there
    assert "Replaces" not in bare and "Kept" not in bare and "Picked up" not in bare   # no empty boxes
    assert err == ""


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_a_record_from_a_file_says_so_in_its_history_and_escapes_what_the_file_wrote() -> None:
    script = (
        "const f=require('./src/ui/static/firstday.js');"
        "console.log(JSON.stringify(f.firstdayHistoryHtml({program:'from a file, says <b>x</b>',model:null,at:null,why:null,"
        "from_file:{claimed_by:'agent:somebody <i>else</i>',at:'2026-12-25T10:00:00+00:00'},replaced:[],replaced_by:[],kept:null,picked_up:null,based_on:[]})));")
    html = json.loads(subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=30, check=True).stdout)
    assert "Came from a file" in html and "the file names agent:somebody" in html and "Written by" not in html
    assert "<i>" not in html and "&lt;i&gt;" in html                          # what a file says is shown, never run


def test_the_command_on_the_first_page_breaks_at_its_spaces_not_inside_its_words() -> None:
    from pathlib import Path
    css = (Path(__file__).resolve().parents[1] / "src" / "ui" / "static" / "osiris.css").read_text()
    rule = next(line for line in css.splitlines() if line.startswith(".firstday-line { font-size"))
    assert "word-break: normal" in rule and "overflow-wrap: anywhere" in rule and "break-all" not in rule
