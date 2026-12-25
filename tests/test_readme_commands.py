"""The front page must not go stale silently: every `uv run osiris ...` command in a code block
of README.md must parse with the real command-line parser, and every file it links must exist."""
from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest
from src.cli import _build_parser as build_parser

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text()


def _commands() -> list[str]:
    blocks = re.findall(r"```bash\n(.*?)```", README, re.S)
    lines = [ln for b in blocks for ln in b.splitlines()]
    return [ln.split("#")[0].strip() for ln in lines if ln.strip().startswith("uv run osiris ")]


def test_the_page_has_commands_to_check() -> None:
    assert len(_commands()) >= 5


@pytest.mark.parametrize("line", _commands())
def test_every_command_on_the_front_page_parses(line: str) -> None:
    words = shlex.split(line)
    args = build_parser().parse_args(words[3:])      # after `uv run osiris`
    assert args.command


def test_every_inline_setup_flag_on_the_page_exists() -> None:
    flags = set(re.findall(r"`uv run osiris setup ((?:--[a-z-]+ ?)+)", README))
    parser = build_parser()
    for group in flags:
        parser.parse_args(["setup", *[w for w in group.split() if w.startswith("--")]])


def test_every_link_in_the_page_points_at_a_file_that_exists() -> None:
    for target in re.findall(r"\]\((?!http)([^)#]+)\)", README):
        assert (ROOT / target).exists(), target
