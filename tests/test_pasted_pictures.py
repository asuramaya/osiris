# ruff: noqa: E501
"""A picture pasted into the message box: saved safely in the session's own folder, its path sent in the message,
taken back when the send fails, and swept after 14 days without ever following a link."""
from __future__ import annotations

import base64
import os
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from src.api.app import create_app
from src.api.deps import get_pool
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

    async def fake(session: str, text: str, sender: str | None = None, *, person: bool) -> tuple[bool, str]:
        assert person       # their own words, with a picture: they may answer a waiting question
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
    assert (await client.post("/sessions/sess1/picture", json={"pictures": [b64(PNG)]})).json()["detail"] == "Image 1 was not sent: it is over 8 MB."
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
    async def fail(session: str, text: str, sender: str | None = None, *, person: bool) -> tuple[bool, str]:
        return False, "It is not running, so nothing was sent. Start it first."

    monkeypatch.setattr("src.orchestrator.home_actions.send", fail)
    r = await client.post("/sessions/sess1/picture", json={"text": "x", "pictures": [b64(PNG)]})
    assert r.json() == {"ok": False, "detail": "It is not running, so nothing was sent. Start it first.", "pictures": 0}
    assert not list((tmp_path / ".osiris-pasted").glob("p-*"))


async def test_a_send_whose_answer_was_lost_keeps_the_file_so_that_one_that_was_delivered_is_not_taken_from_under_its_words(client: httpx.AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def lost(session: str, text: str, sender: str | None = None) -> tuple[bool, str]:
        raise TimeoutError("the program did not answer")

    monkeypatch.setattr("src.orchestrator.home_actions.send", lost)
    r = await client.post("/sessions/sess1/picture", json={"text": "x", "pictures": [b64(PNG)]})
    assert r.status_code == 503 and r.json()["ok"] is False                      # the page holds it and sends it again with its id
    assert len(list((tmp_path / ".osiris-pasted").glob("p-*"))) == 1             # not known whether it went in: the file stays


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


# ── documents ───────────────────────────────────────────────────────────────────────────────

PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


async def _send(client: httpx.AsyncClient, files: list[tuple[bytes, str, str]], **more: object) -> dict[str, object]:
    r = await client.post("/sessions/sess1/picture", json={
        "text": "see these", "pictures": [b64(b) for b, _, _ in files], "names": [n for _, n, _ in files],
        "kinds": [k for _, _, k in files], **more})
    out: dict[str, object] = r.json()
    return out


async def test_a_pdf_and_a_text_file_go_as_documents_counted_apart_from_pictures(client: httpx.AsyncClient, tmp_path: Path, said: list[tuple[str, str]]) -> None:
    out = await _send(client, [(PNG, "a.png", "image"), (PDF, "report.pdf", "document"), (b"a,b\n1,2\n", "table.csv", "document"), (JPG, "b.jpg", "image")])
    assert out["ok"] is True
    words = said[0][1]
    assert words.startswith("see these\n\nPictures the operator pasted:\n- {image 1}: ") and "\n- {image 2}: " in words
    docs = words.split("Documents the operator attached:\n")[1].splitlines()
    assert docs[0].startswith("- {document 1}: ") and docs[0].endswith(".pdf") and docs[1].startswith("- {document 2}: ") and docs[1].endswith(".csv")
    folder = tmp_path / ".osiris-pasted"
    assert len(list(folder.glob("d-*"))) == 2 and len(list(folder.glob("p-*"))) == 2 and all(pasted.NAME.match(p.name) for p in folder.glob("[pd]-*"))


async def test_what_a_file_is_comes_from_its_content_not_its_name(client: httpx.AsyncClient, tmp_path: Path, said: list[tuple[str, str]]) -> None:
    # a PDF called .txt is a PDF; text called .pdf is text; a program called .md is refused; a picture called .txt is not a document
    assert (await _send(client, [(PDF, "notes.txt", "document")]))["ok"] is True
    assert said[-1][1].splitlines()[-1].endswith(".pdf")
    assert (await _send(client, [(b"just words\n", "fake.pdf", "document")]))["ok"] is True
    assert said[-1][1].splitlines()[-1].endswith(".txt")
    assert (await _send(client, [(b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 40, "readme.md", "document")]))["ok"] is False
    bad = await _send(client, [(PNG, "notes.txt", "document")])
    assert bad["ok"] is False and str(bad["detail"]).startswith("Document 1 (notes.txt) was not sent: it holds a picture")
    bad = await _send(client, [(b"hello\n", "x.txt", "image")])
    assert bad["ok"] is False and "pictures" in str(bad["detail"])
    assert len(said) == 2


async def test_a_web_page_or_a_drawing_is_never_taken_whatever_it_is_called(client: httpx.AsyncClient, tmp_path: Path, said: list[tuple[str, str]]) -> None:
    page = b"<!DOCTYPE html><html><script>alert(1)</script></html>"
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>'
    for blob, name in ((page, "notes.txt"), (page, "page.html"), (svg, "logo.svg"), (svg, "logo.txt"), (b"  \n<?xml version='1.0'?><a/>", "data.json"), (b"<p>hi</p>", "x.htm")):
        out = await _send(client, [(blob, name, "document")])
        assert out["ok"] is False and ("code" in str(out["detail"])), (name, out)
    out = await _send(client, [(b"# a note\n\nuse <script> carefully\n", "note.md", "document")])
    assert out["ok"] is True                      # words that mention a tag are only words
    assert said and len(said) == 1 and not list((tmp_path / ".osiris-pasted").glob("*.htm*")) and not list((tmp_path / ".osiris-pasted").glob("*.svg"))


async def test_a_file_that_looks_like_a_key_is_asked_about_first_and_sent_only_when_allowed(client: httpx.AsyncClient, tmp_path: Path, said: list[tuple[str, str]]) -> None:
    shaped = ("-----BEGIN " + "RSA PRIVATE" + " KEY-----\nabc\n-----END " + "RSA PRIVATE" + " KEY-----\n").encode()
    asked = await _send(client, [(b"plain words\n", "a.txt", "document"), (shaped, "notes.txt", "document")])
    assert asked["ok"] is False and asked["ask"] == "keys" and "Document 2 (notes.txt) looks like it holds a key (something inside it is shaped like one)" in str(asked["detail"]) and "Document 1" not in str(asked["detail"])
    assert said == [] and not list((tmp_path / ".osiris-pasted").glob("d-*"))       # nothing is written or sent while the question stands
    by_name = await _send(client, [(b"x=1\n", "id_rsa", "document")])
    assert by_name["ask"] == "keys" and "name" in str(by_name["detail"])
    env = await _send(client, [(b"API_TOKEN=" + b"x" * 12 + b"\n", "config.txt", "document")])
    assert env["ask"] == "keys" and "inside" in str(env["detail"])
    ok = await _send(client, [(shaped, "notes.txt", "document")], allow_keys=True)
    assert ok["ok"] is True and len(said) == 1 and len(list((tmp_path / ".osiris-pasted").glob("d-*.txt"))) == 1
    assert (await _send(client, [(b"nothing special\n", "notes.txt", "document")]))["ok"] is True      # plain files are not asked about


async def test_the_same_limits_hold_for_files_and_the_sweeper_knows_documents(client: httpx.AsyncClient, tmp_path: Path, said: list[tuple[str, str]]) -> None:
    out = await _send(client, [(b"x\n", "a.txt", "document")] * 11)
    assert out["ok"] is False and "At most 10 files" in str(out["detail"])
    out = await _send(client, [(b"", "a.txt", "document")])
    assert out["ok"] is False and out["detail"] == "Document 1 (a.txt) was not sent: it is empty."
    assert (await _send(client, [(b"x\n", "a.txt", "document")]))["ok"] is True
    folder = tmp_path / ".osiris-pasted"
    doc = next(folder.glob("d-*"))
    old = time.time() - 15 * 86400
    os.utime(doc, (old, old))
    assert pasted.sweep(tmp_path) == 1 and not doc.exists()


async def test_a_pdf_is_handed_over_only_as_a_download_and_never_shown(client: httpx.AsyncClient, tmp_path: Path, said: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch) -> None:
    await _send(client, [(PDF, "report.pdf", "document"), (b"hello\n", "n.txt", "document")])
    words = said[0][1]
    pdf = next(line.split(": ", 1)[1] for line in words.splitlines() if line.endswith(".pdf"))
    txt = next(line.split(": ", 1)[1] for line in words.splitlines() if line.endswith(".txt"))
    from src.orchestrator import chat_files, conversation
    monkeypatch.setattr(conversation, "find_job", lambda job: {"cwd": str(tmp_path)} if job == "sess1" else None)
    monkeypatch.setattr(chat_files, "occurs", lambda transcript, needles: set())
    got = chat_files.read_file(pdf, cwd=tmp_path, transcript=None)
    assert got["kind"] == "pdf" and chat_files.read_pdf_bytes(pdf, cwd=tmp_path, transcript=None) == PDF
    assert chat_files.read_pdf_bytes(txt, cwd=tmp_path, transcript=None) is None        # only a PDF, only as bytes to save
    assert chat_files.read_file(txt, cwd=tmp_path, transcript=None)["kind"] == "text"   # a text file opens in the viewer


async def test_a_sent_document_keeps_its_name_beside_it_and_the_list_of_paths_is_unchanged(client: httpx.AsyncClient, tmp_path: Path, said: list[tuple[str, str]]) -> None:
    out = await _send(client, [(b"a,b\n1,2\n", "../odd/table.csv", "document"), (PNG, "a.png", "image")])
    assert out["ok"] is True
    folder = tmp_path / ".osiris-pasted"
    doc, = list(folder.glob("d-*.csv"))
    assert pasted.name_of(doc) == "table.csv"                 # the last part only
    assert pasted.name_of(next(folder.glob("p-*.png"))) is None
    (_, words), = said
    assert str(doc) in words and pasted.NAMES not in words      # agents are told the same paths
    assert pasted.count(folder) == 2 and len(list(folder.glob("d-*"))) == 1
    # it goes with the file: swept, or taken back
    old = time.time() - 40 * 86400
    os.utime(doc, (old, old))
    assert pasted.sweep(tmp_path) == 1 and pasted.name_of(doc) is None



async def test_a_names_list_that_is_a_link_is_left_alone_and_its_target_is_not_touched(tmp_path: Path) -> None:
    folder = pasted.folder_of(tmp_path)
    target = tmp_path / "precious.txt"
    target.write_text("keep me\n")
    os.symlink(target, folder / pasted.NAMES)
    old = pasted.save(tmp_path, [b"a,b\n"], ["x.csv"], ["document"])    # a name cannot be written through the link
    assert target.read_text() == "keep me\n"
    pasted._forget_names(folder)                                          # nor emptied by the tidy
    assert target.read_text() == "keep me\n" and (folder / pasted.NAMES).is_symlink()
    assert pasted.name_of(old[0]) is None
    # a plain list is rewritten as a new file put in its place, keeping only what still exists
    (folder / pasted.NAMES).unlink()
    a, b = pasted.save(tmp_path, [b"1\n", b"2\n"], ["one.csv", "two.csv"], ["document", "document"])
    os.unlink(a)
    pasted._forget_names(folder)
    assert pasted.name_of(b) == "two.csv" and (folder / pasted.NAMES).read_text().count("\n") == 1
    assert not [p for p in folder.iterdir() if p.name.startswith(".names-")]
    # something that is not a plain file there is not touched
    (folder / pasted.NAMES).unlink()
    (folder / pasted.NAMES).mkdir()
    pasted._forget_names(folder)
    assert (folder / pasted.NAMES).is_dir()


async def test_the_messages_say_what_a_sent_document_was_called_in_the_page_and_in_the_stream(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    conv = conversation

    doc, other, picture = pasted.save(tmp_path, [b"a,b\n", b"hello\n", PNG],
                                      ["Plan <b>.csv", "notes.txt", "cat.png"],
                                      ["document", "document", "image"])
    (tmp_path / ".osiris-pasted" / pasted.NAMES).write_text(f"{doc.name}\tPlan <b>.csv\n")
    lie = "/etc/passwd"
    tail = f"\n\nDocuments the operator attached:\n- {{document 1}}: {doc}\n" \
           f"- {{document 2}}: {other}\n- {{document 3}}: {lie}"
    items: list[dict[str, Any]] = [
        {"id": "1.0", "who": "you", "text": "see" + tail, "tool": None},
        {"id": "2.0", "who": "agent", "text": "said" + tail, "tool": None},
        {"id": "3.0", "who": "you", "text": f"no list, only {doc}", "tool": None}]
    got = pasted.with_names(items)
    assert got[0]["names"] == {str(doc): "Plan <b>.csv"}      # no name kept, not ours: left out
    assert "names" not in got[1] and "names" not in got[2] and "names" not in items[0]
    assert str(picture) not in str(got)

    log = tmp_path / "talk.jsonl"
    log.write_text("{}\n")

    async def head(*_: Any) -> dict[str, Any]:
        return {}

    app = create_app()
    app.dependency_overrides[get_pool] = lambda: None
    reads: list[str] = []
    true_name = pasted.name_of
    polls = 0

    def after(*_: Any) -> tuple[list[tuple[str, dict[str, Any], str]], int]:
        nonlocal polls
        polls += 1
        with log.open("a") as f:
            f.write("{}\n")          # it is read again only when it has grown
        if polls == 3:
            app.state.shutting_down.set()
        return ([("item", items[0], "3")] if polls == 1 else []), 3

    monkeypatch.setattr(conv, "find_job", lambda job: {"cwd": str(tmp_path), "sessionId": "s"})
    monkeypatch.setattr(conv, "find_transcript", lambda *a, **k: log)
    monkeypatch.setattr(conv, "header", head)
    monkeypatch.setattr(conv, "read_page", lambda *a, **k: {"items": items, "older": None, "latest": "3"})
    monkeypatch.setattr(conv, "events_after", after)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)), base_url="http://127.0.0.1:8011") as c:
        page = (await c.get("/sessions/sess1/conversation")).json()
        assert page["items"][0]["names"] == {str(doc): "Plan <b>.csv"} and "names" not in page["items"][1]
        monkeypatch.setattr(pasted, "name_of", lambda p: (reads.append(str(p)), true_name(p))[1])
        stream = (await c.get("/sessions/sess1/conversation/stream?after=3")).text
    assert '"names": {' in stream and "Plan <b>.csv" in stream
    assert polls == 3 and reads == [str(doc), str(other), lie]    # once, when the message came


