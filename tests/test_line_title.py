# ruff: noqa: E501, E702
"""One rule for the title of a line that stands for a thing (line_title.py), on made-up texts: the headline where one
was written, else the first whole thought without what stands in front of it, never cut inside a word."""
from __future__ import annotations

import os
import re

import pytest
from src.orchestrator import line_title as rule
from src.orchestrator.line_title import line_title


@pytest.fixture(autouse=True)
def _made_up_seats(monkeypatch: pytest.MonkeyPatch) -> None:
    """The agents of this machine are made up here, so the outcome never hangs on whose computer it is."""
    monkeypatch.setattr(rule, "_SEATS", frozenset({"rowan", "basil", "hazel", "cedar", "aspen", "maple", "willow", "elderwood"}))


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
    assert line_title(text, names=frozenset({"ada", "bo"})) == want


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
    assert line_title("Ada: 1a2b3c4d is being joined now. More words.", names=frozenset({"ada"}), commits=commits) == "The row of files has the sizes of the strip"
    assert line_title("1a2b3c4d on shed-rooms: windowed rows of the table.", commits=commits) == "The row of files has the sizes of the strip"
    assert line_title("9f8e7d6c on shed-rooms: windowed rows of the table.", commits=commits) == "A change on shed-rooms: windowed rows of the table"


def test_a_cut_never_leaves_a_quotation_open() -> None:
    got = line_title('The operator was told "That is too big to send here: this takes up to one megabyte. Send less" and called it a problem.', limit=70)
    assert got.count('"') % 2 == 0


