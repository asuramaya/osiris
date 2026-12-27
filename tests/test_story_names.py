# ruff: noqa: E501
"""Names in the chat that lead to their story (storynames.js): a decision, a work item, a commit or a mail named in an agent's words
is a quiet link where the server knows it, never a dead one, never inside code or another link, asked for in one read."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator.story_names import known

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")


def _run(script: str) -> Any:
    assert _NODE is not None
    pre = f"const s=require({json.dumps(str(_STATIC / 'storynames.js'))});"
    done = subprocess.run([_NODE, "-e", f"{pre}(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"],
                          capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 0, done.stderr[-600:]
    return json.loads(done.stdout)


@needs_node
def test_only_known_names_are_links_and_never_inside_code_or_a_link() -> None:
    got = _run("""
      let calls = [];
      global.fetch = async (url, o) => { calls.push([url, JSON.parse(o.body).names]); return { ok: true, json: async () => ({ known: { 'decision:3d4e5f6a7b8c': 'decision:3d4e5f6a7b8c', '9c27176d': 'commit:9c27176d0000', '27363': 'message:27363' } }) }; };
      const html = '<p>See decision:3d4e5f6a7b8c and 9c27176d, also mail 27363, but not deadbeef1 nor <code>decision:3d4e5f6a7b8c</code> nor <a href="#">9c27176d</a>.</p><pre>9c27176d</pre>';
      const first = s.snLink(html);                       // nothing is known yet: nothing is linked, the names are wanted
      await new Promise(r => setTimeout(r, 200));
      const second = s.snLink(html);
      return { first, second, calls, again: s.snLink('<p>mail 27363 and cafe1234 and a word and 12345678</p>') };""")
    assert "sty-ref" not in got["first"] and len(got["calls"]) == 1                                  # one read for every name of the lines drawn
    assert set(got["calls"][0][1]) == {"decision:3d4e5f6a7b8c", "9c27176d", "27363", "deadbeef1"}   # what stands in code or in a link is not asked for
    second = got["second"]
    assert second.count('class="sty-ref"') == 3 and 'data-story="commit:9c27176d0000"' in second and 'data-story="message:27363">mail 27363</a>' in second
    assert "<code>decision:3d4e5f6a7b8c</code>" in second and '<a href="#">9c27176d</a>' in second and "<pre>9c27176d</pre>" in second   # not in code, not in a link
    assert second.count("deadbeef1") == 1 and "<a" not in second.split("deadbeef1")[0].rsplit("</a>", 1)[-1][-3:]   # an unknown name stays plain words
    assert "12345678" in got["again"] and got["again"].count("sty-ref") == 1                         # digits alone and a word without digits are not names; a known mail still is


def test_the_chat_links_names_when_it_draws_and_draws_again_when_the_answer_comes() -> None:
    conv = (_STATIC / "conversation.js").read_text()
    assert "snLink(html)" in conv and "SN.version" in conv
    index = (_STATIC / "index.html").read_text()
    assert '<script src="/ui/storynames.js"></script>\n<script src="/ui/conversation.js"></script>' in index
    css = (_STATIC / "story.css").read_text()
    assert ".sty-ref {" in css and "border-left" not in css.split(".sty-ref {")[1].split("}")[0]


def test_the_head_of_a_story_wraps_at_phone_width_and_the_messages_view_draws_again() -> None:
    css = (_STATIC / "story.css").read_text()
    assert ".sty-title h2 { white-space: normal;" in css and ".sty-step { flex: 1 1 100%;" in css
    assert "mailPaint(true)" in (_STATIC / "storynames.js").read_text()


async def test_an_id_that_begins_with_eight_digits_is_no_mail_number(actions: Actions) -> None:
    await actions.pool.execute(
        "INSERT INTO objects (id, type, canonical, status) VALUES "
        "('40315926-1111-4111-8111-111111111111', 'Decision', 'decision:0e0e0e0e0e0e', 'active')")
    assert await known(actions.pool, ["40315926", "40315927"]) == {
        "40315926": "decision:0e0e0e0e0e0e"}


def test_on_a_phone_lines_start_at_the_left_the_projects_words_wrap_and_the_table_keeps_its_summary() -> None:
    css = (_STATIC / "osiris.css").read_text()
    assert ".crew .rm-line > summary, .crew .talk-steps > summary, .crew .talk-note > summary, .crew .talk-thought > summary { display: flex; justify-content: flex-start;" in css
    block = css.split("A phone: the table's summary is what a person reads")[1].split("A thumb on a phone")[0]
    assert "th:nth-child(2)" in block and "th:nth-child(5)" in block and "display: none" in block and "width: 84px !important" in block
    page = (_STATIC / "projectpage.css").read_text()
    assert ".pp-line > summary { flex-wrap: wrap;" in page and ".pp-line .rm-t:empty { display: none; }" in page
