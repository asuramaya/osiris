# ruff: noqa: E501
"""The lines the console's first-day page shows are what `osiris setup` writes: one place makes both."""
from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest
from src import installer
from src.installer import Env, connect_lines, register_tools

URL = "http://127.0.0.1:8790/mcp"


def _text(lines: list[dict[str, str]], program: str) -> str:
    return next(x["text"] for x in lines if x["program"] == program)


def test_the_page_shows_what_setup_would_write_for_each_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CODEX_HOME", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    ran: list[list[str]] = []
    env = Env(home=home, repo=tmp_path / "repo", execute=lambda cmd, _e: (ran.append(list(cmd)), 0)[1])
    monkeypatch.setattr(installer, "read_record", lambda _e: {})
    monkeypatch.setattr(installer, "_env_for", lambda _e, _p: {})
    made = register_tools(env, ["claude", "crush"], 8790, lambda _s: None)
    assert made == ["claude", "crush"]
    assert installer._register_codex(env, URL, lambda _s: None) and installer._register_opencode(env, URL, lambda _s: None)
    lines = connect_lines(URL, home)
    assert [x["program"] for x in lines] == ["Claude Code", "Crush", "OpenCode", "Codex"]
    # Claude Code: the very command setup ran (quoted the way a shell wants it)
    assert _text(lines, "Claude Code") == " ".join(f"'{a}'" if " " in a or "$" in a else a for a in ran[0])
    # Crush, OpenCode: the entry setup wrote into the file
    wrote = json.loads((home / ".config" / "crush" / "crush.json").read_text())
    assert json.loads(_text(lines, "Crush"))["mcp"]["osiris"] == wrote["mcp"]["osiris"]
    opened = json.loads((home / ".config" / "opencode" / "opencode.json").read_text())
    assert json.loads(_text(lines, "OpenCode"))["mcp"]["osiris"] == opened["mcp"]["osiris"]
    # Codex: the table setup wrote
    wrote_toml = tomllib.loads((home / ".codex" / "config.toml").read_text())
    assert tomllib.loads(_text(lines, "Codex"))["mcp_servers"]["osiris"] == wrote_toml["mcp_servers"]["osiris"]
    # and each says which file it goes in, the one setup used
    assert str(home / ".codex" / "config.toml") in next(x["where"] for x in lines if x["program"] == "Codex")


def test_the_page_names_the_codex_and_opencode_files_setup_would_use(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    (tmp_path / ".config" / "opencode").mkdir(parents=True)
    (tmp_path / ".config" / "opencode" / "opencode.jsonc").write_text("{}")
    lines = connect_lines(URL, tmp_path)
    assert str(tmp_path / "codex" / "config.toml") in next(x["where"] for x in lines if x["program"] == "Codex")
    assert "opencode.jsonc" in next(x["where"] for x in lines if x["program"] == "OpenCode")
