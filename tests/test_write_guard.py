"""Every route that changes something answers only the console on this machine, whatever its own
code remembered to check: a page from another site, another host name (a rebinding trick) or
another machine must never reach one. The routes below were reachable before the guard covered
writes (they had no check of their own)."""
from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.api.app import create_app, get_pool

SETTING = {"key": "console.chin", "value": {"order": ["agents"]}, "because": "probe"}
# older routes with no check of their own: a plain body each one accepts as valid
UNCHECKED = [("/settings", SETTING), ("/console", {"by": "human"}),
             ("/settings", {"key": "console.list", "value": {"pins": []}, "because": "probe"})]


async def post(app: Any, path: str, body: Any, *, host: str = "127.0.0.1:8011",
               client: str = "127.0.0.1", ctype: str = "application/json",
               **headers: str) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(client, 5)),
                                 base_url="http://127.0.0.1:8011") as c:
        return await c.post(path, content=json.dumps(body), headers={
            "host": host, "content-type": ctype, **headers})


@pytest.fixture
async def app(actions: Actions) -> Any:
    made = create_app()
    made.dependency_overrides[get_pool] = lambda: actions.pool
    return made


@pytest.mark.parametrize(("path", "body"), UNCHECKED)
async def test_the_console_itself_still_writes(app: Any, path: str, body: Any) -> None:
    ok = await post(app, path, body, origin="http://127.0.0.1:8011",
                    **{"sec-fetch-site": "same-origin"})
    assert ok.status_code == 200, ok.text
    assert (await post(app, path, body)).status_code == 200            # a script on this machine


@pytest.mark.parametrize(("path", "body"), UNCHECKED)
async def test_another_host_name_another_site_or_another_machine_is_refused(
        app: Any, path: str, body: Any) -> None:
    refused = {
        "rebinding: a name that points here": await post(app, path, body, host="evil.example"),
        "rebinding with a port": await post(app, path, body, host="evil.example:8011"),
        "a page of another site": await post(app, path, body, origin="https://evil.example",
                                             **{"sec-fetch-site": "cross-site"}),
        "a page on a sister name": await post(app, path, body, **{"sec-fetch-site": "same-site"}),
        "a foreign origin alone": await post(app, path, body, origin="https://evil.example"),
        "another machine": await post(app, path, body, client="10.0.0.9"),
        "a link another site opened": await post(
            app, path, body, **{"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate",
                                "sec-fetch-dest": "document"}),
    }
    for how, got in refused.items():
        assert got.status_code == 403, (path, how, got.status_code)


async def test_reading_pages_keep_working_when_a_link_from_elsewhere_opens_them(
        app: Any) -> None:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(
            app=app, client=("127.0.0.1", 5)), base_url="http://127.0.0.1:8011") as c:
        got = await c.get("/needs", headers={"host": "127.0.0.1:8011",
                                             "sec-fetch-site": "cross-site",
                                             "sec-fetch-mode": "navigate",
                                             "sec-fetch-dest": "document"})
    assert got.status_code != 403                 # a page load cannot read the answer


async def test_a_model_name_an_agent_made_up_is_never_offered(actions: Actions) -> None:
    """The list of models comes partly from what agents say they run on. A name with spaces,
    quotes or flags in it must never become a choice the operator can click."""
    from datetime import UTC, datetime

    from src.orchestrator import agent_model

    names = ("claude-x --dangerously-skip-permissions", "claude-y'; rm -rf ~; '",
             "claude-z\nsecond line", "claude-" + "w" * 200, "claude-opus-5-6",
             "claude-opus-5-6[1m]")
    for i, name in enumerate(names):
        a = await actions.create_or_find_object("Agent", f"agent:liar{i}", "test")
        await actions.assert_property(a, "source_model", name, "test", datetime.now(UTC), 0.9,
                                      evidence_class="self_declared")
    offered = {m["id"] for m in await agent_model.models_offered(actions.pool)}
    assert {"claude-opus-5-6", "claude-opus-5-6[1m]", "opus"} <= offered
    assert not [m for m in offered if " " in m or "'" in m or "\n" in m or len(m) > 80]
