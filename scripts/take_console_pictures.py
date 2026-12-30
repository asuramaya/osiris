# ruff: noqa: E501
"""Take the pictures of docs/images/PICTURES.md again, all of them, from made-up data.

    uv run python scripts/take_console_pictures.py [OUT_DIR [NAME ...]]

The console is the real page (src/ui/static) in a browser; every answer it asks the server for is
made up here (the same stub as the browser tests, tests/test_navigation_ui.py, with more rows). Nothing
real is read and nothing is written: the pictures are the same each time. Each is taken light and dark
at 1440 px wide; the phone pictures are taken at 390 px. Needs the browser the tests use (Playwright)."""
from __future__ import annotations

import asyncio
import json
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from playwright.async_api import async_playwright  # noqa: E402
from tests.test_navigation_ui import _STORY, _THING, _ada, _console, _until  # noqa: E402

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "images"
ISO = "2026-12-23T12:00:00+00:00"
EARLIER = "2026-12-21T09:00:00+00:00"
WHO = ["Ada", "Bo", "Cy"]
PROJECTS = ["alpha", "beta", "gamma"]
KINDS = [("Decision", "decision"), ("Thread", "work item"), ("Commit", "commit"), ("Message", "message"), ("Reference", "reference")]
TITLES = [
    "Use felt on the north shed roof", "The gutter is mended and holds in the rain", "Waits for you: try the new lamp and say if it is bright enough",
    "Handoff from Bo: the yard lamps are wired and tested", "Pinned: the supplier list is checked every Monday", "The test for the shed door passes",
    "Please make the lamp in the yard bright again", "Ordering felt for the south roof", "A change to the lamp setting is ready",
    "How to mend a shed roof", "Look at the wiring of the yard", "The week's plan is posted"]


def rows(place: str | None) -> list[dict[str, Any]]:
    out = []
    for i, title in enumerate(TITLES * 3):
        kind = KINDS[i % len(KINDS)][0]
        out.append({"id": f"{kind.lower()}:{i:012d}", "type": kind, "title": title, "label": title, "who_name": WHO[i % 3],
                    "project": place or PROJECTS[i % 3], "created_at": ISO if i < 4 else EARLIER, "made_at": ISO if i < 4 else EARLIER, "canonical": f"{kind.lower()}:{i}"})
    return out


