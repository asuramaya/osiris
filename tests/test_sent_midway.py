# ruff: noqa: E501, E702
"""A message sent while the agent works: it stands where it was sent, says when it was read, and is told once, whatever
part of the record is read and however it arrives."""
from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import conversation as conv
from src.orchestrator import talk_search

from tests.test_calm_chat import _ITEMS, _js, needs_node
from tests.test_navigation_ui import _console, _run, chromium_available  # noqa: F401

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 40).decode()


def _t(s: int) -> str:
    return f"2026-12-23T10:{s // 60:02d}:{s % 60:02d}.000Z"


def _row(**o: Any) -> str:
    return json.dumps(o, separators=(",", ":"))   # as the record is written, without spaces


def _said(kind: str, s: int, content: Any, **extra: Any) -> str:
    return _row(parentUuid="p", type=kind, timestamp=_t(s), message={"role": kind, "content": content}, **extra)


def _step(n: int, s: int) -> list[str]:
    return [_said("assistant", s, [{"type": "tool_use", "id": f"c{n}", "name": "Bash", "input": {"command": f"make {n}"}}]),
            _said("user", s + 1, [{"type": "tool_result", "tool_use_id": f"c{n}", "content": f"out {n}"}])]


def _queue(op: str, s: int, content: str | None = None, **extra: Any) -> str:
    return _row(type="queue-operation", operation=op, timestamp=_t(s), sessionId="x", **({} if content is None else {"content": content}), **extra)


def _taken(s: int, prompt: Any, **extra: Any) -> str:
    return _row(parentUuid="p", isSidechain=False, attachment={"type": "queued_command", "prompt": prompt, "commandMode": "prompt", "origin": {"kind": "human"}, "timestamp": _t(s), **extra},
                type="attachment", timestamp=_t(s))


def _file(tmp: Path, *lines: Any) -> Path:
    f = tmp / "t.jsonl"
    f.write_text("\n".join(x for part in lines for x in ([part] if isinstance(part, str) else part)) + "\n")
    return f


def _stream(f: Path, one_by_one: bool = True) -> list[dict[str, Any]]:
    """What a page that listens from the first line has at the end, by the page's own merging."""
    size, cursor, got = f.stat().st_size, 0, []
    whole = f.read_bytes()
    part = f.with_name("live.jsonl")
    ends = [i + 1 for i, b in enumerate(whole) if b == 10] if one_by_one else [size]
    for end in ends:
        part.write_bytes(whole[:end])
        events, cursor = conv.events_after(part, cursor)    # every read starts anew, as after a lost connection
        got += [e for _, e, _ in events if "ok" not in e]
    return _js(f"let l=[]; for (const e of {json.dumps(got)}) l=t.talkMerge(l,[e]); return l;")


WORK = [_said("user", 0, "build it", origin={"kind": "human"}), *_step(1, 2)]
MID = [_queue("enqueue", 5, "use blue"), *_step(2, 6), _queue("remove", 9, "use blue", reason="absorbed_mid_turn"), _taken(5, "use blue"), *_step(3, 10),
       _said("assistant", 20, [{"type": "text", "text": "done"}])]


def test_it_stands_where_it_was_sent_and_says_when_it_was_read(tmp_path: Path) -> None:
    items = conv.read_page(_file(tmp_path, WORK, MID))["items"]
    assert [(i["kind"], i["text"]) for i in items] == [("operator", "build it"), ("step", ""), ("operator", "use blue"), ("step", ""), ("step", ""), ("answer", "done")]
    mine = items[2]
    assert mine["at"] == _t(5) and mine["midway"] == {"read": _t(9)} and "midway" not in items[0]


def test_words_before_it_are_not_the_answer_because_of_it(tmp_path: Path) -> None:
    f = _file(tmp_path, WORK, _said("assistant", 4, [{"type": "text", "text": "on it"}]), MID)
    assert [i["kind"] for i in conv.read_page(f)["items"]] == ["operator", "step", "note", "operator", "step", "step", "answer"]


