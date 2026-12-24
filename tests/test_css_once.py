"""The style file says each rule once. Joining branches doubled whole blocks three times in one
night, and an outdated copy further down silently won over the newer rule."""
from collections import Counter
from pathlib import Path

_CSS = Path(__file__).resolve().parents[1] / "src" / "ui" / "static" / "osiris.css"


def test_no_rule_stands_twice_outside_a_media_block() -> None:
    rules = [line for line in _CSS.read_text().splitlines()
             if line and not line[0].isspace() and "{" in line and line.endswith("}")]
    assert [rule for rule, n in Counter(rules).items() if n > 1] == []


def test_the_model_menu_has_one_set_of_rules() -> None:
    lines = _CSS.read_text().splitlines()
    for name in (".model-menu {", ".model-row {", ".crew-ghead {", ".chin-say {"):
        assert sum(line.startswith(name) for line in lines) == 1, name
