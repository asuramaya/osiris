# ruff: noqa: E501
"""The line in For you after the computer restarted (restart.js): when, who was at work before it, one Start for each and
one for all, Later; the word Starting for an agent whose start has begun; and nothing when there is nothing to say."""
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
const r=require(@@);"""


def _run(script: str) -> Any:
    assert _NODE is not None
    pre = _PRE.replace("@@", json.dumps(str(_STATIC / "restart.js")))
    done = subprocess.run([_NODE, "-e", f"{pre}(async()=>{{{script}}})().then(x=>process.stdout.write(JSON.stringify(x)))"],
                          capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_the_line_says_when_it_restarted_who_was_at_work_and_offers_each_start_and_all() -> None:
    got = _run("""
      const A=(id,name,state,detail)=>({id,name,state,detail:detail||''});
      r.RS.data={boot:'b',restarted_at:'2026-12-28T10:55:00',busy:false,agents:[A('a1','Ada','down'),A('b2','Bo','running'),A('c3','Cy','failed','no room on this computer'),A('d4','Di','down')]};
      const html=r.rsHtml();
      r.RS.data.busy=true; r.RS.data.agents[0].state='starting'; r.RS.data.agents[2].state='waiting';
      const busy=r.rsHtml();
      r.RS.data=null;
      return {html,busy,none:r.rsHtml(),left:(r.RS.data={agents:[A('a','A','down'),A('b','B','running'),A('c','C','failed')]}, r.rsLeft(r.RS.data).map(a=>a.id))};""")
    html = got["html"]
    assert "The computer restarted at 10:55. 4 agents were at work before it: Ada, Bo, Cy, Di." in html
    assert html.count('data-rs="one"') == 3 and 'data-rs="all"' in html and 'data-rs="later"' in html   # Ada and Di: Start, Cy: Try again
    assert ">Try again<" in html and "no room on this computer" in html and ">Running<" in html
    assert "Starting" in got["busy"] and "Waits its turn" in got["busy"] and "disabled" in got["busy"]    # nothing is pressed twice
    assert got["none"] == "" and got["left"] == ["a", "c"]
