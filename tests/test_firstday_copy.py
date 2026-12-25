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
