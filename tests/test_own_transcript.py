"""An agent that slept is continued from Claude Code's own file, without a round through the
store; every question about whose conversation it is stays, and the sealed key is opened once."""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from cryptography.fernet import Fernet
from src.actions.core import Actions
from src.ingest import soul_crypto, soul_store
from src.orchestrator import home_start, resume_account, trigger
from src.orchestrator.mounts import _harness_slug
from src.orchestrator.own_transcript import OwnTranscript, _bring, _count, own_transcript

from tests.test_trigger import _managed_pair, _office, _settings

SID = "0fa57a27-0000-4000-8000-000000000001"
AGENT = "agent:sleeper1"
MINE, OTHER = "1" * 8 + "-0000-4000-8000-000000000001", "2" * 8 + "-0000-4000-8000-000000000001"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(resume_account, "_file_owners", {})     # nothing stays for the next test
    (tmp_path / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": MINE}}))
    job = tmp_path / ".claude" / "jobs" / SID[:8]
    job.mkdir(parents=True)
    (job / "state.json").write_text(json.dumps({"sessionId": SID, "respawnFlags": []}))
    return tmp_path


def say(home: Path, folder: str, lines: int, *, owner: str = MINE, age: float = 3600) -> Path:
    path = home / ".claude" / "projects" / folder / f"{SID}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    signed = {"type": "user", "ownerAccountUuid": owner,
              "toolUseResult": json.dumps({"sent": 1, "from": AGENT})}
    path.write_text("".join(json.dumps({**signed, "n": n}) + "\n" for n in range(lines)))
    os.utime(path, (time.time() - age,) * 2)
    return path


async def ask(actions: Actions, home: Path, folder: str | None = None) -> OwnTranscript | None:
    root = home / ".claude" / "projects"
    return await own_transcript(actions.pool, SID[:8], root=root, ceiling_bytes=8_000_000,
                                min_tail_bytes=0, folder=root / folder if folder else None)


async def test_the_newest_file_is_used_where_it_lies(actions: Actions, home: Path) -> None:
    path = say(home, "-office", 5)
    before = path.stat()
    got = await ask(actions, home, "-office")
    assert got is not None and (got.session_id, got.path, got.placed) == (SID, path, True)
    assert path.stat().st_ino == before.st_ino                  # not written anew
    assert await actions.pool.fetchval("SELECT count(*) FROM soul_lines") == 0


async def test_an_older_copy_in_the_folder_is_replaced_and_kept_aside(
        actions: Actions, home: Path) -> None:
    old, new = say(home, "-office", 3, age=7200), say(home, "-tree", 9)
    was = old.read_bytes()
    got = await ask(actions, home, "-office")
    assert got is not None and got.path == old
    assert old.read_bytes() == new.read_bytes()
    assert [p.read_bytes() for p in (old.parent / ".superseded-stubs").iterdir()] == [was]
    assert sorted(p.name for p in old.parent.glob("*")) == [".superseded-stubs", old.name]
    assert old.stat().st_ino == new.stat().st_ino               # nothing written anew
    with old.open("a") as f:                                    # what is said now is in both
        f.write(json.dumps({"n": 9}) + "\n")
    before = old.stat()
    again = await ask(actions, home, "-office")
    assert again is not None and again.path == old and old.stat() == before
    assert len(list((old.parent / ".superseded-stubs").iterdir())) == 1


