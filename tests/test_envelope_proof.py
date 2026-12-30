# ruff: noqa: E501, F401, F811
"""Two safeguards on who the soul key is sealed to: adding a way in first needs a proof (the touch
of a security key already in it, or, where that key is lost, one of its recovery codes), and every
add and every removal is told to the operator's desk, never dropped, also when the database is away
or the file was changed past our commands. Nothing here touches a real key, device or file: the
touch is a PRF output made by the test, the key files are in a temporary folder."""
from __future__ import annotations

import json
import sys
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.cli import cmd_soul_key
from src.ingest import soul_envelope
from src.ingest.soul_crypto import recovery_file_path
from src.orchestrator import envelope_console, envelope_notice

from tests.test_envelope_console import (
    KEY,
    PRF,
    _app_client,
    _b64,
    _hardware,
    _proof,
    _world,
    _write_envelope,
    client,
)

PROOF_OF_K1 = soul_envelope.OpenResult(soul_envelope.STATUS_OK, "k1", None, KEY)


async def _desk(actions: Actions) -> list[str]:
    rows = await actions.pool.fetch(
        "SELECT body FROM fleet_messages WHERE from_agent = 'cron:envelope_notice' "
        "AND to_project = 'operator' ORDER BY id")
    return [str(r["body"]) for r in rows]


class _AwayPool:
    """A database that is not there: every use of it fails."""

    def __getattr__(self, name: str) -> Any:
        raise ConnectionRefusedError("the database is away")


# --- the console door --------------------------------------------------------------------------

async def test_no_proof_or_a_wrong_one_adds_nothing_by_either_console_add(
    client: httpx.AsyncClient, actions: Actions,
) -> None:
    path = _write_envelope([_hardware()])
    before = path.read_bytes()
    none = await client.post("/soul-key/envelope/add-code", json={"label": "paper"})
    assert none.status_code == 400 and "prove it is you" in none.json()["error"]
    wrong = await client.post("/soul-key/envelope/add-code", json={
        "label": "paper", "proof": {**await _proof(client), "prf": _b64(b"x" * 32)}})
    assert wrong.status_code == 400 and "did not open the key" in wrong.json()["error"]
    begin = (await client.post("/soul-key/envelope/add-key/begin", json={"label": "spare"})).json()
    keyless = await client.post("/soul-key/envelope/add-key/finish", json={
        "token": begin["token"], "credential_id": _b64(b"new-cred"), "prf": _b64(b"n" * 32)})
    assert keyless.status_code == 400 and "prove it is you" in keyless.json()["error"]
    assert path.read_bytes() == before
    assert await _desk(actions) == []        # nothing changed, nothing to tell


async def test_a_lost_key_is_got_round_by_proving_with_a_recovery_code(
    client: httpx.AsyncClient, actions: Actions,
) -> None:
    path = _write_envelope([_hardware()])
    code = soul_envelope.envelope_add_code(label="old paper", proof=PROOF_OF_K1)["code"]
    ch = (await client.get("/soul-key/envelope/c2/challenge")).json()
    wrong = await client.post("/soul-key/envelope/add-code", json={"label": "new", "proof": {
        "recipient": "c2", "nonce": ch["nonce"], "code": "A" * 32}})
    assert wrong.status_code == 400 and "recovery code did not match" in wrong.json()["error"]
    assert [r["id"] for r in json.loads(path.read_text())["recipients"]] == ["k1", "c2"]
    ch = (await client.get("/soul-key/envelope/c2/challenge")).json()
    done = await client.post("/soul-key/envelope/add-code", json={"label": "new", "proof": {
        "recipient": "c2", "nonce": ch["nonce"], "code": code}})
    assert done.status_code == 200 and done.json()["id"] == "c3" and done.json()["notice"] == "sent"
    assert code not in done.text.replace(done.json()["code"], "") and code not in path.read_text()


