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