async def test_whatever_is_not_certain_goes_the_long_way_and_changes_nothing(
        actions: Actions, home: Path) -> None:
    old = say(home, "-office", 3, age=7200)
    was = old.read_bytes()

    async def refused() -> bool:
        return (await ask(actions, home, "-office") is None and old.read_bytes() == was
                and [p.name for p in old.parent.iterdir()] == [old.name])

    say(home, "-tree", 9, owner=OTHER)                          # another account's conversation
    assert await refused()
    say(home, "-tree", 9)
    await actions.pool.execute(                                 # the store holds more than the file
        "INSERT INTO soul_sessions (harness, anchor_sid, source_path, last_line_idx) "
        "VALUES ('claude-code', $1, 'x', 10)", SID[:8])
    assert await refused()
    await actions.pool.execute("UPDATE soul_sessions SET last_line_idx=9")
    state = home / ".claude" / "jobs" / SID[:8] / "state.json"
    kept = state.read_text()
    state.write_text(json.dumps({"sessionId": SID[:-1] + "2"}))  # the record of another session
    assert await refused()
    state.unlink()                                              # no record
    assert await refused()
    state.write_text(kept)
    assert await ask(actions, home, "-office") is not None


async def test_the_owner_is_not_counted_twice_and_never_from_a_changed_file(
        actions: Actions, home: Path) -> None:
    path = say(home, "-office", 4)
    assert await ask(actions, home, "-office") is not None
    assert resume_account._remembered_owners(SID[:8]) == {MINE: 4}
    assert await resume_account.store_account_mismatch(actions.pool, SID[:8]) is None
    found = await resume_account.store_account_mismatch(actions.pool, SID[:8], current=OTHER)
    assert found is not None and found["history_owner"] == MINE
    with path.open("a") as f:
        f.write("{}\n")
    assert resume_account._remembered_owners(SID[:8]) is None