def test_while_it_waits_it_says_so_and_one_taken_back_is_gone(tmp_path: Path) -> None:
    waits = _file(tmp_path, WORK, _queue("enqueue", 5, "use blue"), _step(2, 6))
    assert [i["midway"] for i in conv.read_page(waits)["items"] if "midway" in i] == [{"waiting": True}]
    for gone in (_queue("popAll", 9, "use blue"), _queue("remove", 9, "use blue")):
        f = _file(tmp_path, WORK, _queue("enqueue", 5, "use blue"), gone, _step(2, 10))
        assert [i["text"] for i in conv.read_page(f)["items"] if i["who"] == "you"] == ["build it"]


def test_an_older_record_without_a_reason_is_read_when_the_words_follow(tmp_path: Path) -> None:
    f = _file(tmp_path, WORK, _queue("enqueue", 5, "use blue"), _step(2, 6), _queue("remove", 9, "use blue"), _taken(5, "use blue"))
    assert [i["midway"] for i in conv.read_page(f)["items"] if "midway" in i] == [{"read": _t(9)}]


def test_pictures_come_with_it_though_its_first_line_has_no_words(tmp_path: Path) -> None:
    prompt = [{"type": "text", "text": "like this"}, {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": PNG}}]
    f = _file(tmp_path, WORK, _queue("enqueue", 5), _step(2, 6), _queue("remove", 9, "like this", reason="absorbed_mid_turn"), _taken(5, prompt), _step(3, 10))
    items = conv.read_page(f)["items"]
    assert [i["text"] for i in items] == ["build it", "", "like this", "", ""] and items[2]["midway"] == {"read": _t(9)}
    got = conv.read_image_ref(f, items[2]["images"][0]["ref"])
    assert got is not None and got[1] == "image/png" and got[0].startswith(b"\x89PNG")
    # before the words are known nothing is shown, not an empty message
    f = _file(tmp_path, WORK, _queue("enqueue", 5), _step(2, 6))
    assert [i["kind"] for i in conv.read_page(f)["items"]] == ["operator", "step", "step"]


LATE = [_queue("enqueue", 5, "use blue"), *_step(2, 6), _said("assistant", 8, [{"type": "text", "text": "done"}]), _queue("dequeue", 9),
        _said("user", 9, "use blue", origin={"kind": "human"}, promptSource="queued"), *_step(3, 10), _said("assistant", 20, [{"type": "text", "text": "blue now"}])]


def test_one_read_only_after_the_turn_stays_where_it_was_sent_and_the_answer_before_stays_an_answer(tmp_path: Path) -> None:
    items = conv.read_page(_file(tmp_path, WORK, LATE))["items"]
    assert [i["kind"] for i in items] == ["operator", "step", "operator", "step", "answer", "turn", "step", "answer"]
    assert items[2]["midway"] == {"read": _t(9)} and [i["text"] for i in items if i["text"] == "use blue"] == ["use blue"]


def test_an_idle_agent_gets_an_ordinary_message(tmp_path: Path) -> None:
    f = _file(tmp_path, WORK, _said("assistant", 4, [{"type": "text", "text": "done"}]), _queue("enqueue", 50, "go on"), _queue("dequeue", 50),
              _said("user", 50, "go on", origin={"kind": "human"}, promptSource="queued"))
    items = conv.read_page(f)["items"]
    assert [i["text"] for i in items] == ["build it", "", "done", "go on"] and "midway" not in items[3]


def test_notices_and_wake_ups_are_nobodys_words(tmp_path: Path) -> None:
    notice = "<task-notification>\n<task-id>b1</task-id>\n</task-notification>"
    f = _file(tmp_path, WORK, _queue("enqueue", 5, notice), _queue("remove", 6, notice, reason="absorbed_mid_turn"), _taken(5, notice, commandMode="task-notification"),
              _queue("enqueue", 7, "keep going"), _said("user", 7, "keep going", isMeta=True))
    assert [i["kind"] for i in conv.read_page(f)["items"]] == ["operator", "step", "automatic", "automatic"]   # both stand, folded


@pytest.mark.parametrize("tail", [MID, LATE])
def test_every_page_border_tells_it_once_and_the_same(tmp_path: Path, tail: list[str]) -> None:
    f = _file(tmp_path, WORK, tail)
    whole = conv.read_page(f)["items"]
    for limit in range(1, 6):
        seen, page = [], conv.read_page(f, limit=limit)
        while True:
            seen = page["items"] + seen
            if page["older"] is None:
                break
            page = conv.read_page(f, before=int(page["older"]), limit=limit)
        assert [(i["id"], i.get("midway"), i["kind"]) for i in seen] == [(i["id"], i.get("midway"), i["kind"]) for i in whole], limit


@needs_node
@pytest.mark.parametrize("tail", [MID, LATE])
def test_the_live_page_ends_as_a_reload_would(tmp_path: Path, tail: list[str]) -> None:
    f = _file(tmp_path, WORK, tail)
    want = [(i["id"], i["kind"], i["text"], i.get("midway")) for i in conv.read_page(f)["items"]]
    for one in (True, False):
        assert [(i["id"], i["kind"], i["text"], i.get("midway")) for i in _stream(f, one)] == want


@pytest.mark.timeout(120)   # a stream that never ends is a hang; 23 s alone
async def test_the_servers_stream_says_that_it_was_read(actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.api.app import create_app, get_pool
    sid, jobs, projects = "0a1b2c3d-0000-4000-8000-00000000abcd", tmp_path / "jobs", tmp_path / "projects"
    (jobs / "cafe1234").mkdir(parents=True); (projects / "-x").mkdir(parents=True)
    (jobs / "cafe1234" / "state.json").write_text(json.dumps({"sessionId": sid, "name": "Ada", "state": "working", "cwd": "/home/x/ada"}))
    (projects / "-x" / f"{sid}.jsonl").write_text("\n".join([*WORK, *MID]) + "\n")
    monkeypatch.setattr("src.orchestrator.home.JOBS", jobs); monkeypatch.setattr(conv, "PROJECTS", projects)
    app = create_app(); app.dependency_overrides[get_pool] = lambda: actions.pool
    real = conv.events_after

    def once(*a: Any) -> Any:
        app.state.shutting_down.set()        # one round, then the stream ends
        return real(*a)
    monkeypatch.setattr(conv, "events_after", once)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)), base_url="http://127.0.0.1:8011") as c:
        text = (await c.get("/sessions/cafe1234/conversation/stream?after=0", timeout=20)).text
    told = [(b.split("event: ")[1].split("\n")[0], json.loads(b.split("data: ")[1])) for b in text.split("\n\n") if "data: " in b]
    mine = [(kind, d["midway"]) for kind, d in told if "midway" in d]
    assert mine == [("item", {"waiting": True}), ("update", {"read": _t(9)}), ("update", {"read": _t(9)})]
    assert [d["tool"]["ok"] for kind, d in told if kind == "update" and "tool" in d and d["tool"]] == [True] * 3   # steps still get their results