async def test_a_proof_is_used_once_and_only_for_the_way_in_it_was_issued_for(
    client: httpx.AsyncClient,
) -> None:
    path = _write_envelope([_hardware()])
    soul_envelope.envelope_add_code(label="paper", proof=PROOF_OF_K1)
    before = path.read_bytes()
    spent = await _proof(client)
    first = await client.post("/soul-key/envelope/add-code", json={"label": "a", "proof": spent})
    assert first.status_code == 200
    again = await client.post("/soul-key/envelope/add-code", json={"label": "b", "proof": spent})
    assert again.status_code == 400 and "expired or was already used" in again.json()["error"]
    elsewhere = await _proof(client)
    elsewhere["recipient"] = "c2"
    assert (await client.post("/soul-key/envelope/add-code", json={
        "label": "c", "proof": elsewhere})).status_code == 400
    assert len(json.loads(path.read_text())["recipients"]) == len(json.loads(before)["recipients"]) + 1


async def test_every_add_and_every_removal_reaches_the_desk_in_plain_words_without_a_secret(
    client: httpx.AsyncClient, actions: Actions,
) -> None:
    _write_envelope([_hardware()])
    added = (await client.post("/soul-key/envelope/add-code", json={
        "label": "paper", "proof": await _proof(client)})).json()
    removed = await client.post("/soul-key/envelope/remove", json={
        "recipient": "c2", "proof": await _proof(client)})
    assert removed.status_code == 200 and removed.json()["notice"] == "sent"
    first, second = await _desk(actions)
    assert 'a recovery code named "paper" (c2)' in first and "from the console" in first
    assert "remove it now" in first and "osiris soul-key rotate" in first and "stays good" in first
    assert "was removed" in second and 'named "paper" (c2)' in second and "from the console" in second
    for line in (first, second):
        assert added["code"] not in line and _b64(PRF) not in line and KEY.decode() not in line
        assert "—" not in line


async def test_a_database_that_is_away_only_delays_the_notice(actions: Actions) -> None:
    path = _write_envelope([_hardware()])
    opened = soul_envelope.OpenResult(soul_envelope.STATUS_OK, "k1", None, KEY)
    out = await envelope_notice.with_notice(
        envelope_notice.ADDED, label="paper", kind=soul_envelope.KIND_CODE,
        way=envelope_notice.WAY_TERMINAL, pool=_AwayPool(),
        change=lambda: soul_envelope.envelope_add_code(label="paper", proof=opened))
    assert out["notice"] == "owed" and len(json.loads(path.read_text())["recipients"]) == 2
    owed = envelope_notice.owed()
    assert len(owed) == 1 and next(iter(owed.values()))["state"] == "owed"
    assert out["code"] not in json.dumps(owed)
    assert await _desk(actions) == []
    told = await envelope_notice.deliver(actions.pool)           # the database is back
    assert len(told) == 1 and 'a recovery code named "paper" (c2)' in told[0]
    assert envelope_notice.owed() == [] or envelope_notice.owed() == {}
    assert await envelope_notice.deliver(actions.pool) == [] and len(await _desk(actions)) == 1