def test_a_file_is_counted_whole_over_the_ends_of_its_pieces(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    owned = '{"ownerAccountUuid": "%s"}\n'
    text = "".join(["\n", "{}\n", owned % MINE, "x" * 300 + "\n", owned % OTHER.upper(),
                    owned % MINE, json.dumps({"said": owned % OTHER}) + "\n",
                    (owned % OTHER).rstrip()])                  # the last line is not finished
    path = tmp_path / "a.jsonl"
    path.write_text(text)
    for piece in (1, 7, 64, 100, 5000):
        monkeypatch.setattr("src.orchestrator.own_transcript.PIECE", piece)
        assert _count(path) == (7, {MINE: 2, OTHER: 1}), piece


def test_a_conversation_is_copied_whole_where_a_file_cannot_have_two_names(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "a.jsonl"
    path.write_bytes(os.urandom(3_000_000))

    def refused(*_a: Any, **_k: Any) -> None:
        raise OSError("another disk")

    for step in ("two names", "copied by the system", "copied here"):
        if step == "copied by the system":
            monkeypatch.setattr(os, "link", refused)
        if step == "copied here":
            monkeypatch.delattr(os, "copy_file_range", raising=False)
        f, tmp = _bring(path, tmp_path / "b.jsonl")
        f.close()
        assert tmp.read_bytes() == path.read_bytes()
        assert (tmp.stat().st_ino == path.stat().st_ino) is (step == "two names")


async def _sleeper(actions: Actions, office: Path) -> str:
    seat, _ = await _managed_pair(actions, worker_agent=AGENT, manager_agent="agent:mgrsleep",
                                  worker_handle="Sleeper", house="osiris")
    office.mkdir(parents=True, exist_ok=True)
    await _office(actions, seat, str(office))
    obj = await actions.create_or_find_object("Agent", AGENT, "test")
    now = await actions.pool.fetchval("SELECT now()")
    for name, value in (("seat_generation", "1"), ("session", SID[:8])):
        await actions.assert_property(obj, name, value, "test", now, 0.9,
                                      evidence_class="self_declared")
    return seat


async def test_a_start_asks_claude_code_without_the_store_or_the_key(
        actions: Actions, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.orchestrator.offices import seat_office_target

    seat = await _sleeper(actions, home / "work")
    office = await seat_office_target(actions.pool, seat)
    assert office is not None
    say(home, "-elsewhere", 6)
    monkeypatch.setattr(soul_crypto, "get_soul_key", lambda **_: pytest.fail("the key"))
    for name in ("ensure_ingested", "ingest_path", "rematerialize_to_disk", "pattern_counts"):
        monkeypatch.setattr(soul_store.SoulStore, name, lambda *a, **k: pytest.fail("the store"))
    asked: list[tuple[str, str]] = []

    async def spawn(repo: str, prompt: str, *, resume_session: str, **_: Any) -> str:
        asked.append((repo, resume_session))
        return resume_session[:8]

    async def nobody(**_: Any) -> list[dict[str, Any]]:
        return []

    async def adopted(*_: Any, **__: Any) -> dict[str, Any]:
        return {}

    monkeypatch.setattr(trigger, "_adopt_resumed_body", adopted)
    out = await trigger.resume_seat(
        actions, caller="operator", target="Sleeper", operator_authorized=True,
        resume_spawn=spawn, agents_json=nobody, settings=_settings(  # type: ignore[arg-type]
            enabled=True, sense=str(home / ".claude" / "projects")))
    assert out["status"] == "launched", out
    assert asked == [(office, SID)]
    copy = home / ".claude" / "projects" / _harness_slug(office) / f"{SID}.jsonl"
    assert len(copy.read_text().splitlines()) == 6


@pytest.fixture
def sealed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """A key that lies sealed on disk; the list tells on which thread each opening ran."""
    key, opened = Fernet.generate_key(), []
    blob = tmp_path / "soul.cred"
    blob.write_bytes(b"sealed")

    def unseal(_: bytes) -> bytes:
        opened.append(threading.get_ident())
        return key

    for name in ("OSIRIS_SOUL_KEY", "CREDENTIALS_DIRECTORY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(soul_crypto, "_credential_path", lambda *a, **k: blob)
    monkeypatch.setattr(soul_crypto, "_decrypt_with_systemd_creds", unseal)
    return opened


async def test_one_piece_of_work_opens_the_key_once_and_then_forgets_it(sealed: list[int]) -> None:
    held: list[Any] = []

    @soul_crypto.one_key
    async def work(fail: bool = False) -> None:
        held.append(soul_crypto._held.get())
        await asyncio.gather(*(asyncio.to_thread(soul_crypto.get_soul_key) for _ in range(4)))
        assert held[-1].key is not None
        if fail:
            raise ValueError
        soul_crypto.get_soul_key()

    await work()
    assert len(sealed) == 1
    with pytest.raises(ValueError):
        await work(fail=True)
    assert len(sealed) == 2
    assert all(h.key is None and h.blob is None for h in held)
    assert soul_crypto._held.get() is None
    soul_crypto.get_soul_key()
    soul_crypto.get_soul_key()
    assert len(sealed) == 4                                     # outside of it nothing is kept


async def test_the_store_never_opens_the_key_on_the_loop(
        actions: Actions, tmp_path: Path, sealed: list[int]) -> None:
    path = tmp_path / f"{SID}.jsonl"
    path.write_text("".join(json.dumps({"n": n}) + "\n" for n in range(900)))
    store = soul_store.SoulStore(actions.pool)

    @soul_crypto.one_key
    async def long_way() -> None:
        assert await store.ingest_path(str(path), SID[:8]) == 900
        assert await store.resume_diagnostics(SID[:8]) is not None
        await store.pattern_counts(SID[:8], resume_account._OWNER)
        assert await store.verify_chain(SID[:8])
        out = await store.rematerialize_to_disk(SID[:8], dest=str(tmp_path / "again.jsonl"))
        assert out["lines"] == 900

    await long_way()
    assert len(sealed) == 1
    await store.tail_lines(SID[:8], 5)
    assert len(sealed) == 2 and threading.get_ident() not in sealed


def test_the_console_and_the_resume_open_it_once() -> None:
    for work in (home_start.start, trigger.resume_seat, trigger._lineage_resume_candidate,
                 soul_store.SoulStore.ingest_path):
        assert hasattr(work, "__wrapped__")
