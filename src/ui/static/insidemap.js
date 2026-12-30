/* One project from the inside, one step into the Global map (globalmap.js): the agents that work in it, and around each of
 * them what they made, the newest nearest.
 *
 * All of it is stated by the server (GET /map/project/NAME, orchestrator/project_map.py): who made a thing, when, and what it
 * was linked to on purpose. Everything the span holds is drawn; what a span cannot carry is said in words beside it.
 *
 * A thing keeps its direction for as long as it is shown: a new one comes in at the middle and the others move outwards by
 * one place, and the slider only takes the newest away. So nothing turns or jumps. */
const IM = { name: '', system: null, days: 4, at: null, data: null, shown: [], here: [], agents: [], by: {}, lines: [], kept: new Map(), asked: 0, marks: null, failed: '', said: null };
const IM_PLACES = 'osiris.global.inside', IM_SPANS = [1, 4, 14, 30, 0], IM_TURN = 2.39996;
const IM_LOOKS = { Decision: ['diamond', 'purple'], Thread: ['ring', 'purple'], Commit: ['square', 'blue'], File: ['frame', 'blue'], Artifact: ['frame', 'blue'], Message: ['dot', 'muted'] };
const IM_WORDS = { replies_to: 'Answers', answers: 'Settles', decided_in: 'Decided in', resolved_by: 'Settled by', supersedes: 'Replaces', implements: 'Carries out', narrows: 'Narrows', rediscovers: 'Found again', grounded_by: 'Rests on', noted_in: 'Noted in', cites: 'Names', witnesses: 'Speaks for', refuted_by: 'Refuted by' };
const IM_BACK = { replies_to: 'Answered by', answers: 'Settled by', decided_in: 'Holds the decision', resolved_by: 'Settles', supersedes: 'Replaced by', implements: 'Carried out by', narrows: 'Narrowed by', rediscovers: 'Found again in', grounded_by: 'Ground for', noted_in: 'Notes', cites: 'Named by', witnesses: 'Backed by', refuted_by: 'Refutes' };

function imLook(kind) { return IM_LOOKS[kind.type] || (kind.group === 'knowledge' ? ['triangle', 'text'] : ['dot', 'text']); }
function imName(a) { return a.id === GM_YOU ? 'You' : a.id === 'nobody' ? 'Not by an agent' : a.id === 'nameless' ? 'Agents without a name' : a.name || 'An agent'; }
// How far apart an agent's things stand: closer the more there are, wide
// apart when there are few, so that their titles can be read.
function imStep(n) { return Math.max(8, 14 - Math.log2(1 + n / 24)) + Math.max(0, 40 - n) * 0.45; }
function imReach(n) { return 30 + (n ? imStep(n) * Math.sqrt(n) + 6 : 10); }

// ── Where things stand ──────────────────────────────────────────────────────
/* `sizes` is how many things each agent made ({id: n}); `kept` where they stood before. Whoever has a place stays as near to it
 * as the others' things allow; the rest begin on a ring. */
function imPlaces(sizes, kept) {
  var ids = Object.keys(sizes).sort(function(a, b) { return sizes[b] - sizes[a] || (a < b ? -1 : 1); }), by = {}, all = ids.map(function(id, i) {
    var a = i * IM_TURN - 1.57, d = i ? 150 * Math.sqrt(i) : 0, k = kept && kept[id];
    return (by[id] = { id: id, r: imReach(sizes[id]), x: k ? k[0] : Math.cos(a) * d * 1.5, y: k ? k[1] : Math.sin(a) * d * 0.8, had: !!k });
  });
  for (var round = 0; round < 400; round++) {
    var moved = 0;
    all.forEach(function(n) { if (!n.had) { n.x *= 0.985; n.y *= 0.972; } });
    for (var i = 0; i < all.length; i++) for (var j = i + 1; j < all.length; j++) {
      var a = all[i], b = all[j], need = a.r + b.r + 44, dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy); if (d >= need) continue;
      if (d < 0.01) { dx = 0.8; dy = 0.6; d = 1; }
      var f = (need - d) / d * 0.5, share = a.had && !b.had ? 0 : b.had && !a.had ? 1 : b.r * b.r / (a.r * a.r + b.r * b.r);
      a.x -= dx * f * share; a.y -= dy * f * share; b.x += dx * f * (1 - share); b.y += dy * f * (1 - share); moved = Math.max(moved, need - d);
    }
    if (moved < 0.5 && all.every(function(n) { return n.had; })) break;
  }
  return by;
}
/* The direction of each thing, by its place in time: `mark` is what was kept of an earlier look ([a thing, its number]), so the
 * count goes on from there and a thing that leaves at the far end turns nobody. */
