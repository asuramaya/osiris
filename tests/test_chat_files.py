"""Reading a file for the chat: what is shown, and every way it must not be."""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.api.app import create_app
from src.orchestrator import chat_files as cf

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


class World:
    def __init__(self, tmp: Path) -> None:
        self.home = tmp / "home"
        self.proj = self.home / "code" / "proj"
        self.proj.mkdir(parents=True)
        self.outside = tmp / "elsewhere"
        self.outside.mkdir()
        self.said: list[str] = []
        self.transcript = tmp / "t.jsonl"

    def say(self, *paths: Any) -> None:
        self.said += [str(p) for p in paths]
        self.transcript.write_text("".join(f'{{"text":"{p}"}}\n' for p in self.said))

    def read(self, text: str, **kw: Any) -> dict[str, Any]:
        return cf.read_file(text, cwd=self.proj, transcript=self.transcript, home=self.home, **kw)


@pytest.fixture
def w(tmp_path: Path) -> World:
    world = World(tmp_path)
    world.say("nothing yet")
    return world


def test_a_file_in_the_project_folder_is_text_a_page_at_a_time_and_lines_find_their_page(
        w: World) -> None:
    (w.proj / "notes.txt").write_text("".join(f"line {i}\n" for i in range(1, 30001)))
    got = w.read("notes.txt")
    assert got["kind"] == "text" and got["page"] == 0 and got["pages"] > 1
    assert len(got["text"]) <= cf.PAGE_BYTES and got["text"].startswith("line 1\n")
    last = w.read("notes.txt", page=got["pages"] - 1)
    assert last["text"].rstrip().endswith("line 30000") and last["page"] == got["pages"] - 1
    assert w.read("notes.txt", page=99999)["page"] == got["pages"] - 1       # clamped
    at = w.read("notes.txt:25000")
    assert at["line"] == 25000 and "line 25000\n" in at["text"] and at["page"] > 0
    assert "line 25000\n" in w.read("notes.txt#L25000")["text"]
    assert "line 25000\n" in w.read(f"{w.proj}/notes.txt:25000:7")["text"]


