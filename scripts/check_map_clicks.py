#!/usr/bin/env python3
"""Click-check for the map (space.html): does clicking where an object is drawn work?

Opens the console map in a headless browser. For about 10 objects of each main type (project,
decision, thread, commit, agent, seat, message, file), at three zoom levels, it puts the object
somewhere on the map, clicks the pixel where it is drawn, and records:

  select   the object clicked is the one that got selected
  screen   it is still on screen afterwards (the focus ring, or its drawn spot)
  name     the right-hand panel names it in plain words: its own name is there, and the top of
           the panel carries no id, uuid, snake_case or `kind:thing` handle
  fill     milliseconds from the click until the panel is filled in
  covered  controls (toolbar and panel) that another element sits on top of

By default each object is clicked once, the three zoom levels taking turns; --every-zoom clicks each at all three.
It prints one short table per browser width and exits non-zero when a limit is broken.

Read-only: every request must be a GET. The one POST the map makes on its own is the graph
read at /graph/stream/objects (a query, not a write); any other non-GET is aborted and counted
as a violation. Point it at a preview on a read-only database connection, never the live
console: it refuses port 8011.

    uv run python scripts/check_map_clicks.py --url http://127.0.0.1:8861
    uv run python scripts/check_map_clicks.py --url ... --widths 1100,1600 --per-type 10

Needs `playwright` (with a chromium) in the environment.
"""
# ruff: noqa: E501  (page-side JS and table lines run long)
from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

