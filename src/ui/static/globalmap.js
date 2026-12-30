/* Global as a picture, beside its table: a cloud for each project, the agents at work around the project they work in, one
 * line for each pair that wrote to each other, and the projects that are led from one place standing together.
 *
 * Everything drawn is counted by the server (GET /map/global, orchestrator/global_map.py). A cloud's size is how many things
 * the project holds, its brightness when it last moved, a line's width how many messages. Nothing is guessed, and nothing
 * moves by itself: a dot that ran along a line would say that something is being sent now, which is not known.
 *
 * A project keeps its place: places are kept in this browser, and only a project that has none yet is given one.
 *
 * One step in is a project from the inside (insidemap.js): it draws on the same canvas, with the same hands.
 *
 * The Map tab (mappage.js) shows the same picture on a page of its own; one thing with its ties is tiesmap.js.
 *
 *   globalmapSync()   called whenever the page's frame is painted: puts the switch and the map there, or takes them away
 *   gmPlaces()        where everything stands (pure, tried under node)
 */
const GM = { on: null, place: false, days: null, refit: false, reading: false, data: null, live: null, at: null, kept: new Map(), asked: 0, timer: 0, wait: 0, nodes: [], lines: [], by: {}, group: '', kind: '', who: '', point: '', inside: false, into: '', hover: null, view: null, move: 0, places: null, marks: [], failed: '' };
const GM_VIEW = 'osiris.global.view', GM_PLACES = 'osiris.global.places', GM_DAYS = 'osiris.global.days', GM_SPANS = [14, 30, 0], GM_KEPT = 200, GM_DAY = 864e5, GM_FLAT = 820, GM_YOU = 'operator';

