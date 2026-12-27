"""A project read ahead under a resting pointer is only looked at: no conversation is made by it."""
from __future__ import annotations

from pathlib import Path

import httpx
from src.actions.core import Actions
from src.api.app import create_app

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


def test_the_page_reads_ahead_by_looking() -> None:
    ahead = _PAGE.read_text().split("heldAhead('.crew-name", 1)[1]
    assert "/conversation?look=1'" in ahead and "if (!g || !g.id) return;" in ahead