def test_the_search_finds_the_words_and_its_place_leads_to_the_message(tmp_path: Path) -> None:
    f = _file(tmp_path, WORK, MID)
    mine = next(i for i in conv.read_page(f)["items"] if "midway" in i)
    hits = [h for off, raw, _ in conv.lines_forward(f, 0) if raw and talk_search._said(raw) for h in talk_search.hits_in_line(raw, off, ["blue"])]
    assert [h["at_item"] for h in hits] == [mine["alias"]] and hits[0]["who"] == "you"


_MID = _ITEMS + "const mine=(id,at,m)=>it(id,'operator',at,{midway:m,text:'mine '+id});\n"


@needs_node
def test_it_breaks_the_steps_in_two_and_while_it_waits_it_stands_under_the_running_one() -> None:
    got = _js(_MID + """const steps=[it('1','operator','00'),step('2','01'),step('3','02')], later=[step('4','05'),step('5','06')];
const own=require('./ownwords.js'), show=l=>t.talkStretches(own.ownOrder(l),true).map(g=>g.kind+':'+g.items.map(i=>i.id).join('')+(g.live?'*':''));
return {read:show(steps.concat([mine('m','03',{read:'2026-12-24T10:04:00Z'})],later)), waits:show(steps.concat([mine('m','03',{waiting:true})],later)),
 fates:[own.ownFate(mine('m','03',{waiting:true})), own.ownFate(mine('m','03',{read:'2026-12-24T10:04:00Z'})).replace(/\\d.*/,'#'), own.ownFate(mine('m','03',{})), own.ownFate(steps[0]), own.ownFate(Object.assign(mine('m','03',{waiting:true}),{text:'/compact keep the plan'})), own.ownFate(Object.assign(mine('m','03',{waiting:true}),{text:'/compactness'}))]};""")
    assert got["read"] == ["say:1", "stretch:23", "say:m", "stretch:45*"]
    assert got["waits"] == ["say:1", "stretch:2345*", "say:m"]
    assert got["fates"] == ["Sent, not read yet", "Sent while it was working · read at #", "", "", "Runs between two turns", "Sent, not read yet"]


