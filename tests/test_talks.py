"""Talks: every message is read into exactly one talk, from the stored rows alone (made-up people and projects)."""
# ruff: noqa: E501
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from src.actions.core import Actions
from src.orchestrator import talks
from src.orchestrator.mailbox import OPERATOR_ADDR, send_message
from src.orchestrator.messages import Names

T0 = datetime(2026, 12, 28, 10, 0, tzinfo=UTC)
HOME = {"agent:ada": "barn", "agent:bo": "barn", "agent:cy": "barn", "agent:dee": "harbor", "agent:eli": "quay"}


def _row(i: int, sender: str, to: str | None = None, *, project: str | None = None, multi: bool = False, at: int = 0, body: str = "words", event: bool = False) -> dict[str, Any]:
    return {"id": i, "from_agent": sender, "to_agent": to, "to_project": project, "multi": multi, "created_at": T0 + timedelta(seconds=at), "event": event, "h": body}


def _read(rows: list[dict[str, Any]], added: dict[int, list[str]] | None = None, unread: set[int] | None = None) -> tuple[dict[int, talks.Msg], dict[str, talks.Talk]]:
    return talks.build(rows, added or {}, lambda a: a, lambda p: HOME.get(p), unread or set())


def test_a_message_to_one_person_is_the_talk_of_these_two_whichever_their_projects() -> None:
    msgs, tk = _read([_row(1, "agent:ada", "agent:dee"), _row(2, "agent:dee", "agent:ada", at=5, body="back"), _row(3, "agent:eli", "agent:ada", at=9, body="third")])
    assert msgs[1].talk == msgs[2].talk == "d:agent:ada|agent:dee" and msgs[3].talk == "d:agent:ada|agent:eli"
    assert tk["d:agent:ada|agent:dee"].ids == [1, 2] and tk["d:agent:ada|agent:dee"].kind == "direct"


def test_to_two_named_is_the_talk_of_the_three_and_to_three_of_several_projects_a_group_of_exactly_these() -> None:
    msgs, tk = _read([_row(1, "agent:ada", "agent:dee", multi=True), _row(2, "agent:ada", "agent:dee", multi=True, body="more"), _row(3, "agent:ada", "agent:dee", multi=True, at=3, body="x")],
                     {1: ["agent:eli"], 2: ["agent:eli", "agent:bo"], 3: ["agent:eli", "agent:bo", "agent:cy"]})
    assert msgs[1].talk == "g:agent:ada|agent:dee|agent:eli" and tk["g:agent:ada|agent:dee|agent:eli"].kind == "group"
    assert msgs[2].talk == "g:agent:ada|agent:bo|agent:dee|agent:eli"                              # three of several projects: a group with exactly these people
    assert msgs[3].talk == "g:agent:ada|agent:bo|agent:cy|agent:dee|agent:eli"


def test_to_three_or_more_of_one_project_or_to_the_project_is_that_projects_talk() -> None:
    msgs, tk = _read([_row(1, "agent:dee", "agent:ada", multi=True), _row(2, "agent:dee", None, project="barn", body="to all")], {1: ["agent:bo", "agent:cy"]})
    assert msgs[1].talk == "p:barn" and msgs[2].talk == "p:barn" and tk["p:barn"].kind == "project" and tk["p:barn"].project == "barn"


def test_the_same_words_from_one_person_within_a_minute_are_one_message_with_all_its_addressees() -> None:
    msgs, tk = _read([_row(1, "agent:ada", "agent:bo", body="lamp"), _row(2, "agent:ada", "agent:cy", at=20, body="lamp"), _row(3, "agent:ada", "agent:dee", at=200, body="lamp"), _row(4, "agent:ada", "agent:bo", at=250, body="other")])
    assert sorted(msgs) == [1, 3, 4] and msgs[1].row_ids == [1, 2] and msgs[1].to == ["agent:bo", "agent:cy"]
    assert msgs[1].talk == "g:agent:ada|agent:bo|agent:cy"                                   # sent to two named: the talk of the three
    assert msgs[3].talk == "d:agent:ada|agent:dee" and msgs[4].talk == "d:agent:ada|agent:bo"      # a minute later it is a new message


def test_the_operator_is_a_person_like_any_other_and_notices_stand_apart() -> None:
    msgs, tk = _read([_row(1, OPERATOR_ADDR, "agent:ada"), _row(2, "agent:ada", None, project=OPERATOR_ADDR, at=4, body="reply"), _row(3, "cron:build", "agent:ada", at=6, body="done", event=True), _row(4, "deploy:push", None, project="barn", at=7, body="live")],
                     unread={2})
    assert msgs[1].talk == msgs[2].talk == f"d:agent:ada|{OPERATOR_ADDR}" and msgs[2].unread and not msgs[1].unread
    assert msgs[3].talk == "n:agent:ada" and tk["n:agent:ada"].kind == "notices" and msgs[4].talk == "n:barn"