function imNumber(list, mark) {   // list: oldest first
  var i = mark ? list.findIndex(function(t) { return t.ref === mark[0]; }) : -1, first = i >= 0 ? mark[1] - i : mark ? mark[1] + 1 : 0;
  list.forEach(function(t, k) { t.m = first + k; });
  var last = list[list.length - 1]; return last ? [last.ref, last.m] : mark;
}

// ── From the answer to what is drawn ────────────────────────────────────────
function imBuild(d, kept) {
  var sizes = {}, own = {}, by = {}; d.agents.forEach(function(a) { sizes[a.id] = 0; own[a.id] = []; });
  var things = d.things.map(function(t, i) {
    var a = d.agents[t[3]]; sizes[a.id]++;
    var n = { id: 'i:' + t[0], t: 'i', ref: t[0], kind: d.kinds[t[1]], at: t[2] * 1000, who: a.id, name: t[4], i: i, r: 5, links: [], x: 0, y: 0 }; own[a.id].push(n); by[n.id] = n; return n;
  });
  (d.joined || []).forEach(function(j) { things[j[0]].joined = j[1]; });
  d.links.forEach(function(l) { var a = things[l[0]], b = things[l[1]]; a.links.push([IM_WORDS[l[2]] || 'With', b]); b.links.push([IM_BACK[l[2]] || 'With', a]); });
  var places = imPlaces(sizes, kept.places), marks = {}, agents = d.agents.map(function(a) {
    var p = places[a.id], n = { id: a.id, t: a.id === GM_YOU ? 'y' : 'a', name: imName(a), a: a, x: p.x, y: p.y, r: 15, reach: p.r, step: imStep(sizes[a.id]), mine: own[a.id], shown: 0, ox: 0, oy: 1, stands: a.id === 'nobody' || a.id === 'nameless' };
    var m = imNumber(own[a.id].slice().reverse(), (kept.marks || {})[a.id]); if (m) marks[a.id] = m; by[n.id] = n; return n;
  });
  var lines = d.lines.map(function(l) { var a = by[l[0]], b = by[l[1]]; return { a: a, b: b, n: l[2], mx: (a.x + b.x) / 2 - (b.y - a.y) * 0.13, my: (a.y + b.y) / 2 + (b.x - a.x) * 0.13 }; });
  var keep = {}; Object.keys(places).forEach(function(k) { keep[k] = [Math.round(places[k].x), Math.round(places[k].y)]; });
  return { things: things, agents: agents, by: by, lines: lines, kept: { places: Object.assign({}, kept.places, keep), marks: Object.assign({}, kept.marks, marks) } };
}
// What there was at that time, each thing at its distance: the newest nearest.
function imShow(agents, at) {
  var all = [];
  agents.forEach(function(a) {
    var k = 0; a.newest = null;
    a.mine.forEach(function(t) {   // newest first
      if (at && t.at > at) return; if (!k) a.newest = t;
      var R = 30 + a.step * Math.sqrt(k + 0.4), w = t.m * IM_TURN; t.x = a.x + Math.cos(w) * R; t.y = a.y + Math.sin(w) * R; k++; all.push(t);
    });
    a.shown = k;
  });
  return all;
}
// How far an agent's things reach at the time that is looked at.
function imNow(a) { return 30 + a.step * Math.sqrt(a.shown); }
function imLit(n, f) {
  if (!f.group && !f.who && !f.q) return true;
  if (n.t === 'i') return f.who ? n.who === f.who : (!f.group || n.kind.group === f.group && (!f.kind || n.kind.type === f.kind)) && (!f.q || mpHas(n));
  if (f.q) return !f.who ? n.mine.some(function(t) { return imLit(t, f); }) : n.id === f.who || !!f.near[n.id];
  return f.who ? n.id === f.who || !!f.near[n.id] : (f.group === 'people' && !f.kind) || n.mine.some(function(t) { return t.kind.group === f.group && (!f.kind || t.kind.type === f.kind); });
}
function imCounts() { var by = {}; IM.shown.forEach(function(t) { by[t.kind.type] = (by[t.kind.type] || 0) + 1; }); return by; }

