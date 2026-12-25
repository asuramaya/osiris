# ruff: noqa: E501
"""The measuring scripts fit together. They cost money to run, so here a stand-in takes the place of `claude`."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import measure_benefit as benefit  # noqa: E402


@pytest.mark.parametrize("arm", ["nothing", "own", "osiris"])
def test_each_arm_starts_a_session_with_its_own_memory_and_no_other(arm: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "bin" / "claude"
    fake.parent.mkdir()
    fake.write_text(f"#!{sys.executable}\nimport json, os, sys\nprint(json.dumps({{'type': 'result', 'result': json.dumps("
                    "{'args': sys.argv[1:], 'off': os.environ['CLAUDE_CODE_DISABLE_AUTO_MEMORY']})}))\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:/usr/bin:/bin")
    (tmp_path / "gitconfig").write_text("[user]\n\tname = Sam Example\n\temail = sam@example.invalid\n")
    _, ask, files = benefit.CASES["b"]
    folder = benefit.new_project(tmp_path, "notes", files)
    assert (folder / "store.py").read_text() == files["store.py"]
    kept = tmp_path / "kept" if arm == "own" else None
    url = "http://127.0.0.1:1/mcp" if arm == "osiris" else None
    got = json.loads(benefit.session(url, tmp_path, folder, ask, "some-model", tmp_path / "log.jsonl", kept, benefit.ISOLATE)["said"])
    line = " ".join(got["args"])
    assert (str(tmp_path / "kept") in line) == (arm == "own") and got["off"] == ("0" if arm == "own" else "1")
    assert ("127.0.0.1:1/mcp" in line) == (arm == "osiris")
    assert got["args"][-1] == ask and "--restricted" not in line
