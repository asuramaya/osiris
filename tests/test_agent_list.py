"""The agent list: a time is never followed by a second 'ago'."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"


def test_a_time_is_never_followed_by_a_second_ago() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    script = """
const c=require('./crew.js'); const now=Date.parse('2026-12-24T12:00:00Z');
const status=c.crewStatusHtml({context:40,at:(now-8*3600e3)/1000},'Ada',now);
const work=c.crewWorkHtml({piles:[{key:'yours',name:'Yours',count:1}],items:[{id:'a',pile:'yours',
  title:'t',why:'w',touched:new Date(now-8*3600e3).toISOString(),can:[]}]},
  {busy:{},said:{},drafts:{},who:false,undo:null},now);
process.stdout.write(JSON.stringify({status,work}));
"""
    out = json.loads(subprocess.run([node, "-e", script], cwd=_STATIC, capture_output=True,
                                    text=True, timeout=30, check=True).stdout)
    assert "ago ago" not in out["status"] and "ago ago" not in out["work"]
    assert "8 hours ago" in out["status"] and "Last touched 8 hours ago." in out["work"]
