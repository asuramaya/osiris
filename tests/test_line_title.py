# ruff: noqa: E501, E702
"""One rule for the title of a line that stands for a thing (line_title.py), on made-up texts: the headline where one
was written, else the first whole thought without what stands in front of it, never cut inside a word."""
from __future__ import annotations

import pytest
from src.orchestrator.line_title import line_title


@pytest.mark.parametrize(("text", "want"), [
    ("Ada: the shed plan is ready. Bo can read it now.", "The shed plan is ready"),
    ("Ada -> Bo: please look at the roof.", "Please look at the roof"),
    ("NEW JOB, start now, no permission needed (it stood at the end of mail 12345). Go through every roof.",
     "Go through every roof"),
    ("NEW JOB (your two pieces are joined, thank you): prove the wishes on the live page, one by one.",
     "Prove the wishes on the live page, one by one"),
    ("GO ON NOW, two jobs, no stop between them (1fe1ba75 is live). JOB 1: the sort as decided in mail 27102.",
     "The sort as decided in mail 27102"),
    ("JOB NOW: (17) the box turns long text into a document by itself.", "The box turns long text into a document by itself"),
    ("1a2b3c4d is being joined now. Go on with the roof.", "A change is being joined now"),
    ("1a2b3c4d and 9f8e7d6c are in the round that is in its check.", "Changes are in the round that is in its check"),
    ("Hash: abb15a5f, branch shed-notice, on main f504c192. The full check passed.", "The full check passed"),
    ("src/ui/static/page.js: the line stands under the head. More text follows here.", "The line stands under the head"),
    ("/home/someone/code/app/x.py:42 the loop never ends. It should.", "The loop never ends"),
    ("2026-12-26: the roof leaks in the north corner. Fix it.", "The roof leaks in the north corner"),
    ("(2) the second point is the one that matters, said Ada.", "The second point is the one that matters, said Ada"),
    ("Do we want the new logo? Ada thinks yes.", "Do we want the new logo?"),
    ("Use e.g. a ladder for the roof. Then the gutter.", "Use e.g. a ladder for the roof"),
    ("It took 0.8 s on the first try and 2.4 s on the second. Then it got better.", "It took 0.8 s on the first try and 2.4 s on the second"),
    ("Done. The roof is mended and the gutter holds in the rain.", "Done. The roof is mended and the gutter holds in the rain"),
])
def test_the_first_whole_thought_without_what_stands_in_front(text: str, want: str) -> None:
    assert line_title(text) == want


def test_the_headline_where_one_was_written_wins_and_is_cut_only_at_a_word() -> None:
    assert line_title("Ada: a long body that says other things.", "The roof is mended.") == "The roof is mended"
    long = "word " * 60
    cut = line_title("x", long.strip())
    assert cut.endswith("\u2026") and len(cut) <= 111 and cut[:-1].split()[-1] == "word"


def test_a_long_sentence_is_cut_at_a_clause_or_a_word_never_inside_a_word_or_a_bracket() -> None:
    text = ("Ada: the roof of the north shed needs a new beam, because the old one rotted through in the rain, "
            "and the gutter above it (the one that was mended last spring and never checked again) leaks as well.")
    got = line_title(text, limit=100)
    assert got.endswith("\u2026") and len(got) <= 101
    assert got.count("(") == got.count(")")                                    # no half bracket
    for word in got[:-1].lower().split():
        assert word in text.lower()                                            # every word whole
    assert line_title("x" * 200, limit=50).endswith("\u2026")                  # no space at all: still bounded


def test_a_label_that_is_not_a_name_stays_and_a_name_in_the_talk_is_taken_off() -> None:
    assert line_title("Note: the roof leaks in the north corner today.") == "Note: the roof leaks in the north corner today"
    assert line_title("Hal: ok.", names=frozenset({"hal"})) == "Ok"           # a name in the talk is taken off at any length
    assert line_title("Hal: ok.") == "Hal: ok"                                  # not known as a name: too short to take off    assert line_title("Hal: ok, the roof is done.", names=frozenset({"hal"})) == "Ok, the roof is done"
    assert line_title("") == "" and line_title(None, None) == ""


def test_what_is_left_of_a_text_that_was_all_front_is_the_text_itself() -> None:
    assert line_title("1a2b3c4d") == "1a2b3c4d"