async def test_three_megabytes_of_text_attached_as_a_document_reach_the_agent_as_its_first_lines_and_a_path(client: httpx.AsyncClient, tmp_path: Path, said: list[tuple[str, str]]) -> None:
    text = "".join(f"line {i}: some words that make a long pasted log\n" for i in range(60000))      # about 3 MB
    assert 2_900_000 < len(text) < 3_300_000
    head = "\n".join(text.splitlines()[:12])
    out = await _send(client, [(text.encode(), "pasted-text.txt", "document")], text=head)
    assert out["ok"] is True
    words = said[-1][1]
    assert words.startswith("see these") or head.splitlines()[0] in words                         # the first lines are there
    doc = words.split("Documents the operator attached:\n")[1].splitlines()[0]
    assert doc.startswith("- {document 1}: ") and doc.endswith(".txt")
    kept = next((tmp_path / ".osiris-pasted").glob("d-*"))
    assert kept.stat().st_size == len(text.encode())                                                 # the whole text is in the file


async def test_an_agent_that_does_not_run_is_started_with_its_files_in_its_own_folder_and_they_go_only_if_it_did_not_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from src.api import pictures
    from src.orchestrator import home_start, workspace_trust

    async def seat_id(pool: object, seat: str) -> str:
        return "seat:x"

    async def dirs(pool: object, seat: str) -> list[str]:
        return [str(tmp_path)]

    monkeypatch.setattr(home_start, "_seat_id", seat_id)
    monkeypatch.setattr(workspace_trust, "seat_dirs", dirs)
    got: list[str] = []
    outcome: dict[str, Any] = {"ok": True, "status": "launched"}

    async def start(pool: object, seat: str, text: str | None = None, **kw: Any) -> dict[str, Any]:
        got.append(str(text))
        if outcome.get("raise"):
            raise TimeoutError("no answer")
        return dict(outcome)

    monkeypatch.setattr(home_start, "start", start)

    def body(text: str) -> Any:
        return SimpleNamespace(seat="seat:x", text=text, pictures=[b64(PNG)], names=["lamp.png"], kinds=["image"], numbers=[1], allow_keys=False)

    files = lambda: list((tmp_path / ".osiris-pasted").glob("p-*"))  # noqa: E731
    one = await pictures.start_with_files(object(), body("Is this the lamp?"))
    assert one["ok"] is True and got[0].startswith("Is this the lamp?") and "{image 1}" in got[0] and str(tmp_path) in got[0] and len(files()) == 1   # together, in the agent's folder
    alone = await pictures.start_with_files(object(), body(""))
    assert alone["ok"] is True and got[1].startswith("Pictures the operator pasted:")                        # files alone are the message: nothing is invented
    outcome.update(ok=False, status="refused-spawn")
    before = len(files())
    await pictures.start_with_files(object(), body("again"))
    assert len(files()) == before                                                                           # it surely did not start: its files do not stay
    outcome.update(raise_=True, **{"raise": True})
    lost = await pictures.start_with_files(object(), body("lost"))
    assert lost.status_code == 503 and len(files()) == before + 1                                          # not known: they stay, and the page sends again
