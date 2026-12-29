# ruff: noqa: E501
"""One mail written to several people stands as one line in the table, which says to whom (table.js)."""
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
    head = (f"const t=require({json.dumps(str(_STATIC / 'table.js'))});global.document={{getElementById:()=>null,addEventListener(){{}}}};"
            "const row=(id,to,at,title='Merge main before your next hash',who='seat:a')=>({id,type:'Message',who,who_name:'emil',title,created_at:at,to});")
    done = subprocess.run([_NODE, "-e", head + body], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_copies_of_one_mail_stand_as_one_line_that_says_to_whom() -> None:
    got = _node("""
      const rows=[row('1',['ada'],'2026-12-28T10:00:00.100Z'),row('2',['bo'],'2026-12-28T10:00:00.300Z'),row('3',['cy'],'2026-12-28T10:00:00.500Z'),row('4',['dee'],'2026-12-28T10:00:00.700Z'),
        row('5',['ada'],'2026-12-28T10:05:00.000Z'),row('6',['ada'],'2026-12-28T10:00:01Z','Another word')];
      const one=t.tbJoinMail(rows);
      process.stdout.write(JSON.stringify({ids:one.map(r=>r.id),to:one[0].to,words:t.tbToWords(one[0].to),two:t.tbToWords(['ada','bo']),three:t.tbToWords(['a','b','c']),single:t.tbToWords(['a']),html:t.tbRowHtml(one[0]),joined:Object.keys(t.TB.joined)}));""")
    assert got["ids"] == ["1", "5", "6"]                      # a later send of the same words, and other words, are other lines
    assert got["to"] == ["ada", "bo", "cy", "dee"] and got["joined"] == ["2", "3", "4"]
    assert got["words"] == "to Ada, Bo and 2 more" and got["two"] == "to Ada and Bo" and got["three"] == "to A, B and C" and got["single"] == ""
    assert 'class="tb-to">to Ada, Bo and 2 more' in got["html"] and "tb-mail" in got["html"]
