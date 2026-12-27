"""A command the small profile does not offer says so in one sentence, not a raw tool-result
dump, and does not send a newcomer to systemd (setup does not use it)."""
from __future__ import annotations

from src.cli import _mcp_error_line


def test_a_refused_tool_gets_a_sentence() -> None:
    raw = ("error: [TextContent(type='text', text='backlog is not available in the small "
           "profile', annotations=None, meta=None)]")
    line = _mcp_error_line("osiris backlog", raw)
    assert "\n" not in line and "TextContent" not in line and "systemctl" not in line
    assert "small profile" in line and "'backlog'" in line and "full install" in line


def test_a_down_server_names_both_ways_to_start_it() -> None:
    line = _mcp_error_line("osiris search", "error: All connection attempts failed")
    assert "osiris setup --yes" in line and "systemctl --user status osiris-mcp" in line


def test_a_refused_call_comes_back_as_its_words_not_as_block_objects() -> None:
    from types import SimpleNamespace

    from src.orchestrator.mcp_client import tool_error_words

    blocks = [SimpleNamespace(type="text", text="mount first: mail belongs to an agent")]
    assert tool_error_words(blocks) == "mount first: mail belongs to an agent"
    assert tool_error_words([]) == "the memory server refused the call"
    assert "TextContent" not in tool_error_words(blocks)


def test_the_desk_at_a_terminal_of_a_small_install_says_why_it_cannot_be_read() -> None:
    from src.cli import _mcp_error_line

    said = _mcp_error_line("osiris desk", "error: mount first: mail belongs to an agent the "
                                          "server knows")
    assert "small profile" in said and "TextContent" not in said and "systemd" not in said