def test_every_message_stands_in_exactly_one_talk_and_the_counts_add_up() -> None:
    rows = [_row(i, s, t, at=i * 90, body=f"w{i}") for i, (s, t) in enumerate([("agent:ada", "agent:bo"), ("agent:bo", "agent:ada"), ("agent:cy", "agent:dee"), ("agent:dee", "agent:eli"), ("agent:eli", "agent:ada"), ("agent:ada", "agent:eli")], 1)]
    msgs, tk = _read(rows)
    placed = [i for t in tk.values() for i in t.ids]
    assert sorted(placed) == sorted(msgs) == [1, 2, 3, 4, 5, 6] and len(set(placed)) == len(placed)
    assert tk["d:agent:ada|agent:eli"].ids == [5, 6] and tk["d:agent:ada|agent:bo"].ids == [1, 2]


async def test_a_real_database_reads_one_talk_for_a_pair_across_projects_and_leads_an_old_number_to_it(actions: Actions) -> None:
    pool = actions.pool
    one = await send_message(pool, from_agent="agent:aa00aa00", from_project="barn", to_agent="agent:bb00bb00", body="Is the lamp lit?")
    two = await send_message(pool, from_agent="agent:bb00bb00", from_project="harbor", to_agent="agent:aa00aa00", body="Yes, it is lit.", reply_to=int(one["id"]))
    await send_message(pool, from_agent=OPERATOR_ADDR, from_project=None, to_agent="agent:aa00aa00", body="Thank you both.")
    asked = await send_message(pool, from_agent="agent:bb00bb00", from_project="harbor", to_project=OPERATOR_ADDR, desk_kind="decision", body="May we paint the quay?")
    names = _Called({"agent:aa00": "Ada", "agent:bb00": "Bo"})
    await _mount(pool, "agent:aa00aa00", "barn")
    await _mount(pool, "agent:bb00bb00", "harbor")
    got = await talks.list_talks(pool, names)
    by_kind = {t["kind"] for t in got["items"]}
    pair = [t for t in got["items"] if t["kind"] == "direct" and not t["with_you"]]
    assert len(pair) == 1 and pair[0]["count"] == 2                       # one talk of the two, though their projects differ
    mine = [t for t in got["items"] if t["with_you"]]
    assert {t["count"] for t in mine} == {1} and sum(t["unread_for_you"] for t in got["items"]) == 1 and by_kind >= {"direct"}
    assert await talks.unread_count(pool) == 1
    read = await talks.read_talk(pool, names, pair[0]["id"])
    assert read is not None and [m["id"] for m in read["items"]] == [int(one["id"]), int(two["id"])]
    assert read["items"][1]["reply_to"] == int(one["id"]) and read["items"][0]["answered"] is True
    by_old = await talks.read_talk(pool, names, str(int(asked["conversation"])))   # the number of an old conversation leads to the talk of its newest message
    assert by_old is not None and by_old["id"].startswith("d:") and by_old.get("merged_from") == str(int(asked["conversation"]))


async def test_sixty_thousand_messages_are_read_once_in_seconds_and_a_page_after_that_in_milliseconds(actions: Actions) -> None:
    import time

    pool = actions.pool
    await pool.execute(
        "INSERT INTO fleet_messages (from_agent, from_project, to_agent, to_project, body, grade) "
        "SELECT 'agent:' || lpad(to_hex(1 + (g % 300)), 8, '0'), 'p' || (g % 40), "
        "CASE WHEN g % 7 = 0 THEN NULL ELSE 'agent:' || lpad(to_hex(1 + ((g * 7) % 300)), 8, '0') END, "
        "CASE WHEN g % 7 = 0 THEN 'p' || (g % 40) ELSE NULL END, repeat('some words ' || g || ' ', 30), 'fyi' "
        "FROM generate_series(1, 60000) g")
    names = Names()
    began = time.monotonic()
    first = await talks.list_talks(pool, names)
    cold = time.monotonic() - began
    began = time.monotonic()
    again = await talks.list_talks(pool, names)
    warm = time.monotonic() - began
    key = first["items"][0]["id"]
    began = time.monotonic()
    page = await talks.read_talk(pool, names, key)
    one = time.monotonic() - began
    print(f"\n60000 rows: first reading {cold:.2f}s (made in {first['took']}s), list again {warm:.3f}s, one talk {one:.3f}s, {len(first['items'])} talks")
    assert again["items"] and page is not None and page["items"]
    await pool.execute("TRUNCATE fleet_messages CASCADE")      # at once: the cleaning after a test takes them out row by row, which can last minutes
    assert cold < 20 and warm < 1.0 and one < 1.0


