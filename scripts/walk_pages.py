# ruff: noqa
r"""Walk the console the way a person does and report every step after which the page is wrong: it must have a
heading, a filled middle and an address that matches. A walk through every ordered pair of places (one long walk
that visits each pair once), then browser Back and Forward through all of it, then a reload. Reads only.

    uv run python scripts/preview_readonly.py PORT
    uv run python scripts/walk_pages.py http://localhost:PORT [width] [start-address ...]   # width 1440 or 390"""
import sys, json, asyncio, itertools
from playwright.async_api import async_playwright
BASE = sys.argv[1]; W = int(sys.argv[2]) if len(sys.argv) > 2 else 1440
ALL = '--all' in sys.argv; sys.argv = [a for a in sys.argv if a != '--all']
STARTS = sys.argv[3:] or ["", "?open=global", "?open=global&v=details", "?open=project%3Aosiris", "?open=agent%3A{job}&v=chat", "?open=agent%3A{job}&v=details", "?open=global&v=details&f=mail", "?open=agent%3A{job}&v=chat&at={at}"]

STATE = """(()=>{
  var q=new URLSearchParams(location.search), vis=e=>!!e&&e.offsetParent!==null||(e&&getComputedStyle(e).position==='fixed');
  var ov=!document.getElementById('overlay').hidden;
  var heads=Array.from(document.querySelectorAll('#stage h1,#stage h2,#stage h3,#overlay h1,#overlay h2,#overlay h3,#overlay-title,.dg-h')).filter(e=>e.textContent.trim()).map(e=>e.textContent.trim().slice(0,30));
  var title=(document.getElementById('page-title')||{}).textContent;
  var stage=document.getElementById('stage');
  var mid=ov?(document.getElementById('overlay-body')||{}).innerText:(ACTIVE_SURFACE==='conversations'?((document.getElementById('talk-body')||{}).innerText||'')+((document.getElementById('det-host')||{}).innerText||''):(stage.innerText||'')+(stage.querySelector('canvas')?' canvas':''));
  return {surface:ACTIVE_SURFACE, overlay:ov, title:title, heads:heads.slice(0,3), mid:(mid||'').replace(/\\s+/g,' ').trim().length, midStart:(mid||'').replace(/\\s+/g,' ').trim().slice(0,40),
    search:location.search, hash:location.hash.slice(0,20), talk:typeof TALK!=='undefined'?{project:TALK.project,job:TALK.job,sub:TALK.sub&&TALK.sub.id,items:TALK.items.length}:null,
    det:typeof DET!=='undefined'&&DET.scope?{kind:DET.scope.kind,filter:DET.filter,loaded:DET.loaded}:null}})()"""

def judge(s, step):
    bad = []
    if not s["title"]: bad.append("no title in the bar")
    if not s["heads"] and not s["overlay"] and s["surface"] == "conversations": bad.append("no heading")
    if s["mid"] < 25 or s["midStart"].startswith("Loading"): bad.append(f"middle empty or still loading ({s['mid']} chars: {s['midStart']!r})")
    o = None
    for part in s["search"].lstrip("?").split("&"):
        if part.startswith("open="): o = part[5:]
    if s["overlay"]: return bad
    if s["surface"] == "browse" and o: bad.append(f"Map but the address still says open={o}")
    if s["surface"] == "conversations":
        t = s["talk"] or {}
        want = "global" if t.get("project") == "*" else ("project%3A" + str(t.get("project"))) if t.get("project") else ("agent%3A" + str(t.get("job"))) if t.get("job") else None
        if want and (o or "").replace(":", "%3A") != want.replace(":", "%3A") and not (want == "global" and o == "global"):
            bad.append(f"address open={o} does not match what is open ({want})")
        if not want: bad.append("Agents with nothing open")
    return bad

async def settle(pg, ms=2200):
    """Wait for what the page needs, not a fixed time: nothing pending, no 'Loading' line in the middle, the body painted."""
    await pg.wait_for_timeout(250)
    try: await pg.wait_for_function("""(()=>{if(typeof DET!=='undefined'&&DET.pending)return false;
      var m=document.getElementById('overlay')&&!document.getElementById('overlay').hidden?document.getElementById('overlay-body'):(ACTIVE_SURFACE==='conversations'?document.getElementById('talk-body'):null);
      if(m&&/^\\s*Loading/.test(m.innerText||''))return false; return true})()""", timeout=min(ms * 4, 15000))
    except Exception: pass
    await pg.wait_for_timeout(150)