async def route_more(page: Any) -> None:
    def ok(data: Any) -> dict[str, Any]:
        return {"status": 200, "content_type": "application/json", "body": json.dumps(data)}

    async def more(route: Any) -> None:
        req = route.request
        path = req.url.replace("http://osiris.test", "")
        bare = path.split("?")[0]
        if bare == "/compositions/run-spec":
            spec = json.loads(req.post_data or "{}").get("spec", {}).get("scope", {})
            place = (spec.get("project") or [None])[0]
            await route.fulfill(**ok({"composition": "table", "kind": "objects", "count": 36, "items": rows(place)}))
        elif bare == "/objects/new":
            await route.fulfill(**ok({"n": 4}))
        elif bare == "/needs":
            def ask(i: str, who: str, text: str) -> dict[str, Any]:
                return {"source": "request", "id": i, "title": text, "text": text, "project": "alpha", "who": who, "since": ISO, "headline": None,
                        "automatic": False, "label": "To decide", "acts": [], "via": "/home/answer", "session": "j2" if who == "Cleo" else None, "command": None,
                        "decide": {"ok": True}}
            await route.fulfill(**ok({"items": [ask("11", "Ada", "Is the lamp in the yard bright enough?"), ask("12", "Bo", "Can I delete the old logs?")],
                                      "count": 2, "needs_you": 2, "made_of": {}, "older_requests": 0, "flags": {}, "put_off": [], "put_off_count": 0}))
        elif bare == "/global":
            await route.fulfill(**ok({"working": 1, "idle": 2, "needs_you": 2, "unread": 1, "unreadable": [], "problems": [],
                                      "plan": {"five_hour": 34, "seven_day": 12, "five_hour_resets": None, "seven_day_resets": None},
                                      "backup": {"last_ok": ISO, "late": False, "detail": ""}}))
        elif bare == "/story":
            made_up = dict(_STORY, id=str(uuid.UUID(int=1)), exchange=[dict(m, who=("Bo" if m["who"].endswith("bo-i") else "Ada")) for m in _STORY["exchange"]])
            await route.fulfill(**ok(_THING if "ref%3Aref" in path or "ref=ref" in path else made_up))
        elif bare.endswith("/conversation") and bare.startswith("/projects/"):
            await route.fulfill(**ok({"id": 7}))
        elif bare == "/conversations/7":
            def msg(i: int, frm: str, to: list[str], text: str, **more: Any) -> dict[str, Any]:
                return {"id": i, "from": frm, "to": to, "text": text, "at": ISO, "ask": False, "event": False, "thread": i, "reply_to": None, **more}
            await route.fulfill(**ok({"items": [
                msg(1, "Ada", ["Bo"], "The gutter on the north shed is mended. Decided in decision:aaaaaaaaaaaa."),
                msg(2, "Bo", ["Ada"], "Good. Please check the lamp in the yard next."),
                msg(3, "Ada", ["You"], "Is the lamp in the yard bright enough?", ask=True, open_for=["You"])], "older": None, "total": 3}))
        elif bare == "/map/global":
            groups = [{"key": "work", "name": "Work", "kinds": ["Decision", "Thread"], "n": 9980}, {"key": "changes", "name": "Changes", "kinds": ["Commit"], "n": 6650},
                      {"key": "messages", "name": "Messages", "kinds": ["Message"], "n": 3320}, {"key": "knowledge", "name": "Knowledge", "kinds": ["Reference"], "n": 120}]
            projects = [{"name": n, "things": t, "new": 3, "last": ISO if n in ("alpha", "beta", "harbor") else EARLIER, "kinds": {"Decision": t // 4, "Thread": t // 4, "Commit": t // 3, "Message": t // 6}}
                        for n, t in (("alpha", 9000), ("beta", 3200), ("gamma", 900), ("harbor", 5200), ("orchard", 700), ("bakery", 420), ("tides", 300), ("letters", 240))]
            agents = [{"id": f"agent:{n.lower()}", "name": n, "project": p, "state": s, "session": "j1"} for n, p, s in (
                ("Ada", "alpha", "working"), ("Bo", "alpha", "idle"), ("Eve", "alpha", "working"), ("Cy", "beta", "waiting"), ("Dee", "harbor", "working"), ("Finn", "harbor", "idle"), ("Gus", "orchard", None))]
            agents.append({"id": "operator", "name": None, "project": None})
            lines = [["ada", "bo", 24], ["ada", "eve", 12], ["ada", "cy", 6], ["bo", "dee", 3], ["dee", "finn", 15], ["cy", "finn", 2]]
            await route.fulfill(**ok({"until": ISO, "since": EARLIER, "projects": projects, "quiet": [], "forks": [], "agents": agents, "groups": groups,
                                      "systems": [{"lead": "agent:cy", "name": "Cy", "projects": ["beta", "gamma", "orchard"]}],
                                      "unfiled": {"things": 7, "kinds": {}}, "upkeep": {"things": 52, "kinds": {}},
                                      "lines": [[f"agent:{a}", f"agent:{b}", n, ISO] for a, b, n in lines] + [["agent:ada", "operator", 9, ISO], ["agent:cy", "operator", 4, ISO]]}))
        elif bare.startswith("/map/project/"):
            agents = [{"id": f"agent:{n.lower()}", "name": n, "state": s, "session": "j1", "sessions": ["j1"], "project": "alpha"} for n, s in (("Ada", "working"), ("Bo", "idle"), ("Eve", "working"))]
            kinds = [{"type": "Decision", "name": "Decisions", "group": "work", "story": True}, {"type": "Commit", "name": "Commits", "group": "changes", "story": True},
                     {"type": "Message", "name": "Messages", "group": "messages", "story": True}, {"type": "Thread", "name": "Threads", "group": "work", "story": True}]
            t0 = 1766491200
            things = [[f"{kinds[i * 7 % 4]['type'].lower()}:{i:012d}", i * 7 % 4, t0 - i * 700, (0, 0, 1, 2, 0, 1)[i % 6], TITLES[i % len(TITLES)]] for i in range(460)]
            await route.fulfill(**ok({"project": "alpha", "days": 4, "since": EARLIER, "until": ISO, "ended": None, "all": 9000, "people": {"Agent": 3},
                                      "left_out": 0, "agents": agents, "kinds": kinds, "groups": [{"key": "work", "name": "Work"}, {"key": "changes", "name": "Changes"}, {"key": "messages", "name": "Messages"}],
                                      "things": things, "lines": [["agent:ada", "agent:bo", 24, ISO], ["agent:ada", "agent:eve", 12, ISO]], "joined": [], "links": []}))
        elif bare == "/story/links":
            def tie(way: str, kind: str, words: str, titles: list[str]) -> dict[str, Any]:
                return {"direction": way, "type": words.split()[0], "n": len(titles), "kinds": [{"kind": kind, "n": len(titles)}], "words": words, "last": ISO,
                        "examples": [{"ref": f"{kind.lower()}:{words[:4]}{i}", "kind": kind, "text": t, "at": EARLIER} for i, t in enumerate(titles)]}
            await route.fulfill(**ok({"links_total": 8, "links": [
                tie("out", "Decision", "cites 2 decisions", [TITLES[0], TITLES[4]]), tie("out", "Thread", "answers 1 thread", [TITLES[6]]), tie("in", "Commit", "carried out by 3 commits", [TITLES[1], TITLES[5], TITLES[8]]),
                tie("in", "Message", "named in 1 message", [TITLES[11]]), tie("out", "SoftwareProject", "belongs to 1 project", ["alpha"])]}))
        elif bare == "/story/known":
            await route.fulfill(**ok({"known": {"decision:aaaaaaaaaaaa": "decision:aaaaaaaaaaaa"}}))
        elif bare == "/messages":
            await route.fulfill(**ok({"waiting": 2, "items": [], "total": 0}))
        elif bare == "/talks":
            def talk(key: str, kind: str, title: str, people: list[str], who: str, text: str, n: int, unread: int = 0, project: str | None = None) -> dict[str, Any]:
                return {"id": key, "kind": kind, "title": title, "project": project, "people": people, "with_you": "You" in people,
                        "last": {"from": who, "text": text, "line": text, "at": ISO, "event": False}, "count": n, "unread_for_you": unread, "waiting": [], "state": "open"}
            await route.fulfill(**ok({"items": [
                talk("d:ada|operator", "direct", "Ada", ["Ada"], "Ada", "Is the lamp in the yard bright enough?", 3, 1),
                talk("d:ada|bo", "direct", "Ada and Bo", ["Ada", "Bo"], "Bo", "Good. Please check the lamp in the yard next.", 12),
                talk("g:ada|bo|cy", "group", "Ada, Bo and Cy", ["Ada", "Bo", "Cy"], "Cy", "The felt for the south roof is ordered.", 5),
                talk("d:bo|cy", "direct", "Bo and Cy", ["Bo", "Cy"], "Cy", "Thanks, I will take the early shift.", 7),
                talk("p:alpha", "project", "alpha", [], "Ada", "The gutter on the north shed is mended.", 40, 1, "alpha"),
                talk("p:beta", "project", "beta", [], "Cy", "The supplier list is checked.", 22, 0, "beta")], "older": None}))
        elif bare.startswith("/talks/") and bare.count("/") == 2:
            def say(i: int, frm: str, to: list[str], text: str, **more: Any) -> dict[str, Any]:
                return {"id": i, "from": frm, "to": to, "text": text, "line": text, "at": ISO, "ask": False, "event": False, "you": frm == "You", "thread": i, "reply_to": None, "answered": False, **more}
            long = "The lamp was wired to the old switch, which also runs the pump. " * 6
            await route.fulfill(**ok({"id": bare.split("/")[2], "kind": "direct", "title": "Ada and Bo", "people": ["Ada", "Bo"], "older": None, "items": [
                say(1, "Ada", ["Bo"], "The gutter on the north shed is mended."),
                say(2, "Bo", ["Ada"], "Good. Please check the lamp in the yard next.", reply_to=1),
                say(3, "Ada", ["Bo"], long, line="The lamp was wired to the old switch, which also runs the pump."),
                say(4, "Bo", ["Ada"], "Understood. I will give it its own switch.", reply_to=3)]}))
        elif bare == "/sessions/j1/conversation":
            items = [{"id": "100.0", "at": ISO, "who": "you", "tool": None, "text": "Make the lamp bright"},
                     {"id": "200.0", "at": ISO, "who": "agent", "tool": None, "text": "The bulb setting was reset. It is written down in decision:aaaaaaaaaaaa."}]
            await route.fulfill(**ok({"items": items, "older": None, "latest": "300", "name": "Ada"}))
        else:
            await route.fallback()
    await page.route("**/*", more)


async def take(theme: str, width: int, name: str, go: Any) -> None:
    async with async_playwright() as p:
        browser, page, errors = await _console(p, width, [])
        await page.set_viewport_size({"width": width, "height": 900 if width > 500 else 844})
        await route_more(page)
        await page.reload()    # what the page read before these answers were made up is read again
        await _until(page, "!!document.querySelector('#nav-items .lens-item') && !!HOME_DATA")
        await page.evaluate(f"document.documentElement.dataset.theme = '{theme}'")
        try:
            await go(page)
        except Exception:
            OUT.mkdir(parents=True, exist_ok=True)
            await page.screenshot(path=str(OUT / f"FAILED-{name}-{theme}.png"))
            raise
        await page.wait_for_timeout(600)
        OUT.mkdir(parents=True, exist_ok=True)
        shot = await page.evaluate("typeof window.__clip === 'object' ? window.__clip : null")
        if shot:
            await page.screenshot(path=str(OUT / f"{name}-{theme}.png"), clip=shot)
        else:
            await page.screenshot(path=str(OUT / f"{name}-{theme}.png"))
        if errors:
            print(name, theme, "page errors:", errors[:2])
        await browser.close()


async def global_table(page: Any) -> None:
    await page.evaluate("localStorage.setItem('osiris.table.looked.*', '2026-12-22T00:00:00+00:00')")
    await page.locator("#nav-browse:visible, .chin-tab[data-tab=browse]:visible").first.click()
    await _until(page, "document.querySelector(\"#gm-bar [data-gm='table']\")")
    await page.locator("[data-gm='table']").first.click()
    await _until(page, "document.querySelectorAll('#tb .tb-row').length > 3")


async def global_map(page: Any) -> None:
    await page.locator("#nav-browse:visible, .chin-tab[data-tab=browse]:visible").first.click()
    await _until(page, "GM.data && GM.view && GM.nodes.length")
    await page.wait_for_timeout(1500)


async def project_map(page: Any) -> None:
    await global_map(page)
    await page.evaluate("gmInto('p:alpha')")
    await _until(page, "GM.inside && IM.data")
    await page.wait_for_timeout(1500)


async def map_ties(page: Any) -> None:
    await project_map(page)
    await page.evaluate("gmPress(IM.shown.find(t => t.kind.type === 'Decision'))")
    await _until(page, "document.querySelector('#det-side [data-mp=ties]')")
    await page.locator("[data-mp=ties]").click()
    await _until(page, "TIE.ref")
    await page.wait_for_timeout(900)


async def project_switch(page: Any) -> None:
    await page.evaluate("talkOpenProject('alpha', false)")
    await _until(page, "document.querySelector('[data-tb=view]')")


async def story(page: Any) -> None:
    await _ada(page)
    await page.evaluate("storyOpen('message:2')")
    await _until(page, "document.querySelector('#story-page .sty-cols')")


async def story_other(page: Any) -> None:
    await _ada(page)
    await page.evaluate("storyOpen('ref:g')")
    await _until(page, "document.querySelector('#story-page .sty-thing')")


async def name_in_chat(page: Any) -> None:
    await _ada(page)
    await _until(page, "document.querySelectorAll('#talk-body .sty-ref').length >= 1")
    # only the conversation, without the box and its notice
    await page.evaluate("(() => { const r = document.getElementById('talk-body').getBoundingClientRect(); window.__clip = { x: Math.round(r.left), y: Math.round(r.top), width: Math.round(r.width), height: 260 }; })()")


# The first picture of the guide: one agent's conversation, with its project's work beside it. Made-up people and
# words (a kitchen and a weather station), the same each time.
_PEOPLE = [("j1", "Ada", "recipes", "working", 41), ("j2", "Cleo", "recipes", "waiting", 63), ("j3", "Ben", "recipes", "working", 18),
           ("j4", "Dora", "weather-station", "idle", 27), ("j5", "Emil", "weather-station", "idle", 72), ("j6", "Fay", "home-page", "waiting", 35)]


def _says(state: str, words: str) -> dict[str, Any]:
    """The one sentence the server gives for an agent (home.says), as the pictures' made-up people say it."""
    if state == "working":
        return {"before": "", "words": words, "at": None, "kind": "works"}
    if state == "waiting":
        return {"before": "Asks you:", "words": words, "at": ISO, "kind": "asks"}
    return {"before": "Last:", "words": "The export is written and its tests pass.", "at": ISO, "kind": "last"}


def _step(i: int, name: str, summary: str) -> dict[str, Any]:
    return {"id": f"{i}.0", "kind": "step", "who": "tool", "text": "", "at": ISO, "tool": {"name": name, "summary": summary, "ok": True, "ended": ISO, "detail": "", "view": {"kind": "command", "command": summary, "output": "done"}}}


async def route_console(page: Any) -> None:
    def ok(data: Any) -> dict[str, Any]:
        return {"status": 200, "content_type": "application/json", "body": json.dumps(data)}

    async def more(route: Any) -> None:
        bare = route.request.url.replace("http://osiris.test", "").split("?")[0]
        if bare == "/home":
            sessions = [{"id": i, "name": n, "project": pr, "state": st, "line": "Writing the export" if i == "j1" else "", "at": ISO, "can": ["send"], "object": None, "url": "", "session": i,
                         "says": _says(st, "Writing the export" if st == "working" else "Should the old exports be kept or deleted?")} for i, n, pr, st, _c in _PEOPLE]
            await route.fulfill(**ok({"since": ISO, "unsure": False, "needs_you": [], "older_requests": 0, "happened": [], "sessions": sessions}))
        elif bare == "/agents/status":
            await route.fulfill(**ok({"sessions": {i: {"children": [], "status": {"context": c}} for i, _n, _p, _s, c in _PEOPLE}, "usage": None}))
        elif bare == "/needs":
            def ask(i: str, who: str, pr: str, text: str) -> dict[str, Any]:
                return {"source": "request", "id": i, "title": text, "text": text, "project": pr, "who": who, "since": ISO, "headline": None, "automatic": False,
                        "label": "To decide", "acts": [], "via": "/home/answer", "session": "j2" if who == "Cleo" else None, "command": None, "decide": {"ok": True}}
            items = [ask("21", "Cleo", "recipes", "Should the old exports be kept or deleted?"), ask("22", "Fay", "home-page", "Which colour for the header?")]
            await route.fulfill(**ok({"items": items, "count": 2, "needs_you": 2, "made_of": {}, "older_requests": 0, "flags": {"j2": 1, "j6": 1}, "put_off": [], "put_off_count": 0}))
        elif bare == "/work":
            def item(i: str, title: str, pile: str, who: str) -> dict[str, Any]:
                return {"id": i, "title": title, "pile": pile, "why": "owner", "project": "recipes", "kind": "obligation", "who": who, "opened": ISO, "touched": ISO,
                        "automatic": False, "default_owner": False, "can": [], "headline": None}
            items = [item("w1", "Write the export command", "working", "Ada"), item("w2", "Try the import with an old file", "working", "Ben"),
                     item("w3", "Say what the notes folder is for", "waiting", "Cleo"), item("w4", "Check the shopping list page", "waiting", "Cleo"),
                     item("w5", "Add a test for two time zones", "finished", "Ada")]
            piles = [{"key": k, "name": n, "count": c, "automatic": 0, "by_default": 0} for k, n, c in (("yours", "For you", 0), ("working", "Going on", 2), ("waiting", "Waiting", 2), ("finished", "Maybe done", 1), ("old", "Waiting", 0))]
            await route.fulfill(**ok({"piles": piles, "projects": [{"name": "recipes", "count": 5}], "items": items, "older": None}))
        elif bare == "/home/startable":
            await route.fulfill(**ok({"seats": [{"id": "s1", "name": "Gus", "project": "recipes", "last_worked": ISO,
                                                 "says": {"before": "Not running. Left off:", "words": "The shopping list page is half done.", "at": ISO, "kind": "off"}}]}))
        elif bare == "/global":
            await route.fulfill(**ok({"working": 2, "idle": 4, "needs_you": 2, "unread": 3, "unreadable": [], "problems": [],
                                      "plan": {"five_hour": 34, "seven_day": 22, "five_hour_resets": None, "seven_day_resets": None},
                                      "backup": {"last_ok": ISO, "late": False, "detail": ""}}))
        elif bare.endswith("/conversation/stream"):
            await route.fulfill(status=200, content_type="text/event-stream", body=": open\n\n")
        elif bare == "/sessions/j1/conversation":
            def line(i: str, who: str, text: str) -> dict[str, Any]:
                return {"id": i, "at": ISO, "who": who, "kind": "operator" if who == "you" else "answer", "tool": None, "text": text}
            plan = ("Found the reason: both computers name the file by their **local** day. An earlier session had decided on the UTC day, but the command never followed it.\n\n"
                    "I'll do three things:\n\n1. Name every file by its UTC day, in one place.\n2. Add a test for two time zones.\n3. Record the decision again, with the reason, so the next session sees it.\n\n"
                    "```python\ndef export_name(day, tag=\"recipes\"):\n    \"\"\"One file for each day, named by its UTC day.\"\"\"\n    return f\"{tag}-{day:%Y-%m-%d}.csv\"\n```")
            items = [line("100.0", "you", "The exports from two computers overwrote each other. Can you find a rule for the names and make it hold?"), _step(110, "Read", "read the export notes"),
                     _step(120, "Command", "list the files of the folder"), line("200.0", "agent", plan), line("300.0", "agent", "The rule holds now, and the tests for two time zones pass."),
                     line("400.0", "you", "Good. Please add a short note for the others, then write the export command itself."),
                     line("500.0", "agent", "The note is written: Ben and Cleo will see it when they start. Now the command.")]
            await route.fulfill(**ok({"items": items, "older": None, "latest": "500", "name": "Ada"}))
        else:
            await route.fallback()
    await page.route("**/*", more)


async def global_messages(page: Any) -> None:
    await page.locator("#nav-messages:visible, .chin-tab[data-tab=messages]:visible").first.click()
    await _until(page, "document.querySelector('#mb .mb-row[data-id=\"d:ada|bo\"]')")
    await page.locator("#mb-list .mb-row[data-id='d:ada|bo']").click()
    await _until(page, "document.querySelector('#mb-flow .mb-turn')")
    await page.wait_for_timeout(600)


async def agent_messages(page: Any) -> None:
    await page.evaluate("talkOpen('j1', false)")
    await _until(page, "document.querySelector('[data-msgs-open=agent]')")
    await page.locator("[data-msgs-open=agent]").first.click()
    await _until(page, "document.querySelector('#mb .mb-row[data-id=\"d:ada|bo\"]')")
    await page.locator("#mb-list .mb-row[data-id='d:ada|bo']").click()
    await _until(page, "document.querySelector('#mb-flow .mb-turn')")
    await page.wait_for_timeout(600)


async def console(page: Any) -> None:
    theme = await page.evaluate("document.documentElement.dataset.theme || 'light'")
    await route_console(page)
    await page.reload()    # the page reads the answers made up above, and starts in its own theme
    await _until(page, "!!document.querySelector('#nav-items .lens-item') && !!HOME_DATA")
    await page.evaluate(f"document.documentElement.dataset.theme = '{theme}'")
    await page.locator(".crew-nm").filter(has_text="Ada").first.click()
    await _until(page, "!!document.getElementById('talk-text') && !!TALK.ready")
    await page.wait_for_timeout(1500)


# Global with its Now: one row for each agent, the sentence the server gives for it
async def global_now(page: Any) -> None:
    theme = await page.evaluate("document.documentElement.dataset.theme || 'light'")
    await route_console(page)
    await page.reload()
    await _until(page, "!!document.querySelector('#nav-items .lens-item') && !!HOME_DATA")
    await page.evaluate(f"document.documentElement.dataset.theme = '{theme}'")
    await page.evaluate("talkOpenProject('*', false)")
    await _until(page, "document.querySelector('#gn .gn-row')")
    await page.wait_for_timeout(1500)


# An agent that does not run: its row in the list, its conversation read from the file, and the box that starts it.
async def not_running(page: Any) -> None:
    theme = await page.evaluate("document.documentElement.dataset.theme || 'light'")
    await route_console(page)

    def ok(data: Any) -> dict[str, Any]:
        return {"status": 200, "content_type": "application/json", "body": json.dumps(data)}

    async def asleep(route: Any) -> None:
        bare = route.request.url.replace("http://osiris.test", "").replace("%3A", ":").split("?")[0]
        if bare == "/home/startable":
            await route.fulfill(**ok({"seats": [{"id": "seat:gil", "name": "Gil", "project": "home-page", "last_worked": EARLIER}]}))
        elif bare == "/seats/seat:gil/conversation":
            def line(i: str, who: str, text: str) -> dict[str, Any]:
                return {"id": i, "at": EARLIER, "who": who, "kind": "operator" if who == "you" else "answer", "tool": None, "text": text}
            items = [line("100.0", "you", "Which colour should the header of the home page be?"),
                     _step(110, "Read", "read the style sheet"),
                     line("200.0", "agent", "The style sheet already has a blue for headers. I will use it, and ask you only if you want another."),
                     line("300.0", "you", "Blue is fine. Make the links the same blue."),
                     line("400.0", "agent", "Done: the links and the header use the same blue now. The change is saved.")]
            await route.fulfill(**ok({"items": items, "older": None, "newer": None, "latest": None, "last_at": EARLIER, "sessions": 2}))
        else:
            await route.fallback()
    await page.route("**/*", asleep)
    await page.reload()
    await _until(page, "!!document.querySelector('#nav-items .lens-item') && !!HOME_DATA")
    await page.evaluate(f"document.documentElement.dataset.theme = '{theme}'")
    await page.locator("[data-seat-open]").filter(has_text="Gil").first.click()
    await _until(page, "TALK.items.length >= 3")
    await page.evaluate("DET.userOpen = false; detLayout()")    # the stub answers the right side for every agent alike: shut
    await page.wait_for_timeout(900)


PICTURES = [("console", 1440, console), ("global-table", 1440, global_table), ("global-map", 1440, global_map), ("project-map", 1440, project_map),
            ("map-ties", 1440, map_ties), ("project-switch", 1440, project_switch), ("story", 1440, story), ("story-other", 1440, story_other),
            ("name-in-chat", 1440, name_in_chat), ("phone-story", 390, story), ("phone-map", 390, global_map),
            ("global-messages", 1440, global_messages), ("agent-messages", 1440, agent_messages), ("not-running", 1440, not_running), ("global-now", 1440, global_now), ("global-now-phone", 390, global_now)]


async def main() -> None:
    only = sys.argv[2:]

    async def one(theme: str) -> None:
        for name, width, go in PICTURES:
            if not only or name in only:
                await take(theme, width, name, go)
    await asyncio.gather(one("light"), one("dark"))
    print("pictures in", OUT)


if __name__ == "__main__":
    asyncio.run(main())