class _Called(Names):
    """Names as a test says them: an address that starts with a key has its name."""

    def __init__(self, by: dict[str, str]) -> None:
        super().__init__()
        self.by = by

    async def load(self, pool: Any) -> Names:
        return self

    def of(self, address: str | None) -> str:
        for k, v in self.by.items():
            if address and address.startswith(k):
                return v
        return super().of(address)


async def _mount(pool: Any, agent: str, project: str) -> None:
    await pool.execute(
        "INSERT INTO agent_mounts (job_dir, cwd, agent_id, project, last_seen) VALUES ($1, '/x', $2, $3, now())",
        f"/x/{agent}", agent, project)


async def test_agents_of_one_name_in_one_project_are_one_person_and_no_title_stands_twice(actions: Actions, pg_dsn: str) -> None:
    import asyncpg

    pool = actions.pool
    called = _Called({"agent:a1": "Ada", "agent:a2": "Ada", "agent:a3": "Ada", "agent:b0": "Bo", "agent:cc": "Cy"})
    for agent, project in (("agent:a1000000", "barn"), ("agent:a2000000", "barn"), ("agent:a3000000", "harbor"), ("agent:b0000000", "barn"), ("agent:c1000000", "quay"), ("agent:c2000000", "quay"), ("agent:cc000000", "cy")):
        await _mount(pool, agent, project)
    for sender in ("agent:a1000000", "agent:a2000000", "agent:a3000000", "agent:c1000000", "agent:c2000000"):
        await send_message(pool, from_agent=sender, from_project="x", to_agent="agent:b0000000", body=f"Hello from {sender[6:8]}")
    await send_message(pool, from_agent="cron:build", from_project="x", to_agent="agent:b0000000", body="Built it.", event=True)
    await send_message(pool, from_agent="agent:b0000000", from_project="x", to_project="cy", body="A mail to a project that is named as a person.")
    await send_message(pool, from_agent=OPERATOR_ADDR, from_project=None, to_agent="agent:cc000000", body="A word to Cy.")
    await send_message(pool, from_agent="agent:a1000000", from_project="x", to_agent="agent:a2000000", body="A note to my own other line.")
    plain = await asyncpg.create_pool(pg_dsn, min_size=1, max_size=2)            # as the console's own pool is made: no weak reference can be taken of it
    try:
        got = await talks.list_talks(plain, called)
        titles = [t["title"] for t in got["items"]]
        assert sorted(titles) == ["Ada (barn) and Bo", "Ada (harbor) and Bo", "Agents without a name and Bo", "Cy", "Notes of Ada (barn)", "cy (project)"], titles   # the old lines of one name are one; the same name in another project says its project
        assert len(titles) == len(set(titles)) and {t["kind"] for t in got["items"]} == {"direct", "project"}
        assert {t["count"] for t in got["items"] if t["title"] == "Ada (barn) and Bo"} == {2}
        notes = await talks.list_talks(plain, called, notices=True)
        assert [t["kind"] for t in notes["items"]] == ["notices"] and notes["items"][0]["title"] == "Notices to Bo"   # notices stand apart, never between people
    finally:
        await plain.close()


async def test_only_the_new_mail_is_added_when_nothing_older_changed(actions: Actions) -> None:
    pool = actions.pool
    called = _Called({"agent:a1": "Ada", "agent:b0": "Bo", "agent:d0": "Dee"})
    await send_message(pool, from_agent="agent:a1000000", from_project="x", to_agent="agent:b0000000", body="One.")
    first = await talks.list_talks(pool, called)
    st = talks._state(pool)
    built = st.builder
    st.at = float("-inf")
    await send_message(pool, from_agent="agent:b0000000", from_project="x", to_agent="agent:a1000000", body="Two.")
    second = await talks.list_talks(pool, called)
    assert st.builder is built and first["items"][0]["count"] == 1 and second["items"][0]["count"] == 2      # the reading went on, it was not made again
    # the same words to one more person within a minute make it a message of three: it moves to their talk
    await send_message(pool, from_agent="agent:a1000000", from_project="x", to_agent="agent:b0000000", body="Same words.")
    await send_message(pool, from_agent="agent:a1000000", from_project="x", to_agent="agent:d0000000", body="Same words.")
    st.at = float("-inf")
    third = await talks.list_talks(pool, called)
    assert st.builder is built
    assert sorted((t["title"], t["count"]) for t in third["items"]) == [("Ada and Bo", 2), ("Ada, Bo and Dee", 1)]
