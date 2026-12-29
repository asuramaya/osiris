# ruff: noqa: E501
"""One thing, one home: a piece of work on the right side opens its story, where the card in "For you" opens it; what is asked of
the person is answered where it is asked. Made-up names."""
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


@needs_node
def test_a_piece_of_work_opens_its_story_and_a_question_asked_of_you_opens_in_place() -> None:
    script = f"""
const s=require({json.dumps(str(_STATIC / 'side.js'))}); global.homeAgo=()=>'2 hours ago';
const raw=(id)=>({{id,title:'Mend the lamp',project:'harbor',who:'ada',can:['close']}});
const row=(pile,kind)=>Object.assign({{key:'w:'+pile, kind, pile, title:'Mend the lamp', project:'harbor', at:'2026-12-29T00:00:00Z', opened:'2026-12-29T00:00:00Z', raw:raw('3f2a')}});
const st={{scope:{{kind:'global'}},data:{{}}}};
const html=(r)=>s.sideEntryHtml(r,st,Date.parse('2026-12-29T02:00:00Z'));
process.stdout.write(JSON.stringify({{going:html(row('working','work')), asked:html(row('yours','work')), needs:html(Object.assign(row('yours','needs'),{{raw:{{id:'3f2a',source:'thread',title:'Which colour?',acts:['answer']}}}}))}}));"""
    done = subprocess.run([_NODE or "node", "-e", script], cwd=_STATIC, capture_output=True, text=True, timeout=30, check=True)
    got: Any = json.loads(done.stdout)
    assert 'data-story="3f2a"' in got["going"] and "data-det-open" not in got["going"]
    assert "data-det-open" in got["asked"] and "data-story" not in got["asked"]
    assert "data-det-open" in got["needs"] and "data-story" not in got["needs"]
