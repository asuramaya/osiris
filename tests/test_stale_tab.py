"""A tab older than the server reloads or says so; static files are never stale; and no write
route reads an unbounded body."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.api import body_limit
from src.api.app import create_app, get_pool
from src.api.build import compute_build, render_index

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
node = pytest.mark.skipif(_NODE is None, reason="node is not installed")


def js(expression: str, **given: Any) -> Any:
    assert _NODE is not None
    args = "".join(f"const {k}={json.dumps(v)};" for k, v in given.items())
    script = (f"const c=require({json.dumps(str(_STATIC / 'stale.js'))});{args}"
              f"process.stdout.write(JSON.stringify({expression}))")
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30,
                          check=True)
    return json.loads(done.stdout)


# ── the build ───────────────────────────────────────────────────────────────────────────

def test_the_build_changes_with_any_file_of_the_console_and_not_with_vendor(
        tmp_path: Path) -> None:
    (tmp_path / "vendor").mkdir()
    (tmp_path / "a.js").write_text("one")
    (tmp_path / "vendor" / "lib.js").write_text("x")
    first = compute_build(tmp_path)
    assert len(first) == 12 and compute_build(tmp_path) == first
    (tmp_path / "vendor" / "lib.js").write_text("changed, third party")
    assert compute_build(tmp_path) == first
    (tmp_path / "a.js").write_text("two!")
    second = compute_build(tmp_path)
    assert second != first
    (tmp_path / "b.css").write_text("new file")
    assert compute_build(tmp_path) != second
    assert compute_build(tmp_path / "nowhere") == "unknown"


def test_the_page_carries_its_build_in_a_meta_tag(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text(
        '<head><meta name="osiris-build" content="@BUILD@"><title>x</title></head>')
    assert render_index(tmp_path, "abc123def456") == (
        '<head><meta name="osiris-build" content="abc123def456"><title>x</title></head>')
    assert 'content="abc"' in (render_index(tmp_path, 'a"b>c') or "")           # made safe
    assert render_index(tmp_path / "gone", "x") is None
    assert 'content="@BUILD@"' in (_STATIC / "index.html").read_text()          # the real page


async def test_the_server_says_its_build_in_the_page_and_in_global_and_never_from_a_cache(
        actions: Actions) -> None:
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool

    async def get(path: str, **h: str) -> httpx.Response:
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
                base_url="http://127.0.0.1:8011", timeout=30) as c:
            return await c.get(path, headers={"host": "127.0.0.1:8011", **h})

    build = app.state.build
    assert len(build) == 12
    for path in ("/ui/", "/ui/index.html"):
        page = await get(path)
        assert page.status_code == 200 and f'content="{build}"' in page.text, path
        assert page.headers["cache-control"] == "no-cache"
        assert page.headers["x-content-type-options"] == "nosniff"
    assert (await get("/global")).json()["build"] == build
    # every static file is revalidated each time: a changed one is refetched, else a 304
    for name in ("chin.js", "stale.js", "osiris.css", "console.js", "details.js", "home.js"):
        first = await get(f"/ui/{name}")
        assert first.status_code == 200, name
        assert first.headers["cache-control"] == "no-cache", name
        again = await get(f"/ui/{name}", **{"if-none-match": first.headers["etag"]})
        assert again.status_code == 304 and again.headers["cache-control"] == "no-cache", name
    await app.state.warm.close()


# ── the tab ─────────────────────────────────────────────────────────────────────────────

@node
def test_only_two_real_builds_that_differ_make_a_tab_stale() -> None:
    assert js("c.staleDiffers('a','b')") is True
    for mine, now in (("a", "a"), ("", "b"), ("a", ""), ("unknown", "b"), ("a", "unknown"),
                      (None, "b"), ("a", None)):
        assert js("c.staleDiffers(m,n)", m=mine, n=now) is False, (mine, now)


@node
def test_a_hidden_tab_reloads_only_when_nothing_is_in_the_way_a_visible_one_never() -> None:
    assert js("c.staleAction('a','b',true,'')") == "reload"
    assert js("c.staleAction('a','b',true,'a dialog is open')") == "offer"
    assert js("c.staleAction('a','b',false,'')") == "offer"
    assert js("c.staleAction('a','a',true,'')") == ""
    assert js("c.staleAction('a','a',false,'')") == ""


FAKE = """
const els = (tags) => tags.map(t => ({hidden: false, value: t.value || '',
  textContent: t.text || '', tag: t.tag, closest: () => null}));
const world = (items) => ({querySelectorAll: (sel) => els(items.filter(i =>
  (sel.indexOf('textarea') >= 0 && i.tag === 'text') ||
  (sel.indexOf('contenteditable') >= 0 && i.tag === 'editable') ||
  (sel.indexOf('dialog[open]') >= 0 && i.tag === 'dialog') ||
  (sel.indexOf('details[open]') >= 0 && i.tag === 'menu') ||
  (sel.indexOf('data-no-reload') >= 0 && i.tag === 'code')))});