async def test_a_notice_that_cannot_be_written_down_stops_the_change(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _write_envelope([_hardware()])
    before = path.read_bytes()

    def cannot(*a: Any, **k: Any) -> str:
        raise OSError("disk full")

    monkeypatch.setattr(envelope_notice, "promise", cannot)
    out = await envelope_notice.with_notice(
        envelope_notice.ADDED, label="paper", kind=soul_envelope.KIND_CODE,
        way=envelope_notice.WAY_TERMINAL, pool=actions.pool,
        change=lambda: soul_envelope.envelope_add_code(label="paper", proof=PROOF_OF_K1))
    assert out == {"error": envelope_notice.NOT_PROMISED} and path.read_bytes() == before


async def test_a_refused_change_leaves_no_notice_behind(actions: Actions) -> None:
    _write_envelope([_hardware()])
    out = await envelope_notice.with_notice(
        envelope_notice.REMOVED, label="yubikey", kind=soul_envelope.KIND_HARDWARE,
        way=envelope_notice.WAY_TERMINAL, pool=actions.pool, rid="k1",
        change=lambda: soul_envelope.envelope_remove("k1", proof=PROOF_OF_K1))   # only recipient: refused
    assert "error" in out and not envelope_notice.owed() and await _desk(actions) == []


async def test_a_promise_with_no_change_behind_it_is_dropped_after_a_while(actions: Actions) -> None:
    _write_envelope([_hardware()])
    note = envelope_notice.promise(envelope_notice.ADDED, label="x", kind="recovery-code", way="from the terminal")
    assert envelope_notice.owed()[note]["state"] == "pending"
    assert await envelope_notice.deliver(actions.pool) == [] and note in envelope_notice.owed()
    old = envelope_notice._now().replace(year=2020)
    envelope_notice._claim(envelope_notice._now())             # not old yet: kept
    assert note in envelope_notice.owed()
    envelope_notice._edit(lambda r: r[envelope_notice._OWED][note].update(at=old.isoformat()))
    assert await envelope_notice.deliver(actions.pool) == [] and note not in envelope_notice.owed()


# --- a change past our commands ----------------------------------------------------------------

async def test_a_change_made_past_our_commands_is_told_once_and_our_own_is_not_told_twice(
    actions: Actions,
) -> None:
    path = _write_envelope([_hardware()])
    assert envelope_notice.find_changes() == 0               # the first look only remembers
    assert await envelope_notice.deliver(actions.pool) == []
    out = await envelope_notice.with_notice(
        envelope_notice.ADDED, label="paper", kind=soul_envelope.KIND_CODE,
        way=envelope_notice.WAY_TERMINAL, pool=actions.pool,
        change=lambda: soul_envelope.envelope_add_code(label="paper", proof=PROOF_OF_K1))
    assert out["notice"] == "sent"
    assert envelope_notice.find_changes() == 0               # our own change is not told again
    blob = json.loads(path.read_text())
    blob["recipients"].append({**_hardware("k9"), "label": "somebody's key"})   # past our commands
    path.write_text(json.dumps(blob))
    assert envelope_notice.find_changes() == 1
    blob["recipients"] = [r for r in blob["recipients"] if r["id"] != "c2"]
    path.write_text(json.dumps(blob))
    assert envelope_notice.find_changes() == 1
    assert envelope_notice.find_changes() == 0
    told = await envelope_notice.deliver(actions.pool)
    assert len(told) == 2
    added = next(t for t in told if "was added" in t)
    assert 'a security key named "somebody\'s key" (k9)' in added and "outside our commands" in added
    assert "was removed" in next(t for t in told if "was removed" in t)


async def test_an_unreadable_file_is_not_told_as_everybody_removed(actions: Actions) -> None:
    path = _write_envelope([_hardware()])
    envelope_notice.find_changes()
    path.write_text("{not json")
    assert envelope_notice.find_changes() == 0 and await envelope_notice.deliver(actions.pool) == []


async def test_the_daily_check_tells_what_is_owed_and_what_changed(actions: Actions) -> None:
    from src.orchestrator import envelope_drill

    path = _write_envelope([_hardware()])
    envelope_notice.find_changes()
    blob = json.loads(path.read_text())
    blob["recipients"].append(_hardware("k9"))
    path.write_text(json.dumps(blob))
    told = await envelope_drill.surface_stale(
        actions.pool, soul_envelope.envelope_recipients, soul_envelope.envelope_check)
    assert any("was added" in t for t in told)
    assert any("was added" in b for b in await _desk(actions))


# --- the terminal door -------------------------------------------------------------------------

def _terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("src.cli._envelope_pool", _no_pool)


async def _no_pool(pool: Any) -> Any:
    return pool


async def test_the_terminal_adds_nothing_without_a_proof(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, capsys: Any,
) -> None:
    path = _write_envelope([_hardware()])
    before = path.read_bytes()
    _terminal(monkeypatch)
    monkeypatch.setattr(soul_envelope, "_find_fido2_device", lambda: None, raising=False)
    from src.ingest import soul_crypto

    monkeypatch.setattr(soul_crypto, "_find_fido2_device", lambda: None)     # no key plugged in
    for action in ("add-code", "add-key"):
        assert await cmd_soul_key("envelope", path=None, envelope_action=action,
                                  pool=actions.pool) == 1
    err = capsys.readouterr().err
    assert "nothing was added" in err and "no device" in err
    assert path.read_bytes() == before and await _desk(actions) == []


async def test_the_terminal_proves_with_a_key_then_adds_and_tells_the_desk(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, capsys: Any,
) -> None:
    path = _write_envelope([_hardware()])
    _terminal(monkeypatch)
    asked: list[str] = []
    real_open = soul_envelope.envelope_open

    def fake_touch(rid: str, **kw: Any) -> soul_envelope.OpenResult:
        asked.append(rid)       # the fake authenticator: the touch is simulated by the PRF output
        return real_open(rid, path=kw.get("path"), prf=PRF)

    monkeypatch.setattr(soul_envelope, "envelope_open", fake_touch)
    out = await cmd_soul_key("envelope", path=None, envelope_action="add-code",
                             label="paper", pool=actions.pool)
    shown = capsys.readouterr().out
    assert out == 0 and asked == ["k1"] and "WRITE THIS RECOVERY CODE DOWN NOW" in shown
    assert "Your desk (For you) was told" in shown
    assert [r["id"] for r in json.loads(path.read_text())["recipients"]] == ["k1", "c2"]
    (line,) = await _desk(actions)
    assert 'a recovery code named "paper" (c2)' in line and "from the terminal" in line
    code = next(x.strip() for x in shown.splitlines() if x.strip().count("-") == 7)
    assert code not in line and code not in path.read_text()


async def test_the_terminal_with_a_lost_key_proves_with_a_typed_code(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, capsys: Any,
) -> None:
    path = _write_envelope([_hardware()])
    paper = soul_envelope.envelope_add_code(label="paper", proof=PROOF_OF_K1)["code"]
    _terminal(monkeypatch)
    import getpass

    monkeypatch.setattr(getpass, "getpass", lambda prompt="": paper)
    out = await cmd_soul_key("envelope", path=None, envelope_action="add-code",
                             label="second", proof_id="c2", pool=actions.pool)
    assert out == 0 and [r["id"] for r in json.loads(path.read_text())["recipients"]] == ["k1", "c2", "c3"]
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "A" * 32)
    capsys.readouterr()
    again = await cmd_soul_key("envelope", path=None, envelope_action="add-code",
                               label="third", proof_id="c2", pool=actions.pool)
    assert again == 1 and "nothing was added" in capsys.readouterr().err
    assert len(json.loads(path.read_text())["recipients"]) == 3


