"""The page's own scripts come as one file: the same files in the same order, each still a script of
its own; `?files=1` gives the page as it is written."""
from __future__ import annotations

import gzip
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.api import app as app_module
from src.api.app import create_app
from src.api.build import JOINED, join_scripts

from tests.test_navigation_ui import _run, chromium_available  # noqa: F401

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_TAG = r'<script src="/ui/([^"?]+)(?:\?[^"]*)?"></script>'


def _page(tmp_path: Path, **files: str) -> str:
    for name, text in files.items():
        (tmp_path / f"{name}.js").write_text(text)
    return ('<head><script src="/ui/first.js"></script></head><body>\n'
            + "\n".join(f'<script src="/ui/{n}.js"></script>' for n in files)
            + "\n<script>window.end = true;</script></body>")


def test_the_joined_file_holds_the_pages_scripts_in_the_pages_order() -> None:
    html = (_STATIC / "index.html").read_text()
    got = join_scripts(_STATIC, html)
    assert got is not None and len(got.files) > 30
    # put back where it stands, it is the page as it is written: none missing, none twice
    alone = "".join(f'<script src="/ui/{n}"></script>' for n in got.files)
    again = got.html.replace(f'<script src="{JOINED}"></script>', alone)
    assert re.findall(_TAG, again) == re.findall(_TAG, html)
    # after the body begins every script of ours is in it, wherever a new one is added
    assert re.findall(_TAG, got.html.split("<body", 1)[1]) == [JOINED.removeprefix("/ui/")]
    # and inside the file they stand in that order, whole
    text = got.script.decode()
    at = [text.index(f"//# sourceURL=/ui/{n}\"]") for n in got.files]
    assert at == sorted(at) and gzip.decompress(got.packed) == got.script


def test_a_file_that_cannot_be_read_leaves_the_page_as_it_is_written(tmp_path: Path) -> None:
    html = _page(tmp_path, a="1", b="2", c="3", d="4", e="5")
    assert join_scripts(tmp_path, html) is not None
    (tmp_path / "c.js").unlink()
    assert join_scripts(tmp_path, html) is None
    assert join_scripts(tmp_path, "<body></body>") is None


def test_each_file_stays_a_script_of_its_own(
    tmp_path: Path, chromium_available: bool,  # noqa: F811
) -> None:
    if not chromium_available:
        pytest.skip("no browser")
    html = _page(
        tmp_path, a="const A = 1; window.early = typeof C; function same() { return 'a'; }",
        b="window.b = same(); throw new Error('broken here');", c="const C = A + 1;",
        d="this is not a script", e="function same() { return '</script>\u2028'; } window.e = C;")
    got = join_scripts(tmp_path, html)
    assert got is not None

    async def go() -> tuple[Any, list[str]]:
        from playwright.async_api import async_playwright

        async def route(r: Any) -> None:
            path = r.request.url.removeprefix("http://osiris.test")
            body = {"/": got.html, JOINED: got.script.decode()}.get(path, "")
            kind = "text/html" if path == "/" else "text/javascript"
            await r.fulfill(status=200, content_type=f"{kind}; charset=utf-8", body=body)

        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(f"{e.message} {e.stack}"))
            await page.route("**/*", route)
            await page.goto("http://osiris.test/")
            out = await page.evaluate("[early, b, window.e, same(), A + C, window.end,"
                                      " document.querySelectorAll('head script').length]")
            await browser.close()
            return out, errors

    out, errors = _run(go())
    # a name declared further on is not there yet, and a broken file stops itself alone
    assert out == ["undefined", "a", 2, "</script>\u2028", 3, True, 1]
    assert len(errors) == 2 and any("broken here" in e and "/ui/b.js:1" in e for e in errors)


async def test_the_server_gives_one_file_kept_for_good_and_makes_it_again_when_one_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "index.html").write_text(_page(tmp_path, a="1", b="2", c="3", d="4", e="5"))
    monkeypatch.setattr(app_module, "_UI_DIR", tmp_path)
    now = [100.0]
    monkeypatch.setattr(app_module.time, "monotonic", lambda: now[0])
    transport = httpx.ASGITransport(app=create_app(object()),  # type: ignore[arg-type]
                                    client=("127.0.0.1", 1))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as c:
        page = (await c.get("/ui/")).text
        (address,) = re.findall(rf'"({JOINED}\?v=[0-9a-f]+)"', page)
        assert "/ui/a.js" not in page and "/ui/first.js?v=" in page
        packed = await c.get(address, headers={"accept-encoding": "gzip"})
        plain = await c.get(address, headers={"accept-encoding": "identity"})
        assert packed.headers["content-encoding"] == "gzip" and packed.text == plain.text
        assert "immutable" in packed.headers["cache-control"]
        assert plain.headers["content-type"].startswith("text/javascript")
        assert (await c.get(JOINED)).headers["cache-control"] == "no-cache"
        # for whoever works on a file: the page as it is written, each file served as before
        single = (await c.get("/ui/", params={"files": 1})).text
        assert JOINED not in single and re.findall(_TAG, single)[1:] == [
            "a.js", "b.js", "c.js", "d.js", "e.js"]
        assert (await c.get("/ui/a.js")).text == "1"
        (tmp_path / "b.js").write_text("changed")
        now[0] += 6
        page = (await c.get("/ui/")).text
        (new,) = re.findall(rf'"({JOINED}\?v=[0-9a-f]+)"', page)
        assert new != address and "changed" in (await c.get(new)).text
        # an old address gets what there is now, and does not keep it
        assert (await c.get(address)).headers["cache-control"] == "no-cache"