"""


def busy(items: list[dict[str, str]]) -> str:
    assert _NODE is not None
    script = (f"const c=require({json.dumps(str(_STATIC / 'stale.js'))});{FAKE}"
              f"process.stdout.write(JSON.stringify(c.staleBusy(world({json.dumps(items)}))))")
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30,
                          check=True)
    return str(json.loads(done.stdout))


@node
def test_a_reload_waits_for_typed_words_open_menus_dialogs_and_codes() -> None:
    assert busy([]) == ""
    assert busy([{"tag": "text", "value": "half a sentence"}]) == "something is typed in a box"
    assert busy([{"tag": "text", "value": "   "}]) == ""             # an empty box is nothing
    assert busy([{"tag": "editable", "text": "typed"}]) == "something is typed in a box"
    assert busy([{"tag": "dialog"}]) == "a dialog is open"
    assert busy([{"tag": "menu"}]) == "a menu is open"
    assert busy([{"tag": "code"}]) == "a code is on screen"


def seen(mine: str, now: str, hidden: bool, items: list[dict[str, str]]) -> dict[str, Any]:
    assert _NODE is not None
    script = (f"{FAKE}global.document=Object.assign(world({json.dumps(items)}),"
              f"{{hidden:{json.dumps(hidden)}}});let reloads=0,paints=0;"
              "global.location={reload:()=>{reloads++}};global.chinPaint=()=>{paints++};"
              f"const c=require({json.dumps(str(_STATIC / 'stale.js'))});"
              f"c.STALE.mine={json.dumps(mine)};c.staleSeen({json.dumps(now)});"
              "process.stdout.write(JSON.stringify({reloads,paints,item:c.staleItemHtml()}))")
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30,
                          check=True)
    return dict(json.loads(done.stdout))


@node
def test_what_the_tab_does_when_the_server_answers() -> None:
    quiet = seen("old", "new", True, [])
    assert quiet["reloads"] == 1                                       # hidden, safe: reloads
    typing = seen("old", "new", True, [{"tag": "text", "value": "mid-sentence"}])
    assert typing["reloads"] == 0 and typing["paints"] == 1
    assert "New version, reload" in typing["item"]
    visible = seen("old", "new", False, [])
    assert visible["reloads"] == 0 and visible["paints"] == 1
    assert 'data-stale="reload"' in visible["item"] and "aria-label=" in visible["item"]
    same = seen("new", "new", True, [])
    assert same["reloads"] == 0 and same["item"] == ""
    assert seen("", "new", True, [])["reloads"] == 0                    # a page with no build


def test_the_bottom_bar_has_the_one_hook_and_the_page_loads_the_script() -> None:
    chin = (_STATIC / "chin.js").read_text()
    assert "staleSeen(CHIN.data.build)" in chin and "staleItemHtml()" in chin
    page = (_STATIC / "index.html").read_text()
    assert page.index("/ui/stale.js") < page.index("/ui/chin.js")


# ── the size limit ──────────────────────────────────────────────────────────────────────

async def test_a_write_route_refuses_a_body_over_the_limit_with_a_sentence(
        actions: Actions) -> None:
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    here = {"host": "127.0.0.1:8011", "content-type": "application/json"}

    async def post(path: str, content: Any) -> httpx.Response:
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
                base_url="http://127.0.0.1:8011", timeout=60) as c:
            return await c.post(path, content=content, headers=here)

    big = json.dumps({"key": "console.chin", "value": {"x": "a" * (2 * 1024 * 1024)},
                      "because": "probe"})
    declared = await post("/settings", big)                           # length is declared
    assert declared.status_code == 413
    assert "too big" in declared.json()["detail"] and "1 MB" in declared.json()["detail"]

    async def chunks() -> Any:
        for i in range(0, len(big), 64 * 1024):
            yield big[i:i + 64 * 1024].encode()

    streamed = await post("/settings", chunks())                      # no length declared
    assert streamed.status_code == 413 and "too big" in streamed.json()["detail"]
    small = json.dumps({"key": "console.chin", "value": {"order": ["agents"]}, "because": "x"})
    assert (await post("/settings", small)).status_code == 200        # an ordinary one passes
    near = json.dumps({"key": "console.chin", "value": {"x": "a" * (900 * 1024)},
                       "because": "x"})
    assert (await post("/settings", near)).status_code != 413         # generous: under 1 MB
    wide = json.dumps({"ids": ["00000000-0000-0000-0000-000000000000"] * 60000})   # ~2.3 MB
    assert (await post("/objects/batch", wide)).status_code != 413    # a long list, allowed
    assert (await post("/desk/settle", big)).status_code == 413       # a route with no allowance


async def test_reads_are_not_limited_and_the_guard_answers_before_a_body_is_read(
        actions: Actions) -> None:
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
            base_url="http://127.0.0.1:8011") as c:
        got = await c.post("/settings", content="a" * (2 * 1024 * 1024), headers={
            "host": "evil.example", "content-type": "application/json"})
    assert got.status_code == 403                  # a foreign host is refused first, not 413


def test_the_limits_and_their_reasons() -> None:
    assert body_limit.limit_for("/settings") == 1024 * 1024
    assert body_limit.limit_for("/objects/batch") == 8 * 1024 * 1024
    assert body_limit.limit_for("/cases/abc/intake") == 16 * 1024 * 1024
    assert body_limit.limit_for("/casesfoo") == 1024 * 1024
    assert "up to 1 MB" in body_limit.words(1024 * 1024)


def test_the_general_limit_lets_through_what_a_session_route_itself_allows() -> None:
    from src.api import file_save, pictures

    assert body_limit.limit_for("/sessions/abc/picture") >= pictures.BODY_MAX
    assert body_limit.limit_for("/sessions/abc/files/save") >= file_save.BODY_MAX
    assert body_limit.limit_for("/sessions/abc/say") == 1024 * 1024
    assert body_limit.limit_for("/settings/picture") == 1024 * 1024


async def test_a_screenshot_over_one_megabyte_reaches_the_picture_route(actions: Actions) -> None:
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    body = json.dumps({"text": "look", "pictures": ["A" * (3 * 1024 * 1024)], "names": ["a.png"]})
    async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
            base_url="http://127.0.0.1:8011") as c:
        got = await c.post("/sessions/no-such-session/picture", content=body, headers={
            "content-type": "application/json", "origin": "http://127.0.0.1:8011",
            "sec-fetch-site": "same-origin"})
    assert got.status_code == 404, got.text        # the route itself answered, not the limit