async def test_the_terminal_keeps_working_with_the_database_away_and_the_notice_waits(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, capsys: Any,
) -> None:
    _write_envelope([_hardware()])
    soul_envelope.envelope_add_code(label="paper", proof=PROOF_OF_K1)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

    async def away(pool: Any) -> Any:
        return None

    monkeypatch.setattr("src.cli._envelope_pool", away)
    real_open = soul_envelope.envelope_open
    monkeypatch.setattr(soul_envelope, "envelope_open", lambda rid, **kw: (
        real_open(rid, path=kw.get("path"), prf=PRF) if kw.get("interactive") else real_open(rid, **kw)))
    out = await cmd_soul_key("envelope", path=None, envelope_action="remove", recipient="c2")
    assert out == 0 and "could not be told yet" in capsys.readouterr().out
    (note,) = envelope_notice.owed().values()
    assert note["state"] == "owed" and "was removed" in note["body"]
    assert await envelope_notice.deliver(actions.pool) and len(await _desk(actions)) == 1


# --- the page ------------------------------------------------------------------------------------

from tests.node_page import NODE, js  # noqa: E402


@pytest.mark.skipif(NODE is None, reason="node not available in this environment")
def test_the_page_asks_for_a_proof_before_a_way_in_and_says_what_it_does_not_stop() -> None:
    recipients = ("[{id:'c2',kind:'recovery-code',label:'paper'},"
                  "{id:'k1',kind:'fido2-prf',label:'yubikey',rp_id:'localhost'}]")
    html = js("athome.js", f"h.athomeProofHtml({recipients})")
    assert html.index('value="k1"') < html.index('value="c2"')          # a security key first
    assert "prove it is you" in html and "touch a security key" in html
    assert "stops accidents and casual misuse" in html and "somebody who controls your account" in html
    assert 'id="athome-proof-code"' in html and "hidden" in html
    assert js("athome.js", "h.athomeProofHtml([])") == ""
    block = js("athome.js", "h.athomeKeysBlockHtml()")
    assert 'id="athome-proof"' in block


