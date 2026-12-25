# ruff: noqa: E501
"""Colour for code (src/ui/static/colour.js): the letters are the same letters, nothing is ever html, the families
colour what they should, the limits hold, and every colour reads well in both themes."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_CSS = (_STATIC / "osiris.css").read_text()
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node is not installed")

SAMPLES = {
    "python": 'import os\n@dec\ndef foo(a, b=3):\n    """doc\n    string"""\n    return f"x{a}" + \'y\'  # note <b>\nclass Bar: pass\nprint(foo(1))\n',
    "js": '// c\nconst a = 1; /* b\nc */ function f(x){ return `t ${x}`; }\nclass A extends B {}\nf(0x1f, "s<script>alert(1)</script>");\n',
    "css": '/* c */\n@media (min-width: 10px) {\n  .a, #b:hover { color: #fff; margin: -1.5em 0; }\n}\n',
    "html": '<!doctype html>\n<div class="a" id=x>hi &amp; <b>bye</b></div><!-- c\nmore -->\n<script>alert(1)</script>',
    "json": '{"a": [1, 2.5e3, true, null], "b": {"c": "<img src=x onerror=alert(1)>"}}',
    "yaml": '# c\nname: x\nitems:\n  - a: 1\n  - b: "two"\nflag: true\n',
    "ini": '[sec]\nkey = "v"\nn = 3\n; c\n',
    "sh": '$ git commit -m "x y" && echo $HOME\n# comment\nif [ -f a ]; then ls -la | grep foo; fi\n',
    "sql": "-- c\nSELECT a, count(*) FROM t WHERE x = 'it''s' AND y > 10 GROUP BY a;\n",
    "md": "# Title\n\n- item with `code`\n> quote\n```py\nx\n```\n[a](b)\n",
    "diff": "diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1,2 +1,2 @@\n-old\n+new\n same <b>\n",
}


def _js(body: str) -> Any:
    assert _NODE is not None
    script = f"const c=require({json.dumps(str(_STATIC / 'colour.js'))});" + body
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=60, check=True)
    return json.loads(done.stdout)


_UNHTML = ("const un=h=>h.replace(/<[^>]+>/g,'').replace(/&lt;/g,'<').replace(/&gt;/g,'>')"
           ".replace(/&quot;/g,'\"').replace(/&#39;/g,\"'\").replace(/&amp;/g,'&');")


@needs_node
def test_the_letters_are_the_same_letters_and_nothing_is_html() -> None:
    out = _js(_UNHTML + f"const S={json.dumps(SAMPLES)}; const r={{}};"
              "for (const [l,t] of Object.entries(S)) { const L=c.codeHtml(t,l); r[l]=[un(L.join('\\n'))===t, L.length===t.split('\\n').length, /<(script|img|b|div)\\b/.test(L.join('')), (L.join('').match(/<span/g)||[]).length]; }"
              "process.stdout.write(JSON.stringify(r))")
    for lang, (same, lines, raw_html, spans) in out.items():
        assert same and lines, lang                      # the text and the line count are exactly what went in
        assert not raw_html, lang                        # the < of a file or a command never starts a tag
        assert spans > 0, lang                           # and it is coloured


@needs_node
def test_each_family_colours_what_it_should() -> None:
    got = _js("const t=(x,l)=>c.codeHtml(x,l).join('\\n'); process.stdout.write(JSON.stringify({"
              "py:t('def foo(a):\\n    return 1  # c','py'), js:t('const x = `a`; // c','ts'), css:t('a { color: #fff; }','css'),"
              "json:t('{\"k\": \"v\", \"n\": 2, \"b\": null}','json'), yaml:t('name: x\\nok: true','yml'), sh:t('git push && echo $HOME','bash'),"
              "sql:t('select a from t where x = 1','sql'), html:t('<a href=\"x\">y</a>','html'), diff:t('-a\\n+b','diff'), md:t('# T','md')}))")
    assert '<span class="cx-k">def</span> <span class="cx-f">foo</span>' in got["py"] and '<span class="cx-c"># c</span>' in got["py"]
    assert '<span class="cx-k">const</span>' in got["js"] and "cx-s" in got["js"] and "cx-c" in got["js"]
    assert '<span class="cx-n">#fff</span>' in got["css"] and '<span class="cx-f">color</span>' in got["css"]
    assert '<span class="cx-f">&quot;k&quot;</span>' in got["json"] and '<span class="cx-s">&quot;v&quot;</span>' in got["json"] and '<span class="cx-k">null</span>' in got["json"]
    assert '<span class="cx-f">name</span>' in got["yaml"] and '<span class="cx-k">true</span>' in got["yaml"]
    assert '<span class="cx-f">git</span>' in got["sh"] and '<span class="cx-p">$HOME</span>' in got["sh"]
    assert '<span class="cx-k">select</span>' in got["sql"] and '<span class="cx-n">1</span>' in got["sql"]
    assert '<span class="cx-f">&lt;a</span>' in got["html"] and '<span class="cx-s">&quot;x&quot;</span>' in got["html"]
    assert '<span class="cx-del">-a</span>' in got["diff"] and '<span class="cx-add">+b</span>' in got["diff"]
    assert '<span class="cx-p"># T</span>' in got["md"]


@needs_node
def test_a_string_or_comment_over_several_lines_keeps_its_state_and_each_line_closes_its_own_spans() -> None:
    got = _js("process.stdout.write(JSON.stringify({py:c.codeHtml('x = \"\"\"a\\nb\\nc\"\"\"\\ny = 1','python'), js:c.codeHtml('/* a\\nb */ z','js')}))")
    assert got["py"][1] == '<span class="cx-s">b</span>' and got["py"][2].startswith('<span class="cx-s">c&quot;&quot;&quot;</span>')
    assert got["py"][3].startswith("y = ")                      # the string ended: the next line is code again
    assert got["js"][0] == '<span class="cx-c">/* a</span>' and got["js"][1].startswith('<span class="cx-c">b */</span>')
    for line in got["py"] + got["js"]:
        assert line.count("<span") == line.count("</span>")     # a line can be cut out on its own


@needs_node
def test_language_from_the_word_the_name_or_a_cautious_guess() -> None:
    got = _js("const g=c.codeLanguage; process.stdout.write(JSON.stringify({"
              "a:[g('python'),g('PY'),g('python title=x'),g('ts'),g('yml'),g('toml'),g('bash'),g('rust'),g('')],"
              "b:[g('src/a.py'),g('/x/y/app.tsx'),g('Makefile'),g('Dockerfile'),g('package.json'),g('notes.txt'),g('a/b/.env')],"
              "c:[c.codeGuess('{\"a\": 1}'),c.codeGuess('[1, 2]'),c.codeGuess('{not json}'),c.codeGuess('just some words'),c.codeGuess('diff --git a/x b/x\\n--- a/x\\n+++ b/x\\n@@ -1 +1 @@\\n-a\\n+b'),"
              "c.codeGuess('#!/bin/bash\\necho hi'),c.codeGuess('<!doctype html><p>x'),c.codeGuess('git status\\nls -la'),c.codeGuess('the git of it')]}))")
    assert got["a"] == ["python", "python", "python", "js", "yaml", "ini", "sh", "", ""]
    assert got["b"] == ["python", "js", "sh", "sh", "json", "", "ini"]
    assert got["c"] == ["json", "json", "", "", "diff", "sh", "html", "sh", ""]


@needs_node
def test_big_blocks_and_long_lines_stay_plain_and_nothing_throws() -> None:
    got = _js(_UNHTML + "const big=Array.from({length:3001},(_,i)=>'x = '+i).join('\\n');"
              "const long='y = \"'+'a'.repeat(2001)+'\"';"
              "const mixed='a = 1\\n'+long+'\\nb = 2';"
              "const B=c.codeHtml(big,'python'), M=c.codeHtml(mixed,'python'), U=c.codeHtml('x <b>','nope'), E=c.codeHtml('','python'), N=c.codeHtml(null,'js');"
              "process.stdout.write(JSON.stringify({bigPlain:!B.join('').includes('<span'), bigLines:B.length, mid:M[1].includes('<span'), around:[M[0].includes('<span'), M[2].includes('<span')], same:un(M.join('\\n'))===mixed, U, E, N}))")
    assert got["bigPlain"] and got["bigLines"] == 3001
    assert got["mid"] is False and got["around"] == [True, True] and got["same"]
    assert got["U"] == ["x &lt;b&gt;"] and got["E"] == [""] and got["N"] == [""]


@needs_node
def test_what_a_command_printed_stays_plain_except_json_diffs_and_the_words_that_say_how_it_went() -> None:
    got = _js("const o=(x)=>c.codeOutputHtml(x).join('\\n'); process.stdout.write(JSON.stringify({"
              "plain:o('building 3 files\\nlinking'), words:o('Error: no. 1 failed, 3 passed\\nWarning: deprecated'), json:o('{\"a\": 1, \"b\": [true]}'),"
              "diff:o('diff --git a/x b/x\\n--- a/x\\n+++ b/x\\n@@ -1 +1 @@\\n-a\\n+b'), numbers:o('42 files, 3.5 s'), word:o('terrorist errorless')}))")
    assert "<span" not in got["plain"] and "<span" not in got["numbers"] and "<span" not in got["word"]
    assert 'cx-e">Error<' in got["words"] and 'cx-e">failed<' in got["words"] and 'cx-o">passed<' in got["words"] and 'cx-w">Warning<' in got["words"] and 'cx-w">deprecated<' in got["words"]
    assert 'cx-f">&quot;a&quot;' in got["json"] and 'cx-add">+b<' in got["diff"]


@needs_node
def test_colouring_a_long_block_is_quick() -> None:
    py = "\n".join(f"def f{i}(a, b=1):\n    return a + b  # {i}\n" for i in range(1200))
    t0 = time.time()
    got = _js(f"const t=Date.now(); const L=c.codeHtml({json.dumps(py)},'python'); const again=Date.now(); c.codeHtml({json.dumps(py)},'python');"
              "process.stdout.write(JSON.stringify({ms:again-t, again:Date.now()-again, n:L.length}))")
    assert got["n"] == len(py.split("\n")) and got["ms"] < 600 and got["again"] < 20, got   # the second time is the memo
    assert time.time() - t0 < 10


def test_the_page_loads_it_before_the_things_that_use_it_and_each_place_uses_it() -> None:
    page = (_STATIC / "index.html").read_text()
    assert page.count('<script src="/ui/colour.js">') == 1
    assert page.index("/ui/colour.js") < page.index("/ui/steps.js") < page.index("/ui/conversation.js")
    assert "codeLanguage(info) ? info : codeGuess(t)" in (_STATIC / "conversation.js").read_text() and "talkColourWatch(n)" in (_STATIC / "conversation.js").read_text()
    steps = (_STATIC / "steps.js").read_text()
    assert "stepsLines(v.command || '', 'sh')" in steps and "stepsLines(v.output, 'out')" in steps and "stepsTint(h.lines, d.path)" in steps


@needs_node
def test_a_code_block_in_an_answer_a_step_and_a_change_are_coloured_with_the_same_letters() -> None:
    assert _NODE is not None
    script = (f"const fs=require('fs'); globalThis.marked=require({json.dumps(str(_STATIC / 'vendor' / 'marked.min.js'))});"
              f"const home=require({json.dumps(str(_STATIC / 'home.js'))}); globalThis.homeText=home.homeText;"
              f"const col=require({json.dumps(str(_STATIC / 'colour.js'))}); Object.assign(globalThis,col);"
              f"const conv=require({json.dumps(str(_STATIC / 'conversation.js'))}); const st=require({json.dumps(str(_STATIC / 'steps.js'))}); Object.assign(globalThis,st);"
              "const md=conv.talkMarkdown('```python\\nx = 1  # <b>\\n```\\n\\n```\\nplain words\\n```');"
              "const body=st.stepsBodyHtml({tool:{ok:true,view:{kind:'command',command:'git status -s',output:'{\"a\": 1}'}}});"
              "const diff=st.stepsBodyHtml({tool:{ok:true,view:{kind:'edit',diffs:[{path:'a.py',added:1,removed:1,hunks:[{old:1,new:1,lines:['-x = 1','+x = 2  # new',' return']}]}]}}});"
              "process.stdout.write(JSON.stringify({md,body,diff}))")
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=60, check=True)
    got = json.loads(done.stdout)
    # an answer's block is drawn plain and marked with its language; it is coloured when it comes near the view (browser test below)
    assert '<code data-cx="python">x = 1  # &lt;b&gt;\n</code>' in got["md"] and "<code>plain words\n</code>" in got["md"]
    assert '<span class="cx-f">git</span>' in got["body"] and 'cx-f">&quot;a&quot;' in got["body"]
    assert 'class="df-l add"' in got["diff"] and 'class="df-l del"' in got["diff"]      # the grounds are as before
    assert re.search(r'df-l add"><span class="df-n"[^>]*>\d*</span><span class="df-t">\+x = <span class="cx-n">2</span>', got["diff"])
    assert 'cx-c"># new' in got["diff"]


def _hex(token: str, block: str) -> tuple[int, int, int]:
    value = re.search(rf"--{token}:\s*#([0-9a-fA-F]{{6}})", block)
    assert value, token
    h = value.group(1)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _lum(c: tuple[float, float, float]) -> float:
    def f(v: float) -> float:
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])


def _ratio(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _blend(top: tuple[int, int, int], ground: tuple[int, int, int], alpha: float) -> tuple[float, float, float]:
    return tuple(top[i] * alpha + ground[i] * (1 - alpha) for i in range(3))   # type: ignore[return-value]


def _theme_blocks() -> dict[str, str]:
    dark = _CSS[_CSS.index(":root {"):_CSS.index("@media (prefers-color-scheme: light)")]
    light = _CSS[_CSS.index(':root[data-theme="light"] {'):]
    light = light[:light.index("}")]
    return {"dark": dark, "light": light}


def test_every_code_colour_reads_well_in_both_themes_on_every_ground_it_sits_on() -> None:
    for theme, block in _theme_blocks().items():
        grounds = {"panel": _hex("panel", block), "panel2": _hex("panel2", block)}
        green = tuple(int(x) for x in re.search(r"--green-rgb:\s*(\d+) (\d+) (\d+)", block).groups())     # type: ignore[union-attr]
        danger = _hex("danger-text", block)
        grounds["added line"] = _blend(green, grounds["panel"], 0.13)       # type: ignore[arg-type,assignment]
        grounds["removed line"] = _blend(danger, grounds["panel"], 0.13)    # type: ignore[arg-type,assignment]
        for token in ("cx-k", "cx-s", "cx-n", "cx-c", "cx-f", "cx-p", "cx-e", "cx-w", "cx-o", "cx-add", "cx-del"):
            colour = _hex(token, block)
            for name, ground in grounds.items():
                if token in ("cx-add", "cx-del") and name in ("panel2",):
                    continue
                assert _ratio(colour, ground) >= 4.5, f"{theme}: {token} on {name} is {_ratio(colour, ground):.2f}"   # type: ignore[arg-type]


def test_the_code_colours_are_in_all_three_token_sets_and_only_colour_is_set() -> None:
    assert _CSS.count("--cx-k:") == 3
    light_media = _CSS[_CSS.index("@media (prefers-color-scheme: light)"):]
    attr = _CSS[_CSS.index(':root[data-theme="light"] {'):]
    pick = lambda b: re.search(r"--cx-k:[^\n]*", b).group(0)     # noqa: E731
    assert pick(light_media) == pick(attr)
    rules = re.findall(r"\.cx-[a-z]+ \{[^}]*\}", _CSS[_CSS.index("/* Colour for code"):])
    assert len(rules) >= 10 and all(re.fullmatch(r"\.cx-[a-z]+ \{ color: var\(--cx-[a-z]+\); \}", r) for r in rules)   # no size, weight or ground