function gmTab() { return typeof MP !== 'undefined' && MP.open; }          // Global shows its Map, over the whole width (mappage.js)
// The Map is a place of its own and the Table is its second look; Global in Agents has neither (For you, Now, Since you last looked).
function gmPlace() { return GM.place === true && typeof TALK !== 'undefined' && TALK.project === '*' && !(typeof CREW !== 'undefined' && CREW.who) && !(typeof msgsPlaceOn === 'function' && msgsPlaceOn()); }
// leaving the Map place for Agents: Global is its plain page again
function gmLeave() { GM.place = false; GM.on = false; if (typeof globalmapSync === 'function') globalmapSync(); if (typeof mpAround === 'function') mpAround(); if (typeof overviewPaint === 'function') overviewPaint(); if (typeof talkPaintFrame === 'function') talkPaintFrame(); }
function gmTied() { return typeof TIE !== 'undefined' && !!TIE.ref; }       // one thing and its ties are what is drawn
// The words and the projects chosen, over the table or on the Map's page: one choice, wherever it was made.
function gmWords() { return typeof MP !== 'undefined' && typeof TB !== 'undefined' ? TB.q || '' : ''; }
function gmText(s) { return typeof homeText === 'function' ? homeText(s) : String(s == null ? '' : s).replace(/[&<>"']/g, function(c) { return '&#' + c.charCodeAt(0) + ';'; }); }
function gmCount(n) { return String(Math.round(n)).replace(/\B(?=(\d{3})+$)/g, ','); }
function gmMany(n, one, more) { return gmCount(n) + ' ' + (n === 1 ? one : more || one + 's'); }
function gmStore(key, value) { try { if (value === undefined) return JSON.parse(localStorage.getItem(key) || 'null'); localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* not kept */ } return null; }
// the same numbers for the same name, every time
function gmDice(name) { var h = 2166136261; for (var i = 0; i < name.length; i++) h = Math.imul(h ^ name.charCodeAt(i), 0x1000193); return function() { h = Math.imul(h ^ h >>> 15, 2246822507) ^ Math.imul(h ^ h >>> 13, 3266489909); return (h >>> 0) / 4294967296; }; }
function gmSize(things) { return 13 + Math.sqrt(things || 0) * 0.5; }

// ── Where things stand ──────────────────────────────────────────────────────
/* `kept` is what stood somewhere before ({name: [x, y]}): those do not move. The others are put near what they belong to (a
 * system's projects around its centre, a project two systems lead between both, a project beside the one it grew out of)
 * and pushed until nothing overlaps. */
// (the places a reader's browser keeps are under 'family:' keys, from before the word was system: the key stays so that nobody's map is moved)
function gmPlaces(projects, systems, kept, forks) {
  kept = kept || {};
  var all = [], by = {};
  var add = function(key, r, first) { var k = kept[key], n = { key: key, r: r, x: k ? k[0] : first[0], y: k ? k[1] : first[1], fixed: !!k, homes: [] }; by[key] = n; all.push(n); return n; };
  var spiral = function(i, step) { var a = i * 2.39996, d = step * Math.sqrt(i); return [Math.cos(a) * d * 1.4, Math.sin(a) * d * 0.8]; };
  add('you:', 24, [0, 0]);
  var homes = {}, wide = systems.map(function(f) { return f.projects.reduce(function(s, p) { var c = projects.find(function(x) { return x.name === p; }); return s + (c ? Math.pow(gmSize(c.things) + 26, 2) : 0); }, 1600); });
  systems.forEach(function(f, i) {
    var a = -2.2 + i * 6.283 / Math.max(1, systems.length), n = add('family:' + f.lead, 42, [Math.cos(a) * 480, Math.sin(a) * 230]);
    n.reach = Math.sqrt(wide[i]) * 1.12; f.projects.forEach(function(p) { (homes[p] = homes[p] || []).push(n); });
  });
  projects.slice().sort(function(a, b) { return b.things - a.things || (a.name < b.name ? -1 : 1); }).forEach(function(p, i) {
    var mine = homes[p.name] || [], r = gmDice(p.name), at = spiral(i + 1, 92);
    if (mine.length) { var a = r() * 6.283, d = 60 + gmSize(p.things); at = [mine.reduce(function(s, h) { return s + h.x; }, 0) / mine.length + Math.cos(a) * (mine.length > 1 ? 4 : d), mine.reduce(function(s, h) { return s + h.y; }, 0) / mine.length + Math.sin(a) * (mine.length > 1 ? 4 : d)]; }
    add('p:' + p.name, gmSize(p.things), at).homes = mine;
  });
  (forks || []).forEach(function(f) {   // the smaller of the two goes to the larger; one that has a system stays in it
    var a = by['p:' + f[0]], b = by['p:' + f[1]]; if (!a || !b || a === b) return; if (a.r > b.r) { var c = a; a = b; b = c; }
    if (a.homes.length || a.beside || b.beside === a) return; a.beside = b; if (!a.fixed) { a.x = b.x + a.r; a.y = b.y + b.r + a.r; }
  });
  if (all.every(function(n) { return n.fixed; })) return by;
  for (var round = 0; round < 420; round++) {
    var pull = 0.05 * (1 - round / 460);
    all.forEach(function(n) {
      if (n.fixed) return;
      if (n.homes.length) n.homes.forEach(function(h) { n.x += (h.x - n.x) * pull * 1.5 / n.homes.length; n.y += (h.y - n.y) * pull * 1.5 / n.homes.length; });
      else if (n.beside) { n.x += (n.beside.x - n.x) * pull * 1.5; n.y += (n.beside.y - n.y) * pull * 1.5; }
      else if (n.reach) { n.x -= n.x * pull * 0.12; n.y -= n.y * pull * 0.5; }
      else if (n.key !== 'you:') { n.x -= n.x * pull * 0.2; n.y -= n.y * pull * 0.62; }
    });
    for (var i = 0; i < all.length; i++) for (var j = i + 1; j < all.length; j++) {
      var a = all[i], b = all[j]; if (a.fixed && b.fixed) continue;
      var own = a.homes.indexOf(b) >= 0 || b.homes.indexOf(a) >= 0, need = a.r + b.r + (own ? 8 : a.beside === b || b.beside === a ? 12 : 34);
      // who is not of a system keeps off its ground; two systems share ground only through a project of both
      if (!own && a.reach && !b.homes.length && !b.reach) need = Math.max(need, a.reach + b.r);
      if (!own && b.reach && !a.homes.length && !a.reach) need = Math.max(need, b.reach + a.r);
      if (a.reach && b.reach) need = Math.max(need, (a.reach + b.reach) * (all.some(function(n) { return n.homes.indexOf(a) >= 0 && n.homes.indexOf(b) >= 0; }) ? 0.86 : 1.05));
      var dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy); if (d >= need) continue;
      if (d < 0.01) { dx = 0.6; dy = 0.8; d = 1; }
      var f = (need - d) / d * 0.5, fa = a.fixed || a.key === 'you:' ? 0 : b.fixed || b.key === 'you:' ? 1 : b.r * b.r / (a.r * a.r + b.r * b.r), fb = b.fixed || b.key === 'you:' ? 0 : 1 - fa;
      a.x -= dx * f * fa; a.y -= dy * f * fa; b.x += dx * f * fb; b.y += dy * f * fb;
    }
    // a system's ground runs from its middle to each of its projects: nobody else stands on it
    all.forEach(function(m) { m.homes.forEach(function(h) {
      all.forEach(function(n) {
        if (n.fixed || n.reach || n === m || n.key === 'you:' || n.homes.indexOf(h) >= 0) return;
        var ex = m.x - h.x, ey = m.y - h.y, u = Math.max(0, Math.min(1, ((n.x - h.x) * ex + (n.y - h.y) * ey) / (ex * ex + ey * ey || 1))), px = n.x - h.x - ex * u, py = n.y - h.y - ey * u, q = Math.hypot(px, py), space = n.r + 58; if (q >= space) return;
        if (q < 0.01) { px = -ey || 1; py = ex; q = Math.hypot(px, py); }
        n.x += px / q * (space - q) * 0.5; n.y += py / q * (space - q) * 0.5;
      });
    }); });
  }
  return by;
}
// The kept places: what this browser has seen, and what is new put among it.
function gmPlacesKept(projects, systems, forks) {
  var kept = gmStore(GM_PLACES), by = gmPlaces(projects, systems, kept && typeof kept === 'object' ? kept : {}, forks), out = Object.assign({}, kept || {});
  Object.keys(by).forEach(function(k) { out[k] = [Math.round(by[k].x), Math.round(by[k].y)]; });
  if (JSON.stringify(out) !== JSON.stringify(kept)) gmStore(GM_PLACES, out);
  return by;
}

// ── From the answer to what is drawn ────────────────────────────────────────
// `all` is the picture of now: who has no place of their own stands where they stand in it, so nothing moves while somebody goes through time.
function gmBuild(d, places, all) {
  all = all || d; var slots = function(list, id) { var at = {}; list.map(id).sort().forEach(function(k, i) { at[k] = i; }); return function(x, i) { return id(x) in at ? at[id(x)] : list.length + i; }; };
  var nodes = [], by = {}, end = Date.parse(d.until), low = {};
  var put = function(n) { nodes.push(n); by[n.id] = n; return n; };
  var age = function(at) { return at ? Math.max(0, (end - Date.parse(at)) / 864e5) : 99; };
  d.projects.forEach(function(p) { var at = places['p:' + p.name]; if (at) low[p.name.toLowerCase()] = put({ id: 'p:' + p.name, t: 'p', name: p.name, p: p, x: at.x, y: at.y, r: gmSize(p.things), age: age(p.last), homes: [] }); });
  d.systems.forEach(function(f) {
    var at = places['family:' + f.lead]; if (!at) return;
    if (!(f.centre && f.centre.things) && !f.projects.some(function(p) { return low[p.toLowerCase()]; })) return;   // it was not there yet
    var n = put({ id: 'f:' + f.lead, t: 'f', name: f.name ? (typeof crewSystemName === 'function' ? crewSystemName(f.name) : f.name) : 'A system', f: f, x: at.x, y: at.y, r: 24, all: [] });
    f.projects.forEach(function(p) { var q = low[p.toLowerCase()]; if (q) { n.all.push(q); q.homes.push(n); } });
    if (f.centre) low[f.centre.name.toLowerCase()] = n;
  });
  var edge = all === d ? nodes : nodes.concat(all.projects.map(function(p) { var at = places['p:' + p.name]; return at ? { x: at.x, y: at.y, r: gmSize(p.things) } : { x: 0, y: 0, r: 0 }; }), all.systems.map(function(f) { var at = places['family:' + f.lead]; return at ? { x: at.x, y: at.y, r: 24 } : { x: 0, y: 0, r: 0 }; }));
  var X = edge.map(function(n) { return n.x - n.r; }), Y = edge.map(function(n) { return n.y + n.r; }), left = Math.min.apply(null, X.concat(0)), foot = Math.max.apply(null, Y.concat(0)) + 62, right = Math.max.apply(null, edge.map(function(n) { return n.x + n.r; }).concat(0)), wide = Math.max(4, Math.floor((right - left) / 190));
  var quietAt = slots(all.quiet, function(p) { return p.name; });
  d.quiet.slice().sort(function(a, b) { return a.name < b.name ? -1 : 1; }).forEach(function(p, i) { i = quietAt(p, i); low[p.name.toLowerCase()] = low[p.name.toLowerCase()] || put({ id: 'p:' + p.name, t: 'q', name: p.name, p: p, x: left + 14 + (i % wide) * 190, y: foot + 26 + Math.floor(i / wide) * 25, r: 5, age: age(p.last), homes: [] }); });
  var around = {}, away = [], lead = {};
  nodes.forEach(function(n) { if (n.t === 'f' && !n.f.centre) lead[n.f.lead] = n; });
  d.agents.forEach(function(a) {
    if (a.id === GM_YOU) { var y = places['you:'] || { x: 0, y: 0 }; put({ id: a.id, t: 'y', name: 'You', a: a, x: y.x, y: y.y, r: 9, homes: [] }); return; }
    if (lead[a.id]) { var m = lead[a.id]; m.led = put({ id: a.id, t: 'a', name: a.name || 'An agent', a: a, home: m, x: m.x, y: m.y, r: 7, ox: 0, oy: 1, gone: !a.state }); return; }
    var home = a.project && low[String(a.project).toLowerCase()]; if (home) (around[home.id] = around[home.id] || []).push(a); else away.push(a);
  });
  var stands = nodes.filter(function(n) { return n.t === 'a' || n.t === 'y'; });
  Object.keys(around).sort().forEach(function(id) {
    var home = by[id], list = around[id].sort(function(a, b) { return a.id < b.id ? -1 : 1; }), here = list.filter(function(a) { return a.state; }), gone = list.filter(function(a) { return !a.state; });
    here.forEach(function(a, i) { var w0 = i / here.length * 6.283 - 1.2, w = w0, R = home.r + 17;
      // where two clouds meet, the spot may be somebody's already: a little further along the circle then, or on the next one out
      var taken = function() { return stands.some(function(s) { return Math.hypot(s.x - home.x - Math.cos(w) * R, s.y - home.y - Math.sin(w) * R) < 30; }); };
      for (var k = 1; k < 200 && taken(); k++) { if (k % 40 === 0) R += 26; w = w0 + (k % 2 ? 1 : -1) * Math.ceil(k % 40 / 2) * 14 / R; }
      stands.push(put({ id: a.id, t: 'a', name: a.name || 'An agent', a: a, home: home, x: home.x + Math.cos(w) * R, y: home.y + Math.sin(w) * R, r: 7, ox: Math.cos(w), oy: Math.sin(w) })); });
    // who is not at work now stands inside the cloud, small: it is there because of a line
    gone.forEach(function(a) { var r = gmDice(a.id), w = r() * 6.283, R = home.r * (0.35 + 0.5 * r()); put({ id: a.id, t: 'a', name: a.name || 'An agent', a: a, home: home, x: home.x + Math.cos(w) * R, y: home.y + Math.sin(w) * R, r: 3.2, ox: Math.cos(w), oy: Math.sin(w), gone: true }); });
  });
  var homes = {}; if (all !== d) { all.projects.concat(all.quiet).forEach(function(p) { homes[p.name.toLowerCase()] = 1; }); all.systems.forEach(function(f) { if (f.centre) homes[f.centre.name.toLowerCase()] = 1; else homes['by ' + f.lead] = 1; }); }
  var awayAt = slots(all === d ? away : all.agents.filter(function(a) { return a.id !== GM_YOU && !homes['by ' + a.id] && !(a.project && homes[String(a.project).toLowerCase()]); }), function(a) { return a.id; });
  away.sort(function(a, b) { return a.id < b.id ? -1 : 1; }).forEach(function(a, i) { i = awayAt(a, i); put({ id: a.id, t: 'a', name: a.name || 'An agent', a: a, home: null, x: left + 14 + (i % (wide * 5)) * 30, y: foot + 34 + (Math.ceil(all.quiet.length / wide) + Math.floor(i / (wide * 5))) * 25, r: a.state ? 7 : 3.2, ox: 0, oy: 1, gone: !a.state }); });
  var lines = d.lines.filter(function(l) { return by[l[0]] && by[l[1]]; }).map(function(l) { var a = by[l[0]], b = by[l[1]]; return { a: a, b: b, n: l[2], last: l[3], mx: (a.x + b.x) / 2 - (b.y - a.y) * 0.13, my: (a.y + b.y) / 2 + (b.x - a.x) * 0.13 }; });
  return { nodes: nodes, by: by, lines: lines, quiet: d.quiet.length ? { x: left, y: foot, n: d.quiet.length } : null };
}
// How much of a project a pressed group is: 0 to 1, and how many things.
function gmUnquiet(d) {
  var q = {}; d.quiet.forEach(function(p) { q[p.name.toLowerCase()] = 1; });
  return Object.assign({}, d, { quiet: [], agents: d.agents.filter(function(a) { return a.state || !a.project || !q[String(a.project).toLowerCase()]; }) });
}
// Global's Map is wide: the places are drawn apart to its shape, so that the picture fills it. What is kept stays as it was.
function gmSpread(d, places) {
  var el = gmTab() && document.getElementById('gm-stage'); if (!el || !el.clientWidth || d.projects.length < 3) return places;
  var a = 1e9, b = -1e9, c = 1e9, e = -1e9, k, out = {}; d.projects.forEach(function(p) { var n = places['p:' + p.name], r = gmSize(p.things) + 26; if (!n) return; a = Math.min(a, n.x - r); b = Math.max(b, n.x + r); c = Math.min(c, n.y - r); e = Math.max(e, n.y + r); });
  if (b <= a || e <= c) return places; if (el.clientHeight > el.clientWidth * 1.2 && b - a > e - c) { var on = {}; Object.keys(places).forEach(function(n) { on[n] = Object.assign({}, places[n], { x: places[n].y, y: places[n].x }); }); places = on; k = a; a = c; c = k; k = b; b = e; e = k; }   // a phone is held upright: so the picture is turned
  k = el.closest('.talk-split').clientWidth / Math.max(1, el.clientHeight - 60) / ((b - a) / (e - c)); var kx = Math.max(1, Math.min(1.8, k)), ky = Math.max(1, Math.min(1.8, 1 / k));
  Object.keys(places).forEach(function(n) { out[n] = Object.assign({}, places[n], { x: places[n].x * kx, y: places[n].y * ky }); }); return out;
}
function gmShare(p, kinds) { var n = 0; if (p.kinds) kinds.forEach(function(k) { n += p.kinds[k] || 0; }); return { n: n, part: p.things ? n / p.things : 0 }; }
// What stays bright. Nothing pressed: all of it.
function gmLit(node, f) {
  if (!f.group && !f.who && !f.q) return true;
  if (f.who) return node.id === f.who || !!f.near[node.id];
  if (f.q) return node.t === 'p' && mpHits(node.name) > 0;
  if (node.t === 'a' || node.t === 'y') return f.group === 'people' || f.group === 'messages';
  return node.t === 'p' && gmShare(node.p, f.kinds).n > 0;
}
function gmLineLit(l, f) { return f.who ? l.a.id === f.who || l.b.id === f.who : !f.q && (!f.group || f.group === 'messages'); }
function gmFilter() {
  var g = ((GM.inside ? IM.data : GM.data) || {}).groups; g = g && g.find(function(x) { return x.key === GM.group; }), near = {};
  // an agent that is pointed at, here or in the list at the left, is looked at alone for that moment
  var H = GM.hover, who = GM.by[GM.point] ? GM.point : H && !H.line && (H.t === 'a' || H.t === 'y') ? H.id : GM.by[GM.who] ? GM.who : '';
  if (who) { var n = GM.by[who]; if (n && n.home) near[n.home.id] = 1; GM.lines.forEach(function(l) { if (l.a.id === who) near[l.b.id] = 1; if (l.b.id === who) near[l.a.id] = 1; }); }
  var kinds = g ? g.kinds || [] : [], kind = g && !who && GM.kind && (GM.inside || kinds.indexOf(GM.kind) >= 0) ? GM.kind : '';
  return { group: g && !who ? GM.group : '', kind: kind, who: who, kinds: kind ? [kind] : kinds, near: near, q: who ? '' : gmWords() };
}

// ── Reading ─────────────────────────────────────────────────────────────────
// How far back Global looks: 14 days by the hour, 30 days or all of it by the day (a day of the server's, which counts in UTC).
function gmDays() { if (GM.days === null) { var d = gmStore(GM_DAYS); GM.days = GM_SPANS.indexOf(d) >= 0 ? d : GM_SPANS[0]; } return GM.days; }
function gmUnit() { return gmDays() === 14 ? 36e5 : GM_DAY; }
function gmSteps() { var d = gmDays(); if (d) return d * GM_DAY / gmUnit(); var first = GM.live && Date.parse(GM.live.first); return first ? Math.max(1, Math.floor(Date.now() / GM_DAY) - Math.floor(first / GM_DAY)) : 1; }
// the end of the hour or day that lies so many steps back; nothing for now
function gmStepAt(back) { var u = gmUnit(); return back ? Math.floor(Date.now() / u) * u - (back - 1) * u : null; }
function gmStepOf(at) { var u = gmUnit(); return at ? Math.round((Math.floor(Date.now() / u) * u - at) / u) + 1 : 0; }
function gmDate(at) { var d = new Date(at), o = { day: 'numeric', month: 'long', timeZone: 'UTC' }; if (d.getUTCFullYear() !== new Date().getUTCFullYear()) o.year = 'numeric'; return d.toLocaleDateString([], o); }
// What `new` and the lines count, in words: all of the time that is chosen, up to the time that is shown.
function gmSpan() { var s = GM.data && Date.parse(GM.data.since); return !s ? '' : GM.at ? ' from ' + gmDate(s) + ' to ' + gmDate(GM.at - 1) : ' since ' + gmDate(s); }
function gmTimeKey(at) { return gmDays() + '|' + (at || 0); }
function gmUrl(at) { return '/map/global?days=' + gmDays() + (at ? '&until=' + encodeURIComponent(new Date(at).toISOString()) : ''); }
function gmKeep(key, got) { GM.kept.set(key, got); if (GM.kept.size > GM_KEPT) GM.kept.delete(GM.kept.keys().next().value); }
// Another length: the picture stands until the new one is there.
function gmSpanSet(days) { if (GM_SPANS.indexOf(days) < 0 || days === gmDays()) return; GM.days = days; gmStore(GM_DAYS, days); GM.at = null; GM.live = null; GM.refit = true; GM.kept.clear(); clearTimeout(GM.wait); gmTimeRow(); gmRead(null); }
// The single days are read one after another once somebody takes the slider, the newest first, so that dragging finds them here.
async function gmDaysAhead() {
  if (gmUnit() !== GM_DAY || GM.reading || GM.inside) return; GM.reading = true; var days = gmDays(), n = Math.min(gmSteps(), GM_KEPT - 10);
  try {
    for (var i = 1; i <= n && GM.days === days && gmShown() && !GM.inside; i++) {
      var at = gmStepAt(i), key = gmTimeKey(at); if (GM.kept.has(key)) continue;
      var got = await netJson(gmUrl(at)); if (GM.days !== days) break; gmKeep(key, got); if (GM.at === at && GM.data !== got) gmTake(got, at);
    }
  } catch (e) { /* the day that is wanted is read by itself */ } finally { GM.reading = false; }
}
async function gmRead(at) {
  var mine = ++GM.asked, key = gmTimeKey(at), had = at && GM.kept.get(key);
  if (had) { gmTake(had, at); return; }
  try {
    var got = await netJson(gmUrl(at));
    if (at && key === gmTimeKey(at)) gmKeep(key, got);
    if (mine !== GM.asked || GM.at !== at) return;
    GM.failed = ''; gmTake(got, at);
    if (!at && got.renewing) { clearTimeout(GM.again); GM.again = setTimeout(function() { if (gmShown() && !GM.at) gmRead(null); }, 2500); }
  } catch (e) { if (mine === GM.asked) { GM.failed = 'The map could not be read just now. This tries again by itself.'; gmSay(); } }
}
function gmTake(got, at) {
  var first = !GM.data; GM.data = got; if (!at) { if (GM.live && GM.live.since !== got.since) GM.kept.clear(); GM.live = got; gmTimeRow(); } if (GM.inside || gmTied()) return;
  if (!GM.places || !at) GM.places = gmPlacesKept(got.projects, got.systems, got.forks);
  else { var missing = got.projects.some(function(p) { return !GM.places['p:' + p.name]; }); if (missing) GM.places = Object.assign({}, gmPlaces(got.projects, got.systems, gmStore(GM_PLACES) || {}, got.forks), GM.places); }
  var some = typeof mpOnly === 'function' ? mpOnly(got) : got, open = GM.quietOpen || some !== got;   // chosen by name: then it is drawn
  var now = at && GM.live ? (typeof mpOnly === 'function' ? mpOnly(GM.live) : GM.live) : some, b = gmBuild(open ? some : gmUnquiet(some), gmSpread(now, GM.places), now === some ? null : open ? now : gmUnquiet(now)); GM.nodes = b.nodes; GM.by = b.by; GM.lines = b.lines; GM.quiet = b.quiet; GM.hearing = null;
  if (GM.hover) GM.hover = GM.by[GM.hover.id] || null;
  if (GM.into && !GM.by[GM.into]) GM.into = '';
  if (first || !GM.view || (GM.refit && !at && !GM.into)) gmFit(true); if (!at) GM.refit = false;   // more people may stand at the edge of a longer time
  gmBar(); gmSay(); gmDraw();
}

// ── The page around it ──────────────────────────────────────────────────────
function gmPage() { return gmTab() ? '*' : typeof TALK !== 'undefined' && !(typeof CREW !== 'undefined' && CREW.who) ? TALK.project || '' : ''; }
// The project on whose own page the map was chosen (table.js keeps the choice): the picture then starts inside it and stays there.
function gmOwn() { var p = gmPage(); return p && p !== '*' && gmWide() && typeof tbView === 'function' && tbView() === 'map' ? p : ''; }
function gmHere() { return gmPage() === '*' || !!gmOwn(); }
function gmWide() { return !(window.matchMedia && matchMedia('(max-width: 720px)').matches); }
function gmShown() { return (gmTab() || GM.on === true || !!gmOwn()) && !!document.getElementById('gm-stage') && !document.hidden && gmHere() && (gmTab() || typeof ACTIVE_SURFACE === 'undefined' || ACTIVE_SURFACE === 'conversations'); }
function globalmapSync() {
  if (GM.on === null) GM.on = false;   // Agents never starts on the picture: the Map place chooses it (mapGlobal)
  if (typeof mpSync === 'function') mpSync();
  var chat = document.querySelector('.talk.crew .talk-chat'); if (!chat) return;
  var page = gmPage(), bar = document.getElementById('gm-bar');
  if (page === '*' && !gmPlace()) { if (bar) bar.remove(); gmOff(chat); return; }   // Global in Agents has no bar, no table switch and no picture
  if (!page) { if (bar) { bar.remove(); gmOff(chat); } return; }
  if (!bar) { bar = document.createElement('div'); bar.id = 'gm-bar'; bar.className = 'gm-bar'; var head = document.getElementById('mp-head'); if (head) head.after(bar); else chat.prepend(bar); GM.barred = ''; }
  var show = page === '*' ? (GM.on || gmTab()) : !!gmOwn(), stage = document.getElementById('gm-stage');
  if (stage && (!show || GM.page !== page)) { gmOff(chat); stage = null; }   // another page has a picture of its own
  if (show && !stage) { gmOn(chat); if (gmTab()) mpPlace(); }
  gmBar();
}
// The project whose inside the map shows, for the head above, which is drawn again when that changes.
function gmProject() { return !gmTab() && GM.on && gmPage() === '*' ? IM.name : ''; }
function gmHead() { if (gmTab()) mpHead(); else if (typeof talkPaintFrame === 'function') talkPaintFrame(); }
function gmPick(map) { if (typeof MP !== 'undefined' && MP.dots && ACTIVE_SURFACE === 'browse') { mpUndot(); if (map) return mapGlobal(); GM.on = false; gmStore(GM_VIEW, 'table'); return switchSurface('conversations').then(function() { if (TALK.project !== '*' || CREW.who) talkOpenProject('*', false); }); } GM.on = map; gmStore(GM_VIEW, map ? 'map' : 'table'); globalmapSync(); gmHead(); if (!map && typeof overviewPaint === 'function') overviewPaint(); }
function gmOff(chat) { chat.classList.remove('gm-shown'); var s = document.getElementById('gm'); if (s) s.remove(); if (GM.ro) GM.ro.disconnect(); clearInterval(GM.timer); clearTimeout(GM.again); cancelAnimationFrame(GM.move); cancelAnimationFrame(GM.frame); GM.frame = 0; GM.hover = null; GM.view = null; GM.said = null; GM.point = ''; imLeave(); }
function gmOn(chat) {
  chat.classList.add('gm-shown');
  var box = document.createElement('div'); box.id = 'gm'; box.className = 'gm';
  box.innerHTML = '<div id="gm-stage" class="gm-stage"><canvas id="gm-canvas" tabindex="0" role="application" aria-label="Map. The arrow keys go to the next thing in that direction, Enter opens it, plus and minus change the size, Escape goes one step back. The same things follow as a list."></canvas><div id="gm-tip" class="gm-tip" hidden></div><p id="gm-note" class="gm-note" role="status"></p><p id="gm-apart" class="gm-apart"></p><div id="gm-card" class="gm-card" hidden></div><ul id="gm-hear" class="gm-hear"></ul><p id="gm-voice" class="gm-hear" role="status"></p></div><div class="gm-time" id="gm-time"></div>';
  chat.append(box); GM.at = null; GM.into = ''; GM.who = ''; GM.inks = null; GM.page = gmPage();
  gmHands(document.getElementById('gm-canvas'));
  var own = gmOwn(); GM.nodes = []; GM.lines = []; GM.by = {}; if (own) imEnter(own, null);   // nothing of the picture before
  GM.timed = null; gmTimeRow(); if (gmWords()) mpFindSoon(0);
  GM.ro = new ResizeObserver(function() { if (typeof MP !== 'undefined' && MP.still) { MP.still = false; gmDraw(); return; } if (GM.inside || (GM.data && !gmOwn())) { if (gmTab() && !GM.inside && !gmTied()) gmTake(GM.data, GM.at); gmFit(true); gmDraw(); } }); GM.ro.observe(document.getElementById('gm-stage'));
  if (GM.live && !own) gmTake(GM.live, null); else gmSay();   // what was read before stands at once, and is read again
  if (!own) gmRead(null); clearInterval(GM.timer); GM.timer = setInterval(function() { if (!gmShown() || gmTied()) return; if (IM.name) imRead(); else if (!GM.at && !gmOwn()) gmRead(null); }, 15000);
}
// The slider, for the days that are chosen beside it: of all projects, or of the one that is looked into.
function gmTimeRow() {
  var row = document.getElementById('gm-time'); if (row) row.hidden = gmTied();   // ties are as they are now
  var inside = !!IM.name, hours = inside ? imHours() : gmSteps(), from = !inside && GM.live ? gmDate(Date.parse(GM.live.since)) : '', key = inside + '|' + (inside ? IM.days : gmDays() + from) + '|' + hours + '|' + (inside ? IM.name + '|' + (IM.data && IM.data.ended) + imWider() : ''); if (!row) return; if (GM.timed === key) return; GM.timed = key;
  var held = row.contains(document.activeElement) && document.activeElement.dataset.id, at = inside ? null : GM.at;
  row.innerHTML = '<div class="gm-seg" role="group" aria-label="How far back">' + (inside ? IM_SPANS : GM_SPANS).map(function(d) { return '<button type="button" data-gm="days" data-id="' + d + '" aria-pressed="' + (inside ? d === IM.days && !imWider() : d === gmDays()) + '">' + (d === 0 ? 'All' : d === 1 ? '1 day' : d + ' days') + '</button>'; }).join('') + '</div>' + (inside ? '' : '<span id="gm-from">' + gmText(from) + '</span>') +
    '<input type="range" id="gm-range" min="0" max="' + hours + '" step="1" value="' + hours + '" aria-label="Time"><output id="gm-when" for="gm-range">Now</output><button type="button" id="gm-now" class="gm-chip" data-gm="now" hidden>Back to now</button>';
  var r = document.getElementById('gm-range'); r.oninput = function() { gmTime(hours - Number(r.value)); }; if (!inside) r.onpointerdown = r.onfocus = gmDaysAhead;
  gmWhen(null);
  if (at) { r.value = hours - gmStepOf(at); gmWhen(at); }
  if (held) row.querySelectorAll('[data-id]').forEach(function(b) { if (b.dataset.id === held) b.focus({ preventScroll: true }); });
}
function gmWhen(at) {
  var rests = !at && GM.inside && IM.data && IM.data.ended;   // nothing came after that day
  document.getElementById('gm-when').textContent = at && !GM.inside && gmUnit() === GM_DAY ? gmDate(at - 1) : at ? new Date(at).toLocaleString([], { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : rests ? imDate(rests) : 'Now';
  document.getElementById('gm-now').hidden = !at;
}
function gmTime(hoursAgo) {
  if (GM.inside) { imTime(hoursAgo); gmWhen(IM.at); return; } if (gmOwn()) return;
  GM.at = gmStepAt(hoursAgo);
  gmWhen(GM.at);
  clearTimeout(GM.wait); if (!GM.at && GM.live) gmTake(GM.live, null);
  if (GM.at && GM.kept.has(gmTimeKey(GM.at))) { gmRead(GM.at); return; }
  GM.wait = setTimeout(function() { gmRead(GM.at); }, 60);
}
function gmNode() { return GM.into ? GM.by[GM.into] : null; }
// The ways Global is shown: one row, also above the drawing of every dot.
function gmWays(which) {
  return '<div class="gm-seg" role="group" aria-label="How Global is shown">' + [['table', 'Table'], ['map', 'Map']].map(function(w) { return '<button type="button" data-gm="' + w[0] + '" aria-pressed="' + (w[0] === which) + '">' + w[1] + '</button>'; }).join('') + '</div>';
}
function gmBar() {
  var bar = document.getElementById('gm-bar'); if (!bar) return;
  var all = gmPage() === '*', own = gmOwn(), view = all ? '' : own ? 'map' : tbProjectTable() ? 'table' : 'chat', map = all ? !!(GM.on || gmTab()) : !!own, chip = function(g) { return '<button type="button" class="gm-chip" data-gm="group" data-id="' + gmText(g.key) + '" aria-pressed="' + (GM.group === g.key) + '" title="' + gmText(g.name + ', ' + gmCount(g.n)) + '">' + gmText(g.name) + '<i>' + gmCount(g.n) + '</i></button>' + (GM.group === g.key ? gmKindsHtml(gmKinds(g.key)) : ''); };
  var html = ''; bar.classList.toggle('gm-all', all);   // on a phone only Global has this bar
  if (gmTied()) html = '<div class="gm-chips"></div>';
  else if (own ? GM.inside : map && GM.data) {
    html = '<div class="gm-chips" role="group" aria-label="Show only">' + gmGroups().map(chip).join('') + '</div>';
  } else if (own || view === 'chat' || msgsIs()) html = '<div class="gm-chips"></div>';
  else html = '<div class="gm-chips" role="group" aria-label="Show only">' + (typeof tbGroups === 'function' ? tbGroups() : []).map(function(g) { return chip({ key: g.key, name: g.name, n: g.count }); }).join('') + '</div>';
  if (gmTab()) mpHead(); html += (map && !gmTab() && typeof mpNarrowHtml === 'function' ? mpNarrowHtml() : '') + (view ? (typeof tbSystem === 'function' && tbSystem() ? '' : tbSwitch(view)) : gmWays(msgsIs() ? 'messages' : map ? 'map' : 'table'));
  if (!view && typeof msgsPreload === 'function') msgsPreload();
  if (typeof imSoon === 'function') imSoon(view && view !== 'map' && gmWide() ? gmPage() : '');
  if (GM.barred === html && bar.innerHTML) return;
  var had = bar.contains(document.activeElement) && document.activeElement.dataset, name = function(d) { return (d.gm || d.tb) + '/' + (d.id || d.v || ''); }, key = had && name(had);
  bar.innerHTML = html; GM.barred = html;
  if (key) bar.querySelectorAll('button').forEach(function(b) { if (name(b.dataset) === key) b.focus({ preventScroll: true }); });
}
// The kinds of the pressed group stand beside it, so that one of them alone can be looked at. A group of one kind needs none.
function gmKinds(key) {
  if (GM.inside) { var n = imCounts(); return IM.data.kinds.filter(function(k) { return k.group === key && n[k.type]; }).map(function(k) { return { type: k.type, name: k.name, n: n[k.type] }; }).sort(function(a, b) { return b.n - a.n; }); }
  var g = ((gmTab() ? (MP.kinds || {}).groups : typeof tbGroups === 'function' ? tbGroups() : null) || []).find(function(x) { return x.key === key; });
  var some = GM.data && (gmTab() || GM.on) ? gmSome() : null; return g ? g.kinds.map(function(k) { return { type: k.type, name: k.name, n: some ? some.reduce(function(s, p) { return s + gmShare(p, [k.type]).n; }, 0) : k.count }; }).filter(function(k) { return k.n; }) : [];
}
// Kinds that are seldom used stand together under their number; a press shows each with its own.
function gmSeldom(kinds) {
  var all = kinds.reduce(function(s, k) { return s + k.n; }, 0), few = kinds.slice().sort(function(a, b) { return b.n - a.n; }).slice(2).filter(function(k) { return k.n < all * 0.08 && k.type !== GM.kind; });
  return few.length > 1 ? few : [];
}
function gmKindsHtml(kinds) {
  if (kinds.length < 2) return '';
  var few = GM.seldom === GM.group ? [] : gmSeldom(kinds), n = few.reduce(function(s, k) { return s + k.n; }, 0);
  return '<span class="gm-kinds" role="group" aria-label="Only one kind">' + kinds.filter(function(k) { return few.indexOf(k) < 0; }).map(function(k) { return '<button type="button" class="gm-chip" data-gm="kind" data-id="' + gmText(k.type) + '" aria-pressed="' + (GM.kind === k.type) + '">' + gmText(k.name) + '<i>' + gmCount(k.n) + '</i></button>'; }).join('') +
    (few.length ? '<button type="button" class="gm-chip" data-gm="seldom" title="' + gmText(few.map(function(k) { return k.name; }).join(', ')) + '">' + few.length + ' seldom used kinds<i>' + gmCount(n) + '</i></button>' : '') + '</span>';
}
// Inside a system, or with projects chosen, only those are counted: null when it is everything.
function gmSome() { var n = gmNode(); return n && n.t === 'f' ? n.all.map(function(x) { return x.p; }) : gmTab() && mpChosen().length ? GM.nodes.filter(function(x) { return x.t === 'p' || x.t === 'q'; }).map(function(x) { return x.p; }) : null; }
// The groups with how many things each holds now: of everything, of a system, or of what is drawn of one project.
function gmGroups() {
  if (!GM.inside) {
    var some = gmSome(); return !some ? GM.data.groups || [] : (GM.data.groups || []).map(function(g) { return Object.assign({}, g, { n: some.reduce(function(s, p) { return s + gmShare(p, g.kinds || []).n; }, 0) }); }).filter(function(g) { return g.n || GM.group === g.key; });
  }
  var n = {}; IM.shown.forEach(function(t) { n[t.kind.group] = (n[t.kind.group] || 0) + 1; }); n.people = IM.agents.filter(function(a) { return !a.stands; }).length;
  return IM.data.groups.filter(function(g) { return n[g.key] || GM.group === g.key; }).map(function(g) { return { key: g.key, name: g.name, n: n[g.key] || 0 }; });
}
function gmState(s) { return typeof markWords === 'function' && s ? markWords({ state: s, open: true }) : 'Not here now'; }
function gmAgo(at) { return at && typeof homeAgo === 'function' ? homeAgo(at, typeof netNow === 'function' ? netNow() : Date.now()) : ''; }
function gmTipHtml(n) {
  if (n.t === 'k') return tieTipHtml(n);
  if (n.t === 'i') return imTipHtml(n); if (n.mine) return imAgentHtml(n);
  if (n.line) { var l = n.line; return '<b>' + gmText(l.a.name) + ' and ' + gmText(l.b.name) + '</b><span>' + gmMany(l.n, 'message') + gmSpan() + ', the last ' + gmText(gmAgo(l.last)) + '</span>'; }
  if (n.t === 'p' || n.t === 'q') {
    var f = gmFilter(), g = f.group && GM.data.groups.find(function(x) { return x.key === f.group; }), part = g && n.p.kinds ? gmCount(gmShare(n.p, f.kinds).n) + ' in ' + g.name + ' of ' : '';
    return '<b>' + gmText(n.name) + '</b><span>' + part + gmMany(n.p.things, 'thing') + ', ' + gmCount(n.p.new) + ' of them new' + gmSpan() + (n.p.last ? '. Last moved ' + gmText(gmAgo(n.p.last)) : '') + '</span>' + (GM.data.forks || []).filter(function(f) { return f[0] === n.name || f[1] === n.name; }).map(function(f) { return '<span>' + (f[0] === n.name ? 'Grew out of ' + gmText(f[1]) : gmText(f[0]) + ' grew out of it') + '</span>'; }).join('') + (n.homes.length > 1 ? '<span>Led by ' + n.homes.map(function(h) { return gmText(h.name); }).join(' and ') + '</span>' : '');
  }
  if (n.t === 'f') return '<b>' + gmText(n.name) + '</b><span>A system of ' + gmMany(n.all.length, 'project') + ': ' + n.all.map(function(p) { return gmText(p.name); }).join(', ') + '</span>';
  if (n.t === 'y') return '<b>You</b><span>' + gmMany(GM.lines.filter(function(l) { return l.a === n || l.b === n; }).length, 'agent') + ' wrote with you' + gmSpan() + '</span>';
  var row = n.a.session && typeof talkSessions === 'function' ? talkSessions().find(function(s) { return s.id === n.a.session; }) : null;
  return '<b>' + gmText(n.name) + '</b><span>' + (GM.at ? '' : gmState(n.a.state)) + (n.a.project ? (GM.at ? '' : ', ') + gmText(n.a.project) : '') + '</span>' + (!GM.at && row && row.says ? '<span>' + gmText((row.says.before ? row.says.before + ' ' : '') + row.says.words) + '</span>' : '');
}
// What belongs to no project has no place in the picture: how many there are is said.
var GM_APART = { unfiled: ' in no project', upkeep: ' from background jobs' };
// The projects that are not drawn at first: retired, or with fewer than ten pieces of work.
function gmQuietWords(n) { return gmMany(n, 'project') + ' with little or no work'; }
function gmApart(d) {
  var a = d.unfiled && d.unfiled.things, b = d.upkeep && d.upkeep.things, said = (a ? [gmMany(a, 'thing') + GM_APART.unfiled] : []).concat(b ? [gmMany(b, 'thing') + GM_APART.upkeep] : []);
  return said.length ? 'Not drawn: ' + said.join(' and ') + '.' : '';
}
// The line under the picture: the quiet projects, opened by a press, and what is not drawn, which a press shows in the table.
function gmApartHtml(d) {
  var one = function(what, n) { return n ? ['<button type="button" class="gm-word" data-gm="apart" data-id="' + what + '" title="Show them in the table">' + gmText(gmMany(n, 'thing') + GM_APART[what]) + '</button>'] : []; };
  var said = one('unfiled', d.unfiled && d.unfiled.things).concat(one('upkeep', d.upkeep && d.upkeep.things)), q = (d.quiet || []).length;
  return (q ? '<button type="button" class="gm-word" data-gm="quiet" aria-expanded="' + !!GM.quietOpen + '">' + gmQuietWords(q) + '</button>' : '') + (said.length ? '<span>Not drawn: ' + said.join(' and ') + '</span>' : '');
}
// What the picture says beside itself: that it is being read, and what stands under the project one stepped into.
function gmSay() {
  var note = document.getElementById('gm-note'), card = document.getElementById('gm-card'); if (!note) return;
  var said = IM.name ? '' : GM.failed || (GM.data ? '' : 'Reading the map…'); if (note.textContent !== said) note.textContent = said;
  var apart = document.getElementById('gm-apart'), left = gmTied() ? '' : (gmWords() ? '<span>' + gmText(mpFoundWords()) + '</span>' : '') + (IM.name || GM.into || !GM.data || (typeof mpChosen === 'function' && mpChosen().length) ? '' : gmApartHtml(GM.data)); left = left.trim(); if (GM.under !== left || (left && !apart.firstChild)) { GM.under = left; apart.innerHTML = left; }
  // a long list is written once the picture has come to rest
  clearTimeout(GM.hearAt); if (GM.nodes.length > 1000) GM.hearAt = setTimeout(gmHear, 500); else gmHear();
  var n = gmNode(), html = '';
  if (gmTied()) html = '';
  else if (IM.name) html = imCardHtml();
  else if (n) {
    var things = n.p || n.f.centre || null, groups = n.p && n.p.kinds ? GM.data.groups.map(function(g) { return { name: g.name, n: gmShare(n.p, g.kinds).n }; }).filter(function(g) { return g.n; }) : [];
    html = (gmTab() ? '' : '<div class="gm-path"><button type="button" class="gm-word" data-gm="out">Global</button>' + (n.homes || []).slice(0, 1).map(function(h) { return '<span aria-hidden="true">/</span><button type="button" class="gm-word" data-gm="into" data-id="' + gmText(h.id) + '">' + gmText(h.name) + '</button>'; }).join('') + '<span aria-hidden="true">/</span><b>' + gmText(n.name) + '</b></div>') +
      (n.t === 'f' ? '<p>' + gmMany(n.all.length, 'project') + ' led from one place, ' + gmMany(n.all.reduce(function(s, p) { return s + p.p.things; }, 0), 'thing') + '</p>' : '<p>' + gmMany(things.things, 'thing') + ', ' + gmCount(things.new) + ' new' + gmText(gmSpan()) + '</p>') +
      (n.t === 'f' ? '<div class="gm-list">' + n.all.slice().sort(function(a, b) { return b.p.things - a.p.things; }).map(function(p) { return '<button type="button" class="gm-row" data-gm="into" data-id="' + gmText(p.id) + '"><span>' + gmText(p.name) + '</span><i>' + gmCount(p.p.things) + '</i></button>'; }).join('') + '</div>' : '') +
      (groups.length ? '<dl>' + groups.map(function(g) { return '<div><dt>' + gmText(g.name) + '</dt><dd>' + gmCount(g.n) + '</dd></div>'; }).join('') + '</dl>' : '') +
      (n.t === 'f' ? '' : '<button type="button" class="gm-open" data-gm="open" data-id="' + gmText(n.name) + '">Open ' + gmText(n.name) + '</button>');
  }
  if (GM.said === html) return; GM.said = html; card.hidden = !html; card.innerHTML = html;
}
// The same things as a list, for who does not see the picture.
function gmHear(open) {
  var list = document.getElementById('gm-hear'); if (!list || (IM.name && !IM.data)) return;
  if (gmTied()) { if (GM.hearing !== TIE.ref) { GM.hearing = TIE.ref; list.innerHTML = tieHearHtml(); } return; }
  if (open !== undefined) { GM.heard = GM.heard === open ? '' : open; GM.hearing = null; } if (GM.hearing === (IM.name || '*')) return; GM.hearing = IM.name || '*';
  if (list.contains(document.activeElement) && open === undefined) return;   // somebody is reading it: it stays as it is
  list.innerHTML = IM.name ? imHearHtml(GM.heard) : GM.nodes.filter(function(n) { return !n.led && n.t !== 'y' && !n.gone; }).map(function(n) {
    var words = n.t === 'a' ? n.name + ', ' + gmState(n.a.state) + (n.a.project ? ', ' + n.a.project : '') : n.t === 'f' ? n.name + ', a system of ' + gmMany(n.all.length, 'project') : n.name + ', ' + gmMany(n.p.things, 'thing') + ', ' + gmCount(n.p.new) + ' new' + (n.t === 'q' ? ', quiet' : '');
    return '<li>' + (n.t === 'a' && !n.a.session ? gmText(words) : '<button type="button" tabindex="-1" data-gm="' + (n.t === 'a' ? 'talk' : 'into') + '" data-id="' + gmText(n.t === 'a' ? n.a.session : n.id) + '">' + gmText(words) + '</button>') + '</li>';
  }).join('');
  if (open) { var b = Array.from(list.querySelectorAll('[data-gm="hear"]')).find(function(e) { return e.dataset.id === open; }); if (b) b.focus({ preventScroll: true }); }
}

// ── Looking ─────────────────────────────────────────────────────────────────
function gmBox(list, space) { var a = 1e9, b = -1e9, c = 1e9, d = -1e9; list.forEach(function(n) { var r = n.r + (n.t === 'a' || n.t === 'q' ? 4 : 26); a = Math.min(a, n.x - r); b = Math.max(b, n.x + r); c = Math.min(c, n.y - r); d = Math.max(d, n.y + r); }); return [a - space, b + space, c - space, d + space]; }
function gmGoal() {
  var el = document.getElementById('gm-stage'), w = el.clientWidth, h = el.clientHeight, n = GM.inside || gmTied() ? null : gmNode(), list = !n ? GM.nodes : n.t === 'f' ? [n].concat(n.all, GM.nodes.filter(function(a) { return a.home && (a.home === n || n.all.indexOf(a.home) >= 0); })) : [n].concat(GM.nodes.filter(function(a) { return a.home === n; }), n.homes || []);
  if (!list.length || !w) return { z: 1, x: w / 2, y: h / 2 };
  // beside the card, or below it where the middle is narrow; never under it
  var card = document.getElementById('gm-card'), has = !gmTied() && (n || GM.inside), side = has && w > GM_FLAT ? 254 : 0, top = has && !side && card && !card.hidden ? card.offsetHeight + 14 : 0; w -= side + (gmTab() ? mpSideWidth() : 0); var foot = document.getElementById('gm-apart'); h -= top + (GM.inside ? 0 : Math.max(gmWide() || n ? 26 : 100, foot ? foot.offsetHeight : 0));   // the line of what is not drawn stands under the picture
  if (gmTied()) { tiePlace(w, h); if (TIE.space.one) return { z: 1, x: 28, y: 44 }; var ys = TIE.nodes.concat(TIE.heads).map(function(t) { return t.y; }), lo = Math.min.apply(null, ys.concat(-60)) - 34, hi = Math.max.apply(null, ys.concat(110)) + 34, tz = Math.max(0.55, Math.min(1, h / (hi - lo))); return { z: tz, x: w / 2, y: h / 2 - (lo + hi) / 2 * tz }; }
  if (GM.inside) list = IM.agents.map(function(a) { return { t: 'a', x: a.x, y: a.y, r: a.reach }; });
  var b = gmBox(list, n ? 50 : 16), z = Math.min(GM.inside ? 1.5 : n ? 2.6 : 1.8, w / (b[1] - b[0]), h / (b[3] - b[2]));
  return { z: z, x: side + w / 2 - (b[0] + b[1]) / 2 * z, y: top + h / 2 - (b[2] + b[3]) / 2 * z };
}
function gmFit(now) { gmGlide(gmGoal(), now); }
function gmGlide(to, now) {
  var from = GM.view; cancelAnimationFrame(GM.move);
  if (now || !from || (window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches)) { GM.view = to; gmDraw(); return; }
  var start = performance.now(), run = function(t) {
    var u = Math.min(1, Math.max(0, (t - start) / 420)), e = u < 0.5 ? 4 * u * u * u : 1 - Math.pow(2 - 2 * u, 3) / 2, z = Math.exp(Math.log(from.z) + (Math.log(to.z) - Math.log(from.z)) * e), el = document.getElementById('gm-stage'); if (!el) return;
    var cx = el.clientWidth / 2, cy = el.clientHeight / 2, k = Math.abs(to.z - from.z) < 1e-6 ? e : (1 / from.z - 1 / z) / (1 / from.z - 1 / to.z);   // the middle travels with the size, so nothing swings past
    var wx = (cx - from.x) / from.z + ((cx - to.x) / to.z - (cx - from.x) / from.z) * k, wy = (cy - from.y) / from.z + ((cy - to.y) / to.z - (cy - from.y) / from.z) * k;
    GM.view = u < 1 ? { z: z, x: cx - wx * z, y: cy - wy * z } : to; gmMoving(); gmPaint(); if (u < 1) GM.move = requestAnimationFrame(run);
  };
  GM.move = requestAnimationFrame(run);
}
// One step in: to a system, to a project from the inside; and out again to all of them.
function gmInto(id) {
  if (gmOwn()) { if (!id) tbSetView(tbBefore()); return; }
  var was = IM.name && GM.into; if (gmTab()) { mpSideClose(); tieLeave(); }
  if (GM.inside) { gmGhost(false); imLeave(); gmHover(null); GM.data = GM.at ? GM.kept.get(GM.at) || GM.data : GM.live || GM.data; gmTake(GM.data, GM.at); GM.into = was; GM.view = gmGoal(); } else if (IM.name) imLeave();
  if (id && !GM.by[id] && !GM.quietOpen && GM.data && GM.data.quiet.some(function(p) { return 'p:' + p.name === id; })) { GM.quietOpen = true; gmTake(GM.data, GM.at); }
  GM.into = id && GM.by[id] ? id : ''; var n = gmNode();
  if (n && n.t !== 'f') imEnter(n.name, n.homes && n.homes[0]);   // the picture comes nearer while the inside is read
  gmTimeRow(); gmBar(); gmSay(); if (!GM.inside) gmFit(false);
  gmHead();
}
// While the picture moves it is made of what is drawn already; it is drawn sharp when it rests.
/* From one picture to the next: what stood there goes on growing (one step in) or shrinking (one out) and fades, while the next
 * comes up under it. Nothing is drawn twice for it: it is the canvas as it was. */
function gmGhost(inward) {
  var c = document.getElementById('gm-canvas'); if (!c || !c.width || !GM.view || (window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches)) return;
  var s = document.createElement('canvas'); s.width = c.width; s.height = c.height; s.getContext('2d').drawImage(c, 0, 0); GM.ghost = { c: s, at: performance.now(), way: inward ? 1 : -1 }; gmDraw();
}
function gmGhostPaint(x, w, h) {
  var g = GM.ghost; if (!g) return; var u = (performance.now() - g.at) / 340; if (u >= 1) { GM.ghost = null; return; }
  var e = 1 - Math.pow(1 - Math.max(0, u), 2), z = g.way > 0 ? 1 + e * 0.9 : 1 - e * 0.4; x.globalAlpha = 1 - e; x.drawImage(g.c, w / 2 - w * z / 2, h / 2 - h * z / 2, w * z, h * z); x.globalAlpha = 1; gmDraw();
}
function gmMoving() { GM.moving = true; clearTimeout(GM.rest); GM.rest = setTimeout(function() { GM.moving = false; gmDraw(); }, 140); }
function gmDraw() { if (!GM.frame) GM.frame = requestAnimationFrame(function() { GM.frame = 0; gmPaint(); }); }

// ── Drawing ─────────────────────────────────────────────────────────────────
function gmInks() {
  if (GM.inks) return GM.inks;
  var s = getComputedStyle(document.documentElement), v = function(n) { return s.getPropertyValue(n).trim(); };
  GM.sprites = {}; GM.ground = null; GM.wide = {}; if (typeof IM !== 'undefined') IM.rgb = null;
  return (GM.inks = { bg: v('--bg'), text: v('--text'), muted: v('--muted'), blue: v('--blue'), purple: v('--purple'), green: v('--green'), amber: v('--amber'), ink: v('--ink-rgb'), font: v('--font-sans') || 'sans-serif' });
}
// A cloud is drawn once and then only put in place: the dust of a large one is some four hundred points.
function gmCloud(n, C, live, part) {
  var step = part == null ? -1 : Math.ceil(part * 20), size = Math.min(3, Math.max(1, Math.ceil((GM.view.z * (window.devicePixelRatio || 1)) * 1.01))), about = [n.id, Math.round(n.r), live, step].join('|'), key = about + '|' + size, had = GM.sprites[key] || (GM.moving && GM.sprites[about]); if (had) return had;
  var R = n.r * 1.7, c = document.createElement('canvas'), x; c.width = c.height = Math.ceil(R * 2 * size); x = c.getContext('2d'); x.scale(size, size); x.translate(R, R);
  var col = live ? C.blue : 'rgb(' + C.ink + ')', g = x.createRadialGradient(0, 0, 0, 0, 0, R), dice = gmDice(n.name), many = Math.min(420, 36 + n.p.things / 45 | 0), lit = step < 0 ? many : step === 0 ? 0 : Math.max(1, Math.round(many * part));
  g.addColorStop(0, col); g.addColorStop(1, 'transparent'); x.globalAlpha = 0.3 * (step < 0 ? 1 : 0.35 + 0.65 * Math.min(1, part * 2)); x.fillStyle = g; x.beginPath(); x.arc(0, 0, R, 0, 7); x.fill(); x.fillStyle = col;
  for (var i = 0; i < many; i++) { var a = dice() * 6.283, q = Math.sqrt(dice()), s = dice(); x.globalAlpha = (0.25 + s * 0.6) * (i < lit ? 1 : 0.22); x.beginPath(); x.arc(Math.cos(a) * q * n.r, Math.sin(a) * q * n.r, 0.7 + s * 0.8, 0, 7); x.fill(); }
  if (Object.keys(GM.sprites).length > 260) GM.sprites = {};
  return (GM.sprites[key] = GM.sprites[about] = c);
}
// A system's ground: one soft patch under all of its projects, drawn small and shown large, so it has no edge.
function gmGround(C) {
  var fams = GM.nodes.filter(function(n) { return n.t === 'f' && n.all.length; }), key = fams.map(function(f) { return f.id + f.all.map(function(p) { return p.name + Math.round(p.r); }); }).join(';'); if (GM.ground && GM.ground.key === key) return GM.ground.list;
  var list = fams.map(function(f) {
    var b = gmBox(f.all.concat(f), 90), s = 0.1, c = document.createElement('canvas'), x; c.width = Math.ceil((b[1] - b[0]) * s); c.height = Math.ceil((b[3] - b[2]) * s); x = c.getContext('2d'); x.scale(s, s); x.translate(-b[0], -b[2]); x.strokeStyle = x.fillStyle = 'rgb(' + C.ink + ')'; x.lineCap = 'round';
    var soft = document.createElement('canvas'), y; soft.width = c.width; soft.height = c.height; y = soft.getContext('2d');
    f.all.forEach(function(p) { x.beginPath(); x.arc(p.x, p.y, p.r + 26, 0, 7); x.fill(); x.lineWidth = Math.min(p.r + 26, 60); x.beginPath(); x.moveTo(f.x, f.y); x.lineTo(p.x, p.y); x.stroke(); });
    x.beginPath(); x.arc(f.x, f.y, 52, 0, 7); x.fill();
    y.globalAlpha = 1 / 24; for (var i = 0; i < 24; i++) { var w = i * 2.39996, d = 3.4 * Math.sqrt(i / 24); y.drawImage(c, Math.cos(w) * d, Math.sin(w) * d); }
    return { c: soft, b: b, f: f };
  });
  GM.ground = { key: key, list: list }; return list;
}
function gmWidth(x, words, font) { var k = font + words, w = GM.wide[k]; if (w == null) { x.font = font; w = GM.wide[k] = x.measureText(words).width; } return w; }
function gmPaint() {
  var c = document.getElementById('gm-canvas'); if (!c || !GM.view || !(GM.inside || (GM.data && !gmOwn()))) return;
  var x = c.getContext('2d'), d = window.devicePixelRatio || 1, w = c.clientWidth, h = c.clientHeight, C = gmInks(), V = GM.view, z = V.z, f = gmFilter(), H = GM.hover, X = function(n) { return n.x * z + V.x; }, Y = function(n) { return n.y * z + V.y; };
  if (!w) return; if (c.width !== Math.round(w * d) || c.height !== Math.round(h * d)) { c.width = Math.round(w * d); c.height = Math.round(h * d); }
  x.setTransform(d, 0, 0, d, 0, 0); x.clearRect(0, 0, w, h); x.imageSmoothingQuality = GM.moving ? 'low' : 'high';
  if (gmTied()) { tiePaint(x, C, V, w, h); x.globalAlpha = 1; gmGhostPaint(x, w, h); return; }
  if (GM.inside) { imPaint(x, C, V, w, h, f); x.globalAlpha = 1; gmGhostPaint(x, w, h); return; }
  var ink = function(a) { return 'rgb(' + C.ink + ' / ' + a + ')'; }, dim = 0.18;
  gmGround(C).forEach(function(g) { x.globalAlpha = 0.1 * (gmQuiet(g.f, f) ? 0.4 : 1); x.drawImage(g.c, g.b[0] * z + V.x, g.b[2] * z + V.y, (g.b[1] - g.b[0]) * z, (g.b[3] - g.b[2]) * z); });
  GM.nodes.forEach(function(n) {
    if (n.t !== 'p') return; var R = n.r * 1.7 * z; if (X(n) + R < 0 || X(n) - R > w || Y(n) + R < 0 || Y(n) - R > h) return;
    var lit = gmLit(n, f); x.globalAlpha = Math.max(0.2, 1 - n.age / 9) * (lit ? 1 : 0.25) * (gmApartFrom(n) ? 0.12 : 1); x.drawImage(gmCloud(n, C, n.age < 1, f.group && !f.q && f.group !== 'people' && f.group !== 'messages' ? gmShare(n.p, f.kinds).part : null), X(n) - R, Y(n) - R, R * 2, R * 2);
  });
  x.globalAlpha = 1;
  GM.nodes.forEach(function(n) { if (n.t !== 'q') return; x.globalAlpha = gmLit(n, f) ? 0.55 : dim; x.fillStyle = C.muted; x.beginPath(); x.arc(X(n), Y(n), Math.max(2.5, 4 * Math.min(1, z)), 0, 7); x.fill(); });
  GM.lines.forEach(function(l) {
    var on = H && (H === l.a || H === l.b || H.line === l), lit = gmLineLit(l, f); x.globalAlpha = gmApartFrom(l.a) && gmApartFrom(l.b) ? 0.05 : gmApartFrom(l.a) || gmApartFrom(l.b) ? 0.35 : 1; x.strokeStyle = ink(on ? 0.6 : !lit ? 0.04 : f.who || f.group ? 0.42 : H && H.t === 'a' ? 0.08 : 0.17); x.lineWidth = Math.min(5, 0.8 + Math.sqrt(l.n) / 6) * Math.max(0.7, Math.min(1.4, z));
    x.beginPath(); x.moveTo(X(l.a), Y(l.a)); x.quadraticCurveTo(l.mx * z + V.x, l.my * z + V.y, X(l.b), Y(l.b)); x.stroke();
  });
  GM.nodes.forEach(function(n) {
    if (n.t !== 'a' && n.t !== 'y') return; var s = n.a.state, r = n.gone ? Math.max(2.2, 3.2 * Math.min(1.4, z)) : Math.max(5, n.r * Math.min(1.5, z)); x.globalAlpha = (gmLit(n, f) || H === n ? 1 : dim) * (gmApartFrom(n) ? 0.12 : 1);
    var col = n.t === 'y' ? C.text : s === 'working' ? C.green : s === 'awaiting' || s === 'condensing' ? C.blue : s === 'waiting' ? C.amber : C.muted;
    if (n.gone) { x.fillStyle = C.muted; x.beginPath(); x.arc(X(n), Y(n), r, 0, 7); x.fill(); return; }
    x.fillStyle = C.bg; x.beginPath(); x.arc(X(n), Y(n), r, 0, 7); x.fill(); x.strokeStyle = col; x.lineWidth = 2; x.stroke();
    if (s === 'working' || s === 'waiting' || n.t === 'y') { x.fillStyle = col; x.beginPath(); x.arc(X(n), Y(n), r * 0.5, 0, 7); x.fill(); }
    else if (s === 'condensing') { x.fillStyle = col; x.beginPath(); x.arc(X(n), Y(n), r * 0.32, 0, 7); x.fill(); }
    else if (s === 'awaiting') { x.fillStyle = col; x.beginPath(); x.arc(X(n), Y(n), r * 0.5, -Math.PI / 2, Math.PI / 2); x.fill(); }   // half full: its turn is over, its command runs
  });
  if (H && !H.line) { x.globalAlpha = 1; x.strokeStyle = C.text; x.lineWidth = 1.5; x.beginPath(); x.arc(X(H), Y(H), H.t === 'p' ? H.r * z + 4 : Math.max(8, H.r * Math.min(1.5, z) + 4), 0, 7); x.stroke(); }
  if (GM.chosen && GM.by[GM.chosen]) { var S = GM.by[GM.chosen]; x.globalAlpha = 1; x.strokeStyle = C.blue; x.lineWidth = 2; x.beginPath(); x.arc(X(S), Y(S), Math.max(8, S.r * Math.min(1.5, z) + 5), 0, 7); x.stroke(); }
  gmNames(x, C, f, w, h, X, Y, z); gmGhostPaint(x, w, h);
}
// Inside a system the others step back: they are still there, and pressed as before.
function gmApartFrom(n) { var i = gmNode(); if (!i || i.t !== 'f' || n === i || n === GM.hover) return false; var p = n.t === 'a' || n.t === 'y' ? n.home : n; return !(p && (p === i || i.all.indexOf(p) >= 0)); }
function gmQuiet(n, f) { return (f.group || f.who) && !n.all.some(function(p) { return gmLit(p, f); }); }
// Writes a name at the first of its spots that is free, and nowhere when none is (unless it must).
function gmSayer(x, C, w, h, taken) {
  taken = taken || []; var free = function(b) { return b[0] > 2 && b[2] < w - 2 && b[1] > 0 && b[3] < h && !taken.some(function(t) { return b[0] < t[2] && b[2] > t[0] && b[1] < t[3] && b[3] > t[1]; }); };
  return function(words, spots, size, col, bold, must, alpha) {
    var font = (bold ? 600 : 400) + ' ' + size + 'px ' + C.font, wd = gmWidth(x, words, font), hit = null;
    for (var i = 0; i < spots.length && !hit; i++) { var s = spots[i], left = s[2] === 'l' ? s[0] : s[2] === 'r' ? s[0] - wd : s[0] - wd / 2, b = [left - 3, s[1] - size * 0.62 - 1, left + wd + 3, s[1] + size * 0.62 + 1]; if (free(b)) hit = [left, s[1], b]; else if (must && i === spots.length - 1) { s = spots[0]; left = s[2] === 'l' ? s[0] : s[2] === 'r' ? s[0] - wd : s[0] - wd / 2; hit = [left, s[1], [left - 3, s[1] - size * 0.62 - 1, left + wd + 3, s[1] + size * 0.62 + 1]]; } }
    if (!hit) return; if (must && spots[0][0] >= 0 && spots[0][0] <= w) { var in_ = Math.max(4, Math.min(w - wd - 4, hit[0])); if (in_ !== hit[0]) hit = [in_, hit[1], [in_ - 3, hit[2][1], in_ + wd + 3, hit[2][3]]]; }   // written whole, also at the edge
    taken.push(hit[2]); x.globalAlpha = alpha; x.font = font; x.textAlign = 'left'; x.textBaseline = 'middle'; x.lineJoin = 'round'; x.lineWidth = 4; x.strokeStyle = C.bg; x.strokeText(words, hit[0], hit[1]); x.fillStyle = col; x.fillText(words, hit[0], hit[1]);
  };
}
// The names, the ones that matter most first; one that would lie on another is left out until there is space.
function gmNames(x, C, f, w, h, X, Y, z) {
  var taken = [], H = GM.hover, into = gmNode(), say = gmSayer(x, C, w, h, taken);
  var round = function(n, r) { var a = X(n), b = Y(n), l = [a - r - 5, b, 'r'], q = [a + r + 5, b, 'l'], u = [a, b - r - 10, 'c'], o = [a, b + r + 10, 'c']; return Math.abs(n.ox) > 0.6 ? (n.ox > 0 ? [q, o, u, l] : [l, o, u, q]) : n.oy < 0 ? [u, q, l, o] : [o, q, l, u]; };
  var bright = function(n) { return (gmLit(n, f) ? 1 : 0.3) * (gmApartFrom(n) ? 0.16 : 1); }, size = function(n) { return Math.max(13, Math.min(28, n.r * z * 0.34)); }, named = function(n) { var k = f.q ? mpHits(n.name) : f.kinds.length && f.group !== 'people' && f.group !== 'messages' ? gmShare(n.p, f.kinds).n : 0; return k ? n.name + ', ' + gmCount(k) : n.name; };
  GM.nodes.forEach(function(n) { if ((n.t === 'a' && !n.gone) || n.t === 'y') taken.push([X(n) - 6, Y(n) - 6, X(n) + 6, Y(n) + 6]); });
  if (H && !H.line) say(H.name, H.t === 'a' ? round(H, 7) : [[X(H), Y(H) + (H.t === 'q' ? 14 : 0), 'c']], H.t === 'p' ? size(H) : 12, C.text, true, true, 1);
  var P = GM.nodes.filter(function(n) { return n.t === 'p' && n !== H; }).sort(function(a, b) { return b.r - a.r; });
  GM.nodes.forEach(function(n) { if (n.t === 'f' && n !== H) { var up = n.led ? 20 : 0; say(n.name, [[X(n), Y(n) + up, 'c'], [X(n), Y(n) - 16 - up / 4, 'c'], [X(n), Y(n) + 16 + up, 'c']], Math.max(15, Math.min(20, 13 * z)), C.text, true, true, (gmQuiet(n, f) ? 0.3 : 1) * (gmApartFrom(n) ? 0.16 : 1)); } });
  P.filter(function(n) { return n.r * z > 34; }).forEach(function(n) { say(named(n), [[X(n), Y(n), 'c'], [X(n), Y(n) - 18, 'c'], [X(n), Y(n) + 18, 'c']], size(n), n.age < 1 ? C.blue : C.text, true, false, bright(n)); });
  GM.nodes.forEach(function(n) { if (n.t === 'y' && n !== H) say('You', round({ x: n.x, y: n.y, ox: 0, oy: 1 }, 9), 13, C.text, true, false, bright(n)); });
  GM.nodes.forEach(function(n) { if (n.t === 'a' && !n.gone && n !== H && !(n.home && n.home.led === n)) say(n.name, round(n, 7), 13, C.text, false, false, bright(n)); });
  P.filter(function(n) { return n.r * z <= 34; }).forEach(function(n) { var r = n.r * z; say(named(n), [[X(n), Y(n) + r * 0.6 + 8, 'c'], [X(n), Y(n) - r * 0.6 - 8, 'c'], [X(n), Y(n), 'c'], [X(n) + r + 4, Y(n), 'l'], [X(n) - r - 4, Y(n), 'r']], 13, n.age < 1 ? C.blue : C.muted, false, false, bright(n)); });
  if (GM.quiet) say(gmQuietWords(GM.quiet.n), [[GM.quiet.x * z + GM.view.x, GM.quiet.y * z + GM.view.y, 'l']], 12, C.muted, false, false, 1);
  if (z > 1.15 || f.who) GM.nodes.forEach(function(n) { if (n.t === 'a' && n.gone && n !== H && n.a.name && (!f.who || f.near[n.id])) say(n.name, round(n, 4), 11, C.muted, false, false, bright(n)); });
  if (z > 0.62) GM.nodes.forEach(function(n) { if (n.t === 'q' && n !== H) say(n.name, [[X(n) + 9, Y(n), 'l']], z > 0.8 ? 12 : 11, C.muted, false, false, gmApartFrom(n) ? 0.35 : 0.9); });
}

// ── Hands ───────────────────────────────────────────────────────────────────
function gmAt(px, py, thumb) {   // a thumb is wider than a small mark: the nearest one within its reach
  var V = GM.view, z = V && V.z, best = null, far = 1e9; if (!V) return null;
  GM.nodes.forEach(function(n) {
    if (n.led) return; var r = n.t === 'i' ? Math.max(6, 6 * z) : n.t === 'k' ? 14 : n.t === 'p' ? n.r * z : n.t === 'f' ? 24 : n.gone ? 5 : 11, d = Math.hypot(n.x * z + V.x - px, n.y * z + V.y - py), rank = n.t === 'p' ? 1e6 : n.t === 'f' ? 5e5 : 0;
    if (d <= (thumb && n.t !== 'p' ? Math.max(r, n.gone ? 5 : thumb) : r) && rank + d < far) { far = rank + d; best = n; }
  });
  if (!best && gmTied()) best = tieRow(px, py);
  if (GM.inside || gmTied() || (best && best.t !== 'p')) return best;
  var f = gmFilter(), near = 5, line = null;
  GM.lines.forEach(function(l) {
    if (!gmLineLit(l, f)) return; var ax = l.a.x * z + V.x, ay = l.a.y * z + V.y, bx = l.b.x * z + V.x, by = l.b.y * z + V.y, mx = l.mx * z + V.x, my = l.my * z + V.y;
    if (px < Math.min(ax, bx, mx) - 6 || px > Math.max(ax, bx, mx) + 6 || py < Math.min(ay, by, my) - 6 || py > Math.max(ay, by, my) + 6) return;
    for (var i = 1; i < 24; i++) { var u = i / 24, v = 1 - u, d = Math.hypot(v * v * ax + 2 * v * u * mx + u * u * bx - px, v * v * ay + 2 * v * u * my + u * u * by - py); if (d < near) { near = d; line = l; } }
  });
  return line ? { id: 'line', line: line, under: best } : best;   // a line that crosses a cloud can be read; a press goes to the cloud
}
function gmHover(n, px, py) {
  var tip = document.getElementById('gm-tip'), same = n === GM.hover || (n && GM.hover && n.line && n.line === GM.hover.line); if (!tip) return;
  if (!same) { GM.hover = n; tip.hidden = !n; if (n) tip.innerHTML = gmTipHtml(n); gmDraw(); gmAhead(n); }
  if (!n) return;
  var el = document.getElementById('gm-stage'), x = px + 16, y = py + 16; if (x + tip.offsetWidth > el.clientWidth - 8) x = Math.max(8, px - tip.offsetWidth - 14); if (y + tip.offsetHeight > el.clientHeight - 8) y = Math.max(8, py - tip.offsetHeight - 14);
  tip.style.transform = 'translate(' + Math.round(x) + 'px,' + Math.round(y) + 'px)';
}
// Who rests on a project is about to press it: what is inside is read meanwhile.
function gmAhead(n) { clearTimeout(GM.ahead); if (gmTied()) return; if (n && (n.t === 'p' || n.t === 'q' || (n.under && n.under.t === 'p'))) { var name = (n.under || n).name; GM.ahead = setTimeout(function() { imAhead(name); }, 90); } }
function gmPress(n) {
  gmHover(null); if (n && n.line) n = n.under;
  if (gmTied()) { tiePress(n); return; }
  if (!n && gmTab() && mpSideClose()) return;
  if (GM.inside) { if (n) imPress(n); else if (GM.who) { GM.who = ''; gmDraw(); } return; }
  if (!n) { GM.who = ''; if (GM.into) gmInto(''); else gmDraw(); gmBar(); return; }
  if (n.t === 'a') { if (n.a.session && typeof openConversation === 'function') { gmTalk(n); return; } GM.who = GM.who === n.id ? '' : n.id; gmBar(); gmDraw(); return; }   // nobody to talk to there: its lines instead
  if (n.t === 'y') { GM.who = GM.who === n.id ? '' : n.id; gmBar(); gmDraw(); return; }
  gmInto(n.id);
}
// An agent's conversation: at the side of the Map's own page, where the picture stays; else as everywhere.
function gmTalk(n) { if (gmTab()) mpTalk(n.a.session, n); else openConversation(n.a.session); }
function gmHands(c) {
  var down = null, moved = false, two = null, fingers = {}, at = function(e) { var r = c.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  var pair = function() { var k = Object.keys(fingers), a = fingers[k[0]], b = fingers[k[1]]; return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, Math.max(1, Math.hypot(a[0] - b[0], a[1] - b[1]))]; };   // two fingers: their middle and how far apart
  var lift = function(e) { delete fingers[e.pointerId]; if (two && Object.keys(fingers).length < 2) { two = null; down = null; } };
  c.onpointerdown = function(e) { if (!GM.view || e.button) return; if (e.pointerType === 'touch') { fingers[e.pointerId] = at(e); if (Object.keys(fingers).length === 2) { two = pair().concat(GM.view); c.setPointerCapture(e.pointerId); return; } } cancelAnimationFrame(GM.move); down = [e.clientX, e.clientY, GM.view.x, GM.view.y]; moved = false; c.setPointerCapture(e.pointerId); };
  c.onpointermove = function(e) {
    if (fingers[e.pointerId]) fingers[e.pointerId] = at(e);
    if (two) { var m = pair(), V = two[3], z = Math.max(0.15, Math.min(5, V.z * m[2] / two[2])); gmHover(null); GM.view = { z: z, x: m[0] - (two[0] - V.x) * z / V.z, y: m[1] - (two[1] - V.y) * z / V.z }; gmMoving(); gmDraw(); return; }
    if (down) { var dx = e.clientX - down[0], dy = e.clientY - down[1]; if (Math.hypot(dx, dy) > 4) moved = true; if (moved) { gmHover(null); GM.view = { z: GM.view.z, x: down[2] + dx, y: down[3] + dy }; gmMoving(); gmDraw(); } return; }
    var p = at(e), n = gmAt(p[0], p[1]); c.style.cursor = n && (!n.line || n.under) && (!GM.inside || imCan(n)) ? 'pointer' : 'grab'; gmHover(n, p[0], p[1]);
  };
  c.onpointerleave = function() { if (!down) gmHover(null); }; c.onpointercancel = function(e) { down = null; lift(e); };
  c.onpointerup = function(e) { if (two) { lift(e); return; } lift(e); var was = moved, had = down; down = null; moved = false; if (was || !had) return; var p = at(e); gmPress(gmAt(p[0], p[1], e.pointerType === 'touch' ? 22 : 0)); };
  c.addEventListener('wheel', function(e) { if (!GM.view) return; e.preventDefault(); cancelAnimationFrame(GM.move); var p = at(e), V = GM.view, z = Math.max(0.25, Math.min(5, V.z * Math.exp(-e.deltaY * 0.0015))); GM.view = { z: z, x: p[0] - (p[0] - V.x) * z / V.z, y: p[1] - (p[1] - V.y) * z / V.z }; gmHover(null); gmMoving(); gmDraw(); }, { passive: false });
  c.addEventListener('keydown', gmKey);
  c.onblur = function() { gmHover(null); };
}
// The nearest thing in the direction of an arrow key, seen from where one is (or from the middle).
function gmNext(nodes, from, dx, dy) {
  var best = null, least = 1e9;
  nodes.forEach(function(n) { if (n === from) return; var x = n.x - from.x, y = n.y - from.y, on = x * dx + y * dy, off = Math.abs(x * dy) + Math.abs(y * dx); if (on <= 0.5 || off > on * 1.8) return; var far = on + off * 1.6; if (far < least) { least = far; best = n; } });
  return best;
}
function gmZoom(k) { var el = document.getElementById('gm-stage'), V = GM.view, H = GM.hover && !GM.hover.line ? GM.hover : null, cx = H ? H.x * V.z + V.x : el.clientWidth / 2, cy = H ? H.y * V.z + V.y : el.clientHeight / 2, z = Math.max(0.15, Math.min(5, V.z * k)); GM.view = { z: z, x: cx - (cx - V.x) * z / V.z, y: cy - (cy - V.y) * z / V.z }; gmMoving(); gmDraw(); if (H) gmHover(H, H.x * GM.view.z + GM.view.x, H.y * GM.view.z + GM.view.y); }
function gmKey(e) {
  if (!GM.view || e.ctrlKey || e.metaKey || e.altKey) return; var arrow = { ArrowRight: [1, 0], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowUp: [0, -1] }[e.key], el = document.getElementById('gm-stage'), V = GM.view;
  if (arrow && e.shiftKey) { e.preventDefault(); cancelAnimationFrame(GM.move); gmHover(null); GM.view = { z: V.z, x: V.x - arrow[0] * 80, y: V.y - arrow[1] * 80 }; gmMoving(); gmDraw(); return; }
  if (arrow) {
    e.preventDefault(); var H = GM.hover && !GM.hover.line ? GM.hover : null, list = GM.nodes.filter(function(n) { return !n.gone && !n.led; }), mid = { x: (el.clientWidth / 2 - V.x) / V.z, y: (el.clientHeight / 2 - V.y) / V.z };
    var n = H ? gmNext(list, H, arrow[0], arrow[1]) : list.slice().sort(function(a, b) { return Math.hypot(a.x - mid.x, a.y - mid.y) - Math.hypot(b.x - mid.x, b.y - mid.y); })[0]; if (!n) return;
    var px = n.x * V.z + V.x, py = n.y * V.z + V.y, left = (IM.name || GM.into) && el.clientWidth > GM_FLAT ? 270 : 60, qx = Math.max(left, Math.min(el.clientWidth - 60, px)), qy = Math.max(50, Math.min(el.clientHeight - 50, py));   // the picture follows to where it can be seen
    if (qx !== px || qy !== py) { cancelAnimationFrame(GM.move); GM.view = { z: V.z, x: V.x + qx - px, y: V.y + qy - py }; gmMoving(); }
    gmHover(n, qx, qy); var voice = document.getElementById('gm-voice'), tip = document.getElementById('gm-tip'); if (voice && tip) voice.textContent = Array.from(tip.children).map(function(c) { return c.textContent; }).join('. ');
  } else if (e.key === '+' || e.key === '=' || e.key === '-') { e.preventDefault(); cancelAnimationFrame(GM.move); gmZoom(e.key === '-' ? 1 / 1.25 : 1.25); }
  else if (e.key === 'Enter' && GM.hover) { e.preventDefault(); gmPress(GM.hover); }
}
// One step back: first what is pressed, then out of a project into its system, then to all of them.
function gmEscape() {
  if (gmTab()) return mpBack();
  if (GM.kind && GM.inside) { GM.kind = ''; gmBar(); gmDraw(); return true; }
  if (GM.who || GM.group) { GM.who = ''; GM.group = ''; GM.kind = ''; gmBar(); gmDraw(); return true; }
  if (gmOwn()) { tbSetView(tbBefore()); return true; }
  if (IM.name) { gmInto(IM.system ? IM.system.id : ''); return true; }
  if (GM.into) { gmInto(''); return true; }
  return false;
}
// Escape works from the picture and from what stands around it; a page that lies over the map takes it first.
function gmEscKey(e) {
  if (e.key !== 'Escape' || e.defaultPrevented || !gmShown() || (document.getElementById('story-page') && !gmTab())) return;
  var at = document.activeElement; if (at && at !== document.body && !at.closest('#gm, #gm-bar, #mp-head, #det-side')) return;
  if (gmEscape()) { e.preventDefault(); e.stopPropagation(); var c = document.getElementById('gm-canvas'); if (c && (!document.activeElement || document.activeElement === document.body)) c.focus({ preventScroll: true }); }
}
// An agent in the list at the left that is pointed at (or reached with the keys): the picture shows it alone.
function gmPoint(e) {
  if (!document.getElementById('gm-stage')) return;
  var row = (e.type === 'pointerover' || e.type === 'focusin') && e.target.closest && e.target.closest('.talk-pick[data-job]'), n = row && GM.nodes.find(function(x) { return x.a && x.a.session === row.dataset.job; }), id = n ? n.id : '';
  if (id !== GM.point) { GM.point = id; gmDraw(); }
}
// Messages is the third way Global is shown (messages.js)
function msgsIs() { return typeof msgsOn === 'function' && msgsOn(); }
function gmClick(e) {
  var t = e.target.closest && e.target.closest('[data-gm]'); if (!t) return; var id = t.dataset.id || '';
  switch (t.dataset.gm) {
    case 'table': if (msgsIs()) msgsStop(); gmPick(false); break;
    case 'map': if (msgsIs()) msgsStop(); gmPick(true); break;
    case 'kind': case 'group': if (t.dataset.gm === 'kind') GM.kind = GM.kind === id ? '' : id; else { GM.group = GM.group === id ? '' : id; GM.kind = ''; } GM.who = ''; gmBar(); gmDraw(); if (gmTab()) mpAgain(); else if (!gmOwn() && typeof tableGroup === 'function') tableGroup(); break;
    case 'seldom': GM.seldom = GM.group; gmBar(); if (typeof tableGroup === 'function' && !gmTab()) tableGroup(); break;
    case 'talk': var one = gmTab() && GM.nodes.find(function(x) { return x.a && x.a.session === id; }); if (one) gmTalk(one); else openConversation(id); break;
    case 'hear': gmHear(id); break;
    case 'quiet': GM.quietOpen = !GM.quietOpen; gmTake(GM.data, GM.at); gmFit(false); var qb = document.querySelector('#gm-apart [data-gm="quiet"]'); if (qb) qb.focus({ preventScroll: true }); break;
    case 'apart': tbApartShow(id); break;
    case 'days': if (GM.inside || IM.name) imDays(Number(id)); else gmSpanSet(Number(id)); break;
    case 'out': gmInto(''); break;
    case 'into': gmInto(id); break;
    case 'open': talkOpenProject(id, false); break;
    case 'now': var r = document.getElementById('gm-range'); r.value = r.max; gmTime(0); r.focus(); break;
  }
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', gmClick);
  document.addEventListener('keydown', gmEscKey);
  ['pointerover', 'focusin', 'pointerleave', 'focusout'].forEach(function(k) { document.addEventListener(k, gmPoint); });
  window.addEventListener('osiris-theme', function() { GM.inks = null; gmDraw(); });
  document.addEventListener('visibilitychange', function() { if (gmShown() && !gmTied()) { if (IM.name) imRead(); else if (!GM.at && !gmOwn()) gmRead(null); } });
  if (window.matchMedia) matchMedia('(max-width: 720px)').addEventListener('change', function() { if (!gmPage()) return; globalmapSync(); if (gmPage() !== '*' && typeof overviewPaint === 'function') overviewPaint(); });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { GM, gmOwn, gmApart, gmKinds, gmKindsHtml, gmPlaces, gmBuild, gmShare, gmLit, gmLineLit, gmFilter, gmTipHtml, gmSize, gmAt, gmUrl, gmDays, gmSteps, gmStepAt, gmStepOf, gmSpan, gmNext, gmGroups, gmSeldom, gmTab };
