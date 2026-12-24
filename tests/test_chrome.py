"""The data behind the fleet and the mail overview (fleet_data, mail_overview, mail_threads),
against the live graph via `actions`. The pages that drew them were removed."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from src.actions.core import Actions
from src.orchestrator.mounts import save_mount

NOW = datetime.now(UTC)


async def test_fleet_folds_one_soul_to_one_row(actions: Actions) -> None:
    """THE FOLD: an agent's mount rows should fold to one card keyed on the agent
    identity, not one card per row. An agent with many mount rows (its durable anchor
    plus a tab viewing it) renders ONCE; the realest row testifies for the card (a view's
    stale model label never wins over the session's own row), and ×N confesses the
    bodies."""
    from src.api.chrome import fleet_data
    from src.orchestrator.mounts import save_mount

    p = actions.pool
    # the real session's row: MCP-touched (sid:), model = the truth after a swap
    await save_mount(p, job_dir="/jobs/aaaa0001", agent_id="agent:cafe99aa",
                     project="osiris", cwd="/w/osiris", model="claude-opus-4-8",
                     session_key="sid:realconn")
    # the tab's window: marked view-of, carrying the stale model stamped at ITS birth
    await save_mount(p, job_dir="/jobs/bbbb0002", agent_id="agent:cafe99aa",
                     project="osiris", cwd="/w/osiris", model="claude-fable-5",
                     session_key="view-of:aaaa0001")
    data = await fleet_data(p)
    mine = [m for m in data["mounts"] if m["agent_id"] == "agent:cafe99aa"]
    assert len(mine) == 1                          # one soul, one row
    assert mine[0]["model"] == "claude-opus-4-8"   # the real row testifies
    assert mine[0]["sessions"] == 2 and mine[0]["live"] is True


async def test_desk_and_fleet_data_round_trip_the_live_graph(actions: Actions) -> None:
    """One end-to-end pass over the real graph shapes: the desk, the mail overview, one box's
    threads and the fleet read without shape errors on a live (empty-ish) instance."""
    from src.api.chrome import fleet_data, mail_overview, mail_threads
    from src.orchestrator.mailbox import read_desk, send_message

    p = actions.pool
    # send_message refuses a to_project nobody has ever mounted under (see #117,
    # shape 3) -- alive=False registers 'neo' as existing without a live pulse, matching
    # test_mailbox.py's/test_trigger.py's own already-fixed seed idiom.
    await save_mount(p, job_dir="/test/seed/neo", agent_id="agent:seed-neo",
                     project="neo", cwd="/test", model=None, session_key=None, alive=False)
    await send_message(p, from_agent="agent:a", from_project="osiris",
                       to_project="operator", body="🚨 CRITICAL: decide something")
    await send_message(p, from_agent="agent:a", from_project="osiris",
                       to_project="neo", body="lateral note")
    desk = await read_desk(p)
    assert "osiris" in str(desk)
    boxes = await mail_overview(p)
    assert {g["project"] for g in boxes} == {"operator", "neo"}
    threads = await mail_threads(p, "neo")
    assert "lateral note" in str(threads)
    assert "mounts" in await fleet_data(p, wake_budget=30)


async def test_fleet_folds_generations_under_the_living_head(actions: Actions) -> None:
    """THE SOUL IS THE LINEAGE: a real incident showed several generations of the same
    seat listed as separate agents instead of superseded ancestors. Generations fold UNDER
    the freshest one: the head is the face, ancestors render as past lives inside the
    unfold, never as peer rows."""
    from datetime import UTC, datetime

    from src.api.chrome import fleet_data
    from src.orchestrator.mounts import save_mount

    p = actions.pool
    for gen, handle_gen in (("agent:3e7a0001", 1), ("agent:3e7a0001-ii", 2),
                            ("agent:3e7a0001-iii", 3)):
        o = await actions.create_or_find_object("Agent", gen, gen)
        await actions.assert_property(o, "handle", "Metra", gen, datetime.now(UTC), 0.9,
                                      evidence_class="self_declared")
        await actions.assert_property(o, "seat_generation", str(handle_gen), gen,
                                      datetime.now(UTC), 0.9,
                                      evidence_class="self_declared")
        await save_mount(p, job_dir=f"/jobs/{gen.removeprefix('agent:')}", agent_id=gen,
                         project="metrahouse", cwd="/w/metra", model=None,
                         session_key=None)
    # age the ancestors so -iii is unambiguously the head
    await p.execute("UPDATE agent_mounts SET last_seen = now() - interval '2 days' "
                    "WHERE agent_id IN ('agent:3e7a0001','agent:3e7a0001-ii')")

    data = await fleet_data(p)
    mine = [m for m in data["mounts"] if m["agent_id"].startswith("agent:3e7a0001")]
    assert len(mine) == 1                                   # one lineage, ONE row
    assert mine[0]["agent_id"] == "agent:3e7a0001-iii"      # the living head is the face
    assert len(mine[0]["ancestors"]) == 2                   # the past lives fold under it


async def test_fleet_folds_a_name_across_rebased_id_lineages(actions: Actions) -> None:
    """A restart can re-mint the ID BASE mid-lineage (a real specimen rode a new base while
    its two ancestors kept the old). The NAME is the soul, so the fold spans bases when a
    handle exists: one row, the freshest generation as the face."""
    from datetime import UTC, datetime

    from src.api.chrome import fleet_data
    from src.orchestrator.mounts import save_mount

    p = actions.pool
    for agent, gen in (("agent:01d0ba5e", "7"), ("agent:4e60ba5e", "8")):
        o = await actions.create_or_find_object("Agent", agent, agent)
        await actions.assert_property(o, "handle", "Metrix", agent, datetime.now(UTC),
                                      0.9, evidence_class="self_declared")
        await actions.assert_property(o, "seat_generation", gen, agent,
                                      datetime.now(UTC), 0.9,
                                      evidence_class="self_declared")
        await save_mount(p, job_dir=f"/jobs/{agent.removeprefix('agent:')}",
                         agent_id=agent, project="metrixhouse", cwd="/w/mx", model=None,
                         session_key=None)
    await p.execute("UPDATE agent_mounts SET last_seen = now() - interval '3 days' "
                    "WHERE agent_id='agent:01d0ba5e'")

    data = await fleet_data(p)
    mine = [m for m in data["mounts"] if (m.get("handle") == "Metrix")]
    assert len(mine) == 1                              # one NAME, one row, across bases
    assert mine[0]["agent_id"] == "agent:4e60ba5e"     # the freshest life is the face
    assert len(mine[0]["ancestors"]) == 1              # the old base is a past life


async def test_fleet_counts_seated_minds_never_passing_strangers(actions: Actions) -> None:
    """SEATED ONLY: a real incident showed chrome reporting fleet 5 when only 3 agents
    were actually up. The whisper's own echo (agent id derived from the session id, no
    active object behind it: a bg-pty host, a spare) is a visiting stranger's entry, not
    a seat. Real, live, confessed beside
    the number as a visitor; never counted inside it. A sid-derived id that EARNED an object
    is seated (the visitor gate's other witness)."""
    from src.api.chrome import fleet_data
    from src.orchestrator.mounts import save_mount

    p = actions.pool
    # a seated mind: the bound base differs from the sid-derived base
    await save_mount(p, job_dir="/jobs/beef0001", agent_id="agent:0af3c001",
                     project="osiris", cwd="/w/osiris", model="claude-fable-5",
                     session_key="whisper:beef0001")
    # a passing stranger: id == sid base, no object behind it
    await save_mount(p, job_dir="/jobs/feed0002", agent_id="agent:feed0002",
                     project="atlas", cwd="/w/atlas", model=None,
                     session_key="whisper:feed0002")
    # the earned name: sid-derived base but a real active object, seated
    await actions.create_or_find_object("Agent", "agent:ca11ab1e", "agent:ca11ab1e")
    await save_mount(p, job_dir="/jobs/ca11ab1e", agent_id="agent:ca11ab1e",
                     project="kast", cwd="/w/kast", model=None,
                     session_key="whisper:ca11ab1e")
    data = await fleet_data(p)
    by_id = {m["agent_id"]: m for m in data["mounts"]}
    assert by_id["agent:0af3c001"]["seated"] is True
    assert by_id["agent:feed0002"]["seated"] is False
    assert by_id["agent:ca11ab1e"]["seated"] is True


# --- /overhead (neo's eye, task #34) ---------------------------------------------------

# ── /roadmap: render_roadmap RETIRED ───────────────
# /roadmap now reads compositions.ROADMAP through the generic composition renderer (osiris.js's
# table()/renderResult); its own tests live in test_compositions.py (the composition end to
# end). chrome.py's own render_composition + _comp_* chain, once the Python-side generic
# renderer, retired with /canon (second cut); its tests retired with it.

# ── /docs: render_docs RETIRED; /canon (its route)
# and render_composition (its renderer) both RETIRED, the composition
# end-to-end tests live in test_compositions.py.


async def test_mail_overview_folds_generations_with_a_fixed_number_of_reads(
        actions: Actions) -> None:
    """The /mail page took 4.7 s: every lane walked its soul's whole lineage, about 60 reads a
    lane. The lanes of one soul (each generation's address) still fold to ONE row under the
    living head, and the reads no longer grow with the lanes."""
    from src.api.chrome import mail_overview
    from src.orchestrator.mailbox import send_message

    p = actions.pool
    for gen, agent in enumerate(("agent:abc12345", "agent:abc12345-ii", "agent:abc12345-iii")):
        await save_mount(p, job_dir=f"/jobs/soul{gen}", agent_id=agent, project="osiris",
                         cwd="/w", model=None, session_key=None, alive=gen == 2)
        await send_message(p, from_agent="agent:other", from_project="osiris",
                           to_agent=agent, body=f"hello {gen}")

    class Counting:
        def __init__(self, pool: Any) -> None:
            self.pool, self.reads = pool, 0

        def __getattr__(self, name: str) -> Any:
            real = getattr(self.pool, name)

            async def counted(*a: Any, **k: Any) -> Any:
                self.reads += 1
                return await real(*a, **k)
            return counted

    counted = Counting(p)
    boxes = await mail_overview(counted)  # type: ignore[arg-type]
    souls = [s for g in boxes for s in g["souls"] if s["box"].startswith("@agent:abc12345")]
    assert len(souls) == 1 and souls[0]["msgs"] == 3 and souls[0]["box"] == "@agent:abc12345-iii"
    assert counted.reads <= 15, counted.reads