TYPES: dict[str, str] = {
    "project": "SoftwareProject", "decision": "Decision", "thread": "Thread",
    "commit": "Commit", "agent": "Agent", "seat": "Seat", "message": "Message", "file": "File",
}
# The map's zoom levels as fractions of the fitted whole-graph view size.
ZOOMS: dict[str, float] = {"far": 1.0, "mid": 1 / 8, "near": 1 / 40}
STAGE_HEIGHT = 900  # px; width is what varies
FILL_TIMEOUT_MS = 2500
# The graph draws tens of thousands of points: on the GPU a click costs milliseconds, in software
# GL seconds. The first set asks for the real GPU (EGL); the second is the software fallback.
GPU_ARGS = ["--enable-gpu", "--ignore-gpu-blocklist", "--use-gl=angle", "--use-angle=gl-egl"]
SOFT_ARGS = ["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]
BROWSER_ARGS = GPU_ARGS
ALLOWED_POSTS = ("/graph/stream/objects",)

# Proposed limits (the exit code). A row is a type or a zoom; "all" is every trial.
LIMITS: dict[str, float] = {
    "select_min": 0.95,     # share of clicks that select the object clicked
    "screen_min": 0.98,     # share still on screen afterwards
    "name_min": 0.98,       # share whose panel names it in plain words
    "fill_p95_max_ms": 1500,
    "covered_max": 0,       # trials with a covered control
    "row_select_min": 0.80,  # no single type or zoom may fall below this
}

_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_HEXID = re.compile(r"\b[0-9a-f]{8,}\b", re.I)
_SNAKE = re.compile(r"\b[a-z0-9]+(?:_[a-z0-9]+)+\b")
# internal type names written as one word (the plain words, like Decision, are fine)
_JOINED_TYPES = {t.lower() for t in (
    "SoftwareProject", "BlindSpot", "SystemSource", "Superstition")}
_HANDLE = re.compile(r"\b[a-z][a-z0-9-]*:[a-z0-9][\w./+-]{2,}", re.I)  # agent:seat-1, repo:osiris

# page-side helpers, installed once
INSTALL_JS = """() => {
  const S = window.__space;
  window.__byId = new Map(S.idToNode.map(n => [n.id, n]));
  window.__tClick = 0;
  window.addEventListener('click', () => { window.__tClick = performance.now(); }, true);
  const cam = S.camera;
  window.__fitView = cam.top - cam.bottom;
  window.__proj = (nd) => {
    cam.updateMatrixWorld();
    const v = new cam.position.constructor(nd.x || 0, nd.y || 0, 0).project(cam);
    const r = document.querySelector('#canvas-wrap canvas').getBoundingClientRect();
    return [(v.x * 0.5 + 0.5) * r.width + r.left, (-v.y * 0.5 + 0.5) * r.height + r.top];
  };
  const r = document.querySelector('#canvas-wrap canvas').getBoundingClientRect();
  return { w: r.width, h: r.height, fit: window.__fitView,
           hidden: [...S.hiddenNodeTypes],
           types: S.idToNode.reduce((a, n) => { (a[n.type] = a[n.type] || []).push(n.id); return a; }, {}) };
}"""

PREPARE_JS = """async ([id, factor, fx, fy]) => {
  const S = window.__space, cam = S.camera, nd = window.__byId.get(id);
  S.clearFocus();
  await new Promise(r => setTimeout(r, 30));
  const rect = document.querySelector('#canvas-wrap canvas').getBoundingClientRect();
  const want = window.__fitView * factor;
  const cur = cam.top - cam.bottom;
  S.zoomAt(rect.left + rect.width / 2, rect.top + rect.height / 2, Math.log(want / cur) * 1000);
  const tx = rect.left + fx * rect.width, ty = rect.top + fy * rect.height;
  let [px, py] = window.__proj(nd);
  const wpp = S.worldPerPx();
  cam.position.x += (px - tx) * wpp;
  cam.position.y -= (py - ty) * wpp;
  cam.updateMatrixWorld();
  S.pickLabelsNow(); S.forceRender();
  [px, py] = window.__proj(nd);
  return { x: px, y: py, view: cam.top - cam.bottom, label: nd.label || '', degree: nd.degree || 0 };
}"""

SETTLE_JS = """async ([id, timeoutMs]) => {
  const S = window.__space, nd = window.__byId.get(id);
  const rail = document.getElementById('right');
  const t0 = window.__tClick || performance.now();
  const placeholder = (t) => !t || /click any object to inspect/i.test(t) || /^\\s*(loading|…|\\.\\.\\.)/i.test(t);
  const before = rail.innerText;
  let fill = null;
  const deadline = performance.now() + timeoutMs;
  while (performance.now() < deadline) {
    const t = rail.innerText;
    if (t !== before && !placeholder(t) && t.trim().length > 12 && !/loading/i.test(t.slice(0, 40))) {
      fill = performance.now() - t0; break;
    }
    await new Promise(r => requestAnimationFrame(r));
  }
  // let the camera finish moving
  const cam = S.camera;
  let last = [cam.position.x, cam.position.y, cam.top], still = 0;
  const camDeadline = performance.now() + 1200;
  while (still < 3 && performance.now() < camDeadline) {
    await new Promise(r => setTimeout(r, 40));
    const now = [cam.position.x, cam.position.y, cam.top];
    still = (now[0] === last[0] && now[1] === last[1] && now[2] === last[2]) ? still + 1 : 0;
    last = now;
  }
  S.forceRender();
  const stage = document.querySelector('#canvas-wrap canvas').getBoundingClientRect();
  const ring = document.querySelector('.focus-ring');
  let cx, cy, via;
  if (ring && !ring.hidden) {
    const rr = ring.getBoundingClientRect(); cx = rr.left + rr.width / 2; cy = rr.top + rr.height / 2; via = 'ring';
  } else { [cx, cy] = window.__proj(nd); via = 'spot'; }
  const onScreen = cx >= stage.left + 8 && cx <= stage.right - 8 && cy >= stage.top + 8 && cy <= stage.bottom - 8;
  // controls: toolbar plus panel, those actually showing, whose centre another element covers
  const covered = [];
  const rr = rail.getBoundingClientRect();
  const controls = document.querySelectorAll('button, a[href], input, select, summary, [role=button], [onclick]');
  for (const el of controls) {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || el.hidden || el.closest('[hidden]')) continue;
    if (getComputedStyle(el).visibility === 'hidden') continue;
    const inRail = rail.contains(el);
    if (inRail && (r.bottom < rr.top || r.top > rr.bottom)) continue;   // scrolled out of the panel
    const x = r.left + r.width / 2, y = r.top + Math.min(r.height / 2, 12);
    if (x < 0 || y < 0 || x > innerWidth || y > innerHeight) continue;
    const top = document.elementFromPoint(x, y);
    if (!top || top === el || el.contains(top) || top.contains(el)) continue;
    covered.push((el.innerText || el.getAttribute('aria-label') || el.id || el.tagName).trim().slice(0, 30));
  }
  return {
    fill, sel: S.selectedId === id || S.pathFocusId === id || S.drillContainerId === id,
    selectedOther: S.selectedId && S.selectedId !== id ? (window.__byId.get(S.selectedId) || {}).type || '?' : null,
    onScreen, via, cx, cy, head: rail.innerText.trim().split('\\n').map(s => s.trim()).filter(Boolean).slice(0, 6),
    covered,
  };
}"""


@dataclass
class Trial:
    kind: str
    zoom: str
    width: int
    id: str
    selected: bool = False
    on_screen: bool = False
    name_ok: bool = False
    fill_ms: float | None = None
    covered: list[str] = field(default_factory=list)
    note: str = ""


def _plain(head: list[str], label: str) -> tuple[bool, str]:
    """Does the top of the panel name the object in plain words?"""
    top = " ".join(head[:4])
    if not top:
        return False, "empty panel"
    for line in head[:4]:   # an internal type name run together: SoftwareProject, BlindSpot
        if line.lower() in _JOINED_TYPES:
            return False, f"type name {line!r}"
    for bad, why in ((_UUID, "uuid"), (_HANDLE, "handle"), (_SNAKE, "snake_case"), (_HEXID, "id")):
        m = bad.search(top)
        if m:
            return False, f"{why} {m.group(0)[:24]!r}"
    want = re.sub(r"[…\.]+$", "", label or "").strip().lower()
    if want and want[:14] not in " ".join(head[:6]).lower():
        return False, "own name missing"
    return True, ""


def _pct(n: int, d: int) -> str:
    return f"{100 * n / d:3.0f}%" if d else "  - "


def _p(values: list[float], q: float) -> float:
    if not values:
        return math.nan
    s = sorted(values)
    return s[min(len(s) - 1, int(math.ceil(q * len(s))) - 1)]


def _row(name: str, ts: list[Trial]) -> tuple[str, dict[str, float]]:
    n = len(ts)
    sel = sum(t.selected for t in ts)
    scr = sum(t.on_screen for t in ts)
    nam = sum(t.name_ok for t in ts)
    fills = [t.fill_ms for t in ts if t.fill_ms is not None]
    never = sum(t.fill_ms is None for t in ts)
    cov = sum(bool(t.covered) for t in ts)
    p50, p95 = _p(fills, 0.5), _p(fills, 0.95)
    line = (f"{name:<10}{n:>4}  {_pct(sel, n):>6}{_pct(scr, n):>8}{_pct(nam, n):>7}"
            f"{p50:>8.0f}{p95:>8.0f}{never:>7}{cov:>8}")
    return line, {"n": n, "select": sel / n if n else 1, "screen": scr / n if n else 1,
                  "name": nam / n if n else 1, "p95": 0 if math.isnan(p95) else p95,
                  "never": never, "covered": cov}


def report(width: int, trials: list[Trial]) -> tuple[list[str], list[str]]:
    lines = [f"── {width}px wide, {len(trials)} clicks ──",
             f"{'':<10}{'n':>4}  {'select':>6}{'screen':>8}{'name':>7}{'p50ms':>8}{'p95ms':>8}"
             f"{'never':>7}{'covered':>8}"]
    stats: dict[str, dict[str, float]] = {}
    for kind in TYPES:
        row, st = _row(kind, [t for t in trials if t.kind == kind])
        lines.append(row)
        stats[kind] = st
    lines.append("")
    for z in ZOOMS:
        row, st = _row("zoom " + z, [t for t in trials if t.zoom == z])
        lines.append(row)
        stats["zoom " + z] = st
    row, allst = _row("ALL", trials)
    lines += ["", row]
    bad: list[str] = []
    tag = f"{width}px"
    if allst["select"] < LIMITS["select_min"]:
        bad.append(f"{tag}: right object selected {allst['select']:.0%} < {LIMITS['select_min']:.0%}")
    if allst["screen"] < LIMITS["screen_min"]:
        bad.append(f"{tag}: on screen after {allst['screen']:.0%} < {LIMITS['screen_min']:.0%}")
    if allst["name"] < LIMITS["name_min"]:
        bad.append(f"{tag}: plain name {allst['name']:.0%} < {LIMITS['name_min']:.0%}")
    if allst["p95"] > LIMITS["fill_p95_max_ms"] or allst["never"]:
        bad.append(f"{tag}: panel fill p95 {allst['p95']:.0f}ms (limit {LIMITS['fill_p95_max_ms']}), "
                   f"{allst['never']:.0f} never filled")
    if allst["covered"] > LIMITS["covered_max"]:
        bad.append(f"{tag}: {allst['covered']:.0f} clicks left a control covered")
    for k, st in stats.items():
        if st["n"] and st["select"] < LIMITS["row_select_min"]:
            bad.append(f"{tag}: {k} selects only {st['select']:.0%} < {LIMITS['row_select_min']:.0%}")
    return lines, bad


async def run_width(pw: Any, url: str, width: int, per_type: int, seed: int,
                    violations: list[str], verbose: bool, every_zoom: bool) -> list[Trial]:
    browser = await pw.chromium.launch(args=BROWSER_ARGS)
    try:
        ctx = await browser.new_context(viewport={"width": width, "height": STAGE_HEIGHT})
        page = await ctx.new_page()

        async def gate(route: Any) -> None:
            req = route.request
            if req.method in ("GET", "HEAD", "OPTIONS") or any(
                    urlparse(req.url).path == p for p in ALLOWED_POSTS):
                await route.continue_()
                return
            violations.append(f"{req.method} {req.url}")
            await route.abort()

        await page.route("**/*", gate)
        await page.goto(url.rstrip("/") + "/ui/space.html", wait_until="networkidle", timeout=90000)
        await page.wait_for_function(
            "() => window.__space && window.__space.idToNode && window.__space.idToNode.length > 100",
            timeout=90000)
        await page.wait_for_timeout(1500)
        info = await page.evaluate(INSTALL_JS)
        rng = random.Random(seed)
        trials: list[Trial] = []
        for kind, typ in TYPES.items():
            ids = sorted(info["types"].get(typ, []))
            if typ in info["hidden"] or not ids:
                continue
            picked = rng.sample(ids, min(per_type, len(ids)))
            # default: each object once, the zooms taking turns; --every-zoom: each at all three
            plan = [(z, f, oid) for i, oid in enumerate(picked) for j, (z, f) in enumerate(ZOOMS.items())
                    if every_zoom or j == i % len(ZOOMS)]
            plan.sort(key=lambda p: list(ZOOMS).index(p[0]))
            if True:
                for zoom, factor, oid in plan:
                    fx, fy = rng.uniform(0.2, 0.8), rng.uniform(0.2, 0.8)
                    t = Trial(kind, zoom, width, oid)
                    trials.append(t)
                    try:
                        spot = await page.evaluate(PREPARE_JS, [oid, factor, fx, fy])
                        await page.mouse.click(spot["x"], spot["y"])
                        got = await page.evaluate(SETTLE_JS, [oid, FILL_TIMEOUT_MS])
                    except Exception as exc:  # a page that breaks mid-run is a finding, not a crash
                        t.note = f"error: {str(exc)[:80]}"
                        await page.wait_for_timeout(200)
                        continue
                    t.selected = bool(got["sel"])
                    t.on_screen = bool(got["onScreen"])
                    t.fill_ms = got["fill"]
                    t.covered = got["covered"]
                    t.name_ok, why = _plain(got["head"], spot["label"])
                    t.note = why or (f"selected a {got['selectedOther']}" if got["selectedOther"] else "")
                    if verbose and (not t.selected or not t.on_screen or not t.name_ok):
                        print(f"  {width}px {kind}/{zoom} {oid[:8]}: sel={t.selected} "
                              f"screen={t.on_screen} name={t.name_ok} {t.note}", file=sys.stderr)
        return trials
    finally:
        await browser.close()


def _write_json(path: str, rows: list[dict[str, Any]]) -> None:
    Path(path).write_text(json.dumps(rows, indent=1))


async def main_async(args: argparse.Namespace) -> int:
    from playwright.async_api import async_playwright

    port = urlparse(args.url).port
    if port == 8011:
        print("refusing :8011, the live console. Use a preview on a read-only connection.",
              file=sys.stderr)
        return 2
    widths = [int(w) for w in args.widths.split(",")]
    violations: list[str] = []
    t0 = time.perf_counter()
    async with async_playwright() as pw:
        results = await asyncio.gather(*(
            run_width(pw, args.url, w, args.per_type, args.seed, violations, args.verbose,
                      args.every_zoom)
            for w in widths))
    bad: list[str] = []
    for w, trials in zip(widths, results, strict=True):
        lines, b = report(w, trials)
        print("\n".join(lines) + "\n")
        bad += b
    if violations:
        bad.append(f"{len(violations)} non-GET request(s) were blocked, first: {violations[0]}")
    if args.json:
        _write_json(args.json, [t.__dict__ for ts in results for t in ts])
    print(f"{time.perf_counter() - t0:.0f}s. " + ("OVER LIMITS:" if bad else "within limits."))
    for b in bad:
        print("  " + b)
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--url", required=True, help="preview base url, e.g. http://127.0.0.1:8861")
    ap.add_argument("--widths", default="1600", help="browser widths in px, comma separated")
    ap.add_argument("--per-type", type=int, default=10)
    ap.add_argument("--every-zoom", action="store_true",
                    help="click each object at all three zooms (3x the clicks, about 5 minutes)")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--json", help="also write every click's record here")
    ap.add_argument("--verbose", action="store_true", help="print each failing click to stderr")
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
