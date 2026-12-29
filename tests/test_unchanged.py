"""A list the page already holds is answered with nothing; anything new comes whole."""
from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse, StreamingResponse
from src.actions.core import Actions
from src.api.app import create_app
from src.api.deps import get_pool
from src.api.unchanged import Unchanged
from starlette.middleware.gzip import GZipMiddleware

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
NONE = {"If-None-Match": '""'}


def _to(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
                             base_url="http://127.0.0.1:8011")


async def test_the_same_answer_is_not_sent_twice_and_a_changed_one_comes_whole() -> None:
    app, rows = FastAPI(), ["a shed"] * 400
    app.add_middleware(Unchanged)
    app.add_middleware(GZipMiddleware, minimum_size=1000)

    @app.get("/list")
    async def read() -> dict[str, Any]:
        return {"rows": rows}

    async with _to(app) as c:
        first = await c.get("/list", headers=NONE)
        tag = first.headers["etag"]
        assert first.json() == {"rows": rows} and first.headers["cache-control"] == "no-store"
        assert first.headers["content-encoding"] == "gzip"
        same = await c.get("/list", headers={"If-None-Match": tag})
        assert (same.status_code, same.content, same.headers["etag"]) == (304, b"", tag)
        rows.append("a roof")
        new = await c.get("/list", headers={"If-None-Match": tag})
        assert new.status_code == 200 and new.json() == {"rows": rows}
        assert new.headers["etag"] != tag


async def test_whoever_does_not_ask_and_what_is_no_plain_answer_is_left_alone() -> None:
    app = FastAPI()
    app.add_middleware(Unchanged)

    async def lines() -> AsyncIterator[bytes]:
        yield b"data: 1\n\n"
        yield b"data: 2\n\n"

    app.get("/plain")(lambda: {"a": 1})
    app.get("/gone")(lambda: JSONResponse({"detail": "gone"}, status_code=404))
    app.get("/stream")(lambda: StreamingResponse(lines(), media_type="text/event-stream"))
    app.get("/own")(lambda: JSONResponse({"a": 1}, headers={"ETag": '"mine"'}))
    app.post("/plain")(lambda: {"a": 1})
    async with _to(app) as c:
        assert "etag" not in (await c.get("/plain")).headers
        assert "etag" not in (await c.post("/plain", headers=NONE)).headers
        gone = await c.get("/gone", headers=NONE)
        assert (gone.status_code, gone.json()) == (404, {"detail": "gone"})
        assert "etag" not in gone.headers
        stream = await c.get("/stream", headers=NONE)
        assert stream.text == "data: 1\n\ndata: 2\n\n" and "etag" not in stream.headers
        assert (await c.get("/own", headers=NONE)).headers["etag"] == '"mine"'


async def test_the_console_answers_its_own_list_so(actions: Actions) -> None:
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    async with _to(app) as c:
        first = await c.get("/needs", headers=NONE)
        assert first.status_code == 200, first.text
        tag = first.headers["etag"]
        assert (await c.get("/needs", headers={"If-None-Match": tag})).status_code == 304
        # what may not be read is refused before anything is compared
        other = await c.get("/needs", headers={"If-None-Match": tag, "Origin": "http://x.example"})
        assert other.status_code == 403


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_the_page_says_what_it_holds_and_each_reader_gets_its_own_copy() -> None:
    script = """const n=require('./netget.js'); n.NET.retry=[1]; n.NET.join=0;
let held='"1"', body={rows:[1]}, asked=[];
global.fetch=async(u,i)=>{ const h=(i.headers||{})['If-None-Match']; asked.push([u,h===undefined?null:h]);
  const same=h===held; return {ok:!same,status:same?304:200,headers:{get:k=>k==='etag'?held:null},text:async()=>same?'':JSON.stringify(body)}; };
const later=()=>new Promise(d=>setTimeout(d,5));
(async()=>{
const one=await n.netJson('/needs'); one.rows.push(9); await later();
const two=await n.netJson('/needs'); await later();
held='"2"'; body={rows:[2]}; const three=await n.netJson('/needs'); await later();
global.fetch=(f=>async(u,i)=>{ const r=await f(u,i); r.ok=false; r.status=404; r.text=async()=>'{"detail":"gone"}'; return r; })(global.fetch);
held='"3"'; let said=''; try{ await n.netJson('/needs'); }catch(e){ said=e.message; } const kept=Object.keys(n.NET.held);
global.fetch=async(u,i)=>{ asked.push([u,(i.headers||{})['If-None-Match']||null]); return {ok:true,status:200,headers:{get:()=>null},text:async()=>'{}'}; };
await n.netJson('/story?ref=x');
global.fetch=async(u)=>({ok:true,status:200,headers:{get:k=>k==='etag'?'"t"':null},text:async()=>'{}'});
for(let k=0;k<60;k++) await n.netJson('/work?who='+k);
process.stdout.write(JSON.stringify({two,three,asked,said,kept,most:Object.keys(n.NET.held).length}));})()"""  # noqa: E501
    done = subprocess.run(["node", "-e", script], cwd=_STATIC, capture_output=True, text=True,
                          timeout=60, check=True)
    out = json.loads(done.stdout)
    assert out["two"] == {"rows": [1]} and out["three"] == {"rows": [2]}
    assert out["asked"] == [["/needs", '""'], ["/needs", '"1"'], ["/needs", '"1"'],
                            ["/needs", '"2"'], ["/story?ref=x", None]]
    assert out["said"] == "gone" and out["kept"] == []      # a refusal is never hidden by what was
    assert out["most"] == 40
