# ruff: noqa: E501
"""Colour for code (src/ui/static/colour.js, CodeMirror's runMode behind it): the letters are the same letters, nothing is
ever html, the families colour what they should, the limits hold with their reason said, the mode is fetched when code is
first coloured (plain until then), and every colour reads well in both themes. Run in the console's own page: CodeMirror
needs a browser."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from tests.test_navigation_ui import _console, _run, chromium_available  # noqa: F401

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_CSS = (_STATIC / "osiris.css").read_text()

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



_READY = """async () => { const fams = ['python', 'js', 'css', 'html', 'json', 'yaml', 'ini', 'sh', 'sql', 'md', 'diff']; fams.forEach(f => codeHtml('x', f));
  for (let i = 0; i < 200 && !fams.every(f => codeReady(f)); i++) await new Promise(r => setTimeout(r, 100));
  return fams.filter(f => !codeReady(f)); }"""


def _in_page(body: str, width: int = 1440) -> Any:
    """`body` is the text of a function that returns what is looked at; it runs in the console's page once every family is ready."""
    async def go() -> Any:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, [])
            plain = await page.evaluate("(() => { const L = codeHtml('def f(): pass', 'python'); return [L.join('\\n'), codeReady('python')]; })()")
            missing = await page.evaluate(_READY)
            out = await page.evaluate("async () => {" + body + "}")
            await browser.close()
            return {"plain": plain, "missing": missing, "out": out, "errors": errors}
    got = _run(go())
    assert got["missing"] == [] and not got["errors"], got
    return got["out"] if "plain_first" not in body else got


_UNHTML = ("const un=h=>h.replace(/<[^>]+>/g,'').replace(/&lt;/g,'<').replace(/&gt;/g,'>')"
           ".replace(/&quot;/g,'\"').replace(/&#39;/g,\"'\").replace(/&amp;/g,'&');")


def test_the_letters_are_the_same_letters_and_nothing_is_html(chromium_available: bool) -> None:  # noqa: F811
    out = _in_page(_UNHTML + f"const S={json.dumps(SAMPLES)}; const r={{}};"
                   "for (const [l,t] of Object.entries(S)) { const L=codeHtml(t,l); r[l]=[un(L.join('\\n'))===t, L.length===t.split('\\n').length, /<(script|img|b|div)\\b/.test(L.join('')), (L.join('').match(/<span/g)||[]).length]; }"
                   "return r;")
    for lang, (same, lines, raw_html, spans) in out.items():
        assert same and lines, lang                      # the text and the line count are exactly what went in
        assert not raw_html, lang                        # the < of a file or a command never starts a tag
        assert spans > 0, lang                           # and it is coloured


def test_each_family_colours_what_it_should(chromium_available: bool) -> None:  # noqa: F811
    got = _in_page("const t=(x,l)=>codeHtml(x,l).join('\\n'); return {"
                   "py:t('def foo(a):\\n    return 1  # c\\n','python'), js:t('const a = 1; // c\\nf(\"s\")','js'), css:t('a { color: #fff; }','css'), json:t('{\"k\": \"v\", \"n\": 1, \"b\": true}','json'),"
                   "yaml:t('name: x\\nflag: true','yaml'), sh:t('git commit -m \"x\" # c','sh'), sql:t('SELECT 1 FROM t','sql'), html:t('<a href=\"x\">hi</a>','html'), diff:t('-a\\n+b','diff'), md:t('# T\\ntext','md')};")
    assert 'cx-k">def<' in got["py"] and 'cx-f">foo<' in got["py"] and 'cx-c"># c' in got["py"] and 'cx-n">1<' in got["py"]
    assert 'cx-k">const<' in got["js"] and 'cx-s">&quot;s&quot;<' in got["js"] and 'cx-c">// c' in got["js"]
    assert 'cx-k">#fff<' in got["css"] and 'cx-f">color<' in got["css"]
    assert 'cx-s">&quot;k&quot;<' in got["json"] and 'cx-s">&quot;v&quot;<' in got["json"] and 'cx-n">1<' in got["json"] and 'cx-k">true<' in got["json"]
    assert 'cx-k">name<' in got["yaml"] and 'cx-k">true<' in got["yaml"]
    assert 'cx-c"># c' in got["sh"] and "cx-s" in got["sh"]
    assert 'cx-k">SELECT<' in got["sql"] and 'cx-n">1<' in got["sql"]
    assert "cx-f" in got["html"] and 'cx-s">&quot;x&quot;<' in got["html"]
    assert 'cx-del">-a<' in got["diff"] and 'cx-add">+b<' in got["diff"]
    assert "cx-p" in got["md"]


