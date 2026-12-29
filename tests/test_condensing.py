# ruff: noqa: E501
"""An agent whose memory is condensed says so: the record the hook leaves, how it ends, the state in the list, the words."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from src.orchestrator import condensing
from src.orchestrator.conversation import read_page
from src.orchestrator.home import sessions

_ROOT = Path(__file__).resolve().parents[1]
_STATIC = _ROOT / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node is not installed")
_ID = "0d5a1c2e-made-up00-sess-ion000000001"
_NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)


@pytest.fixture
def hook(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    monkeypatch.setenv("OSIRIS_CONDENSING_DIR", str(tmp_path / "condensing"))
    spec = importlib.util.spec_from_file_location("osiris_hook_condensing", _ROOT / "scripts" / "osiris_hook.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _line(**more: Any) -> str:
    return json.dumps(more) + "\n"


def _said(at: datetime, words: str = "On it.") -> str:
    return _line(type="assistant", timestamp=at.isoformat(), message={"role": "assistant", "content": [{"type": "text", "text": words}]})


@pytest.mark.parametrize(("trigger", "words", "by", "at"), [
    ("manual", "osiris self-compaction at 74% (>= 70%, per the ruling)", "osiris", 74), ("manual", "keep the names", "you", None),
    ("manual", None, "you", None), ("auto", "", "itself", None)])
def test_the_hook_says_since_when_and_who_asked_and_never_a_word_of_the_talk(hook: Any, tmp_path: Path, trigger: str, words: str | None, by: str, at: int | None) -> None:
    talk = tmp_path / "talk.jsonl"
    talk.write_text(_said(_NOW, "a secret"))
    hook._say_condensing({"session_id": _ID, "transcript_path": str(talk), "trigger": trigger, "custom_instructions": words})
    got = condensing.now({"sessionId": _ID})
    assert got and (got["by"], got["at"]) == (by, at) and abs(datetime.now(UTC) - datetime.fromisoformat(got["since"])) < timedelta(seconds=30)
    kept = (tmp_path / "condensing" / f"{_ID}.json").read_text()
    assert "secret" not in kept and "keep the names" not in kept
    hook._condensed(_ID)        # the session starts again
    assert condensing.now({"sessionId": _ID}) is None and not list((tmp_path / "condensing").iterdir())


def _record(folder: Path, talk: Path, since: datetime = _NOW) -> None:
    folder.mkdir(exist_ok=True)
    (folder / f"{_ID}.json").write_text(json.dumps({"since": since.isoformat(), "by": "osiris", "at": 74, "transcript": str(talk), "size": talk.stat().st_size}))


@pytest.mark.parametrize(("then", "goes_on"), [
    ("", True),
    (_said(_NOW + timedelta(seconds=1)), True),                                     # was still on its way to the file
    (_line(type="attachment", timestamp=_NOW.isoformat(), attachment={"type": "date"}), True),
    ('{"type":"system","subtype":"compact_boundary","timest', True),                # half a line
    (_line(type="system", subtype="compact_boundary", timestamp=(_NOW + timedelta(minutes=1)).isoformat()), False),
    (_said(_NOW + timedelta(seconds=9)), False),                                    # it works on: nothing holds it up
    (_line(type="user", timestamp=(_NOW + timedelta(seconds=5)).isoformat(), message={"content": "<local-command-stderr>Compaction canceled.</local-command-stderr>"}), False)])
def test_it_ends_with_what_comes_after_it_in_the_conversation(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, then: str, goes_on: bool) -> None:
    monkeypatch.setenv("OSIRIS_CONDENSING_DIR", str(tmp_path / "c"))
    talk = tmp_path / "talk.jsonl"
    talk.write_text(_line(type="system", subtype="compact_boundary", timestamp=(_NOW - timedelta(hours=1)).isoformat()))    # an earlier one
    _record(tmp_path / "c", talk)
    with talk.open("a") as f:
        f.write(then)
    assert (condensing.now({"sessionId": _ID}, _NOW + timedelta(minutes=2)) is not None) is goes_on


def test_it_ends_after_fifteen_minutes_and_a_strange_record_says_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OSIRIS_CONDENSING_DIR", str(tmp_path / "c"))
    talk = tmp_path / "talk.jsonl"
    talk.write_text("")
    _record(tmp_path / "c", talk)
    assert condensing.now({"sessionId": _ID}, _NOW + timedelta(minutes=14)) and condensing.now({"sessionId": _ID}, _NOW + timedelta(minutes=16)) is None
    for odd in ("", "[]", "{}", '{"since": "soon"}'):
        (tmp_path / "c" / f"{_ID}.json").write_text(odd)
        assert condensing.now({"sessionId": _ID}, _NOW) is None
    assert condensing.now({"sessionId": "../../etc/passwd"}, _NOW) is None and condensing.now({}, _NOW) is None


@pytest.mark.parametrize("status", [{"status": "busy"}, {"status": "idle", "state": "done"}, {"status": "waiting"}])
def test_the_list_says_condensing_in_place_of_working_idle_or_waiting(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, status: dict[str, str]) -> None:
    monkeypatch.setenv("OSIRIS_CONDENSING_DIR", str(tmp_path / "c"))
    talk = tmp_path / "talk.jsonl"
    talk.write_text("")
    jobs = {"a": {"sessionId": _ID, "updatedAt": _NOW.isoformat()}}
    row = {"id": "a", "pid": 7, **status}
    before = sessions([row], jobs, {}, _NOW)[0]
    assert before["state"] != "condensing" and "condensing" not in before
    _record(tmp_path / "c", talk)
    got = sessions([row], jobs, {}, _NOW + timedelta(minutes=1))[0]
    assert got["state"] == "condensing" and got["condensing"] == {"since": _NOW.isoformat(), "by": "osiris", "at": 74} and got["since"] == _NOW.isoformat()
    assert sessions([], jobs, {}, _NOW + timedelta(minutes=1))[0]["state"] == "stopped"         # not running: nothing condenses


def test_the_line_that_stays_says_who_asked_and_how_long_it_took(tmp_path: Path) -> None:
    def talk(args: str, **meta: Any) -> dict[str, Any]:
        path = tmp_path / "t.jsonl"
        path.write_text(_line(type="system", subtype="compact_boundary", timestamp=_NOW.isoformat(), compactMetadata={"preTokens": 300000, "postTokens": 9000, **meta})
                        + _line(type="user", isMeta=True, timestamp=_NOW.isoformat(), message={"content": f"<command-name>/compact</command-name>\n<command-message>compact</command-message>\n<command-args>{args}</command-args>"}))
        return next(i for i in read_page(path)["items"] if i["kind"] == "condensed")["condensed"]  # type: ignore[no-any-return]
    assert talk("osiris self-compaction at 74% (>= 70%)", trigger="manual", durationMs=62799) == {"before": 300000, "after": 9000, "by": "osiris", "at": 74, "ms": 62799}
    assert talk("", trigger="manual", durationMs=900) == {"before": 300000, "after": 9000, "by": "you", "ms": 900}
    assert talk("", trigger="auto", durationMs=46, precomputed=True)["by"] == "itself" and "ms" not in talk("", trigger="auto", durationMs=46, precomputed=True)


@needs_node
def test_the_words_while_it_goes_on_and_afterwards() -> None:
    assert _NODE is not None
    got = json.loads(subprocess.run([_NODE, "-e", """
      const c=require('./condensing.js'), m=require('./agentmark.js'), l=require('./agentlist.js'); global.homeAgo=(a,b)=>Math.round((b-Date.parse(a))/60000)+' min ago';
      const at='2026-12-29T12:00:00Z', a=(by,n)=>({state:'condensing',since:at,condensing:{since:at,by:by,at:n==null?null:n}}), now=Date.parse(at)+60000;
      const done=(x)=>c.condensedWords({at:at,condensed:Object.assign({before:300000,after:9000},x)},'Ada');
      process.stdout.write(JSON.stringify({word:m.markWords(a('osiris',74),now), short:m.markShort(a('osiris',74),now), mark:m.markSvg('condensing'), live:['osiris','you','itself'].map(b=>c.condensingLineHtml(a(b,b==='osiris'?74:null))),
        none:[c.condensingLineHtml(null), c.condensingLineHtml({state:'idle',condensing:a('you').condensing})], done:[done({by:'osiris',at:74,ms:62799}),done({by:'you',ms:60000}),done({by:'itself',ms:46})]}));"""],
        cwd=_STATIC, capture_output=True, text=True, timeout=30, check=True).stdout)
    assert got["short"] == "Condensing, 1 min"
    assert got["word"] == "Condensing its memory, 1 minute" and "crew-sym condensing" in got["mark"]
    assert "Its memory is being condensed since " in got["live"][0] and got["none"] == ["", ""]
    assert ["Osiris asked for it at 74%." in got["live"][0], "You asked for it." in got["live"][1], "It does so by itself, it was full." in got["live"][2]] == [True] * 3
    assert "Ada condensed its memory. Osiris asked for it at 74%. It took 1 min 3 s. It held about 300k tokens before and about 9k after." in got["done"][0]
    assert "You asked for it. It took 1 min. " in got["done"][1] and "It did so by itself, it was full. It held" in got["done"][2]
