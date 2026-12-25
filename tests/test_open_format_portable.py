"""A file must be readable without Osiris: scripts/read_open_format.py (standard library only,
written from the description in docs/CLI.md) must agree with our own reader on whole files and
refuse the same damaged, cut and newer files."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from src.actions.core import Actions
from src.orchestrator import open_format as of
from src.orchestrator.capture import open_thread, record_decision, resolve_thread

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "read_open_format.py"


def _run(path: Path, *flags: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own script, a path from tmp_path
        [sys.executable, "-I", str(SCRIPT), str(path), *flags],
        capture_output=True, text=True, timeout=60, check=False)


async def _record(a: Actions) -> None:
    await record_decision(a, "Keep the ledger plain text", kind="ruling",
                          rationale="it outlives programs", repo="portproj", source="agent:one")
    await record_decision(a, "The first wording was wrong", kind="finding", repo="portproj",
                          source="agent:one")
    await record_decision(a, "STATE OF THE BOARD: import next", kind="handoff",
                          repo="portproj", source="agent:two")
    await open_thread(a, "Write the importer", repo="portproj", source="agent:one")
    done = await open_thread(a, "Already finished work", repo="portproj", source="agent:one")
    await resolve_thread(a, str(done), because="done")
    t = datetime(2026, 2, 1, tzinfo=UTC)
    d = await a.create_or_find_object("Decision", "corrected", "test")
    await a.assert_property(d, "summary", "first wording", "agent:one", t, 0.9)
    await a.assert_property(d, "summary", "corrected wording", "agent:two",
                            t + timedelta(hours=1), 0.9)
    await a.assert_property(d, "kind", "finding", "agent:one", t, 0.9)


def test_the_reader_imports_nothing_from_osiris() -> None:
    tree = ast.parse(SCRIPT.read_text())
    mods = {n.names[0].name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import)}
    mods |= {(n.module or "").split(".")[0] for n in ast.walk(tree)
             if isinstance(n, ast.ImportFrom)}
    assert mods <= set(sys.stdlib_module_names), mods - set(sys.stdlib_module_names)


async def test_plain_reader_agrees_with_ours_on_a_whole_file(
        actions: Actions, tmp_path: Path) -> None:
    await _record(actions)
    out = tmp_path / "a.jsonl"
    await of.export_records(actions.pool, out)
    ours = list(of._iter_checked(out))  # our own reader: validates, then we read the facts
    theirs = json.loads(_run(out, "--json").stdout)
    summaries = {r["name"]: r for r in ours if r["t"] == "assertion" and r["name"] == "summary"}
    assert summaries
    got = {d["summary"] for d in theirs["decisions"]}
    expected_current: dict[str, str] = {}
    for r in ours:
        if r["t"] == "assertion" and r["name"] == "summary":
            expected_current[r["object"]] = r["value"]  # later line wins at equal confidence
    dec_ids = {r["id"] for r in ours if r["t"] == "object" and r["native_type"] == "Decision"}
    assert got == {expected_current[i] for i in dec_ids if i in expected_current}
    assert "corrected wording" in got and "first wording" not in got  # history, not current
    assert {p["summary"] for p in theirs["open_promises"]} == {"Write the importer"}
    assert {h["summary"] for h in theirs["handoffs"]} == {"STATE OF THE BOARD: import next"}
    by = {d["summary"]: d["written_by"] for d in theirs["decisions"]}
    assert by["STATE OF THE BOARD: import next"] == "agent:two"
    assert by["Keep the ledger plain text"] == "agent:one"
    text = _run(out)
    assert text.returncode == 0 and "Handoffs (1)" in text.stdout


async def test_plain_reader_refuses_what_ours_refuses(
        actions: Actions, tmp_path: Path) -> None:
    await _record(actions)
    out = tmp_path / "a.jsonl"
    await of.export_records(actions.pool, out)
    lines = out.read_text().splitlines()
    head = json.loads(lines[0])
    head["version"] = 2
    head["h"] = of._line_hash(head)
    cases: dict[str, bytes] = {
        "edited": "\n".join([lines[0], lines[1].replace("object", "objecX", 1), *lines[2:]]
                            ).encode() + b"\n",
        "cut": "\n".join(lines[:-1]).encode() + b"\n",
        "removed": "\n".join([*lines[:2], *lines[3:]]).encode() + b"\n",
        "garbage": "\n".join([lines[0], "{not json", *lines[2:]]).encode() + b"\n",
        "newer": "\n".join([of._canon(head), *lines[1:]]).encode() + b"\n",
        "after_end": ("\n".join(lines) + "\n" + lines[1] + "\n").encode(),
        "not_text": b"\xff\xfe\x00 not text",
        "empty": b"",
        "other_format": b'{"t":"header","format":"something-else","version":1}\n',
    }
    for name, data in cases.items():
        bad = tmp_path / f"{name}.jsonl"
        bad.write_bytes(data)
        with pytest.raises(of.FormatError):
            list(of._iter_checked(bad))
        res = _run(bad)
        assert res.returncode == 2 and res.stderr.startswith("refused:"), (name, res.stderr)
        assert res.stdout == ""