async def test_the_titles_of_commits_come_from_git_in_one_call(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    import subprocess

    from src.orchestrator import commit_titles
    def git(*a: str) -> str:
        return subprocess.run(["git", "-C", str(tmp_path), *a], capture_output=True, text=True, check=True, timeout=30,
                              env={**os.environ, "GIT_AUTHOR_DATE": "2026-12-20T12:00:00+00:00", "GIT_COMMITTER_DATE": "2026-12-20T12:00:00+00:00"}).stdout.strip()

    git("init", "-q"); git("config", "user.email", "a@b.c"); git("config", "user.name", "A")
    (tmp_path / "f").write_text("1"); git("add", "f"); git("commit", "-q", "-m", "The shed door shuts by itself\n\nA longer reason.")
    full = git("rev-parse", "HEAD")
    assert any(c in "abcdef" for c in full[:8]), full     # a hash of digits only is passed over on purpose
    monkeypatch.setattr(commit_titles, "ROOT", tmp_path)
    monkeypatch.setattr(commit_titles, "_KNOWN", {})
    assert commit_titles.hashes_in([f"{full[:8]} is joined. deadbeef1 is not.", "no hash here"]) == [full[:8], "deadbeef1"]
    got = await commit_titles.titles_of([full[:8], "deadbeef1"])
    assert got == {full[:8]: "The shed door shuts by itself"}                    # the unknown one has no title and is remembered
    assert commit_titles._KNOWN["deadbeef1"] is None


@pytest.mark.parametrize(("text", "want"), [
    ("Ed IX — your three doubts answered. Two of the three were misplaced and the third is open.", "Your three doubts answered"),
    ("fay → gus: one more small change in your engine, for review. It is on the branch.", "One more small change in your engine, for review"),
    ("hazel IV → operator. Launched fresh, worked from the graph as instructed.", "Launched fresh, worked from the graph as instructed"),
    ("Gus (agent 122fb23d-xx). New information only. The brake pad is worn through.", "The brake pad is worn through"),
    ("READ 7f16cc8a and handoff afac7be6. The operator wants the roof mended first.", "The operator wants the roof mended first"),
    ("Ra XL — ordinary act, taken alone, telling you rather than asking.", "Ordinary act, taken alone, telling you rather than asking"),
])
def test_a_signature_and_a_few_words_about_a_hash_say_nothing_and_are_skipped(text: str, want: str) -> None:
    assert line_title(text) == want


def test_a_full_stop_inside_a_quotation_does_not_end_the_thought() -> None:
    got = line_title('Rowan: the operator was told "That is too big to send here. Send less" and called it a problem. Next.')
    assert got == 'The operator was told "That is too big to send here. Send less" and called it a problem'


def test_a_row_of_the_maps_table_is_called_by_the_same_title_as_every_other_line() -> None:
    from src.orchestrator.compositions import label_line
    said = {"summary": "Rowan: NEW JOB, start now. Go through every roof of the north shed. Then the gutter."}
    assert label_line("Thread", said, "thread:x") == "Go through every roof of the north shed"
    assert label_line("Thread", {**said, "headline": "The roofs of the north shed"}, "thread:x") == "The roofs of the north shed"
    assert label_line("Person", {"name": "Ada Example"}, "person:ada") == "Ada Example"      # a name stays a name
    assert label_line("Thread", {}, "thread:x") == "thread:x"                                 # nothing written: the canonical



# ── Labels (the rule of the long titles) ────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(("text", "want"), [
    # a heading says what it is once; who and the day are in other columns
    ("HANDOFF Basil, 2026-12-26 night: branch basil-inside on main 271eaab9 is ready and tested in the full check", "Handoff from Basil: Branch basil-inside on main is ready and tested in the full check"),
    ("HANDOFF hazel XXXVIII, 2026-12-27 00:28 CST. Log: /home/x/y", "Handoff from Hazel, 2026-12-27"),
    ("STATE 26 Dec 2026 ~20:45 CST", "State of the work, 26 Dec 2026"),
    ("MACHINE-MINTED FALLBACK HANDOFF: no complete settle before compaction (session c76ed1da, 2026-12-27 05:54 UTC)", "A handoff the machine wrote when the memory was condensed"),
    # what waits for the person is a sign where the list does not say it
    ("OPERATOR owed: try the EQ redesign on localhost (desktop and phone) and give the word to deploy it", "Needs you: Try the EQ redesign on localhost (desktop and phone) and give the word to deploy it"),
    ("PINNED by operator (2026-12-11): SMP bank menu redesign (PR 1 of the sampler merge)", "Pinned: SMP bank menu redesign (PR 1 of the sampler merge)"),
    # a branch and its hash in front of the words are not the words; ids inside them go
    ("cedar-judge-who 6a94dc01: maple's read of the delta 66aac54d..6a94dc01, gate 57", "Maple's read of the delta, gate 57"),
    ("aspen-scan-small 989b3ad6 (on mh-gate-70 f0d13975): key pictures' own times", "Key pictures' own times"),
    ("Confirming-read bench built: cedar-confirm-bench 354b5dc2 (code 0e3c01a1), C0 today", "Confirming-read bench built: cedar-confirm-bench, C0 today"),
    # capitals: plain letters, the short names that are always capitals stay
    ("THE 47 NEW FACTORY PRESETS ARE LIVE AND UN-EAR-TESTED", "The 47 new factory presets are live and un-ear-tested"),
    ("STREAMER mark test read (26 Dec): no labels wrong in 15 of 60", "Streamer mark test read (26 Dec): no labels wrong in 15 of 60"),
    ("THE MCP SERVICE AND THE NAS ARE DOWN", "The MCP service and the NAS are down"),
    # an ordinary sentence with a colon is a sentence, not a name
    ("Decided: no pager for the list", "Decided: no pager for the list"),
    ("The map: one bar for both", "The map: one bar for both"),
])
def test_labels_are_taken_off_and_ids_inside_the_words_go(text: str, want: str) -> None:
    assert line_title(text) == want


def test_a_known_name_in_front_of_a_colon_is_taken_off_and_only_a_known_one() -> None:
    assert line_title("aspen: judge elderwood's numbers after the first booking", names=frozenset({"aspen"})) == "Judge elderwood's numbers after the first booking"
    assert line_title("stranger: judge the numbers after the first booking") == "stranger: judge the numbers after the first booking"


def test_a_label_is_dropped_only_where_the_list_says_it_and_a_sentence_the_ids_leave_hanging_keeps_them() -> None:
    assert line_title("OPERATOR owed: try the redesign", owed_here=True) == "Try the redesign"
    assert line_title("OPERATOR owed: try the redesign") == "Needs you: Try the redesign"
    kept = line_title("Willow-table is at fdd38cf1 (table eba81982, project switch bfe2568c) and all mails sent")
    assert "fdd38cf1" in kept or "Willow-table is and" not in kept          # never "is and"
    assert "\u2014" not in line_title("HANDOFF Basil, 26 Dec: a thing is ready and tested for the round")