def test_a_string_or_comment_over_several_lines_keeps_its_state_and_each_line_closes_its_own_spans(chromium_available: bool) -> None:  # noqa: F811
    got = _in_page("return {py:codeHtml('x = \"\"\"a\\nb\\nc\"\"\"\\ny = 1','python'), js:codeHtml('/* a\\nb */ z','js')};")
    assert got["py"][1] == '<span class="cx-s">b</span>' and got["py"][2].startswith('<span class="cx-s">c&quot;&quot;&quot;</span>')
    assert got["py"][3].startswith("y = ")                      # the string ended: the next line is code again
    assert got["js"][0] == '<span class="cx-c">/* a</span>' and got["js"][1].startswith('<span class="cx-c">b */</span>')
    for line in got["py"] + got["js"]:
        assert line.count("<span") == line.count("</span>")     # a line can be cut out on its own


def test_language_from_the_word_the_name_or_a_cautious_guess(chromium_available: bool) -> None:  # noqa: F811
    got = _in_page("const g=codeLanguage; return {"
                   "a:[g('python'),g('PY'),g('python title=x'),g('ts'),g('yml'),g('toml'),g('bash'),g('rust'),g('')],"
                   "b:[g('src/a.py'),g('/x/y/app.tsx'),g('Makefile'),g('Dockerfile'),g('package.json'),g('notes.txt'),g('a/b/.env')],"
                   "c:[codeGuess('{\"a\": 1}'),codeGuess('[1, 2]'),codeGuess('{not json}'),codeGuess('just some words'),codeGuess('diff --git a/x b/x\\n--- a/x\\n+++ b/x\\n@@ -1 +1 @@\\n-a\\n+b'),"
                   "codeGuess('#!/bin/bash\\necho hi'),codeGuess('<!doctype html><p>x'),codeGuess('git status\\nls -la'),codeGuess('the git of it')]};")
    assert got["a"] == ["python", "python", "python", "js", "yaml", "ini", "sh", "", ""]
    assert got["b"] == ["python", "js", "sh", "sh", "json", "", "ini"]
    assert got["c"] == ["json", "json", "", "", "diff", "sh", "html", "sh", ""]


def test_big_blocks_and_long_lines_stay_plain_with_the_reason_said_and_nothing_throws(chromium_available: bool) -> None:  # noqa: F811
    got = _in_page(_UNHTML + "const big=Array.from({length:3001},(_,i)=>'x = '+i).join('\\n'); const long='y = \"'+'a'.repeat(2001)+'\"'; const mixed='a = 1\\n'+long+'\\nb = 2';"
                   "const B=codeHtml(big,'python'), M=codeHtml(mixed,'python'), U=codeHtml('x <b>','nope'), E=codeHtml('','python'), N=codeHtml(null,'js');"
                   "return {bigPlain:!B.join('').includes('<span'), bigLines:B.length, mixedPlain:!M.join('').includes('<span'), same:un(M.join('\\n'))===mixed, U, E, N, why:[codeWhyPlain(big), codeWhyPlain(mixed), codeWhyPlain('a = 1')]};")
    assert got["bigPlain"] and got["bigLines"] == 3001 and got["mixedPlain"] and got["same"]
    assert got["U"] == ["x &lt;b&gt;"] and got["E"] == [""] and got["N"] == [""]
    assert "more than 3,000 lines" in got["why"][0] and "longer than 2,000 letters" in got["why"][1] and got["why"][2] == ""    # the reason is said in words


def test_until_the_mode_has_come_the_lines_are_plain_and_the_page_is_told_when_they_can_be_coloured(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])
            out: dict[str, Any] = {"errors": errors}
            out["loaded_at_start"] = await page.evaluate("typeof CodeMirror !== 'undefined'")
            await page.evaluate("window.__told = 0; document.addEventListener('osiris-colour', () => window.__told++); window.__first = codeHtml('def f(): pass', 'python').join('')")
            out["first"] = await page.evaluate("window.__first")
            await page.wait_for_function("window.__told > 0 && codeReady('python')", timeout=20000)
            out["then"] = await page.evaluate("codeHtml('def f(): pass', 'python').join('')")
            await browser.close()
            return out

    got = _run(go())
    assert got["loaded_at_start"] is False                      # nothing of CodeMirror is fetched at the start of the page
    assert got["first"] == "def f(): pass"                      # plain at first
    assert 'cx-k">def<' in got["then"]                          # coloured once it has come
    assert not got["errors"], got["errors"]