async def test_the_first_enrollment_is_told_too_and_is_not_taken_for_a_change_past_our_commands(
    actions: Actions,
) -> None:
    assert envelope_notice.find_changes() == 0             # no file yet: the check remembers nobody

    def enroll() -> dict[str, Any]:
        _write_envelope([_hardware()])                      # what enroll-recovery makes
        return {"enrolled": True}

    out = await envelope_notice.with_notice(
        envelope_notice.ADDED, label="security key", kind=soul_envelope.KIND_HARDWARE,
        way=envelope_notice.WAY_TERMINAL, pool=actions.pool, change=enroll,
        recipient_of=lambda _done: soul_envelope.envelope_recipients()[0])
    assert out["notice"] == "sent" and envelope_notice.find_changes() == 0
    (line,) = await _desk(actions)
    assert 'a security key named "yubikey" (k1)' in line and "from the terminal" in line


# --- removing needs the same proof -------------------------------------------------------------

async def test_no_proof_removes_nothing_at_any_door_and_a_removal_after_a_proof_is_told(
    client: httpx.AsyncClient, actions: Actions, monkeypatch: pytest.MonkeyPatch, capsys: Any,
) -> None:
    path = _write_envelope([_hardware()])
    paper = soul_envelope.envelope_add_code(label="paper", proof=PROOF_OF_K1)["code"]
    before = path.read_bytes()
    assert soul_envelope.envelope_remove("c2")["error"] == soul_envelope.ERR_NO_PROOF_REMOVE
    bare = await client.post("/soul-key/envelope/remove", json={"recipient": "c2"})
    assert bare.status_code == 400 and "nothing was removed" in bare.json()["error"]
    wrong = await client.post("/soul-key/envelope/remove", json={
        "recipient": "c2", "proof": {**await _proof(client), "prf": _b64(b"x" * 32)}})
    assert wrong.status_code == 400 and "nothing was removed" in wrong.json()["error"]
    # the terminal: no key to touch means nothing is removed
    from src.ingest import soul_crypto

    monkeypatch.setattr(soul_crypto, "_find_fido2_device", lambda: None)
    monkeypatch.setattr("src.cli._envelope_pool", _no_pool)
    assert await cmd_soul_key("envelope", path=None, envelope_action="remove", recipient="c2",
                              pool=actions.pool) == 1
    assert "nothing was removed" in capsys.readouterr().err
    assert path.read_bytes() == before and await _desk(actions) == []
    # a lost key: a recovery code proves it, and the removal is told
    soul_envelope.envelope_add_code(label="second", proof=PROOF_OF_K1)           # c3
    ch = (await client.get("/soul-key/envelope/c2/challenge")).json()
    done = await client.post("/soul-key/envelope/remove", json={"recipient": "c3", "proof": {
        "recipient": "c2", "nonce": ch["nonce"], "code": paper}})
    assert done.status_code == 200 and done.json()["notice"] == "sent"
    assert [r["id"] for r in json.loads(path.read_text())["recipients"]] == ["k1", "c2"]
    (line,) = await _desk(actions)
    assert "was removed" in line and 'named "second" (c3)' in line and paper not in line