@pytest.mark.parametrize(("text", "want"), [
    ("Gate 62 = 13304405 (tree bee9b1e7) approved by Hazel in all parts", "Gate 62 approved by Hazel in all parts"),                      # an id takes its equals sign with it
    ("STATE 26 Dec 15:20. mill-gate-68 = d86c9a30 (tree d53fc53f) in $T/wt-g68: access door", "State of the work: Mill-gate-68 in $T/wt-g68: access door"),
    ("LIVE = local main = 9c27176d (Global map, inside of a project, six groups)", "State of the work: Global map, inside of a project, six groups"),   # one label at most
    ("Live and local main: 5f691316", "State of the work, live main"),
    ("HANDOFF 25 Dec 2026 02:45, basil: gate U live (731f489e)", "Handoff from Basil: Gate U live"),                                      # who is found after the date
    ("HANDOFF cedar, 26 Dec 2026 (takes the place of 397fdad7). Gate 60 is merged and the round is joined", "Handoff from Cedar: Gate 60 is merged and the round is joined"),
])
def test_the_mends_of_the_first_round_of_labels(text: str, want: str) -> None:
    assert line_title(text) == want


def test_the_name_of_the_project_in_front_of_a_colon_goes_where_the_project_column_stands() -> None:
    assert line_title("barnyard: seasonal job orders added as contact sources", names=frozenset({"barnyard"})) == "Seasonal job orders added as contact sources"
    assert line_title("barnyard: seasonal job orders added as contact sources") == "barnyard: seasonal job orders added as contact sources"


@pytest.mark.parametrize(("text", "want"), [
    # the ids of a list go and what stands between them goes too
    ("All three taken: 5d5a0666, de664b71, f8fad5c3; I join them now. The first is done.", "All three taken; I join them now"),
    ("Both hashes are in: aaaa1111 and bbbb2222. Then the rest follows soon.", "Both hashes are in"),
    # a first sentence that only says who answers which mails says nothing
    ("Hazel on 27536, 27541, 27556.\n\nThe round holds three commits and its check passed on the second run.", "The round holds three commits and its check passed on the second run"),
    ("Basil on mails 27536 and 27541. Waiting for the reading of the table before the next step.", "Waiting for the reading of the table before the next step"),
    # a list of mail numbers in front is taken off whole, with its marks
    ("Hazel: 27392 / 27408 done: branch rowan-table, 9dbb6ca8 (main merged first)", "Done: branch rowan-table (main merged first)"),
    ("Hazel: 27418 + 27420 done: branch rowan-table", "Done: branch rowan-table"),
    # a numbered point that is a sentence of its own is a point
    ("(3) is done: cedar-ahead, directly on main", "Point 3 is done: cedar-ahead, directly on main"),
    # a bracket and one word about a hash say nothing
    ("1) JOINED, one hash on main 2c6954b2: 0437acd2 (branch rowan-join). The whole table is drawn with its lines now.", "The whole table is drawn with its lines now"),
])
def test_the_second_round_of_labels(text: str, want: str) -> None:
    assert line_title(text, names=frozenset({"hazel", "basil"})) == want


@pytest.mark.parametrize(("text", "want"), [
    # a sentence that ends in its id keeps the id: without it the title stops on "now"
    ("Main and the live console are now 5d28bcdb (your last pieces are in it: story names). Merge main into your branch.", "Main and the live console are now 5d28bcdb (your last pieces are in it: story names)"),
    ("The round is main and live: now 5d28bcdb. Merge it first.", "The round is main and live: now 5d28bcdb"),
])
def test_a_sentence_that_ends_in_its_id_keeps_the_id(text: str, want: str) -> None:
    assert line_title(text) == want


def test_a_title_that_stops_short_does_not_stop_on_a_word_that_opens_a_thought() -> None:
    cut = line_title("The first part of the plan is that every project keeps its own table and that the rest of it is at", limit=60)
    assert cut.endswith("\u2026") and not cut.rstrip("\u2026").endswith((" at", " is", " the", " of", " that", " and"))
    shown = line_title("The page lists all of them and the…")
    assert not shown.rstrip("\u2026").endswith(" the") and not shown.rstrip("\u2026").endswith(" and")


def test_a_title_that_begins_with_what_the_list_says_loses_it_where_the_list_is_that_one() -> None:
    assert line_title("Needs you: Try the new curve on a phone", limit=140, owed_here=True) == "Try the new curve on a phone"
    assert line_title("Needs you: Try the new curve on a phone", limit=140).startswith("Needs you")   # elsewhere it stays as the sign


