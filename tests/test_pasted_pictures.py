# ruff: noqa: E501
"""A picture pasted into the message box: saved safely in the session's own folder, its path sent in the message,
taken back when the send fails, and swept after 14 days without ever following a link."""
from __future__ import annotations

import base64
import os
import time
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from src.api.app import create_app
from src.orchestrator import conversation, pasted

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 40
JPG = b"\xff\xd8\xff\xe0" + b"y" * 40
SAME = {"origin": "http://127.0.0.1", "sec-fetch-site": "same-origin", "content-type": "application/json"}


def b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


@pytest_asyncio.fixture
async def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    monkeypatch.setattr(conversation, "find_job", lambda job: {"cwd": str(tmp_path)} if job == "sess1" else None)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)),
                                 base_url="http://127.0.0.1", headers=SAME) as c:
        yield c


@pytest.fixture
def said(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []

    async def fake(session: str, text: str, sender: str | None = None) -> tuple[bool, str]:
        out.append((session, text))
        return True, "Delivered."

    monkeypatch.setattr("src.orchestrator.home_actions.send", fake)
    return out


async def test_a_picture_is_saved_in_the_sessions_folder_and_its_path_goes_in_the_message(client: httpx.AsyncClient, tmp_path: Path, said: list[tuple[str, str]]) -> None:
    r = await client.post("/sessions/sess1/picture", json={"text": "look at this", "pictures": [b64(PNG), b64(JPG)]})
    assert r.json()["ok"] is True and r.json()["pictures"] == 2
    folder = tmp_path / ".osiris-pasted"
    files = sorted(p.name for p in folder.iterdir())
    assert (folder / ".gitignore").read_bytes() == b"*\n" and oct(folder.stat().st_mode & 0o777) == "0o700"
    assert len([f for f in files if f.startswith("p-")]) == 2 and any(f.endswith(".png") for f in files) and any(f.endswith(".jpg") for f in files)
    (session, words), = said
    assert session == "sess1" and words.startswith("look at this\n\nPictures the operator pasted:\n- {image 1}: ") and "\n- {image 2}: " in words and str(folder) in words
    for p in folder.glob("p-*"):
        assert oct(p.stat().st_mode & 0o777) == "0o600" and str(p) in words


async def test_one_picture_is_one_plain_line_and_the_name_is_the_servers_own(client: httpx.AsyncClient, tmp_path: Path, said: list[tuple[str, str]]) -> None:
    await client.post("/sessions/sess1/picture", json={"text": "", "pictures": [b64(PNG)], "name": "../../etc/passwd"})
    words = said[0][1]
    assert words.startswith("Pictures the operator pasted:\n- {image 1}: ") and "passwd" not in words
    assert pasted.NAME.match(Path(words.split(": ", 1)[1]).name)


async def test_each_picture_keeps_the_number_it_has_in_the_words(client: httpx.AsyncClient, said: list[tuple[str, str]]) -> None:
    await client.post("/sessions/sess1/picture", json={"text": "first {image 7} then {image 4}", "pictures": [b64(PNG), b64(JPG)], "numbers": [7, 4]})
    words = said[0][1]
    assert words.startswith("first {image 7} then {image 4}\n\n") and "\n- {image 7}: " in words and words.split("{image 4}: ")[1].endswith(".jpg")
    for bad in ([1], [2, 2], ["x", 3], [True, 2], [0, 1], "12", None):     # numbers that make no sense: 1, 2
        await client.post("/sessions/sess1/picture", json={"text": "", "pictures": [b64(PNG), b64(JPG)], "numbers": bad})
        assert "\n- {image 1}: " in said[-1][1] and "\n- {image 2}: " in said[-1][1]


async def test_only_real_pictures_of_the_four_kinds_within_the_limits(client: httpx.AsyncClient, tmp_path: Path, said: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch) -> None:
    for bad in (b"<html>not a picture</html>", b"GIF", b""):
        r = await client.post("/sessions/sess1/picture", json={"pictures": [b64(bad)]})
        assert r.json()["ok"] is False
    monkeypatch.setattr(pasted, "IMAGE_MAX", 30)
    assert (await client.post("/sessions/sess1/picture", json={"pictures": [b64(PNG)]})).json()["detail"] == "A picture is over 8 MB."
    monkeypatch.setattr(pasted, "IMAGE_MAX", 8 * 1024 * 1024)
    r = await client.post("/sessions/sess1/picture", json={"pictures": [b64(PNG)] * 11})
    assert r.json()["ok"] is False and "At most 10" in r.json()["detail"]
    assert said == [] and not list((tmp_path / ".osiris-pasted").glob("p-*")) if (tmp_path / ".osiris-pasted").exists() else said == []


async def test_forty_in_a_folder_is_the_most(client: httpx.AsyncClient, tmp_path: Path, said: list[tuple[str, str]]) -> None:
    for _ in range(4):
        assert (await client.post("/sessions/sess1/picture", json={"pictures": [b64(PNG)] * 10})).json()["ok"] is True
    r = await client.post("/sessions/sess1/picture", json={"pictures": [b64(PNG)]})
    assert r.json()["ok"] is False and "40" in r.json()["detail"]
    assert len(list((tmp_path / ".osiris-pasted").glob("p-*"))) == 40 and len(said) == 4


async def test_a_send_that_fails_leaves_no_file(client: httpx.AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def fail(session: str, text: str, sender: str | None = None) -> tuple[bool, str]:
        return False, "That session is not running. Resume it first."

    monkeypatch.setattr("src.orchestrator.home_actions.send", fail)
    r = await client.post("/sessions/sess1/picture", json={"text": "x", "pictures": [b64(PNG)]})
    assert r.json() == {"ok": False, "detail": "That session is not running. Resume it first.", "pictures": 0}
    assert not list((tmp_path / ".osiris-pasted").glob("p-*"))


async def test_the_folder_refuses_to_be_a_link_or_a_file_and_nothing_is_written(client: httpx.AsyncClient, tmp_path: Path, said: list[tuple[str, str]]) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    (tmp_path / ".osiris-pasted").symlink_to(target)
    r = await client.post("/sessions/sess1/picture", json={"pictures": [b64(PNG)]})
    assert r.json()["ok"] is False and "link" in r.json()["detail"] and not list(target.iterdir()) and said == []
    (tmp_path / ".osiris-pasted").unlink()
    (tmp_path / ".osiris-pasted").write_text("a file")
    assert (await client.post("/sessions/sess1/picture", json={"pictures": [b64(PNG)]})).json()["ok"] is False


async def test_only_the_console_page_may_send_and_an_unknown_session_is_not_found(client: httpx.AsyncClient, said: list[tuple[str, str]]) -> None:
    body = {"pictures": [b64(PNG)]}
    assert (await client.post("/sessions/sess1/picture", json=body, headers={"origin": "http://evil.example"})).status_code == 403
    assert (await client.post("/sessions/sess1/picture", content=b"{}", headers={"content-type": "text/plain"})).status_code == 403
    assert (await client.post("/sessions/nope/picture", json=body)).status_code == 404
    assert said == []


def test_the_sweeper_removes_only_old_regular_files_of_its_own_name_directly_inside(tmp_path: Path) -> None:
    folder = pasted.folder_of(tmp_path)
    old, new = time.time() - 15 * 86400, time.time() - 13 * 86400
    mine = folder / ("p-" + "a" * 24 + ".png")
    young = folder / ("p-" + "b" * 24 + ".png")
    other = folder / "notes.txt"
    wrong_ext = folder / ("p-" + "c" * 24 + ".exe")
    for f in (mine, young, other, wrong_ext):
        f.write_bytes(b"x")
    os.utime(mine, (old, old))
    os.utime(young, (new, new))
    os.utime(other, (old, old))
    os.utime(wrong_ext, (old, old))
    secret = tmp_path / "secret.txt"                       # a link must not be followed, nor its target removed
    secret.write_text("keep")
    link = folder / ("p-" + "d" * 24 + ".png")
    link.symlink_to(secret)
    os.utime(link, (old, old), follow_symlinks=False)
    sub = folder / ("p-" + "e" * 24 + ".png")              # a sub-folder with our kind of name is not a regular file
    sub.mkdir()
    inner = sub / ("p-" + "f" * 24 + ".png")
    inner.write_bytes(b"x")
    os.utime(inner, (old, old))
    assert pasted.sweep(tmp_path) == 1
    assert not mine.exists() and young.exists() and other.exists() and wrong_ext.exists() and (folder / ".gitignore").exists()
    assert link.is_symlink() and secret.read_text() == "keep" and sub.is_dir() and inner.exists()


def test_the_sweeper_does_nothing_through_a_linked_folder_and_remove_only_takes_back_our_own(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    victim = real / ("p-" + "a" * 24 + ".png")
    victim.write_bytes(b"x")
    old = time.time() - 30 * 86400
    os.utime(victim, (old, old))
    (tmp_path / ".osiris-pasted").symlink_to(real)
    assert pasted.sweep(tmp_path) == 0 and victim.exists()
    stray = tmp_path / "keep.png"
    stray.write_bytes(b"x")
    pasted.remove([stray])
    assert stray.exists()


def test_every_known_session_is_swept_at_most_once_an_hour(tmp_path: Path) -> None:
    import json

    cwd = tmp_path / "proj"
    cwd.mkdir()
    folder = pasted.folder_of(cwd)
    old = folder / ("p-" + "a" * 24 + ".png")
    old.write_bytes(b"x")
    t = time.time()
    os.utime(old, (t - 20 * 86400, t - 20 * 86400))
    jobs = tmp_path / "jobs" / "j1"
    jobs.mkdir(parents=True)
    (jobs / "state.json").write_text(json.dumps({"cwd": str(cwd)}))
    pasted._SWEPT_AT = 0.0
    assert pasted.sweep_known(tmp_path / "jobs", now=t) == 1 and not old.exists()
    again = folder / ("p-" + "b" * 24 + ".png")
    again.write_bytes(b"x")
    os.utime(again, (t - 20 * 86400, t - 20 * 86400))
    assert pasted.sweep_known(tmp_path / "jobs", now=t + 60) == 0 and again.exists()   # not again within the hour