# --- three gaps found in review of the first commit ----------------------------------------------

async def test_a_change_past_our_commands_is_not_swallowed_by_a_later_command_of_ours(
    actions: Actions,
) -> None:
    path = _write_envelope([_hardware()])
    assert envelope_notice.find_changes() == 0                      # who is there is remembered
    blob = json.loads(path.read_text())
    blob["recipients"].append({**_hardware("k9"), "label": "edited in by hand"})   # at 10
    path.write_text(json.dumps(blob))
    out = await envelope_notice.with_notice(                                        # at 11
        envelope_notice.ADDED, label="paper", kind=soul_envelope.KIND_CODE,
        way=envelope_notice.WAY_TERMINAL, pool=actions.pool,
        change=lambda: soul_envelope.envelope_add_code(label="paper", proof=PROOF_OF_K1))
    assert out["notice"] == "sent"
    lines = await _desk(actions)
    assert len(lines) == 2
    by_hand = next(x for x in lines if "k9" in x)
    assert "outside our commands" in by_hand and "edited in by hand" in by_hand
    assert any('named "paper" (c2)' in x and "from the terminal" in x for x in lines)
    assert envelope_notice.find_changes() == 0 and await envelope_notice.deliver(actions.pool) == []


async def test_an_envelope_of_an_older_key_takes_no_new_way_in_and_loses_none_after_a_rotate(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _write_envelope([_hardware()])
    soul_envelope.envelope_add_code(label="paper", proof=PROOF_OF_K1)
    before = path.read_bytes()
    from src.ingest.soul_crypto import key_fingerprint

    # the key in use is a newer one than the one the envelope protects (a rotate happened)
    monkeypatch.setattr(soul_envelope, "cached_key_fingerprint",
                        lambda path=None: key_fingerprint(b"a newer key"))
    results = [
        soul_envelope.envelope_add_code(proof=PROOF_OF_K1),
        soul_envelope.envelope_add_key(proof=PROOF_OF_K1),
        soul_envelope.envelope_add_key_from_prf(
            credential_id=_b64(b"c" * 16), salt=b"s" * 32, rp_id="localhost", prf=b"p" * 32,
            proof=PROOF_OF_K1),
        soul_envelope.envelope_remove("c2", proof=PROOF_OF_K1),
    ]
    for out in results:
        assert "older key than the live one" in out["error"]
    assert path.read_bytes() == before


async def test_the_code_is_never_lost_when_the_notice_cannot_be_written_or_sent(
    client: httpx.AsyncClient, actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _write_envelope([_hardware()])

    def breaks(*a: Any, **k: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(envelope_notice, "confirm", breaks)
    out = await envelope_notice.with_notice(
        envelope_notice.ADDED, label="paper", kind=soul_envelope.KIND_CODE,
        way=envelope_notice.WAY_TERMINAL, pool=actions.pool,
        change=lambda: soul_envelope.envelope_add_code(label="paper", proof=PROOF_OF_K1))
    assert len(out["code"].split("-")) == 8 and out["recipient"]["id"] == "c2"   # the person gets it
    assert out["notice"] == "lost" and "could not be written down" in out["notice_note"]
    assert [r["id"] for r in json.loads(path.read_text())["recipients"]] == ["k1", "c2"]
    # the same at the console door: the code still comes back, with the plain note
    added = await client.post("/soul-key/envelope/add-code", json={
        "label": "again", "proof": await _proof(client)})
    body = added.json()
    assert added.status_code == 200 and len(body["code"].split("-")) == 8
    assert body["notice"] == "lost" and "could not be written down" in body["notice_note"]