@pytest.mark.parametrize(("text", "want"), [
    # an id taken out leaves no hole: the words are mended where the grammar allows it
    ("Main is now aaaa1111, live; the same commit is in the check. Merge it first.",
     "Main is live now; the same commit is in the check"),
    ("The harbor job landed: bbbb2222 (gate passed): the lamp test runs in two seconds.",
     "The harbor job landed (gate passed): the lamp test runs in two seconds"),
    ("Live and main: cccc3333 (the new map, plain titles). Merge main into your branch first.",
     "Live and main (the new map, plain titles)"),
    ("There is one more commit, dddd4444 (Ada's finding): an emoji shows too early.",
     "There is one more commit (Ada's finding): an emoji shows too early"),
    ("notes/plan.md is in its final form, read it before the quay opens.",
     "notes/plan.md is in its final form, read it before the quay opens"),
])
def test_an_id_taken_out_leaves_no_hole_in_the_words(text: str, want: str) -> None:
    assert line_title(text) == want


@pytest.mark.parametrize("text", [
    "The barn is now eeee5555, with Bo for the difference. Mutants are cut.",     # unsure: the words stay as written
    "Main is now ffff6666, your aaaa7777 and bbbb8888 are live and the lamps are back.",
])
def test_a_title_with_a_hole_the_grammar_cannot_close_keeps_its_ids(text: str) -> None:
    got = line_title(text)
    assert re.search(r"[0-9a-f]{8}", got) and not re.search(r"\bnow[,;:]|\(\s*\)", got)


def test_an_emptied_bracket_goes_and_one_that_was_written_empty_stays() -> None:
    assert "()" not in line_title("The lamp is mended (aaaa1111, bbbb2222). The barn is next.")
    assert "tablePaint()" in line_title("Take tablePaint() as he has it and write the groups beside it.")


def test_the_same_words_are_worked_out_once_and_another_reader_gets_another_title(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rule, "_KEPT", {})
    worked: list[object] = []
    real = rule._line_title
    monkeypatch.setattr(rule, "_line_title", lambda *a: (worked.append(a[0]), real(*a))[1])
    words = "Juniper: the shed plan is ready. Bo can read it now."
    assert line_title(words) == line_title(words) and len(worked) == 1
    assert line_title(words, names=frozenset({"juniper"})) == "The shed plan is ready" and len(worked) == 2
    assert line_title(words, "The roof") == "The roof" and line_title("The roof", words) != "The roof"
    # what can be the title of a change is asked anew: the change may have a title by now
    about = "1a2b3c4d is on main."
    assert line_title(about, commits={}) != "The roof is tight"
    assert line_title(about, commits={"1a2b3c4d": "The roof is tight"}) == "The roof is tight"


def test_the_kept_titles_have_a_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rule, "_KEPT", {})
    monkeypatch.setattr(rule, "_KEPT_MOST", 3)
    for n in range(10):
        line_title(f"The shed number {n} is ready.")
        assert len(rule._KEPT) <= 3


@pytest.mark.parametrize(("text", "first"), [
    ('She said "it is done. Go on. " and left. Then rain came.', 'She said "it is done. Go on. " and left.'),
    ("It takes 0.8 s, e.g. For a roof of tin. Then rain.", "It takes 0.8 s, e.g. For a roof of tin."),
    ("See fig. Two for the roof. and so on. The end is here.", "See fig. Two for the roof. and so on."),
    ("Nothing ends here, not once", "Nothing ends here, not once"),
])
def test_where_a_thought_ends(text: str, first: str) -> None:
    assert text[:rule._sentence_end(text, 3)] == first


# --- the same titles, worked out cheaper (the first list of hundreds after a start) ---

def test_a_front_anchored_pattern_is_dropped_the_same_way_by_match_as_by_sub() -> None:
    from src.orchestrator import line_title as lt

    for pattern in (lt._SHOUT, lt._FROM_TO, lt._ROMAN, lt._COMMIT, lt._MAIL_NO, lt._PATH, lt._DATE, lt._MARK):
        assert pattern.pattern.startswith(("^", "^(")), pattern.pattern
        for text in ("", "Operator decision 3: go on", "From Ada to Bo. Next", "Ada III - the plan", "commit abcdef1 was good",
                     "mail 28543: the table", "src/a/b.py:12: is wrong", "2026-12-30 started", "1) first. 2) second",
                     "nothing at the front 2026-12-30 inside"):
            assert lt._drop(pattern, text) == pattern.sub("", text), (pattern.pattern, text)


def test_texts_with_no_id_in_them_skip_the_id_patterns_and_come_out_the_same() -> None:
    from src.orchestrator import line_title as lt

    assert "abcdef12" not in lt._plain_ids("Gate 62 = abcdef12 (tree 99ab12cd): done")
    assert lt._plain_ids("A plain thought, with no id in it.") == "A plain thought, with no id in it."