// ── Reading ─────────────────────────────────────────────────────────────────
function imUrl(name, days) { return '/map/project/' + encodeURIComponent(name) + '?days=' + days; }
function imAsk(name, days) {   // one question for everybody who asks at once, and a short memory for a return
  var key = name + '|' + days, had = IM.kept.get(key); if (had && (had.waiting || Date.now() - had.t < 12000)) return had.p;
  var one = { t: Date.now(), waiting: true, got: had && had.got, p: null };
  one.p = netJson(imUrl(name, days)).then(function(d) { one.got = d; one.waiting = false; one.t = Date.now(); return d; }, function(e) { IM.kept.delete(key); throw e; });
  IM.kept.delete(key); IM.kept.set(key, one); if (IM.kept.size > 6) IM.kept.delete(IM.kept.keys().next().value);
  return one.p;
}
function imAhead(name) { imAsk(name, IM.days).catch(function() { /* the press asks again and says so */ }); }
// Who stays a moment on a project's conversation or table finds its map read when they press Map; resting on the button does the same.
// A project the server has not drawn lately takes it up to a second.
function imSoon(name) {
  if (IM.soon === name) return;
  IM.soon = name; clearTimeout(IM.soonAt);
  if (name) IM.soonAt = setTimeout(function() { if (IM.soon === name && !document.hidden) imAhead(name); }, 800);
}
if (typeof heldAhead === 'function') heldAhead('.tb-switch [data-v="map"]', function() { if (gmPage() && gmPage() !== '*') imAhead(gmPage()); });
async function imRead() {
  var mine = ++IM.asked, name = IM.name, days = IM.days, had = IM.kept.get(name + '|' + days);
  if (had && had.got && had.got !== IM.data) imTake(had.got);
  try {
    var got = await imAsk(name, days); if (mine !== IM.asked || IM.name !== name) return;
    IM.failed = ''; if (got !== IM.data) imTake(got); else gmSay();
    // what the server kept is given at once and read anew behind it: ask for that shortly
    if (Date.now() - Date.parse(got.until) > 25000 && !IM.again) IM.again = setTimeout(function() { IM.again = 0; if (IM.name === name && gmShown()) { IM.kept.delete(name + '|' + days); imRead(); } }, 1500);
  } catch (e) { if (mine === IM.asked && IM.name === name) { IM.failed = e && /no project of that name/.test(e.message) ? 'There is nothing to show of this project yet.' : 'This project could not be read just now. This tries again by itself.'; gmSay(); } }
}
function imTake(d) {
  if (gmTied()) return;   // one thing is looked at; read again when it is left
  var all = gmStore(IM_PLACES) || {}, b = imBuild(d, all[d.project] || {}), first = !IM.data || IM.data.project !== d.project || IM.data.days !== d.days, text = JSON.stringify(b.kept), was = GM.inside;
  if (JSON.stringify(all[d.project]) !== text) { delete all[d.project]; all[d.project] = b.kept; var names = Object.keys(all); if (names.length > 40) delete all[names[0]]; gmStore(IM_PLACES, all); }
  IM.data = d; IM.agents = b.agents; IM.by = b.by; IM.lines = b.lines; GM.inside = true; imSet();
  gmSay();
  if (first && !was) gmGhost(true);
  if (first) {   // it opens from a little further away, and a change of days goes from where one is
    if (!was) { var to = gmGoal(), el = document.getElementById('gm-stage'), cx = el.clientWidth / 2, cy = el.clientHeight / 2; GM.view = { z: to.z * 0.82, x: cx - (cx - to.x) * 0.82, y: cy - (cy - to.y) * 0.82 }; }
    gmFit(false);
  }
  gmBar(); gmTimeRow(); gmDraw(); if (first && gmWords()) mpFindSoon(0);
}
function imSet() {
  IM.shown = imShow(IM.agents, IM.at); IM.here = IM.agents.filter(function(a) { return a.shown || !a.stands; }); GM.nodes = IM.shown.concat(IM.here); GM.by = IM.by; GM.lines = IM.lines; GM.hearing = null;
  if (GM.hover) { var h = IM.by[GM.hover.id]; GM.hover = h && (h.t !== 'i' || GM.nodes.indexOf(h) >= 0) ? h : null; if (!GM.hover) { var tip = document.getElementById('gm-tip'); if (tip) tip.hidden = true; } }
}
function imEnter(name, system) { IM.name = name; IM.note = ''; IM.system = system || null; IM.at = null; IM.failed = ''; GM.who = ''; return imRead(); }   // what is filtered goes along
function imLeave() { IM.name = ''; IM.note = ''; IM.asked++; IM.data = null; IM.agents = []; IM.here = []; IM.shown = []; IM.by = {}; IM.lines = []; clearTimeout(IM.again); IM.again = 0; GM.inside = false; }
function imDays(days) { if (days === IM.days) return; IM.days = days; IM.at = null; gmTimeRow(); imRead(); }
// Where the time shown ends: now, or for a project that rests the day somebody last worked there. Days 0 are all there were.
function imEnd() { return Date.parse(IM.data.ended || IM.data.until); }
function imHours() { return IM.days && !(IM.data && IM.data.ended && IM.data.days === IM.days) ? IM.days * 24 : IM.data && IM.data.days === IM.days ? Math.max(1, Math.ceil((imEnd() - Date.parse(IM.data.since)) / 36e5)) : 24; }
// A project that rests may be shown further back than was asked for, so that there is something to see.
function imWider() { var d = IM.data; return !!(d && d.ended && d.days && imEnd() - Date.parse(d.since) > d.days * 864e5 + 6e4); }
function imDate(at) { var d = new Date(at), o = { day: 'numeric', month: 'long' }; if (d.getFullYear() !== new Date().getFullYear()) o.year = 'numeric'; return d.toLocaleDateString([], o); }
function imMade(d, n) {
  if (!d.things.length) return 'Nobody has made anything here yet.';
  var last = d.ended ? 'Last worked on ' + imDate(d.ended) + '. ' : '', many = gmMany(n, 'thing'), days = d.days === 1 ? '24 hours' : d.days + ' days';
  if (!d.days) return last + many + (IM.at ? ' made by then, from ' : ' made since ') + imDate(d.since) + (IM.at ? ' on.' : '.');
  if (imWider()) return last + many + ' made from ' + imDate(d.since) + ' to ' + (IM.at ? 'the time shown' : 'that day') + '.';
  return last + many + (IM.at ? ' made by then in these ' + days : d.ended ? ' made in the ' + days + ' up to then' : ' made in the last ' + days) + '.';
}
function imTime(hoursAgo) { IM.at = hoursAgo && IM.data ? imEnd() - hoursAgo * 36e5 : null; imSet(); gmBar(); gmSay(); gmDraw(); }

