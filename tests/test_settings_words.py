"""The Settings page: every setting has a plain name, and what is typed is read as it was meant.
The page's own code runs in node."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from src.config.settings_registry import SETTINGS
from src.config.settings_words import GROUPS, REPAIRS, WORDS, for_page, when

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_NODE = shutil.which("node")


def _node(script: str) -> Any:
    assert _NODE is not None
    got = subprocess.run(
        [_NODE, "-e", f"const m=require({json.dumps(str(_STATIC / 'settings.js'))});"
         f"process.stdout.write(JSON.stringify({script}))"],
        capture_output=True, text=True, timeout=30, check=True)
    return json.loads(got.stdout)


def _page() -> dict[str, Any]:
    return for_page([{"key": s.key, "type": s.type, "default": s.default, "value": s.default,
                      "live": None, "saved": False, "effect": s.effect,
                      "consequence": s.consequence,
                      "requires_because": s.requires_because, "choices": None}
                     for s in SETTINGS])


def test_every_setting_has_words_and_no_words_are_left_over() -> None:
    assert set(WORDS) == {s.key for s in SETTINGS}
    groups = {g[0] for g in GROUPS}
    names = [w.label for w in WORDS.values()]
    assert len(names) == len(set(names))
    for key, w in WORDS.items():
        assert w.group in groups, key
        assert w.help.endswith("."), key
        # a code name on the page is what this module exists to end
        assert not re.search(r"\w_\w|\w\.\w", w.label), key
    by_key = {s.key: s for s in SETTINGS}
    for key, w in WORDS.items():
        if w.scale != 1:
            assert by_key[key].type == "int" and by_key[key].default % w.scale == 0, key
        if w.choices:
            assert by_key[key].default in [c[0] for c in w.choices], key


def test_every_effect_is_said_without_a_program_name() -> None:
    for s in SETTINGS:
        assert "osiris-" not in when(s.effect) and "_" not in when(s.effect), s.key


def test_the_repairs_are_the_ones_that_exist() -> None:
    from src.orchestrator.backfill import BACKFILL_TARGETS, UI_APPLY_EXCLUDED_TARGETS

    assert {r.key for r in REPAIRS} == set(BACKFILL_TARGETS)
    assert {r.key for r in REPAIRS if r.command} == set(UI_APPLY_EXCLUDED_TARGETS)


@pytest.mark.skipif(_NODE is None, reason="node is not installed")
def test_a_typed_value_is_stored_in_the_unit_the_setting_uses() -> None:
    mins = {"type": "int", "scale": 60}
    got = _node(f"[['15',{json.dumps(mins)}],['1.5',{json.dumps(mins)}],['',{json.dumps(mins)}],"
                f"['-1',{json.dumps(mins)}],['soon',{json.dumps(mins)}],"
                "['2.5',{type:'int',scale:1}],['2.5',{type:'float',scale:1}],"
                "['  ',{type:'path'}],[' a b ',{type:'str'}],['',{type:'secret_ref'}]]"
                ".map(p=>m.setRead(p[1],p[0]))")
    assert got[0] == {"value": 900} and got[1] == {"value": 90}
    assert all("error" in got[i] for i in (2, 3, 4, 5, 9))
    assert got[6] == {"value": 2.5} and got[7] == {"value": None} and got[8] == {"value": "a b"}


@pytest.mark.skipif(_NODE is None, reason="node is not installed")
def test_a_weighty_change_asks_why_and_a_small_one_does_not() -> None:
    page = _page()
    heavy = next(s for s in page["settings"] if s["requires_because"] and s["type"] == "bool")
    light = next(s for s in page["settings"] if not s["requires_because"] and s["type"] == "int")
    draft = {"drafts": {heavy["key"]: not heavy["value"], light["key"]: "3"},
             "why": {}, "busy": {}, "said": {}}
    a, b = _node(f"[m.setRowHtml({json.dumps(draft)},{json.dumps(heavy)}),"
                 f"m.setRowHtml({json.dumps(draft)},{json.dumps(light)})]")
    assert "Why are you changing this?" in a and "Cancel" in a
    assert "Why are you changing this?" not in b and "Save</button>" in b


@pytest.mark.skipif(_NODE is None, reason="node is not installed")
def test_every_group_shows_and_no_code_name_is_visible() -> None:
    page = _page()
    state = {"items": page["settings"], "groups": page["groups"], "drafts": {}, "why": {},
             "busy": {}, "said": {}, "more": {}, "q": ""}
    html = _node(f"{json.dumps(page['groups'])}.map(g=>m.setGroupHtml({json.dumps(state)},g))")
    text = re.sub(r"<[^>]+>", " ", " ".join(html))
    for s in page["settings"]:
        assert s["key"] not in text, s["key"]
    # the plain words of a setting are on its group's page (the one search finds it by those words)
    assert "Resume a stopped agent when it gets direct mail" in text


@pytest.mark.skipif(_NODE is None, reason="node is not installed")
def test_what_a_setting_holds_is_shown_and_never_run() -> None:
    bad = '"><img src=x onerror=alert(1)>'
    s = {"key": "a.b", "type": "str", "value": bad, "default": bad + "2", "live": bad + "3",
         "label": bad, "help": bad, "unit": bad, "empty": bad, "scale": 1, "choices": [],
         "when": bad, "requires_because": True, "consequence": "high"}
    set_ = {"drafts": {}, "why": {"a.b": bad}, "busy": {}, "said": {"a.b": {"text": bad}},
            "checked": {"a.b": {"out": {bad: 1, "x": bad}}}}
    html = "".join(_node(
        f"[m.setRowHtml({json.dumps(set_)},{json.dumps(s)}),"
        f"m.setRowHtml(Object.assign({json.dumps(set_)},{{drafts:{{'a.b':{json.dumps(bad)}}}}}),"
        f"{json.dumps(s)}),m.setRepairHtml({json.dumps(set_)},{json.dumps(s)}),"
        f"m.setBoxHtml({{version:{{}},steps:[{{status:'x',label:{json.dumps(bad)},"
        f"reason:{json.dumps(bad)},action:{{commands:[{json.dumps(bad)}]}}}}]}})]"))
    assert "<img" not in html


@pytest.mark.skipif(_NODE is None, reason="node is not installed")
def test_the_page_scripts_do_not_claim_each_others_names() -> None:
    # they share one scope in the browser: a const declared twice stops the whole second file
    html = (_STATIC / "index.html").read_text()
    files = [f for f in re.findall(r'<script src="/ui/([\w.]+)">', html)]
    seen: dict[str, str] = {}
    for f in files:
        for kind, name in re.findall(r"^(?:async )?(const|let|class|function|var) +([\w$]+)",
                                     (_STATIC / f).read_text(), re.M):
            assert name not in seen or seen[name] == f, f"{name} ({kind}) in {seen[name]} and {f}"
            seen[name] = f


def test_a_value_given_to_the_service_itself_is_shown_until_one_is_saved() -> None:
    item = {"key": "wake.trigger.enabled", "effect": "next_tick", "default": False,
            "value": False, "live": True, "saved": False}
    assert for_page([item])["settings"][0]["value"] is True  # type: ignore[index]
    saved = for_page([{**item, "saved": True}])["settings"][0]  # type: ignore[index]
    assert saved["value"] is False


_BLANK = {"drafts": {}, "why": {}, "busy": {}, "said": {}, "more": {}, "q": "", "checked": {}}


@pytest.mark.skipif(_NODE is None, reason="node is not installed")
def test_a_key_is_never_shown_and_replacing_it_asks_first() -> None:
    s = next(s for s in _page()["settings"] if s["type"] == "secret_ref")
    s = {**s, "value": {"set": True}}
    shown, typed = _node(
        f"[m.setRowHtml({json.dumps(_BLANK)},{json.dumps(s)}),m.setRowHtml("
        f"{json.dumps({**_BLANK, 'drafts': {s['key']: 'x'}})},{json.dumps(s)})]")
    assert 'type="password"' in shown and "Paste a new one" in shown and 'value=""' in shown
    assert "Replace the key" in typed and "Why are you changing this?" in typed


@pytest.mark.skipif(_NODE is None, reason="node is not installed")
def test_a_repair_checks_first_and_the_widest_one_stays_in_the_terminal() -> None:
    repairs = {r["key"]: r for r in _page()["repairs"]}
    plain, wide = repairs["desk_triage"], repairs["operator_charter"]
    seen = {**_BLANK, "checked": {k: {"out": {"to_settle": 3}} for k in repairs}}
    fresh, checked, terminal = _node(
        f"[m.setRepairHtml({json.dumps(_BLANK)},{json.dumps(plain)}),"
        f"m.setRepairHtml({json.dumps(seen)},{json.dumps(plain)}),"
        f"m.setRepairHtml({json.dumps(seen)},{json.dumps(wide)})]")
    assert "Check</button>" in fresh and "Carry it out" not in fresh
    assert "to settle: 3" in checked and "Nothing was changed yet." in checked
    assert "Why are you doing this?" in checked and "Carry it out" in checked
    assert "Carry it out" not in terminal and "Copy the command" in terminal


@pytest.mark.skipif(_NODE is None, reason="node is not installed")
def test_set_up_folds_away_when_done_and_says_what_is_left() -> None:
    done = {"key": "a", "label": "First thing", "status": "done", "mode": "auto"}
    hands = {"key": "recovery_verified", "label": "Recovery checked", "status": "waiting",
             "mode": "hands", "action": {"kind": "verify_recovery"}}
    auto = {"key": "b", "label": "Encrypting", "status": "waiting", "mode": "auto",
            "progress": {"done": 1, "total": 4}}
    skipped = {**auto, "label": "Extra", "optional": True, "progress": None}
    version = {"running_sha": "x", "in_sync": True}
    full, part = _node(
        f"[[{json.dumps(done)},{json.dumps(skipped)}],"
        f"[{json.dumps(done)},{json.dumps(hands)},{json.dumps(auto)}]]"
        f".map(s=>m.setBoxHtml({{steps:s,version:{json.dumps(version)}}}))")
    assert "Everything is set up." in full and "up to date" in full
    assert "Everything is set up." not in part and "25% done." in part
    assert "osiris soul-key verify-recovery" in part and "PIN" in part


@pytest.mark.skipif(_NODE is None, reason="node is not installed")
def test_steps_this_install_cannot_do_are_left_out_and_one_line_says_what_is_missing() -> None:
    def step(label: str, needs: str | None) -> dict[str, object]:
        return {"key": label, "label": label, "status": "missing", "mode": "auto", "needs": needs}

    steps = [step("Key made", None), step("Touch your key", "security_key"),
             step("Encrypting", "worker"), step("Copy to another place", "deploy_units")]
    adds = "The full install adds <the map>. Add it with `./osiris setup --with-worker`."
    nothing = {"running_sha": None, "deploy_snapshot_sha": None, "in_sync": False}
    small, full, older, lost, setup = _node(
        f"[{{steps:{json.dumps(steps)},version:{json.dumps(nothing)},adds:{json.dumps(adds)},"
        "can:{map:false,security_key:false,worker:false,deploy_units:false}},"
        f"{{steps:{json.dumps(steps)},version:{{running_sha:'x',deploy_snapshot_sha:'y'}},"
        "can:{map:true,security_key:true,worker:true,deploy_units:true},adds:null},"
        f"{{steps:{json.dumps(steps)},version:{{running_sha:'x',in_sync:true}}}},"
        f"{{steps:{json.dumps(steps)},version:{{}}}},"
        f"{{steps:{json.dumps(steps)},version:{json.dumps(nothing)},adds:null,"
        "can:{map:true,security_key:true,worker:true,deploy_units:false}}].map(b=>m.setBoxHtml(b))")
    assert "Key made" in small and "Touch your key" not in small and "Encrypting" not in small
    assert small.count("full install adds") == 1
    assert "<code>./osiris setup --with-worker</code>" in small
    assert "&lt;the map&gt;" in small and "made by hand" in small and "Open Backups" in small
    assert "Version" not in small and "could not be read" not in small    # nothing there to read
    assert "Copy to another place" not in small
    # made by setup with a worker: that encrypts, and still nobody makes the copies
    assert "Touch your key" in setup and "Encrypting" in setup
    assert "Copy to another place" not in setup
    assert "made by hand" in setup and "full install adds" not in setup
    for whole in (full, older, lost):      # a server that says nothing about it leaves nothing out
        assert "Touch your key" in whole and "Encrypting" in whole
        assert "Copy to another place" in whole
        assert "full install adds" not in whole and "made by hand" not in whole
    assert "An update is ready" in full and "up to date" in older and "could not be read" in lost


def test_settings_opens_over_the_page_of_the_console() -> None:
    js = (_STATIC / "console.js").read_text()
    surfaces = (_STATIC / "surfaces.js").read_text()
    assert "['settings', 'Settings'" in surfaces.split("SURFACE_OVERLAYS", 1)[1].split(";", 1)[0]
    assert "else await renderSettings(host);" in js
    assert "surfaceFirst(last, location.search" in js  # a reload returns to the page underneath
    ours = (_STATIC / "settings.js").read_text()
    assert "confirm(" not in ours and "prompt(" not in ours and "alert(" not in ours


def test_what_left_settings_still_opens_from_the_old_names() -> None:
    js = (_STATIC / "console.js").read_text()
    body = js.split("function openSettings(section) {", 1)[1].split("\n}", 1)[0]
    for old, page in (("vault", "backups"), ("backups", "backups"), ("waiting", "backups"),
                      ("desk", "work")):
        assert f"{old}: '{page}'" in body
