# ruff: noqa: E501
"""A system (projects led from one place) has a page of its own: the lead's name and the word, its projects one line each,
and Global's questions and table narrowed to them. Made-up names throughout."""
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
    head = (f"const o=require({json.dumps(str(_STATIC / 'overview.js'))});const c=require({json.dumps(str(_STATIC / 'crew.js'))});const t=require({json.dumps(str(_STATIC / 'table.js'))});"
            "global.document={getElementById:()=>null,addEventListener(){},querySelectorAll:()=>[]};global.CREW=c.CREW;global.crewSystemName=c.crewSystemName;global.crewNeeds=c.crewNeeds;global.TALK={project:'ada',system:true};"
            "c.CREW.sys={systems:[{name:'ada',lead:'seat:x',head:'repo:ada-house',projects:['repo:p1','repo:p2','repo:p3']}],system_of:{p1:'ada',p2:'ada',p3:'ada','ada-house':'ada'}};")
    done = subprocess.run([_NODE, "-e", head + body], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_the_page_of_a_system_names_its_lead_lists_its_projects_and_takes_only_their_questions() -> None:
    got = _node("""
      global.listGone=()=>false;
      const sc=o.ovScope(), q=(project)=>({source:'thread',id:project,project,since:'2026-12-20T10:00:00Z',kind:'question',acts:['answer'],ask:true});
      const needs=['p1','p3','elsewhere','ada-house'].map(q);
      const kept=o.ovQuestions(needs.filter(n=>true),sc,{}).map(n=>n.project);
      const sessions=[{id:'a',name:'Bea',project:'p1',state:'working',open:true},{id:'b',name:'Cy',project:'p2',state:'waiting',open:true}];
      const html=o.ovSystemHtml(sc,sessions);
      TALK.system=false; const plain=o.ovScope();
      process.stdout.write(JSON.stringify({sc,name:c.crewSystemName('ada'),kept,html,plain,tableOnly:t.tbSystem===undefined?null:(TALK.system=true,t.tbSystem())}));""")
    assert got["sc"]["kind"] == "system" and got["sc"]["projects"] == ["p1", "p2", "p3"] and got["sc"]["homes"] == ["p1", "p2", "p3", "ada-house"]
    assert got["name"] == "Ada\u2019s system" and "Ada\u2019s system, 3 projects" in got["html"]
    assert "1 working" in got["html"] and "at rest" in got["html"] and 'data-ov="project"' in got["html"]
    assert sorted(got["kept"]) == ["ada-house", "p1", "p3"]          # the questions of its projects and of the lead's house, none of another place
    assert got["plain"]["kind"] == "project" and got["tableOnly"] is True
