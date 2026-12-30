"""The soul key's envelope, read-only half: who the key is sealed to, and the unattended check.

These read a recovery file and never open the key. The files here are built the way the real
enrollment builds them (a Fernet token, base64url-wrapped again), so the shape check is
exercised on real tokens, not on hand-made strings."""
from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import pytest
from cryptography.fernet import Fernet
from src.ingest import soul_envelope
from src.ingest.soul_crypto import key_fingerprint, recovery_file_path


def _wrapped(secret: bytes = b"k" * 32) -> str:
    """A wrapped key as `_enroll_and_wrap` writes it: a Fernet token, base64url'd again."""
    token = Fernet(Fernet.generate_key()).encrypt(secret)
    return base64.urlsafe_b64encode(token).decode()


def _proof(key: bytes) -> soul_envelope.OpenResult:
    """What opening an existing recipient gives, built directly: the tests stand in for the
    touch of a security key or a typed code, which is never asked for here."""
    return soul_envelope.OpenResult(soul_envelope.STATUS_OK, "k1", None, key)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode()


@pytest.fixture
def keyfile(tmp_path: Path) -> str:
    return str(tmp_path / "soul.key")


def _write(keyfile: str, blob: dict[str, Any]) -> Path:
    path = recovery_file_path(path=keyfile)
    path.write_text(json.dumps(blob))
    return path


def _v1(fingerprint: str = "abcd1234abcd1234") -> dict[str, Any]:
    return {"credential_id": _b64(b"cred"), "salt": _b64(b"s" * 32), "wrapped_key": _wrapped(),
            "key_fingerprint": fingerprint, "rp_id": "localhost"}


PROVEN = "2026-11-12T01:00:00Z"


def _hw(rid: str = "k1", label: str = "yubikey A") -> dict[str, Any]:
    return {"id": rid, "kind": "fido2-prf", "label": label, "added_at": "2026-11-12T00:00:00Z",
            "last_opened_at": PROVEN, "credential_id": _b64(b"cred-" + rid.encode()),
            "salt": _b64(b"s" * 32), "wrapped_key": _wrapped(), "rp_id": "localhost"}


def _code(rid: str = "c1") -> dict[str, Any]:
    return {"id": rid, "kind": "recovery-code", "label": "printed code",
            "added_at": "2026-11-12T00:00:00Z", "last_opened_at": PROVEN,
            "salt": _b64(b"c" * 16), "wrapped_key": _wrapped()}


def test_no_file_means_no_recipients_and_a_plain_not_ok(keyfile: str) -> None:
    assert soul_envelope.envelope_recipients(path=keyfile) == []
    out = soul_envelope.envelope_check(path=keyfile)
    assert out["ok"] is False and out["recipients"] == 0
    assert "no recovery file" in out["problems"][0]


def test_a_version_1_file_reads_as_one_hardware_recipient_called_r0(keyfile: str) -> None:
    _write(keyfile, _v1())
    recs = soul_envelope.envelope_recipients(path=keyfile)
    assert [(r["id"], r["kind"], r["unattended"]) for r in recs] == [("r0", "fido2-prf", False)]
    out = soul_envelope.envelope_check(path=keyfile)
    # structurally fine, but a version 1 file has never been proven through this tool
    assert out["ok"] is False and out["recipients"] == 1 and out["hardware"] == 1
    assert out["unproven"] == ["r0"] and "never been proven" in out["problems"][0]


def test_the_listing_never_carries_a_secret(keyfile: str) -> None:
    blob = {"version": 2, "key_fingerprint": "f" * 16, "recipients": [_hw(), _code()]}
    _write(keyfile, blob)
    recs = soul_envelope.envelope_recipients(path=keyfile)
    assert [r["id"] for r in recs] == ["k1", "c1"]
    for r in recs:
        assert set(r) == {"id", "kind", "label", "added_at", "enrolled_at", "last_opened_at",
                          "unattended", "needs_touch", "needs_human", "rp_id"}
        assert r["unattended"] is False and r["needs_human"] is True
    assert [r["needs_touch"] for r in recs] == [True, False]
    # the web origin a key is bound to is not a secret (a console needs it to know which page can
    # open the key); only a security key has one
    assert [r["rp_id"] for r in recs] == [blob["recipients"][0].get("rp_id"), None]
    dumped = json.dumps(recs)
    for secret in (blob["recipients"][0]["wrapped_key"], blob["recipients"][0]["salt"],
                   blob["recipients"][0]["credential_id"], blob["recipients"][1]["wrapped_key"]):
        assert secret not in dumped