@pytest.mark.parametrize(("text", "want"), [
    ("Thank you. The roof beam is rotten and needs a new one. More text.", "The roof beam is rotten and needs a new one"),
    ("Very good, above all the cross. Now the gutter needs mending before winter.", "Now the gutter needs mending before winter"),
    ("Excellent list; 1a2b3c4d and 9f8e7d6c go into the next round. JOB NOW: (17) the box takes long text as a document.",
     "The box takes long text as a document"),
    ("Outstanding find. The four commits of the speed branch lead the next round.", "The four commits of the speed branch lead the next round"),
    ("1a2b3c4d is being joined now. Go on: typing while a chat streams, then a console left open.", "Typing while a chat streams, then a console left open"),
    ("Very good work, 1a2b3c4d is being joined now. NEW JOB, start now: your point 4. Find why waking was dark.",
     "Your point 4. Find why waking was dark"),
    ("Thank you. It is being joined now.", "Thank you"),                                  # nothing else says anything: the first stays
    ("1a2b3c4d is being joined now.", "A change is being joined now"),                   # and a hash alone is a change, unnamed
    ("Accepted, very good check. (a) decision: made and name over all rows, yes.", "Decision: made and name over all rows, yes"),
])
def test_thanks_praise_and_is_being_joined_are_skipped_for_the_next_thought_that_names_something(text: str, want: str) -> None:
    assert line_title(text) == want


def test_a_thought_that_begins_with_a_hash_takes_the_commits_own_title_when_it_is_known() -> None:
    commits = {"1a2b3c4d": "The row of files has the sizes of the strip."}
    assert line_title("Ada: 1a2b3c4d is being joined now. More words.", commits=commits) == "The row of files has the sizes of the strip"
    assert line_title("1a2b3c4d on shed-rooms: windowed rows of the table.", commits=commits) == "The row of files has the sizes of the strip"
    assert line_title("9f8e7d6c on shed-rooms: windowed rows of the table.", commits=commits) == "A change on shed-rooms: windowed rows of the table"


def test_a_cut_never_leaves_a_quotation_open() -> None:
    got = line_title('The operator was told "That is too big to send here: this takes up to one megabyte. Send less" and called it a problem.', limit=70)
    assert got.count('"') % 2 == 0


async def test_the_titles_of_commits_come_from_git_in_one_call(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    import subprocess

    from src.orchestrator import commit_titles
    def git(*a: str) -> str:
        return subprocess.run(["git", "-C", str(tmp_path), *a], capture_output=True, text=True, check=True, timeout=30).stdout.strip()

    git("init", "-q"); git("config", "user.email", "a@b.c"); git("config", "user.name", "A")
    (tmp_path / "f").write_text("1"); git("add", "f"); git("commit", "-q", "-m", "The shed door shuts by itself\n\nA longer reason.")
    full = git("rev-parse", "HEAD")
    monkeypatch.setattr(commit_titles, "ROOT", tmp_path)
    monkeypatch.setattr(commit_titles, "_KNOWN", {})
    assert commit_titles.hashes_in([f"{full[:8]} is joined. deadbeef1 is not.", "no hash here"]) == [full[:8], "deadbeef1"]
    got = await commit_titles.titles_of([full[:8], "deadbeef1"])
    assert got == {full[:8]: "The shed door shuts by itself"}                    # the unknown one has no title and is remembered
    assert commit_titles._KNOWN["deadbeef1"] is None


@pytest.mark.parametrize(("text", "want"), [
    ("Ptah IX — your three doubts answered. Two of the three were misplaced and the third is open.", "Your three doubts answered"),
    ("metron → deckard: one more small change in your engine, for review. It is on the branch.", "One more small change in your engine, for review"),
    ("henry IV → operator. Launched fresh, worked from the graph as instructed.", "Launched fresh, worked from the graph as instructed"),
    ("Deckard (agent 122fb23d-xx). New information only. The brake pad is worn through.", "The brake pad is worn through"),
    ("READ 7f16cc8a and handoff afac7be6. The operator wants the roof mended first.", "The operator wants the roof mended first"),
    ("Ra XL — ordinary act, taken alone, telling you rather than asking.", "Ordinary act, taken alone, telling you rather than asking"),
])
def test_a_signature_and_a_few_words_about_a_hash_say_nothing_and_are_skipped(text: str, want: str) -> None:
    assert line_title(text) == want


def test_a_full_stop_inside_a_quotation_does_not_end_the_thought() -> None:
    got = line_title('Thoth: the operator was told "That is too big to send here. Send less" and called it a problem. Next.')
    assert got == 'The operator was told "That is too big to send here. Send less" and called it a problem'


def test_a_row_of_the_maps_table_is_called_by_the_same_title_as_every_other_line() -> None:
    from src.orchestrator.compositions import label_line
    said = {"summary": "Thoth: NEW JOB, start now. Go through every roof of the north shed. Then the gutter."}
    assert label_line("Thread", said, "thread:x") == "Go through every roof of the north shed"
    assert label_line("Thread", {**said, "headline": "The roofs of the north shed"}, "thread:x") == "The roofs of the north shed"
    assert label_line("Person", {"name": "Ada Example"}, "person:ada") == "Ada Example"      # a name stays a name
    assert label_line("Thread", {}, "thread:x") == "thread:x"                                 # nothing written: the canonical