def test_every_page_says_the_number_of_its_first_line(w: World) -> None:
    (w.proj / "n.txt").write_text("".join(f"line {i}\n" for i in range(1, 30001)))
    pages = w.read("n.txt")["pages"]
    assert w.read("n.txt")["first_line"] == 1
    for page in range(pages):
        got = w.read("n.txt", page=page)
        n, text = got["first_line"], got["text"]
        # the page's first line is line n, whole or (mid-line) its tail; the next one is n + 1
        whole = f"line {n}"
        top, _, rest = text.partition("\n")
        assert whole.endswith(top) and rest.startswith(f"line {n + 1}\n"), (page, n, top)
    (w.proj / "huge.txt").write_bytes(b"x\n" * (cf.LINE_SCAN_MAX // 2 + 10))
    assert w.read("huge.txt", page=1)["first_line"] is None


def test_a_huge_file_is_never_read_whole(w: World) -> None:
    big = w.proj / "big.log"
    with big.open("wb") as fh:
        fh.truncate(3 * 1024 * 1024 * 1024)                  # 3 GB, sparse
        fh.seek(0)
        fh.write(b"start of a log\n" * 1000)
    t = time.time()
    got = w.read("big.log")
    assert got["kind"] == "text" and got["size"] == 3 * 1024 ** 3
    assert len(got["text"]) <= cf.PAGE_BYTES and time.time() - t < 5
    assert w.read("big.log:900")["page"] == 0                     # too big to count lines: page 0


def test_images_are_shown_by_what_they_are_not_by_their_name(w: World) -> None:
    (w.proj / "shot.png").write_bytes(PNG)
    (w.proj / "liar.png").write_text("this is not a picture\n")
    (w.proj / "huge.png").write_bytes(PNG + b"\x00" * (cf.IMAGE_MAX + 1))
    (w.proj / "a.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><script>x</script></svg>')
    (w.proj / "page.html").write_text("<html><script>alert(1)</script></html>")
    assert w.read("shot.png") == {"kind": "image", "name": "shot.png", "mime": "image/png",
                                  "path": str(w.proj / "shot.png"), "size": len(PNG)}
    assert w.read("liar.png")["kind"] == "text"                    # a text file in a picture's coat
    assert w.read("huge.png")["kind"] == "not_shown" and "too big" in w.read("huge.png")["why"]
    assert w.read("a.svg")["mime"] == "image/svg+xml"
    html = w.read("page.html")
    assert html["kind"] == "text" and "<script>" in html["text"]    # shown as words, never run
    got = cf.read_image_bytes("shot.png", cwd=w.proj, transcript=w.transcript, home=w.home)
    assert got == (PNG, "image/png")
    for name in ("liar.png", "page.html", "huge.png", "nope.png"):
        assert cf.read_image_bytes(name, cwd=w.proj, transcript=w.transcript, home=w.home) is None


def test_folders_missing_files_and_binary_files(w: World) -> None:
    sub = w.proj / "sub"
    sub.mkdir()
    (sub / "a.txt").write_text("a")
    (sub / ".env").write_text("KEY=1")
    (sub / "bin.dat").write_bytes(b"\x00\x01\x02" * 50)
    out = w.read("sub")
    assert out["kind"] == "folder" and out["hidden"] == 1
    assert sorted(e["name"] for e in out["entries"]) == ["a.txt", "bin.dat"]
    assert w.read("sub/gone.txt")["kind"] == "missing"
    assert w.read("sub/bin.dat")["kind"] == "not_shown" and \
        "not a text file" in w.read("sub/bin.dat")["why"]
    for i in range(cf.FOLDER_MAX + 20):
        (w.proj / f"f{i:04}").write_text("x")
    many = w.read(".")
    assert len(many["entries"]) == cf.FOLDER_MAX and many["more"] is True


def test_the_agent_writing_a_path_in_the_conversation_makes_it_readable_outside_the_folder(
        w: World) -> None:
    other = w.outside / "report.txt"
    other.write_text("hello")
    assert w.read(str(other))["kind"] == "not_shown"
    w.say(other)
    assert w.read(str(other))["text"] == "hello"
    # the home folder, written with a tilde, counts the same once it is written that way
    (w.home / "plan.txt").write_text("plan")
    assert w.read("~/plan.txt")["kind"] == "not_shown"
    w.say("~/plan.txt")
    assert w.read("~/plan.txt")["text"] == "plan"
    assert w.read("file://" + str(other))["text"] == "hello"


def test_dot_dot_tricks_cannot_leave_the_folder_or_reach_a_secret(w: World) -> None:
    secret = w.outside / "private.txt"
    secret.write_text("nobody named this")
    ssh = w.home / ".ssh"
    ssh.mkdir()
    (ssh / "id_rsa").write_text("-----BEGIN-----")
    rel = os.path.relpath(secret, w.proj)
    assert w.read(rel)["kind"] == "not_shown"
    assert w.read("../../.ssh/id_rsa")["kind"] == "not_shown"
    assert w.read("sub/../../../../.ssh/id_rsa")["kind"] == "not_shown"
    assert w.read("./../../.ssh/../.ssh/id_rsa")["kind"] == "not_shown"
    w.say("../../.ssh/id_rsa", str(ssh / "id_rsa"))        # even when the conversation says it
    assert "keys" in w.read("../../.ssh/id_rsa")["why"]
    assert "keys" in w.read(str(ssh / "id_rsa"))["why"]


def test_symlinks_are_followed_first_and_the_real_place_is_what_is_judged(w: World) -> None:
    ssh = w.home / ".ssh"
    ssh.mkdir()
    (ssh / "id_ed25519").write_text("secret")
    plain = w.outside / "plain.txt"
    plain.write_text("plain")
    (w.proj / "innocent.txt").symlink_to(ssh / "id_ed25519")
    (w.proj / "dir").symlink_to(ssh)
    (w.proj / "to_plain.txt").symlink_to(plain)
    (w.proj / "loop").symlink_to(w.proj / "loop")
    (w.proj / "dangling").symlink_to(w.outside / "absent")
    assert "keys" in w.read("innocent.txt")["why"]
    assert "keys" in w.read("dir/id_ed25519")["why"]
    assert w.read("to_plain.txt")["kind"] == "not_shown"            # leads outside, never named
    w.say("to_plain.txt")                                           # naming the link is not enough
    assert w.read("to_plain.txt")["kind"] == "not_shown"
    w.say(plain)                                                    # naming the real place is
    assert w.read("to_plain.txt")["text"] == "plain"
    assert w.read("loop")["kind"] in ("not_shown", "missing")
    assert w.read("dangling")["kind"] in ("not_shown", "missing")
    # a folder listing hides what its links lead to
    assert [e["name"] for e in w.read(".")["entries"] if e["name"] == "innocent.txt"] == []


def test_keys_credentials_profiles_the_vault_and_tokens_are_never_shown(w: World) -> None:
    h = w.home
    files = [".env", ".env.local", "prod.env", ".npmrc", ".git-credentials", "id_rsa", "x.pem",
             "server.key", "my_secrets.txt", "api_token.txt", "passwords.csv", "credentials.json"]
    for name in files:
        (w.proj / name).write_text("x")
    elsewhere = [".ssh/config", ".gnupg/key", ".aws/credentials", ".kube/config",
                 ".claude/.credentials.json", ".claude/settings.json", ".claude/jobs/j/state.json",
                 ".mozilla/firefox/p/logins.json",
                 ".config/google-chrome/Default/Cookies",
                 ".config/chromium/Default/Login Data", ".osiris/vault/key",
                 ".osiris/seats/a/token",
                 ".password-store/x.gpg", ".docker/config.json", ".config/gh/hosts.yml"]
    for name in elsewhere:
        (h / name).parent.mkdir(parents=True, exist_ok=True)
        (h / name).write_text("x")
    for name in files:
        assert w.read(name)["kind"] == "not_shown", name
    for name in elsewhere:
        w.say(h / name)                                           # the conversation names it
        got = w.read(str(h / name))
        assert got["kind"] == "not_shown" and got["why"], name
    assert "(0)" not in str(cf.forbidden(h / "proj" / "notes.txt", h))


def test_what_an_agent_leaves_for_the_person_in_its_scratch_folder_is_allowed(w: World) -> None:
    shot = w.home / ".claude" / "jobs" / "7f55" / "tmp" / "shot.png"
    shot.parent.mkdir(parents=True)
    shot.write_bytes(PNG)
    assert w.read(str(shot))["kind"] == "not_shown"                 # not named yet
    w.say(shot)
    assert w.read(str(shot))["kind"] == "image"
    state = w.home / ".claude" / "jobs" / "7f55" / "state.json"
    state.write_text("{}")
    w.say(state)
    assert w.read(str(state))["kind"] == "not_shown"                # the rest of it never


def test_pipes_devices_and_system_folders_are_not_opened(w: World) -> None:
    fifo = w.proj / "pipe"
    os.mkfifo(fifo)
    t = time.time()
    assert w.read("pipe")["kind"] == "not_shown" and time.time() - t < 5   # and it did not hang
    for p in ("/dev/zero", "/proc/self/environ", "/etc/shadow", "/sys/kernel/notes"):
        w.say(p)
        assert w.read(p)["kind"] == "not_shown", p
    (w.proj / "zero").symlink_to("/dev/zero")
    assert w.read("zero")["kind"] == "not_shown"


def test_nonsense_paths_are_refused_in_words(w: World) -> None:
    for text in ("", "   ", "a\x00b", "a\nb", "x" * (cf.PATH_MAX + 1)):
        got = w.read(text)
        assert got["kind"] == "not_shown" and got["why"], repr(text[:20])
    no_folder = cf.read_file("relative.txt", cwd=None, transcript=w.transcript, home=w.home)
    assert no_folder["kind"] == "not_shown" and "no" in no_folder["why"].lower()


def test_the_conversation_is_scanned_in_chunks_and_a_name_across_a_chunk_edge_is_found(
        tmp_path: Path) -> None:
    t = tmp_path / "big.jsonl"
    name = "/data/target/file.txt"
    with t.open("wb") as fh:
        fh.write(b"a" * (cf.SCAN_CHUNK - 6) + b" " + name.encode() + b" " + b"b" * 100)
    assert cf.occurs(t, [name, "/data/not/there"]) == {name}
    assert cf.occurs(None, [name]) == set() and cf.occurs(tmp_path / "gone", [name]) == set()


def test_a_name_counts_only_when_it_stands_whole_in_the_conversation(tmp_path: Path) -> None:
    t = tmp_path / "t.jsonl"
    name = "/home/u/x"

    def found(text: str) -> bool:
        t.write_text(text)
        return name in cf.occurs(t, [name])

    assert found('{"text":"open /home/u/x"}') and found("/home/u/x") and found("see /home/u/x.")
    assert found("(/home/u/x), or /home/u/x:12") and found('"/home/u/x"\n')
    assert not found("/home/u/xyz") and not found("/home/u/x2") and not found("/home/u/x/more")
    assert not found("/a/home/u/x") and not found("/home/u/x.txt") and not found("my/home/u/x")
    assert not found("nothing here")
    # the same holds across a chunk edge, in front and behind
    edge = b"a" * (cf.SCAN_CHUNK - 4) + b" " + name.encode()
    t.write_bytes(edge + b" tail")
    assert name in cf.occurs(t, [name])
    t.write_bytes(edge + b"yz")
    assert name not in cf.occurs(t, [name])
    t.write_bytes(b"a" * (cf.SCAN_CHUNK - 6) + b" " + name.encode() + b"/more")
    assert name not in cf.occurs(t, [name])


def test_splitting_a_line_off_a_path() -> None:
    assert cf.split_line("src/a.py:12") == ("src/a.py", 12)
    assert cf.split_line("src/a.py:12:5") == ("src/a.py", 12)
    assert cf.split_line("src/a.py#L40") == ("src/a.py", 40)
    assert cf.split_line("src/a.py") == ("src/a.py", None)
    assert cf.split_line("C:notes") == ("C:notes", None)


async def test_the_route_is_for_this_computer_only_and_says_the_same_things(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.orchestrator import conversation

    w = World(tmp_path)
    (w.proj / "shot.png").write_bytes(PNG)
    (w.proj / "a.svg").write_text('<svg><script>1</script></svg>')
    (w.proj / "n.txt").write_text("hi there")
    (w.home / ".ssh").mkdir()
    (w.home / ".ssh" / "id_rsa").write_text("k")
    w.say("shot.png", "n.txt", "a.svg", w.home / ".ssh" / "id_rsa")
    state = {"cwd": str(w.proj), "sessionId": "x"}
    monkeypatch.setattr(conversation, "find_job", lambda job, root=None: state if job == "j1"
                        else None)
    monkeypatch.setattr(conversation, "find_transcript", lambda st, projects=None: w.transcript)
    app = create_app()

    async def get(path: str, host: str = "127.0.0.1") -> httpx.Response:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 5)),
                                     base_url="http://127.0.0.1:8011") as c:
            return await c.get(path)

    from src.orchestrator import pasted
    sent = pasted.save(w.proj, [b"a,b\n"], ["Totals.csv"], ["document"])[0]
    said = await get("/sessions/j1/file?path=" + str(sent))
    assert said.json()["given_name"] == "Totals.csv" and said.json()["name"] == sent.name
    assert "given_name" not in (await get("/sessions/j1/file?path=n.txt")).json()
    ok = await get("/sessions/j1/file?path=n.txt")
    assert ok.status_code == 200 and ok.json()["text"] == "hi there"
    assert ok.headers["x-content-type-options"] == "nosniff"
    img = (await get("/sessions/j1/file?path=shot.png")).json()
    assert img["kind"] == "image" and img["image_url"] == "/sessions/j1/file?raw=1&path=shot.png"
    raw = await get(img["image_url"])
    assert raw.content == PNG and raw.headers["content-type"] == "image/png"
    assert raw.headers["x-content-type-options"] == "nosniff"
    svg = await get("/sessions/j1/file?raw=1&path=a.svg")
    assert svg.headers["content-type"].startswith("image/svg+xml")
    assert "default-src 'none'" in svg.headers["content-security-policy"]
    assert "sandbox" in svg.headers["content-security-policy"]
    assert svg.headers["x-content-type-options"] == "nosniff"
    assert (await get("/sessions/j1/file?raw=1&path=n.txt")).status_code == 404   # not a picture
    refused = (await get("/sessions/j1/file?path=" + str(w.home / ".ssh" / "id_rsa"))).json()
    assert refused["kind"] == "not_shown"
    assert (await get("/sessions/nope/file?path=n.txt")).status_code == 404
    assert (await get("/sessions/j1/file?path=n.txt", host="10.0.0.9")).status_code == 403


def test_what_was_sent_to_an_agent_inside_the_vault_folder_is_shown_and_nothing_else(
        w: World) -> None:
    office = w.home / ".osiris" / "seats" / "ada"
    pasted = office / ".osiris-pasted"
    pasted.mkdir(parents=True)
    other = w.home / ".osiris" / "seats" / "bo" / ".osiris-pasted"
    other.mkdir(parents=True)
    png, name = b"\x89PNG\r\n\x1a\n" + b"x" * 40, "p-" + "ab12" * 6 + ".png"
    for folder in (pasted, other):
        (folder / name).write_bytes(png)
    (office / "token.png").write_bytes(png)
    (pasted / "token.png").write_bytes(png)
    (pasted / "p").mkdir()
    (pasted / "p" / name).write_bytes(png)
    linked = "p-" + "cd34" * 6 + ".png"
    (pasted / linked).symlink_to(office / "token.png")

    def read(path: Path) -> str:
        w.say(path)                     # even a path the conversation names is not enough
        got = cf.read_file(str(path), cwd=office, transcript=w.transcript, home=w.home)
        return str(got["kind"])

    assert read(pasted / name) == "image"
    raw = cf.read_image_bytes(str(pasted / name), cwd=office, transcript=w.transcript, home=w.home)
    assert raw is not None and raw[0] == png
    for never in (other / name, office / "token.png", pasted / "token.png", pasted / "p" / name,
                  pasted / linked, pasted / ".gitignore"):
        assert read(never) == "not_shown", never
    assert cf.forbidden(pasted / name, w.home, office) is not None     # read only: never written to