def test_what_a_command_printed_stays_plain_except_json_diffs_and_the_words_that_say_how_it_went(chromium_available: bool) -> None:  # noqa: F811
    got = _in_page("const o=(x)=>codeOutputHtml(x).join('\\n'); return {"
                   "plain:o('building 3 files\\nlinking'), words:o('Error: no. 1 failed, 3 passed\\nWarning: deprecated'), json:o('{\"a\": 1, \"b\": [true]}'),"
                   "diff:o('diff --git a/x b/x\\n--- a/x\\n+++ b/x\\n@@ -1 +1 @@\\n-a\\n+b'), numbers:o('42 files, 3.5 s'), word:o('terrorist errorless')};")
    assert "<span" not in got["plain"] and "<span" not in got["numbers"] and "<span" not in got["word"]
    assert 'cx-e">Error<' in got["words"] and 'cx-e">failed<' in got["words"] and 'cx-o">passed<' in got["words"] and 'cx-w">Warning<' in got["words"] and 'cx-w">deprecated<' in got["words"]
    assert 'cx-s">&quot;a&quot;' in got["json"] and 'cx-add">+b<' in got["diff"]


def test_colouring_a_long_block_is_quick(chromium_available: bool) -> None:  # noqa: F811
    py = "\n".join(f"def f{i}(a, b=1):\n    return a + b  # {i}\n" for i in range(1200))
    got = _in_page(f"const py={json.dumps(py)}; const t=performance.now(); const L=codeHtml(py,'python'); const again=performance.now(); codeHtml(py,'python'); return {{ms:again-t, again:performance.now()-again, n:L.length}};")
    assert got["n"] == len(py.split("\n")) and got["ms"] < 1500 and got["again"] < 50, got   # the second time is the memo


def test_the_page_loads_it_before_the_things_that_use_it_and_each_place_uses_it() -> None:
    page = (_STATIC / "index.html").read_text()
    assert page.count('<script src="/ui/colour.js">') == 1
    assert page.index("/ui/colour.js") < page.index("/ui/steps.js") < page.index("/ui/conversation.js")
    conv = (_STATIC / "conversation.js").read_text()
    assert "codeLanguage(info) ? info : codeGuess(t)" in conv and "talkColourWatch(n)" in conv and "'osiris-colour'" in conv
    steps = (_STATIC / "steps.js").read_text()
    assert "stepsLines(v.command || '', 'sh')" in steps and "stepsLines(v.output, 'out')" in steps and "stepsTint(h.lines, d.path)" in steps and "'osiris-colour'" in steps
    # a change in a tab is drawn before the mode has come, so the file view listens too
    assert "'osiris-colour', function() { if (FILES.open) filePaint(); }" in (_STATIC / "files.js").read_text()


def test_a_code_block_in_an_answer_a_step_and_a_change_are_coloured_with_the_same_letters(chromium_available: bool) -> None:  # noqa: F811
    got = _in_page("const md=talkMarkdown('```python\\nx = 1  # <b>\\n```\\n\\n```\\nplain words\\n```');"
                   "const body=stepsBodyHtml({tool:{ok:true,view:{kind:'command',command:'git status -s',output:'{\"a\": 1}'}}});"
                   "const diff=stepsBodyHtml({tool:{ok:true,view:{kind:'edit',diffs:[{path:'a.py',added:1,removed:1,hunks:[{old:1,new:1,lines:['-x = 1','+x = 2  # new',' return']}]}]}}});"
                   "return {md,body,diff};")
    # an answer's block is drawn plain and marked with its language; it is coloured when it comes near the view (browser test below)
    assert '<code data-cx="python">x = 1  # &lt;b&gt;\n</code>' in got["md"] and "<code>plain words\n</code>" in got["md"]
    assert "cx-" in got["body"] and 'cx-s">&quot;a&quot;' in got["body"]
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
