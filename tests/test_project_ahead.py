"""A project read ahead under a resting pointer is only looked at: no conversation is made by it."""
from __future__ import annotations

from pathlib import Path

import httpx
from src.actions.core import Actions
from src.api.app import create_app
from src.orchestrator.mailbox import send_message

_PAGE = Path(__file__).parent.parent / "src" / "ui" / "static" / "projectpage.js"


async def test_looking_at_a_project_makes_nothing_and_opening_it_makes_one(
    actions: Actions,
) -> None:
    p = actions.pool
    await p.execute("INSERT INTO agent_mounts (job_dir, cwd, agent_id, project) "
                    "VALUES ('/x', '/x', 'agent:a', 'shed')")
    app = create_app(p)
    app.state.pool = p
    many = "SELECT count(*) FROM conversations WHERE kind = 'project'"
    at = "/projects/shed/conversation"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)),
                                 base_url="http://127.0.0.1") as c:
        assert (await c.get(at, params={"look": 1})).json()["id"] is None
        assert await p.fetchval(many) == 0
        one = (await c.get(at)).json()["id"]
        assert one and (await c.get(at, params={"look": 1})).json()["id"] == one
        assert (await c.get(at)).json()["id"] == one and await p.fetchval(many) == 1
        # with its messages, for a first visit: the very answer the page would read next
        with_words = {"look": 1, "said": 1}
        empty = (await c.get(at, params=with_words)).json()
        assert empty["id"] == one and empty["said"]["items"] == []
        await send_message(p, from_agent="agent:a", from_project="shed", to_project="shed",
                           body="The door sticks.")
        said = (await c.get(at, params=with_words)).json()["said"]
        assert [m["text"] for m in said["items"]] == ["The door sticks."]
        assert said == (await c.get(f"/conversations/{one}?limit=40&bare=1")).json()


def test_the_page_reads_ahead_by_looking() -> None:
    ahead = _PAGE.read_text().split("heldAhead('.crew-name", 1)[1]
    assert "ask(ppUrl(el.dataset.id))" in ahead and "if (!g || !g.id) return;" in ahead
    assert "/conversation?look=1&said=1'; }" in _PAGE.read_text()