// ── Words ───────────────────────────────────────────────────────────────────
function imOne(kind) { return { Decision: 'Decision', Thread: 'Thread', Commit: 'Commit', Message: 'Message', File: 'File' }[kind.type] || kind.name; }
function imTipHtml(n) {
  var who = IM.by[n.who], by = who.id === 'nobody' ? 'not by an agent' : who.id === 'nameless' ? 'by an agent without a name' : 'by ' + (who.t === 'y' ? 'you' : who.name);
  return '<b>' + gmText(n.name) + '</b><span>' + gmText(imOne(n.kind) + ' ' + by + (n.joined ? ', joined by ' + n.joined : '') + ', ' + gmAgo(new Date(n.at).toISOString())) + '</span>' +
    n.links.slice(0, 5).map(function(l) { return '<span>' + gmText(l[0] + ': ' + l[1].name) + '</span>'; }).join('') + (n.links.length > 5 ? '<span>' + gmMany(n.links.length, 'link') + ' in all</span>' : '');
}
function imAgentHtml(n) {
  var row = n.a.session && typeof talkSessions === 'function' ? talkSessions().find(function(s) { return s.id === n.a.session; }) : null, made = gmMany(n.shown, 'thing') + ' made here' + (IM.data.days && !imWider() ? ' in ' + (IM.data.days === 1 ? 'one day' : IM.data.days + ' days') : '');
  if (n.id === 'nobody') return '<b>Not by an agent</b><span>' + made + ', by programs or by somebody the graph does not know</span>';
  return '<b>' + gmText(n.name) + '</b><span>' + (n.t === 'y' || n.stands || IM.at ? '' : gmState(n.a.state) + '. ') + made + '</span>' + (!IM.at && row && row.line ? '<span>' + gmText(row.line) + '</span>' : '') + (n.newest ? '<span>Newest: ' + gmText(n.newest.name) + '</span>' : '');
}
function imCardHtml() {
  var d = IM.data, step = function(what, id, words) { return '<button type="button" class="gm-word" data-gm="' + what + '" data-id="' + gmText(id) + '">' + gmText(words) + '</button><span aria-hidden="true">/</span>'; };
  var own = !!gmOwn(), html = own || gmTab() ? '' : '<div class="gm-path">' + step('out', '', 'Global') + (IM.system ? step('into', IM.system.id, IM.system.name) : '') + '<b>' + gmText(IM.name) + '</b></div>';
  if (IM.failed && !d) return html + '<p>' + gmText(IM.failed) + '</p>'; if (!d) return html + '<p>Reading…</p>';
  var counts = imCounts(), came = Object.keys(d.people).reduce(function(s, k) { return s + (k === 'Agent' ? d.people[k] : 0); }, 0);
  return html + (IM.note ? '<p>' + gmText(IM.note) + '</p>' : '') + '<p>' + imMade(d, IM.shown.length) + ' The project holds ' + gmCount(d.all) + ' in all.</p>' +
    (d.left_out ? '<p>' + gmMany(d.left_out, 'older thing') + (d.days ? ' of this time ' : ' ') + (d.left_out === 1 ? 'is' : 'are') + ' not drawn: ' + (d.days ? 'choose fewer days to see all of them.' : 'the picture holds the newest ' + gmCount(d.things.length) + '.') + '</p>' : '') +
    '<dl>' + d.kinds.filter(function(k) { return counts[k.type]; }).sort(function(a, b) { return counts[b.type] - counts[a.type]; }).map(function(k) { var l = imLook(k); return '<div><dt><i class="im-mark ' + l[0] + ' ' + l[1] + '" aria-hidden="true"></i>' + gmText(k.name) + '</dt><dd>' + gmCount(counts[k.type]) + '</dd></div>'; }).join('') +
    (came && !IM.at ? '<div><dt>Agents that came</dt><dd>' + gmCount(came) + '</dd></div>' : '') + '</dl>' +
    (own || gmTab() ? '' : '<button type="button" class="gm-open" data-gm="open" data-id="' + gmText(IM.name) + '">Open ' + gmText(IM.name) + '</button>');
}
// The same as a list, for who does not see the picture. An agent's things are written when it is opened.
function imHearHtml(open) {
  return IM.here.slice().sort(function(a, b) { return b.shown - a.shown; }).map(function(a) {
    var on = open === a.id;
    return '<li>' + (a.a.session ? '<button type="button" tabindex="-1" data-gm="talk" data-id="' + gmText(a.a.session) + '">' + gmText(a.name + ', ' + gmState(a.a.state)) + '</button>' : gmText(a.name)) +
      (a.shown ? '<button type="button" tabindex="-1" data-gm="hear" data-id="' + gmText(a.id) + '" aria-expanded="' + on + '">' + gmMany(a.shown, 'thing') + ' by ' + gmText(a.name) + '</button>' : '') +
      (on ? '<ol>' + IM.shown.filter(function(t) { return t.who === a.id; }).map(function(t) { var w = gmText(imOne(t.kind) + ': ' + t.name + (t.joined ? ', joined by ' + t.joined : '') + ', ' + gmAgo(new Date(t.at).toISOString())); return '<li>' + (t.kind.story ? '<button type="button" tabindex="-1" data-story="' + gmText(t.ref) + '">' + w + '</button>' : w) + '</li>'; }).join('') + '</ol>' : '') + '</li>';
  }).join('');
}