def test_a_good_two_recipient_envelope_checks_ok(keyfile: str) -> None:
    _write(keyfile, {"version": 2, "key_fingerprint": "f" * 16, "recipients": [_hw(), _code()]})
    out = soul_envelope.envelope_check(path=keyfile)
    assert out == {"ok": True, "problems": [], "by_recipient": {}, "unproven": [],
                   "recipients": 2, "hardware": 1, "stale": None}


@pytest.mark.parametrize("mutate,words", [
    (lambda b: b["recipients"].append(_hw("k1")), "appears more than once"),
    (lambda b: b["recipients"][0].update(kind="gpg"), "unknown kind"),
    (lambda b: b["recipients"][0].pop("salt"), "is missing salt"),
    (lambda b: b["recipients"][0].update(wrapped_key="not-a-token"), "not a well-formed token"),
    (lambda b: b["recipients"][0].update(wrapped_key=_b64(b"\x00" * 90)),
     "not a well-formed token"),
    (lambda b: b["recipients"].__setitem__(slice(None), [_code()]),
     "no recipient is a hardware key"),
    (lambda b: b["recipients"].clear(), "no recipients"),
    (lambda b: b.pop("key_fingerprint"), "no key fingerprint"),
])
def test_each_structural_fault_is_named_in_plain_words(
    keyfile: str, mutate: Any, words: str,
) -> None:
    blob = {"version": 2, "key_fingerprint": "f" * 16, "recipients": [_hw()]}
    mutate(blob)
    _write(keyfile, blob)
    out = soul_envelope.envelope_check(path=keyfile)
    assert out["ok"] is False
    assert any(words in p for p in out["problems"]), out["problems"]


def test_an_unreadable_file_is_reported_not_raised(keyfile: str) -> None:
    recovery_file_path(path=keyfile).write_text("{not json")
    with pytest.raises(soul_envelope.EnvelopeUnreadable) as err:
        soul_envelope.envelope_recipients(path=keyfile)
    assert "{not json" not in str(err.value)
    out = soul_envelope.envelope_check(path=keyfile)
    assert out["ok"] is False and "cannot be read" in out["problems"][0]
    recovery_file_path(path=keyfile).write_text("[1, 2]")
    assert "not a JSON object" in soul_envelope.envelope_check(path=keyfile)["problems"][0]