@needs_node
def test_the_way_from_one_to_the_next() -> None:
    got = _js("""const {ownNext,ownLine}=require('./ownwords.js'), tops=[{id:'a',top:-900},{id:'b',top:200},{id:'c',top:500}], id=x=>x&&x.id;
return [id(ownNext(tops,-1,200,null)), id(ownNext(tops,1,200,null)), id(ownNext(tops,-1,300,'c')), id(ownNext(tops,1,300,'c')), id(ownNext(tops,1,300,'b')), ownLine({text:'\\n  first line\\nsecond'}), ownLine({text:'',images:[{}]})];""")
    assert got == ["a", "c", "b", None, "c", "first line", "A picture"]


@pytest.mark.parametrize("width", [1500, 390])
def test_in_the_page_the_last_own_message_stays_readable_and_the_jumps_lead_to_each(chromium_available: bool, width: int) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, [], "?open=agent%3Ajob1&v=chat")
            page.set_default_timeout(15000)
            await page.wait_for_function("typeof TALK !== 'undefined' && TALK.job === 'job1' && !!document.getElementById('talk-body').firstChild")
            await page.wait_for_timeout(500)
            await page.evaluate("""() => { const at = n => new Date(Date.UTC(2026, 11, 24, 10, n)).toISOString(), l = [];
              const say = (id, n, m) => l.push({ id, kind: 'operator', who: 'you', at: at(n), text: 'mine ' + id, tool: null, ...(m ? { midway: m } : {}) });
              const note = n => l.push({ id: 'n' + n, kind: 'note', who: 'agent', at: at(n), text: ('Words of the work. ').repeat(60), tool: null });
              say('a', 0); for (let n = 1; n < 9; n++) note(n); say('b', 9, { read: at(10) }); for (let n = 11; n < 20; n++) note(n); say('c', 20, { waiting: true });
              TALK.items = l; TALK.older = null; TALK.follow = true; talkPaint(); }""")
            await page.wait_for_function("!TALK.holding"); await page.wait_for_timeout(300)
            bar = "[document.getElementById('own-bar').hidden, (document.querySelector('#own-bar .own-words') || {}).textContent]"
            seen = "[...document.querySelectorAll('.talk-turn.you')].filter(e => { const b = document.getElementById('talk-body').getBoundingClientRect(), r = e.getBoundingClientRect(); return r.top >= b.top && r.bottom <= b.bottom; }).map(e => e.dataset.item)"
            out: dict[str, Any] = {"bar": await page.evaluate(bar), "foot": await page.evaluate(seen), "last": await page.evaluate("[...document.querySelectorAll('#talk-body [data-item]')].pop().dataset.item")}
            out["sizes"] = await page.evaluate("[...document.querySelectorAll('#own-bar, [data-own-jump]')].map(b => { const r = b.getBoundingClientRect(); return Math.min(r.width, r.height); })")
            out["folded"] = await page.evaluate("document.querySelectorAll('details .talk-turn.you').length")

            async def press(what: str) -> Any:
                await page.click(what); await page.wait_for_timeout(700); return await page.evaluate(seen)
            out["on bar"] = await press("#own-bar"); out["up"] = await press("[data-own-jump='-1']"); out["bar at the first"] = await page.evaluate(bar)
            out["down"] = await press("[data-own-jump='1']"); out["errors"] = errors
            await browser.close(); return out
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["bar"] == [False, "mine b"] and got["foot"] == ["c"] and got["last"] == "c" and got["folded"] == 0
    assert min(got["sizes"]) >= 32
    assert "b" in got["on bar"] and "a" in got["up"] and got["bar at the first"][0] is True and "b" in got["down"], got