// ── Drawing ─────────────────────────────────────────────────────────────────
function imShape(x, shape, X, Y, r) {
  if (shape === 'square' || shape === 'frame') x.rect(X - r * 0.88, Y - r * 0.88, r * 1.76, r * 1.76);
  else if (shape === 'diamond') { r *= 1.25; x.moveTo(X, Y - r); x.lineTo(X + r, Y); x.lineTo(X, Y + r); x.lineTo(X - r, Y); x.closePath(); }
  else if (shape === 'triangle') { r *= 1.2; x.moveTo(X, Y - r); x.lineTo(X + r, Y + r * 0.8); x.lineTo(X - r, Y + r * 0.8); x.closePath(); }
  else { x.moveTo(X + r, Y); x.arc(X, Y, r, 0, 7); }
}
// A thing with a line to who made it and to each thing it is linked with.
function imTies(x, C, H, X, Y, r, ink) {
  var home = IM.by[H.who]; x.strokeStyle = ink(0.35); x.lineWidth = 1; x.beginPath(); x.moveTo(X(home), Y(home)); x.lineTo(X(H), Y(H)); x.stroke();
  x.strokeStyle = C.text; x.lineWidth = 1.5; H.links.forEach(function(l) { var o = l[1]; if (IM.at && o.at > IM.at) return; x.beginPath(); x.moveTo(X(H), Y(H)); x.lineTo(X(o), Y(o)); x.stroke(); x.beginPath(); x.arc(X(o), Y(o), r + 3, 0, 7); x.stroke(); });
  x.lineWidth = 2; x.beginPath(); x.arc(X(H), Y(H), r + 4, 0, 7); x.stroke();
}
// Thousands of things while the picture moves: small squares put straight into the points of a picture of their own, which takes
// a tenth of the time their shapes take. The shapes are drawn when it rests.
const IM_MANY = 4000;
function imRgb(col) {
  var had = (IM.rgb = IM.rgb || {})[col]; if (had) return had; var c = document.createElement('canvas'), x; c.width = c.height = 1; x = c.getContext('2d', { willReadFrequently: true }); x.fillStyle = col; x.fillRect(0, 0, 1, 1); var d = x.getImageData(0, 0, 1, 1).data;
  return (IM.rgb[col] = d[0] | d[1] << 8 | d[2] << 16);
}
function imDust(x, heaps, C, w, h, r) {
  var c = IM.dust = IM.dust || document.createElement('canvas'); if (c.width !== w || c.height !== h) { c.width = w; c.height = h; } var y = c.getContext('2d'), pic = y.createImageData(w, h), to = new Uint32Array(pic.data.buffer), half = Math.max(1, Math.round(r * 0.8));
  heaps.forEach(function(list, key) {
    var k = key.split('|'), v = (imRgb(C[k[1]]) | Math.round(Number(k[2]) * 25.5) << 24) >>> 0;
    for (var i = 0; i < list.length; i += 2) { var x0 = Math.max(0, Math.round(list[i] - half)), x1 = Math.min(w, Math.round(list[i] + half)), y1 = Math.min(h, Math.round(list[i + 1] + half)); for (var b = Math.max(0, Math.round(list[i + 1] - half)); b < y1; b++) to.fill(v, b * w + x0, b * w + Math.max(x0, x1)); }
  });
  y.putImageData(pic, 0, 0); x.globalAlpha = 1; x.drawImage(c, 0, 0);
}
function imPaint(x, C, V, w, h, f) {
  var z = V.z, H = GM.hover, X = function(n) { return n.x * z + V.x; }, Y = function(n) { return n.y * z + V.y; }, ink = function(a) { return 'rgb(' + C.ink + ' / ' + a + ')'; };
  var end = IM.at || imEnd(), span = imHours() * 36e5, r = Math.max(1.5, 4.4 * Math.min(2, z)), heaps = new Map(), old = IM.shown.length <= 40 ? 6 : 3;      // among few things the oldest is not made faint
  GM.lines.forEach(function(l) {
    var on = H && (H === l.a || H === l.b), lit = f.who ? l.a.id === f.who || l.b.id === f.who : !f.q && (!f.group || f.group === 'messages');
    x.strokeStyle = ink(on ? 0.5 : lit ? (f.who ? 0.4 : 0.13) : 0.03); x.lineWidth = Math.min(5, 0.8 + Math.sqrt(l.n) / 6) * Math.max(0.7, Math.min(1.4, z)); x.beginPath(); x.moveTo(X(l.a), Y(l.a)); x.quadraticCurveTo(l.mx * z + V.x, l.my * z + V.y, X(l.b), Y(l.b)); x.stroke();
  });
  // alike things are drawn with one stroke: there can be thousands
  IM.shown.forEach(function(t) {
    var a = X(t), b = Y(t); if (a < -9 || b < -9 || a > w + 9 || b > h + 9) return;
    var look = imLook(t.kind), lit = imLit(t, f), dim = lit ? Math.max(old, Math.round(10 - Math.max(0, end - t.at) / span * (10 - old))) : 1, key = look[0] + '|' + look[1] + '|' + dim, heap = heaps.get(key); if (!heap) heaps.set(key, heap = []); heap.push(a, b);
  });
  if (GM.moving && IM.shown.length > IM_MANY) imDust(x, heaps, C, w, h, r);
  else heaps.forEach(function(list, key) {
    var k = key.split('|'), hollow = k[0] === 'ring' || k[0] === 'frame', col = C[k[1]]; x.globalAlpha = Number(k[2]) / 10; x.beginPath(); for (var i = 0; i < list.length; i += 2) imShape(x, k[0], list[i], list[i + 1], hollow ? r * 0.85 : r);
    if (hollow) { x.strokeStyle = col; x.lineWidth = Math.max(1, r * 0.4); x.stroke(); } else { x.fillStyle = col; x.fill(); }
  });
  x.globalAlpha = 1;
  var S = GM.chosen ? IM.by[GM.chosen] : null; if (S && S.t === 'i' && S !== H && GM.nodes.indexOf(S) >= 0) imTies(x, C, S, X, Y, r, ink);
  if (S && S.t !== 'i') { x.strokeStyle = C.blue; x.lineWidth = 2; x.beginPath(); x.arc(X(S), Y(S), Math.max(6, S.r * Math.min(1.4, z)) + 6, 0, 7); x.stroke(); }
  if (H && H.t === 'i') imTies(x, C, H, X, Y, r, ink);
  IM.here.forEach(function(n) {
    var R = Math.max(6, n.r * Math.min(1.4, z)) * (n.stands ? 0.55 : 1), s = IM.at ? null : n.a.state, col = n.t === 'y' ? C.text : s === 'working' ? C.green : s === 'awaiting' || s === 'condensing' ? C.blue : s === 'waiting' ? C.amber : C.muted; x.globalAlpha = imLit(n, f) ? 1 : 0.25;
    x.fillStyle = C.bg; x.beginPath(); x.arc(X(n), Y(n), R, 0, 7); x.fill(); x.strokeStyle = col; x.lineWidth = n.stands ? 1.5 : 2.5; x.stroke();
    if (s === 'working' || s === 'waiting' || n.t === 'y') { x.fillStyle = col; x.beginPath(); x.arc(X(n), Y(n), R * 0.5, 0, 7); x.fill(); }
    else if (s === 'condensing') { x.fillStyle = col; x.beginPath(); x.arc(X(n), Y(n), R * 0.32, 0, 7); x.fill(); }
    else if (s === 'awaiting') { x.fillStyle = col; x.beginPath(); x.arc(X(n), Y(n), R * 0.5, -Math.PI / 2, Math.PI / 2); x.fill(); }
    if (H === n) { x.strokeStyle = C.text; x.lineWidth = 1.5; x.beginPath(); x.arc(X(n), Y(n), R + 5, 0, 7); x.stroke(); }
  });
  // a title never lies on a mark, nor an agent's newest thing on the things of another
  var marks = [], titles = !(GM.moving && IM.shown.length > IM_MANY) && z >= 1.7 || (z > 0.9 && IM.shown.length <= 40); if (titles) IM.shown.forEach(function(t) { var a = X(t), b = Y(t); if (a > 0 && b > 0 && a < w && b < h) marks.push([a - r, b - r, a + r, b + r]); });
  if (titles) IM.here.forEach(function(n) { var q = Math.max(6, n.r * Math.min(1.4, z)) + 1; marks.push([X(n) - q, Y(n) - q, X(n) + q, Y(n) + q]); });
  var over = function(X0, Y0, n) { return IM.here.some(function(o) { if (o === n) return false; var q = imNow(o) * z + 8, dx = Math.max(0, Math.abs(X(o) - X0) - 130), dy = Y(o) - Y0; return dx * dx + dy * dy < q * q; }); };
  var say = gmSayer(x, C, w, h, marks), short = function(s, n) { return s.length > n ? s.slice(0, n).replace(/\s\S*$/, '') + '…' : s; };
  IM.here.slice().sort(function(a, b) { return b.reach - a.reach; }).forEach(function(n) { var R = Math.max(6, n.r * Math.min(1.4, z)) * (n.stands ? 0.55 : 1); say(n.name, [[X(n), Y(n) + R + 10, 'c'], [X(n), Y(n) - R - 10, 'c'], [X(n) + R + 6, Y(n), 'l']], 13, C.text, !n.stands, !n.stands || H === n, imLit(n, f) ? 1 : 0.35); });
  if (!titles) IM.here.forEach(function(n) { if (!n.newest || n.stands) return; var q = imNow(n) * z + 16, spots = [[X(n), Y(n) + q, 'c'], [X(n), Y(n) - q, 'c']].filter(function(s) { return !over(s[0], s[1], n); }); if (spots.length) say('Newest: ' + short(n.newest.name, 40), spots, 12, C.muted, false, false, imLit(n, f) ? 1 : 0.35); });
  else IM.shown.slice().sort(function(a, b) { return b.at - a.at; }).some(function(t, i) { var a = X(t), b = Y(t); if (a > 0 && b > 0 && a < w && b < h && imLit(t, f)) say(short(t.name, 38), [[a, b - r - 9, 'c'], [a, b + r + 9, 'c'], [a + r + 5, b, 'l'], [a - r - 5, b, 'r']], 12, C.text, false, false, 1); return i > 1500; });
}
// "On the map" of an agent: its project from the inside, with that agent chosen. One that made nothing in the days shown is looked for
// further back; false where the picture cannot show it at all, so that the caller can show it another way.
async function imShowAgent(s) {
  if (!s.object || !s.project) return false;
  GM.on = true;
  if (typeof ACTIVE_SURFACE === 'undefined' || ACTIVE_SURFACE !== 'conversations') await switchSurface('conversations');
  GM.place = true; GM.on = true;   // this is the Map place, and opening Agents above left it
  talkOpenProject('*', false); globalmapSync();
  if (!document.getElementById('gm-stage')) return false;
  if (IM.name) gmInto('');   // out of the one that was open, so that nothing of it is left
  GM.into = 'p:' + s.project; var before = IM.days, read = imEnter(s.project, null), mine = function() { return IM.name === s.project && gmShown(); };
  gmTimeRow(); gmBar(); gmSay(); gmHead(); await read;
  var find = function() { return IM.agents.find(function(a) { return (a.a.sessions || [a.a.session]).indexOf(s.id) >= 0; }); }, there = find();
  for (var i = IM_SPANS.indexOf(before) + 1; mine() && IM.data && !there && i < IM_SPANS.length; i++) { IM.days = IM_SPANS[i]; IM.at = null; await imRead(); there = find(); }
  if (!mine()) return true;   // somewhere else was opened meanwhile
  if (!IM.data) { gmInto(''); return false; }
  if (there) { GM.who = there.id; gmBar(); gmDraw(); return true; }
  IM.days = before; await imRead(); if (mine()) { IM.note = s.name + ' has made nothing here yet.'; gmTimeRow(); gmSay(); }
  return true;
}
function imPress(n) {
  if (n.t === 'i') {
    if (!n.kind.story || typeof storyOpen !== 'function') return;
    if (gmTab() && GM.chosen === n.id && STORY.ref === n.ref && STORY.data && STORY.data.id) { tieEnter(STORY.data.id, n.ref, n.name, n.kind.type); return; }   // pressed again: one step in
    storyOpen(n.ref, document.getElementById('gm-canvas')); return;
  }
  if (n.a.session && typeof openConversation === 'function') { gmTalk(n); return; }
  GM.who = GM.who === n.id ? '' : n.id; gmBar(); gmDraw();
}
function imCan(n) { return n.t !== 'i' || (!!n.kind.story && typeof storyOpen === 'function'); }
if (typeof module !== 'undefined' && module.exports) module.exports = { IM, imPlaces, imNumber, imBuild, imShow, imLit, imTipHtml, imCardHtml, imHearHtml, imUrl, imReach, imLook, imCounts, imEnd, imHours, imDate, imMade, imWider, imPress, imCan, imShowAgent };
