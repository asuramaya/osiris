# ruff: noqa: E501
"""Starting a sleeping agent: from the press the page says in words that it is being started, where the person looks
(in the list at the left and over the writing box), with the seconds counting; a failure says why and offers Try again;
an agent somebody opened meanwhile is said to be running already and its chat opens."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node is not installed")


def _node(body: str) -> Any:
    assert _NODE is not None
    head = (f"const c=require({json.dumps(str(_STATIC / 'crew.js'))});const v=require({json.dumps(str(_STATIC / 'conversation.js'))});"
            "let now=1000000;Date.now=()=>now;global.talkPaintFrame=()=>{};global.crewTick=()=>{};global.homeLoad=async()=>{};"
            "global.HOME_DATA={startable:[{id:'seat:t',name:'Ada'}],sessions:[]};global.talkSessions=()=>HOME_DATA.sessions;"
            "global.document={querySelectorAll:()=>[],addEventListener(){},getElementById:()=>null};global.setInterval=()=>1;global.talkOpenNow=()=>false;global.STARTING=c.STARTING;global.startingWords=c.startingWords;")
    body = body.replace("process.stdout.write(", "process.exitCode=0;process.stdout.write(")
    done = subprocess.run([_NODE, "-e", head + body + ";setTimeout(()=>process.exit(0),50)"], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_the_seconds_count_and_after_twenty_the_words_say_it_takes_long() -> None:
    got = _node("""
      c.startingBegin('seat:t','Ada'); const seen=[];
      for (const s of [0,3,19,25]) { now=1000000+s*1000; seen.push([c.startingWords('seat:t'), c.startingWords('seat:t',true)]); }
      process.stdout.write(JSON.stringify({seen}));""")
    assert got["seen"][0] == ["Starting Ada… 0 s", "Starting 0 s"]
    assert got["seen"][1][0] == "Starting Ada… 3 s"
    assert got["seen"][2][1] == "Starting 19 s"
    assert "taking long: 25 s" in got["seen"][3][0] and got["seen"][3][1] == "Taking long, 25 s"


@needs_node
def test_the_list_row_and_the_box_say_starting_at_once_and_the_button_cannot_be_pressed_twice() -> None:
    got = _node("""
      c.startingBegin('seat:t','Ada'); c.CREW.busy['start:seat:t']=true; now+=2000;
      const row=c.crewOffHtml([{id:'seat:t',name:'Ada',project:'harbor'}],'harbor',c.CREW);
      const box=v.talkBoxHtml({id:'seat:t',name:'Ada',can:['resume']},{drafts:{},busy:'Starting…'});
      process.stdout.write(JSON.stringify({row,box}));""")
    assert "Starting 2 s" in got["row"] and 'data-starting="seat:t"' in got["row"] and "disabled" in got["row"]
    assert "Starting Ada… 2 s" in got["box"] and 'data-starting="seat:t"' in got["box"]


@needs_node
def test_a_start_that_failed_says_why_and_offers_try_again_and_one_that_runs_already_opens_its_chat() -> None:
    got = _node("""
      (async()=>{const opened=[]; global.talkOpen=(id)=>opened.push(id);
      global.fetch=async()=>({ok:true,status:200,json:async()=>({ok:false,status:'refused-spawn',detail:'Claude Code said no.'})});
      await c.crewStart('seat:t');
      const failed=c.crewOffHtml([{id:'seat:t',name:'Ada',project:'harbor'}],'harbor',c.CREW);
      global.fetch=async()=>({ok:true,status:200,json:async()=>({ok:false,status:'already-live',detail:'That agent is already running, so nothing new was started.'})});
      global.HOME_DATA.sessions=[{id:'j9',name:'Ada',state:'idle'}];
      await c.crewStart('seat:t');
      process.stdout.write(JSON.stringify({failed,said:c.CREW.said["start:seat:t"],opened,left:Object.keys(c.STARTING.at)}));})();""")
    assert "Claude Code said no." in got["failed"] and "Try again" in got["failed"]
    assert got["said"] == {"ok": True, "detail": "It is running already."}
    assert got["opened"] == ["j9"] and got["left"] == []
