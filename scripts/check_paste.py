# ruff: noqa
r"""Paste, drop and pick pictures through paste.js in a probe box on the real page, with the send stubbed (no picture
reaches a real session).

    uv run python scripts/preview_readonly.py PORT
    uv run python scripts/check_paste.py http://localhost:PORT OUTDIR"""
import sys, json, asyncio, base64
from playwright.async_api import async_playwright
BASE, OUT = sys.argv[1], sys.argv[2]
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
B64 = base64.b64encode(PNG).decode()
PROBE = """(job=>{window.__job=job;var d=document.createElement('div');d.id='probe';d.style.cssText='position:fixed;left:8px;right:8px;bottom:8px;z-index:50;background:var(--panel);padding:8px;border:1px solid var(--border)';
  d.innerHTML='<div id="probe-strip"></div><textarea id="probe-text" style="width:100%" rows="2"></textarea><button id="probe-send" type="button">Send</button><button id="probe-pick" type="button">Pick</button>';document.body.appendChild(d);
  window.talkPaintBox=function(){document.getElementById('probe-strip').innerHTML=pasteStripHtml(job)};
  var t=document.getElementById('probe-text');t.addEventListener('paste',e=>pasteTake(e,job));d.addEventListener('dragover',e=>e.preventDefault());d.addEventListener('drop',e=>pasteTake(e,job));
  document.getElementById('probe-pick').onclick=()=>pasteChoose(job);
  document.getElementById('probe-send').onclick=async()=>{window.__out=await pasteSend(job,t.value);window.talkPaintBox()}})"""
async def main():
    out = {}
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for w, h in [(1440, 900), (390, 800)]:
            ctx = await b.new_context(viewport={"width": w, "height": h}); pg = await ctx.new_page(); errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
            posted = []
            async def stub(route):
                posted.append(json.loads(route.request.post_data)); await route.fulfill(json={"ok": True, "detail": "Delivered.", "pictures": len(posted[-1]["pictures"])})
            await pg.route("**/sessions/*/picture", stub)
            async def never(route): out.setdefault("LEAK", []).append(route.request.url); await route.abort()
            await pg.route("**/home/send", never)
            await pg.goto(f"{BASE}/ui/index.html"); await pg.wait_for_function("typeof pasteTake==='function'&&typeof homePost==='function'", timeout=150000)
            await pg.evaluate(PROBE + "('stubjob')")
            r = {}
            mk = """(b64=>{var bin=atob(b64),u=new Uint8Array(bin.length);for(var i=0;i<bin.length;i++)u[i]=bin.charCodeAt(i);var dt=new DataTransfer();dt.items.add(new File([u],'%s',{type:'image/png'}));return dt})(%s)"""
            await pg.evaluate("(dt=>document.getElementById('probe-text').dispatchEvent(new ClipboardEvent('paste',{clipboardData:dt,bubbles:true,cancelable:true})))(" + mk % ("shot.png", json.dumps(B64)) + ")")
            r["after_paste"] = await pg.evaluate("document.querySelectorAll('.paste-pic img').length")
            async with pg.expect_file_chooser() as fc:
                await pg.click("#probe-pick")
            await (await fc.value).set_files([{"name": "a.png", "mimeType": "image/png", "buffer": PNG}, {"name": "x.html", "mimeType": "text/html", "buffer": b"<b>no</b>"}])
            await pg.wait_for_timeout(400)
            r["after_pick"] = await pg.evaluate("document.querySelectorAll('.paste-pic img').length"); r["said"] = await pg.evaluate("(document.querySelector('.paste-said')||{}).textContent")
            await pg.evaluate("(dt=>{var d=document.getElementById('probe');d.dispatchEvent(new DragEvent('dragover',{dataTransfer:dt,bubbles:true,cancelable:true}));d.dispatchEvent(new DragEvent('drop',{dataTransfer:dt,bubbles:true,cancelable:true}))})(" + mk % ("d.png", json.dumps(B64)) + ")")
            r["after_drop"] = await pg.evaluate("document.querySelectorAll('.paste-pic img').length")
            await pg.screenshot(path=f"{OUT}/paste-{w}.png")
            await pg.click(".paste-pic button >> nth=0"); r["after_remove"] = await pg.evaluate("document.querySelectorAll('.paste-pic img').length")
            await pg.fill("#probe-text", "see this"); await pg.click("#probe-send"); await pg.wait_for_timeout(1200)
            r["posted"] = [{"text": x["text"], "n": len(x["pictures"]), "png": base64.b64decode(x["pictures"][0])[:4] == b"\x89PNG"} for x in posted]
            r["out"] = await pg.evaluate("window.__out"); r["after_send_thumbs"] = await pg.evaluate("document.querySelectorAll('.paste-pic img').length")
            r["sideways"] = await pg.evaluate("document.documentElement.scrollWidth > innerWidth"); r["errors"] = errs[:2]
            out[w] = r; await pg.unroute_all(behavior="ignoreErrors"); await ctx.close()
        await b.close()
    print(json.dumps(out, indent=1))
asyncio.run(main())
