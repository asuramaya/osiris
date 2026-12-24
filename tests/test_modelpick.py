"""The model selector in an agent's header (modelpick.js): a quiet button, a menu of the models
the server offers, 'now' asks first and says what happens, a refusal is a tooltip."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")


def _js(body: str) -> dict[str, object]:
    script = ("const m=require('./modelpick.js');const a={id:'j1',name:'Ada'};" + body)
    done = subprocess.run(["node", "-e", script], cwd=_STATIC, capture_output=True, text=True,
                          timeout=30, check=True)
    return json.loads(done.stdout)  # type: ignore[no-any-return]


@needs_node
def test_the_model_name_is_a_quiet_button_and_its_menu_offers_now_and_next_start() -> None:
    out = _js("""
const closed=m.modelPickHtml(a,'Sonnet 5.5');
m.MODEL.open='j1';
m.MODEL.models=[{id:'opus',why:'a name Claude Code accepts'},{id:'sonnet',why:'x'}];
const open=m.modelPickHtml(a,'Sonnet 5.5');
m.MODEL.said={'j1/opus':{when:'now',detail:'Ada is in the middle of a turn.'}};
const refused=m.modelPickHtml(a,'Sonnet 5.5');
m.MODEL.confirm={job:'j1',model:'opus'};
const asking=m.modelPickHtml(a,'Sonnet 5.5');
process.stdout.write(JSON.stringify({closed,open,refused,asking}));""")
    assert 'class="model-btn"' in str(out["closed"]) and "model-menu" not in str(out["closed"])
    assert 'aria-expanded="false"' in str(out["closed"])
    menu = str(out["open"])
    assert menu.count('data-model="now"') == 2 and menu.count('data-model="next"') == 2
    assert "At the next start" in menu and 'aria-expanded="true"' in menu
    # a refusal is the tooltip of the button that was refused, and nothing else is disabled
    refused = str(out["refused"])
    assert 'aria-disabled="true" title="Ada is in the middle of a turn."' in refused
    assert refused.count('aria-disabled="true"') == 1
    # "now" asks first, in the page, and says what happens
    asking = str(out["asking"])
    assert 'role="alertdialog"' in asking and "new generation" in asking
    assert 'data-model="yes"' in asking and 'data-model="no"' in asking


def test_the_header_and_the_page_take_the_selector_from_modelpick_js() -> None:
    assert '<script src="/ui/modelpick.js"></script>' in (_STATIC / "index.html").read_text()
    head = (_STATIC / "conversation.js").read_text()
    assert "modelPickHtml(a, crewModel(line.model))" in head
