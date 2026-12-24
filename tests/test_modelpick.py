"""The model menu in an agent's header (modelpick.js): a quiet button; a menu of at most five rows
(in use, the newest of each family, Older models); one button per row; choosing opens, in place of
the list, 'Change <agent> to <model>?' with Now and At the next start; a refusal is a line and a
tooltip."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")

_MENU = """{in_use:{id:'claude-opus-5-5',name:'Opus 5.5'},
newest:[{id:'claude-opus-5-6',name:'Opus 5.6'},{id:'claude-fable-5-2',name:'Fable 5.2'},
        {id:'claude-sonnet-5-6',name:'Sonnet 5.6'},{id:'claude-haiku-5-5',name:'Haiku 5.5'}],
older:[{id:'claude-opus-5-5',name:'Opus 5.5'},{id:'claude-opus-4-8',name:'Opus 4.8'}]}"""


def _js(body: str) -> dict[str, str]:
    script = ("const m=require('./modelpick.js');const a={id:'j1',name:'Imhotep'};"
              "const line={model:'claude-opus-5-5',generation:{number:79}};"
              f"m.MODEL.menu={_MENU};m.MODEL.open='j1';" + body)
    done = subprocess.run(["node", "-e", script], cwd=_STATIC, capture_output=True, text=True,
                          timeout=30, check=True)
    return json.loads(done.stdout)  # type: ignore[no-any-return]


@needs_node
def test_the_menu_is_in_use_then_the_newest_of_each_family_then_older_models_in_place() -> None:
    out = _js("""
const closed=(m.MODEL.open=null, m.modelPickHtml(a,'Opus 5.5',line)); m.MODEL.open='j1';
const open=m.modelPickHtml(a,'Opus 5.5',line);
m.MODEL.older=true; const older=m.modelPickHtml(a,'Opus 5.5',line);
process.stdout.write(JSON.stringify({closed,open,older}));""")
    assert 'class="model-btn"' in out["closed"] and "model-menu" not in out["closed"]
    menu = out["open"]
    # in use first (a check, the words), then one button per family, then Older models: 5 rows
    assert menu.index("in use") < menu.index("Opus 5.6") < menu.index("Fable 5.2")
    assert menu.index("Sonnet 5.6") < menu.index("Haiku 5.5") < menu.index("Older models")
    assert menu.count('data-model="pick"') == 4 and menu.count("model-row") == 6   # 1 + 4 + more
    assert "claude-opus-5-6" in menu and ">claude-" not in menu      # the id is only the tooltip
    body = menu.split('role="menu"', 1)[1]
    assert "Opus 4.8" not in body and body.count("Opus 5.5") == 1     # older ones stay folded
    assert "Opus 4.8" in out["older"] and out["older"].count('data-model="pick"') == 5


@needs_node
def test_choosing_a_row_asks_in_place_with_now_and_next_start_and_a_refusal_is_a_line() -> None:
    out = _js("""
m.MODEL.pick={job:'j1',id:'claude-opus-5-6',name:'Opus 5.6'};
const asking=m.modelPickHtml(a,'Opus 5.5',line);
m.MODEL.said={when:'now',detail:'Imhotep is in the middle of a turn.'};
const refused=m.modelPickHtml(a,'Opus 5.5',line);
process.stdout.write(JSON.stringify({asking,refused}));""")
    ask = out["asking"]
    assert "Change Imhotep to Opus 5.6?" in ask and 'role="alertdialog"' in ask
    assert "generation 80" in ask and "stops what it is doing" in ask.lower()
    assert 'data-model="now"' in ask and 'data-model="next"' in ask and 'data-model="back"' in ask
    assert "data-model=\"pick\"" not in ask                       # in place of the list
    assert 'aria-disabled="true" title="Imhotep is in the middle of a turn."' in out["refused"]
    assert out["refused"].count('aria-disabled="true"') == 1


def test_the_header_and_the_page_take_the_selector_from_modelpick_js() -> None:
    assert '<script src="/ui/modelpick.js"></script>' in (_STATIC / "index.html").read_text()
    head = (_STATIC / "conversation.js").read_text()
    assert "modelPickHtml(a, crewModel(line.model), line)" in head