def test_a_file_for_an_older_key_than_the_live_one_is_stale(
    keyfile: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    live = key_fingerprint(b"the live key bytes")
    _write(keyfile, {"version": 2, "key_fingerprint": live, "recipients": [_hw()]})
    monkeypatch.setattr(soul_envelope, "cached_key_fingerprint", lambda path=None: live)
    assert soul_envelope.envelope_check(path=keyfile)["stale"] is False
    monkeypatch.setattr(soul_envelope, "cached_key_fingerprint",
                        lambda path=None: key_fingerprint(b"a newer key"))
    out = soul_envelope.envelope_check(path=keyfile)
    assert out["stale"] is True and out["ok"] is False
    assert any("older key than the live one" in p for p in out["problems"])


# --- the write half ---------------------------------------------------------------------------

def test_a_problem_with_one_recipient_is_keyed_by_its_id(keyfile: str) -> None:
    bad = _hw("k2")
    bad.pop("salt")
    _write(keyfile, {"version": 2, "key_fingerprint": "f" * 16, "recipients": [_hw("k1"), bad]})
    out = soul_envelope.envelope_check(path=keyfile)
    assert list(out["by_recipient"]) == ["k2"] and "missing salt" in out["by_recipient"]["k2"][0]
    assert out["by_recipient"]["k2"][0] in out["problems"]


RAW = b"0123456789abcdef0123456789abcdef"      # stands in for the live key bytes


def _v2_with_keys(keyfile: str, *recipients: dict[str, Any]) -> Path:
    return _write(keyfile, {"version": 2, "key_fingerprint": key_fingerprint(RAW),
                            "recipients": list(recipients), "serial": len(recipients)})


def _remove(rid: str, **kw: Any) -> dict[str, Any]:
    """A removal after a proof (the key stands in for a touch or a typed code)."""
    return soul_envelope.envelope_remove(rid, proof=_proof(RAW), **kw)


def _mode(path: Path) -> int:
    import stat

    return stat.S_IMODE(path.stat().st_mode)


def test_adding_a_recovery_code_returns_it_once_and_it_opens_the_key(keyfile: str) -> None:
    path = _write(keyfile, {**_v1(key_fingerprint(RAW))})
    out = soul_envelope.envelope_add_code(path=keyfile, label="paper copy", proof=_proof(RAW))
    code = out["code"]
    assert len(code.split("-")) == 8 and all(len(g) == 4 for g in code.split("-"))
    assert out["recipient"]["kind"] == "recovery-code" and out["recipient"]["id"] == "c2"
    text = path.read_text()
    assert code not in text and code.replace("-", "") not in text     # stored nowhere
    blob = json.loads(text)
    assert blob["version"] == 2 and [r["id"] for r in blob["recipients"]] == ["r0", "c2"]
    assert _mode(path) == 0o600
    # the version 1 reader still finds the hardware recipient at the top level
    assert blob["credential_id"] == _v1()["credential_id"] and "wrapped_key" in blob
    # the code, typed the way a person types it (lower case, spaces), opens the key
    rec = blob["recipients"][1]
    fernet = soul_envelope.code_wrap_key(
        code.lower().replace("-", " "), base64.urlsafe_b64decode(rec["salt"]), rec["kdf"])
    assert fernet.decrypt(base64.urlsafe_b64decode(rec["wrapped_key"])) == RAW
    # a wrong code does not
    from cryptography.fernet import InvalidToken

    wrong = soul_envelope.code_wrap_key(
        "AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA", base64.urlsafe_b64decode(rec["salt"]),
        rec["kdf"])
    with pytest.raises(InvalidToken):
        wrong.decrypt(base64.urlsafe_b64decode(rec["wrapped_key"]))
    # and the listing and the check see it
    assert [r["id"] for r in soul_envelope.envelope_recipients(path=keyfile)] == ["r0", "c2"]
    assert soul_envelope.envelope_check(path=keyfile)["unproven"] == ["r0", "c2"]


def test_adding_refuses_without_an_envelope_or_for_an_older_key(keyfile: str) -> None:
    assert "enroll a hardware key first" in soul_envelope.envelope_add_code(
        path=keyfile, proof=_proof(RAW))["error"]
    _write(keyfile, _v1(key_fingerprint(b"an older key")))
    out = soul_envelope.envelope_add_code(path=keyfile, proof=_proof(RAW))
    assert "older key than the live one" in out["error"]


def test_ids_are_never_reused_after_a_removal(keyfile: str) -> None:
    _v2_with_keys(keyfile, _hw("k1"))
    first = soul_envelope.envelope_add_code(path=keyfile, proof=_proof(RAW))["recipient"]["id"]
    assert _remove(first, path=keyfile)["removed"]["id"] == first
    second = soul_envelope.envelope_add_code(path=keyfile, proof=_proof(RAW))["recipient"]["id"]
    assert first == "c2" and second == "c3"


def test_removal_keeps_one_way_in_and_one_hardware_key(keyfile: str) -> None:
    _v2_with_keys(keyfile, _hw("k1"))
    only = _remove("k1", path=keyfile)
    assert "only recipient" in only["error"]
    soul_envelope.envelope_add_code(path=keyfile, proof=_proof(RAW))
    last_hw = _remove("k1", path=keyfile)
    assert "last hardware key" in last_hw["error"]
    forced = _remove("k1", path=keyfile, allow_no_hardware=True)
    assert forced["removed"]["id"] == "k1" and forced["remaining"] == ["c2"]
    assert "does not revoke a copy" in forced["note"] and "rotate" in forced["note"]
    assert "no recipient" in _remove("zz", path=keyfile)["error"]
    assert "no envelope" in _remove("k1", path=keyfile + "-nope")["error"]


def test_removing_a_second_hardware_key_is_fine_and_the_legacy_mirror_follows(
    keyfile: str,
) -> None:
    path = _v2_with_keys(keyfile, _hw("k1"), _hw("k2"))
    out = _remove("k1", path=keyfile)
    assert out["remaining"] == ["k2"]
    blob = json.loads(path.read_text())
    assert blob["credential_id"] == _b64(b"cred-k2")      # the version 1 reader follows k2


def test_a_failed_write_leaves_the_old_file_and_no_temp_file(
    keyfile: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os

    path = _v2_with_keys(keyfile, _hw("k1"), _hw("k2"))
    before = path.read_bytes()

    def boom(src: Any, dst: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        _remove("k2", path=keyfile)
    assert path.read_bytes() == before
    assert not [p for p in path.parent.iterdir() if p.name.startswith(".envelope-")]


def test_marking_a_recipient_opened_is_the_only_change_and_is_private(keyfile: str) -> None:
    rec = {**_hw("k1"), "last_opened_at": None}
    other = _hw("k2")
    path = _v2_with_keys(keyfile, rec, other)
    assert soul_envelope.envelope_check(path=keyfile)["unproven"] == ["k1"]
    assert soul_envelope.mark_opened("k1", path=keyfile) is True
    after = json.loads(path.read_text())
    assert after["recipients"][0]["last_opened_at"].endswith("Z")
    assert after["recipients"][0]["wrapped_key"] == rec["wrapped_key"]      # nothing else moved
    assert after["recipients"][1] == other
    assert _mode(path) == 0o600
    assert soul_envelope.envelope_check(path=keyfile)["unproven"] == []
    assert soul_envelope.mark_opened("nope", path=keyfile) is False
    assert soul_envelope.mark_opened("k1", path=keyfile + "-nope") is False


# --- adding a hardware key (no real hardware: the same deterministic fake the soul-key tests use)

class _TwoFakeKeys:
    """Two fake security keys; `plug_in` chooses which one the next call talks to."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from src.ingest import soul_crypto

        from tests.test_soul_crypto import _FakeFido2Client

        self.keys = {"A": _FakeFido2Client(b"secret-of-key-A"),
                     "B": _FakeFido2Client(b"secret-of-key-B")}
        self.keys["A"]._credential_id = b"credential-of-key-A-0123456789"
        self.keys["B"]._credential_id = b"credential-of-key-B-0123456789"
        self.present: str | None = "A"
        monkeypatch.setattr(soul_crypto, "_find_fido2_device",
                            lambda: object() if self.present else None)
        monkeypatch.setattr(soul_crypto, "_fido2_client",
                            lambda device, rp_id: self.keys[self.present or "A"])

    def plug_in(self, which: str | None) -> None:
        self.present = which


def test_a_second_hardware_key_is_added_and_opens_the_key_by_itself(
    keyfile: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.ingest import soul_crypto

    fakes = _TwoFakeKeys(monkeypatch)
    # the first key, the way `soul-key enroll-recovery` writes it (a version 1 file)
    first = soul_crypto._enroll_and_wrap(object(), RAW, rp_id="localhost")["blob"]
    path = _write(keyfile, first)
    assert [r["id"] for r in soul_envelope.envelope_recipients(path=keyfile)] == ["r0"]

    fakes.plug_in("B")
    out = soul_envelope.envelope_add_key(path=keyfile, label="spare key", proof=_proof(RAW))
    rec = out["recipient"]
    assert rec["kind"] == "fido2-prf" and rec["id"] == "k2" and rec["label"] == "spare key"
    blob = json.loads(path.read_text())
    assert blob["version"] == 2 and [r["id"] for r in blob["recipients"]] == ["r0", "k2"]
    assert _mode(path) == 0o600
    # the version 1 mirror still points at the FIRST key, so soul_key_recover is unchanged
    assert blob["credential_id"] == first["credential_id"]
    # the new key, and only it, unwraps the key: derive the wrap key the way an open does
    new = blob["recipients"][1]
    prf = fakes.keys["B"].get_assertion(
        type("O", (), {"extensions": {"prf": {"eval": {
            "first": base64.urlsafe_b64decode(new["salt"])}}}})()
    ).get_response(0).client_extension_results.prf.results.first
    token = base64.urlsafe_b64decode(new["wrapped_key"])
    assert soul_crypto._hkdf_wrap_key(prf).decrypt(token) == RAW
    # the other key's secret does not open it
    from cryptography.fernet import InvalidToken

    other = fakes.keys["A"].get_assertion(
        type("O", (), {"extensions": {"prf": {"eval": {
            "first": base64.urlsafe_b64decode(new["salt"])}}}})()
    ).get_response(0).client_extension_results.prf.results.first
    with pytest.raises(InvalidToken):
        soul_crypto._hkdf_wrap_key(other).decrypt(token)
    assert soul_envelope.envelope_check(path=keyfile)["unproven"] == ["r0", "k2"]


def test_adding_a_key_refuses_cleanly_when_it_cannot(
    keyfile: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    fakes = _TwoFakeKeys(monkeypatch)
    assert "enroll the first key" in soul_envelope.envelope_add_key(
        path=keyfile, proof=_proof(RAW))["error"]
    _write(keyfile, _v1(key_fingerprint(b"an older key")))
    assert "older key than the live one" in soul_envelope.envelope_add_key(
        path=keyfile, proof=_proof(RAW))["error"]
    _write(keyfile, _v1(key_fingerprint(RAW)))
    fakes.plug_in(None)
    assert "plug in the NEW key" in soul_envelope.envelope_add_key(
        path=keyfile, proof=_proof(RAW))["error"]


# --- opening a recipient and proving it -----------------------------------------------------------

def _enrolled(keyfile: str, fakes: Any) -> Path:
    """A version 1 file written by the real enrollment against fake key A."""
    from src.ingest import soul_crypto

    fakes.plug_in("A")
    return _write(keyfile, soul_crypto._enroll_and_wrap(object(), RAW, rp_id="localhost")["blob"])


def test_a_code_recipient_opens_the_key_and_the_key_is_zeroed_on_exit(keyfile: str) -> None:
    _v2_with_keys(keyfile, _hw("k1"))
    code = soul_envelope.envelope_add_code(path=keyfile, proof=_proof(RAW))["code"]
    with soul_envelope.envelope_open("c2", path=keyfile, code=code.lower()) as opened:
        assert opened.status == "ok" and opened.reason is None
        assert opened.key == RAW and opened.fingerprint == key_fingerprint(RAW)
        assert RAW.decode() not in repr(opened) and RAW.decode() not in str(opened)
    with pytest.raises(ValueError):
        opened.key  # noqa: B018 - the key is gone after the block
    assert opened.fingerprint is None
    wrong = soul_envelope.envelope_open("c2", path=keyfile, code="AAAA-" * 7 + "AAAA")
    assert (wrong.status, wrong.reason) == ("failed", "the code does not match")
    nobody = soul_envelope.envelope_open("c2", path=keyfile)
    assert (nobody.status, nobody.reason) == ("needs_operator_key", "the recovery code is needed")
    missing = soul_envelope.envelope_open("zz", path=keyfile)
    assert missing.status == "failed" and "no recipient" in (missing.reason or "")


def test_a_hardware_recipient_opens_only_with_its_own_key_and_only_when_interactive(
    keyfile: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.ingest import soul_crypto

    fakes = _TwoFakeKeys(monkeypatch)
    _enrolled(keyfile, fakes)
    fakes.plug_in("A")
    with soul_envelope.envelope_open("r0", path=keyfile, interactive=True) as ok:
        assert ok.status == "ok" and ok.key == RAW
    fakes.plug_in("B")
    other = soul_envelope.envelope_open("r0", path=keyfile, interactive=True)
    assert (other.status, other.reason) == ("failed", "wrong key or damaged envelope")
    fakes.plug_in(None)
    gone = soul_envelope.envelope_open("r0", path=keyfile, interactive=True)
    assert (gone.status, gone.reason) == ("unavailable", "no device")
    # unattended: never touches the device at all
    monkeypatch.setattr(soul_crypto, "_find_fido2_device",
                        lambda: pytest.fail("the device was touched while unattended"))
    quiet = soul_envelope.envelope_open("r0", path=keyfile, interactive=False)
    assert quiet.status == "needs_operator_key"


def test_opening_a_recipient_never_reads_the_live_key(
    keyfile: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.ingest import soul_crypto

    fakes = _TwoFakeKeys(monkeypatch)
    _enrolled(keyfile, fakes)
    code = soul_envelope.envelope_add_code(path=keyfile, proof=_proof(RAW))["code"]

    def forbidden(*a: Any, **k: Any) -> Any:
        raise AssertionError("the live key was read")

    for target in (soul_envelope, soul_crypto):
        for name in ("read_key_bytes_at", "get_soul_key", "get_soul_fernet"):
            if hasattr(target, name):
                monkeypatch.setattr(target, name, forbidden)
    assert soul_envelope.envelope_open("r0", path=keyfile, interactive=True).status == "ok"
    assert soul_envelope.envelope_open("c2", path=keyfile, code=code).status == "ok"


def test_verify_proves_one_recipient_and_writes_only_last_opened_at(
    keyfile: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _v2_with_keys(keyfile, _hw("k1"))
    code = soul_envelope.envelope_add_code(path=keyfile, proof=_proof(RAW))["code"]
    seen: list[bytes] = []

    def on_key(key: bytes) -> bool:
        seen.append(bytes(key))  # the buffer is zeroed after
        return True

    before = json.loads(recovery_file_path(path=keyfile).read_text())
    out = soul_envelope.envelope_verify("c2", path=keyfile, code=code, on_key=on_key)
    assert out["ok"] is True and out["fingerprint_matches"] is True and out["artifact_ok"] is True
    assert out["needs_operator_key"] is False and out["error"] is None and out["recipient"] == "c2"
    assert seen == [RAW]                                   # called once, with the key
    assert RAW.decode() not in json.dumps(out)             # the key is never in the result
    after = json.loads(recovery_file_path(path=keyfile).read_text())
    assert after["recipients"][1]["last_opened_at"].endswith("Z")
    after["recipients"][1]["last_opened_at"] = before["recipients"][1]["last_opened_at"]
    assert after == before                                  # nothing else moved


def test_verify_tells_a_failed_proof_from_a_person_who_did_not_act(
    keyfile: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.ingest import soul_crypto

    _v2_with_keys(keyfile, _hw("k1"))
    code = soul_envelope.envelope_add_code(path=keyfile, proof=_proof(RAW))["code"]
    # no code given: the person did not act, not a failed proof
    nobody = soul_envelope.envelope_verify("c2", path=keyfile)
    assert nobody["ok"] is False and nobody["needs_operator_key"] is True
    # a wrong code is a failed proof
    bad = soul_envelope.envelope_verify("c2", path=keyfile, code="A" * 32)
    assert bad["ok"] is False and bad["needs_operator_key"] is False
    assert bad["error"] == "the code does not match"
    # the key says no touch in time: the person did not act
    monkeypatch.setattr(soul_crypto, "_find_fido2_device", lambda: object())
    monkeypatch.setattr(soul_crypto, "_fido2_client", lambda device, rp_id: object())

    def timed_out(*a: Any, **k: Any) -> Any:
        raise RuntimeError("operation timed out waiting for a touch")

    monkeypatch.setattr(soul_crypto, "_prf_eval", timed_out)
    late = soul_envelope.envelope_verify("k1", path=keyfile)
    assert late["needs_operator_key"] is True and late["error"] == "touch timed out"
    # a wrong PIN is a failed proof
    monkeypatch.setattr(soul_crypto, "_prf_eval",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("PIN invalid")))
    pin = soul_envelope.envelope_verify("k1", path=keyfile)
    assert pin["needs_operator_key"] is False and pin["error"] == "wrong PIN"
    assert not any(r["last_opened_at"] for r in json.loads(
        recovery_file_path(path=keyfile).read_text())["recipients"] if r["id"] == "c2")
    del code


def test_verify_reports_a_differing_fingerprint_or_artifact_without_marking_it_proven(
    keyfile: str,
) -> None:
    _v2_with_keys(keyfile, _hw("k1"))
    code = soul_envelope.envelope_add_code(path=keyfile, proof=_proof(RAW))["code"]
    # the callback says the key did not decrypt the artifact
    no = soul_envelope.envelope_verify("c2", path=keyfile, code=code, on_key=lambda k: False)
    assert no["ok"] is False and no["artifact_ok"] is False and "did not decrypt" in no["error"]
    # a callback that raises: False, and its text is nowhere
    def boom(key: bytes) -> bool:
        raise RuntimeError("super secret callback text")

    out = soul_envelope.envelope_verify("c2", path=keyfile, code=code, on_key=boom)
    assert out["artifact_ok"] is False and "super secret" not in json.dumps(out)
    # the envelope says a different key than the one the recipient yields
    path = recovery_file_path(path=keyfile)
    blob = json.loads(path.read_text())
    blob["key_fingerprint"] = key_fingerprint(b"another key entirely")
    path.write_text(json.dumps(blob))
    fp = soul_envelope.envelope_verify("c2", path=keyfile, code=code)
    assert fp["ok"] is False and fp["fingerprint_matches"] is False
    assert fp["error"] == "the fingerprint differs"
    assert not json.loads(path.read_text())["recipients"][1]["last_opened_at"]


def test_an_opened_key_gives_a_fernet_that_decrypts_a_real_token() -> None:
    real = Fernet.generate_key()
    sealed = Fernet(real).encrypt(b"a sealed soul line")
    with soul_envelope.OpenResult("ok", "k1", None, real) as opened:
        assert opened.fernet().decrypt(sealed) == b"a sealed soul line"
    assert opened.status == "ok" and opened.fingerprint is None


def test_the_key_buffer_is_the_one_that_is_zeroed() -> None:
    opened = soul_envelope.OpenResult("ok", "k1", key=RAW)
    buf = opened.key_buffer
    assert bytes(buf) == RAW
    opened.close()
    assert set(buf) == {0}  # the same buffer was wiped, not a copy left behind


# --- adding needs a proof ---------------------------------------------------------------------

def _all_adds(keyfile: str, proof: soul_envelope.OpenResult | None) -> list[dict[str, Any]]:
    return [
        soul_envelope.envelope_add_code(path=keyfile, proof=proof),
        soul_envelope.envelope_add_key(path=keyfile, proof=proof),
        soul_envelope.envelope_add_key_from_prf(
            credential_id=_b64(b"c" * 16), salt=b"s" * 32, rp_id="localhost", prf=b"p" * 32,
            path=keyfile, proof=proof),
    ]


def test_no_proof_writes_nothing_by_any_of_the_three_adds(keyfile: str) -> None:
    path = _v2_with_keys(keyfile, _hw("k1"))
    before = path.read_bytes()
    failed = soul_envelope.OpenResult(soul_envelope.STATUS_NEEDS_OPERATOR, "k1", "touch needed")
    wrong = soul_envelope.OpenResult(
        soul_envelope.STATUS_FAILED, "k1", soul_envelope.ERR_WRONG_CODE)
    for proof in (None, failed, wrong):
        for out in _all_adds(keyfile, proof):
            assert out == {"error": soul_envelope.ERR_NO_PROOF}
    assert path.read_bytes() == before
    # a proof that was closed (its key zeroed) is no proof either
    closed = _proof(RAW)
    closed.close()
    refused = soul_envelope.envelope_add_code(path=keyfile, proof=closed)
    assert refused["error"] == soul_envelope.ERR_NO_PROOF
    assert path.read_bytes() == before


def test_what_is_sealed_is_the_key_the_proof_opened_never_the_boxes_own_key(
    keyfile: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.ingest import soul_crypto

    def boom(*a: Any, **k: Any) -> bytes:
        raise AssertionError("the key file of this computer was read to add a way in")

    for name in ("read_key_bytes_at", "get_soul_key", "get_soul_fernet"):
        monkeypatch.setattr(soul_crypto, name, boom, raising=False)
    _v2_with_keys(keyfile, _hw("k1"))
    out = soul_envelope.envelope_add_code(path=keyfile, proof=_proof(RAW))
    with soul_envelope.envelope_open("c2", path=keyfile, code=out["code"]) as opened:
        assert opened.status == soul_envelope.STATUS_OK and opened.key == RAW


def test_a_proof_for_another_key_than_the_envelope_protects_is_refused(keyfile: str) -> None:
    path = _v2_with_keys(keyfile, _hw("k1"))
    before = path.read_bytes()
    other = _proof(b"fedcba9876543210fedcba9876543210")
    for out in _all_adds(keyfile, other):
        assert "older key than the live one" in out["error"]
    assert path.read_bytes() == before


def test_removing_needs_the_same_proof_and_writes_nothing_without_it(keyfile: str) -> None:
    path = _v2_with_keys(keyfile, _hw("k1"), _hw("k2"))
    before = path.read_bytes()
    failed = soul_envelope.OpenResult(soul_envelope.STATUS_NEEDS_OPERATOR, "k1", "touch needed")
    for proof in (None, failed):
        out = soul_envelope.envelope_remove("k2", path=keyfile, proof=proof)
        assert out == {"error": soul_envelope.ERR_NO_PROOF_REMOVE}
    other = _proof(b"fedcba9876543210fedcba9876543210")
    assert "older key" in soul_envelope.envelope_remove("k2", path=keyfile, proof=other)["error"]
    assert path.read_bytes() == before
    assert _remove("k2", path=keyfile)["removed"]["id"] == "k2"
