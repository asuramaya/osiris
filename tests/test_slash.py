"""The slash commands the message box offers, and what a command's answer looks like."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from src.orchestrator import conversation, slash

_JS = Path(__file__).resolve().parents[1] / "src/ui/static/slash.js"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _named(found: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    return {c["name"]: c for c in found}


def test_what_is_offered_is_what_is_on_this_computer_for_that_session(tmp_path: Path) -> None:
    home, repo = tmp_path / "home", tmp_path / "work" / "repo"
    _write(home / ".claude/commands/settle.md", "The end-of-context ritual. Call the osiris tool.")
    _write(home / ".claude/commands/tidy.md", "# \n\nTidy the desk. Then more.")
    _write(home / ".claude/skills/prose/SKILL.md", "---\nname: prose\ndescription: >\n  Write\n"
           "  plainly.\n---\nbody")
    _write(repo / ".claude/commands/ship/now.md", "---\ndescription: \"Ship it\"\n---\nx")
    _write(repo / ".claude/commands/tidy.md", "The project's own.")
    _write(tmp_path / "work/.claude/commands/outside.md", "Above the repository.")
    (repo / ".git").mkdir()
    (repo / "deep").mkdir()

    found = slash.commands(str(repo / "deep"), home=home)
    by = _named(found)
    assert by["settle"]["of"] == "Osiris" and by["compact"]["of"] == "Claude Code"
    assert by["tidy"] == {"name": "tidy", "about": "The project's own.", "of": "this project"}
    assert by["prose"]["about"] == "Write plainly." and by["ship:now"]["about"] == "Ship it"
    assert "outside" not in by
    assert found[0]["of"] == "Osiris" and found[-1]["of"] == "yours"


def test_a_folder_that_is_missing_or_not_a_path_offers_the_harness_s_own(tmp_path: Path) -> None:
    for cwd in (None, "relative", str(tmp_path / "gone")):
        assert set(_named(slash.commands(cwd, home=tmp_path))) == set(slash.HARNESS["claude"])
    assert slash.commands(None, harness="another", home=tmp_path) == []


def test_every_osiris_command_file_has_a_line_for_a_person() -> None:
    assert {f.stem for f in slash.OURS.glob("*.md")} <= set(slash.OSIRIS)


def _js(expr: str) -> Any:
    out = subprocess.run(["node", "-e", "global.homeText=s=>String(s).replace(/</g,'&lt;');"
                          f"const t=require({json.dumps(str(_JS))});"
                          f"process.stdout.write(JSON.stringify({expr}))"],
                         capture_output=True, text=True, check=True, timeout=30)
    return json.loads(out.stdout)


def test_the_list_follows_the_first_word_only() -> None:
    cmds = json.dumps([{"name": n, "about": a, "of": "x"} for n, a in (
        ("osiris-settings", "Read a setting"), ("settle", "Write it down"), ("compact", "Condense"),
        ("wake", "Wake an agent"))])

    def names(typed: str) -> list[str]:
        return list(_js(f"t.slashMatches({cmds},{json.dumps(typed)}).map(c=>c.name)"))

    assert names("/se") == ["settle", "osiris-settings"]
    assert names("/COM") == ["compact"] and len(names("/")) == 4
    assert names("/settle now") == names("hello /se") == names("") == names("/zzz") == []


def _line(**more: Any) -> bytes:
    return json.dumps({"timestamp": "2026-12-24T01:00:00Z"} | more).encode()


def test_a_command_the_harness_answers_itself_is_shown_with_its_answer() -> None:
    asked, _ = conversation.parse_line(0, _line(
        type="system", subtype="local_command",
        content="<command-name>/model</command-name>\n<command-message>model</command-message>\n"
                "<command-args>opus</command-args>"))
    assert [(i["who"], i["text"]) for i in asked] == [("you", "/model opus")]
    said, _ = conversation.parse_line(9, _line(
        type="system", subtype="local_command",
        content="<local-command-stdout>Set model to \x1b[1mOpus\x1b[22m</local-command-stdout>"))
    assert [(i["who"], i["text"]) for i in said] == [("agent", "Set model to Opus")]


def test_the_harness_s_own_word_about_condensing_is_not_said_twice() -> None:
    items, _ = conversation.parse_line(0, _line(type="user", message={
        "role": "user", "content": "<local-command-stdout>\x1b[2mCompacted (ctrl+o to see full "
                                   "summary)\x1b[22m</local-command-stdout>"}))
    assert items == []
