"""The Lineage filter for the details view: rows from the read, the lower part, the foot, and
that it stands in the agent scope only. The page's own code runs in node."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(_NODE is None, reason="node is not installed")


def js(expression: str, **given: Any) -> Any:
    assert _NODE is not None
    args = "".join(f"const {k}={json.dumps(v)};" for k, v in given.items())
    script = (f"const c=require({json.dumps(str(_STATIC / 'lineage.js'))});{args}"
              f"process.stdout.write(JSON.stringify({expression}))")
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30,
                          check=True)
    return json.loads(done.stdout)


def row(number: int, **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "number": number, "agent": "agent:x", "model": "claude-opus-5-6",
        "harness": "claude-code", "since": "2026-12-24T02:03:48+00:00",
        "until": "2026-12-24T04:50:06+00:00", "holds_now": False, "began": "condensed",
        "ended": "model changed", "wrote_anything": True, "handoff": None, "held_twice": False}
    return {**base, **kw}


READ: dict[str, Any] = {
    "seat": "seat:x", "total": 141, "counted": 89, "offset": 52, "rests_on_offset": True,
    "rows": [row(141, holds_now=True, until=None, ended=None),
             row(140, handoff="Pick up the chin."), row(139, began="not recorded")],
    "next_before": 139, "more": True, "earlier": None}


def test_the_filter_stands_in_the_agent_scope_only() -> None:
    assert js("c.lineageFilterFor({kind:'agent',id:'j'})") == ["lineage", "Lineage"]
    assert js("c.lineageFilterFor({kind:'project',id:'p'})") is None
    assert js("c.lineageFilterFor({kind:'global'})") is None
    assert js("c.lineageFilterFor(null)") is None


def test_rows_come_in_the_order_read_with_plain_titles_and_keys() -> None:
    rows = js("c.lineageRows(r)", r=READ)
    assert [r["title"] for r in rows] == [
        "Generation 141, condensed, now", "Generation 140, condensed", "Generation 139"]
    assert [r["key"] for r in rows] == ["l:141", "l:140", "l:139"]
    assert rows[0]["mark"] == "●" and rows[1]["mark"] == "·"
    assert all(r["kind"] == "lineage" and r["at"] for r in rows)
    assert js("c.lineageRows(null)") == [] and js("c.lineageRows({})") == []


def test_the_lower_part_says_everything_in_words_and_nothing_as_an_id() -> None:
    rows = js("c.lineageRows(r)", r=READ)
    low = js("c.lineageLower(rows[1], r, 0)", rows=rows, r=READ)
    for words in ("Generation 140, condensed", "from 2026-12-24 02:03 UTC to 2026-12-24 04:50 UTC",
                  "Began because", "condensed", "Ended because", "model changed",
                  "claude-opus-5-6", "claude-code", "Yes.", "Pick up the chin.",
                  "52 earlier generations that have no record here"):
        assert words in low, words
    assert "agent:x" not in low and "seat:x" not in low
    now = js("c.lineageLower(rows[0], r, 0)", rows=rows, r=READ)
    assert "It has not ended." in now and "to now" in now
    unknown = js("c.lineageLower(rows[2], r, 0)", rows=rows, r=READ)
    assert "The reason was not recorded." in unknown and "None." in unknown
    assert "Choose a generation" in js("c.lineageLower(null, r, 0)", r=READ)


def test_a_held_twice_and_a_silent_generation_are_said() -> None:
    r = {**READ, "rows": [row(7, held_twice=True, wrote_anything=False)]}
    low = js("c.lineageLower(c.lineageRows(r)[0], r, 0)", r=r)
    assert "Counted once, it is the same mind." in low
    assert "No, it left nothing behind." in low


def test_hostile_words_from_the_server_are_escaped() -> None:
    r = {**READ, "rows": [row(3, handoff="<img src=x onerror=alert(1)>", model="<b>m</b>")]}
    low = js("c.lineageLower(c.lineageRows(r)[0], r, 0)", r=r)
    assert "<img" not in low and "<b>m" not in low and "&lt;img" in low


def test_the_foot_says_the_earlier_line_once_and_pages_with_a_real_button() -> None:
    assert "Reading older generations" in js("c.lineageFoot(r)", r=READ)
    assert 'data-lineage-more="139"' in js("c.lineageFoot(r)", r=READ)
    last = {**READ, "more": False, "next_before": None,
            "earlier": {"count": 52, "words": "52 earlier generations, no record here"}}
    foot = js("c.lineageFoot(r)", r=last)
    assert "52 earlier generations, no record here." in foot and "<button" not in foot
    plain = {**READ, "rests_on_offset": False, "more": False, "next_before": None}
    assert js("c.lineageFoot(r)", r=plain) == ""
    assert js("c.lineageFoot(null)") == ""


def test_the_number_is_plain_digits_and_says_when_it_rests_on_an_offset() -> None:
    assert js("c.lineageNumber({number:90,rests_on_offset:false})") == "Generation 90"
    assert "counted from a known starting point" in js(
        "c.lineageNumber({number:140,rests_on_offset:true})")
    assert js("c.lineageNumber(null)") == "" and js("c.lineageNumber({number:0})") == ""


def test_the_path_pages_by_generation_and_escapes_the_reference() -> None:
    assert js("c.lineagePath('agent:a b')") == "/agents/lineage?ref=agent%3Aa%20b&limit=20"
    assert js("c.lineagePath('seat:x',139)").endswith("&before=139")