async def main():
    import urllib.request
    sess = json.load(urllib.request.urlopen(f"{BASE}/home"))["sessions"]
    job = next(s["id"] for s in sess if s.get("name") and s.get("state") == "working") if any(s.get("state") == "working" for s in sess) else sess[0]["id"]
    items = json.load(urllib.request.urlopen(f"{BASE}/sessions/{job}/conversation?limit=100"))["items"]
    at = items[5]["id"] if len(items) > 5 else items[0]["id"]
    fails = []; log = []
    async with async_playwright() as p:
        b = await p.chromium.launch()
        gate = asyncio.Semaphore(4)
        async def one(start):
          async with gate:
              start = start.format(job=job, at=at)
              ctx = await b.new_context(viewport={"width": W, "height": 900 if W > 600 else 800}); pg = await ctx.new_page(); errs = []
              pg.on("pageerror", lambda e: errs.append(str(e)))
              await pg.goto(f"{BASE}/ui/index.html{start}"); await settle(pg, 4000)
              places = {
                "global": "talkOpenProject('*', false)", "project": "talkOpenProject('osiris', false)", "agent": f"talkOpen('{job}', true)",
                "details": "(()=>{DET.userOpen=true; detLayout();})()", "group": "(()=>{var b=document.querySelector('#det-host [data-det-group]'); if(b) b.click();})()",
                "mail": "(()=>{openMail && openMail();})()", "map": "switchSurface('browse')", "agents": "switchSurface('conversations')",
                "backups": "switchSurface('backups')", "settings": "switchSurface('settings')"}
              names = list(places)
              walk = [(a, b2) for a in names for b2 in names if a != b2 and (ALL or abs(names.index(a) - names.index(b2)) <= 2 or b2 in ('map', 'agents'))]
              # an Eulerian-ish order: sort so consecutive pairs chain (a->b, b->c ...) and every ordered pair appears
              order = []; left = set(walk); cur = names[0]
              while left:
                  nxt = next((e for e in sorted(left) if e[0] == cur), None)
                  if nxt is None: cur = sorted(left)[0][0]; nxt = next(e for e in sorted(left) if e[0] == cur)
                  left.discard(nxt); order.append(nxt[1]); cur = nxt[1]
              steps = [("start " + (start or "(no address)"), None)] + [(n, places[n]) for n in order]
              s0 = await pg.evaluate(STATE); log.append((start, "start", s0)); 
              for why in judge(s0, "start"): fails.append({"start": start or "(none)", "steps": ["open " + (start or "no address")], "why": why})
              done = []
              for name, js in steps[1:]:
                  try: await pg.evaluate(js)
                  except Exception as e: fails.append({"start": start or "(none)", "steps": done[-3:] + [name], "why": "action threw: " + str(e)[:90]}); continue
                  done.append(name); await settle(pg, 1600 if W > 600 else 1800)
                  s = await pg.evaluate(STATE)
                  for why in judge(s, name): fails.append({"start": start or "(none)", "steps": done[-4:], "why": why, "at": s["search"][:70]})
              # Back and Forward through what was made
              for i in range(6):
                  await pg.go_back(); await settle(pg, 1500); s = await pg.evaluate(STATE)
                  for why in judge(s, "back"): fails.append({"start": start or "(none)", "steps": [f"after the walk: Back x{i+1}"], "why": why, "at": s["search"][:70]})
              for i in range(3):
                  await pg.go_forward(); await settle(pg, 1500); s = await pg.evaluate(STATE)
                  for why in judge(s, "forward"): fails.append({"start": start or "(none)", "steps": [f"after Back x6: Forward x{i+1}"], "why": why, "at": s["search"][:70]})
              await pg.reload(); await settle(pg, 4500); s = await pg.evaluate(STATE)
              for why in judge(s, "reload"): fails.append({"start": start or "(none)", "steps": ["reload"], "why": why, "at": s["search"][:70]})
              if errs: fails.append({"start": start or "(none)", "steps": ["whole walk"], "why": "page errors: " + "; ".join(errs[:2])})
              await ctx.close()
        await asyncio.gather(*[one(x) for x in STARTS])
        await b.close()
    seen = {}
    for f in fails: seen.setdefault((f["why"][:70], " > ".join(f["steps"][-2:])), f)
    print(json.dumps({"width": W, "failures": len(fails), "distinct": list(seen.values())[:40]}, indent=1))
asyncio.run(main())
