/* One thing and what it is tied to: the last step into the map (globalmap.js draws, insidemap.js has the shapes).
 *
 * The thing stands in the middle, and at both sides what it is tied to: together by what the tie is, the newest first, each with
 * its title. A page too narrow for two sides (a phone) has them all under it in one column. All of it is stated by the server (GET /story/links, api/story_links.py): how many
 * there are of each is said even where only the newest are drawn.
 *
 *   tieEnter(id, ref, title)   goes in; tieBack() one thing back; tieLeave() out to what was there before */
const TIE_SPACE = { row: 30, reach: 220, wide: 290 };
const TIE = { ref: '', id: '', title: '', kind: '', links: null, space: TIE_SPACE, placed: '', trail: [], nodes: [], heads: [], lines: [], from: null, seq: 0, failed: '' };

// A thing that is tied in several ways stands once, under all their words: "Answers and settled 1 thread".
function tieOnce(links) {
  var of = {}, out = [], both = {}; links.forEach(function(g, i) { g.examples.forEach(function(e) { (of[e.ref] = of[e.ref] || []).indexOf(i) < 0 && of[e.ref].push(i); }); });
  links.forEach(function(g, i) {
    var gone = 0, own = g.examples.filter(function(e) {
      if (of[e.ref].length < 2) return true;
      var key = of[e.ref].join('+'), m = both[key]; gone++;
      if (!m) { m = both[key] = { direction: g.direction, type: g.type, examples: [], n: 0, kinds: [], verbs: of[e.ref].map(function(j) { return tieVerb(links[j]); }).filter(function(v, j, all) { return all.indexOf(v) === j; }) }; out.push(m); }
      if (of[e.ref][0] === i) { m.examples.push(e); m.n++; var k = m.kinds.find(function(x) { return x.kind === e.kind; }); if (k) k.n++; else m.kinds.push({ kind: e.kind, n: 1 }); }
      return false;
    });
    if (!gone) { out.push(g); return; }
    if (g.n <= gone) return;   // what is left has no example here: it is still counted
    var left = (g.kinds || []).map(function(k) { return { kind: k.kind, n: k.n - g.examples.filter(function(e) { return e.kind === k.kind && of[e.ref].length > 1; }).length }; }).filter(function(k) { return k.n > 0; });
    out.push(Object.assign({}, g, { examples: own, n: g.n - gone, kinds: left, verbs: [tieVerb(g)] }));
  });
  return out;
}
function tieVerb(g) { return (typeof storyLinkWords === 'function' ? storyLinkWords(g) : String(g.words || g.type)).replace(/\s*(about )?\b\d.*$/, '').trim(); }
// Where everything stands: `links` as the server gives them. Two sides, each a column that is centred on the thing.
function tieBuild(links, me, space) {
  space = space || TIE_SPACE; var ROW = space.row, REACH = space.reach;
  var mid = { id: 'k:' + me.ref, t: 'k', ref: me.ref, name: me.title, kind: { type: me.kind }, x: 0, y: 0, r: 11, mid: true }, nodes = [mid], heads = [], lines = [], seen = {}; seen[me.ref] = 1;
  var sides = { left: [], right: [] }, load = { left: 0, right: 0 };
  tieOnce(links).sort(function(a, b) { return b.examples.length - a.examples.length; }).forEach(function(g) {
    var side = g.direction === 'in' ? 'left' : 'right', other = side === 'left' ? 'right' : 'left', size = g.examples.length + 1.6;
    if (space.one) side = 'right'; else if (load[side] > load[other]) side = other;   // the words say which way a tie goes, so both sides are used
    sides[side].push(g); load[side] += size;
  });
  ['left', 'right'].forEach(function(side) {
    var way = side === 'left' ? -1 : 1, y = space.one ? 40 : -load[side] * ROW / 2, all = load[side];
    sides[side].forEach(function(g) {
      heads.push({ words: tieWords(g), more: tieMore(g), x: way * REACH, y: y + ROW * 0.6, side: side }); y += ROW * 1.2;
      g.examples.forEach(function(e) {
        var bow = space.one ? 1 : Math.cos(Math.min(1, Math.abs(y) / Math.max(1, all * ROW / 2)) * 1.3), n = { id: 'k:' + e.ref + (seen[e.ref] ? ':' + nodes.length : ''), t: 'k', ref: e.ref, name: e.ref === 'person:operator' ? 'You' : /^agent:[0-9a-f-]+$/.test(e.text || e.ref) ? 'An agent without a name' : String(e.text || e.ref).replace(/^[#>\s*-]+/, '').replace(/(\*\*|__|`)/g, '').replace(/\s+/g, ' ').trim(), kind: { type: e.kind }, at: e.at, x: way * (REACH + (1 - bow) * -40), y: y + ROW / 2, r: 6, side: side, tie: heads[heads.length - 1].words };
        seen[e.ref] = 1; nodes.push(n); lines.push({ a: mid, b: n }); y += ROW;
      });
      y += ROW * 0.4;
    });
  });
  return { nodes: nodes, heads: heads, lines: lines };
}
// The ties fill the space there is: few of them stand far apart and large, many close together.
function tiePlace(w, h) {
  if (!TIE.links) return; var key = [TIE.ref, w, h].join('|'); if (TIE.placed === key) return; TIE.placed = key;
  if (w < 480) {
    var n = tieOnce(TIE.links).reduce(function(s, g) { return s + g.examples.length + 1.6; }, 0); TIE.space = { one: true, row: Math.max(44, Math.min(70, (h - 100) / Math.max(1, n))), reach: 30, wide: w - 84 };
  } else {
  var flat = tieBuild(TIE.links, TIE), rows = Math.max(2, (Math.max.apply(null, flat.nodes.concat(flat.heads).map(function(n) { return Math.abs(n.y); })) * 2 + 40) / TIE_SPACE.row), reach = Math.max(90, Math.min(300, w * 0.17));
  TIE.space = { row: Math.max(30, Math.min(70, h * 0.9 / rows)), reach: reach, wide: Math.max(110, w / 2 - reach - 22) };
  }
  var b = tieBuild(TIE.links, TIE, TIE.space); TIE.nodes = GM.nodes = b.nodes; TIE.heads = b.heads; TIE.lines = b.lines; GM.hover = null;
}
function tieWords(g) { var words = g.verbs ? g.verbs.join(' and ') + ' ' + g.kinds.map(function(k) { return typeof storyKindName === 'function' ? k.n + ' ' + storyKindName(k.kind, k.n) : k.n; }).join(', ') : typeof storyLinkWords === 'function' ? storyLinkWords(g) : g.words || g.type; return words.charAt(0).toUpperCase() + words.slice(1); }
function tieMore(g) { return g.n > g.examples.length ? ', newest ' + g.examples.length + ' here' : ''; }
// What a thing is, as the table calls it
function tieKindName(type) {
  var hit = ''; ((typeof MP !== 'undefined' && MP.kinds || {}).groups || []).forEach(function(g) { g.kinds.forEach(function(k) { if (k.type === type) hit = k.name; }); });
  hit = hit ? hit.replace(/ies$/, 'y').replace(/s$/, '') : String(type || '').replace(/([a-z])([A-Z])/g, '$1 $2').toLowerCase().replace('software project', 'project'); return hit.charAt(0).toUpperCase() + hit.slice(1);
}
// What it is and when it was made; a project has no such day worth saying
function tieIs(n) { return tieKindName(n.kind.type) + (n.at && n.kind.type !== 'SoftwareProject' ? ', ' + gmAgo(n.at) : ''); }
async function tieEnter(id, ref, title, kind, out) {
  var mine = ++TIE.seq, back = TIE.ref ? null : { view: GM.view };
  if (TIE.ref && TIE.ref !== ref && !out) TIE.trail.push({ id: TIE.id, ref: TIE.ref, title: TIE.title, kind: TIE.kind });
  if (back) { TIE.from = back; TIE.trail = []; }
  try {
    var got = await netJson('/story/links?id=' + encodeURIComponent(id)); if (mine !== TIE.seq || !document.getElementById('gm-stage')) return;
    tieTake(got.links || [], { id: id, ref: ref, title: title, kind: kind || tieKind(ref) });
  } catch (e) { if (mine === TIE.seq) { GM.failed = 'What this is tied to could not be read just now.'; gmSay(); GM.failed = ''; } }
}
// The kind is the first word of a thing's address
function tieKind(ref) { var k = String(ref).split(':')[0]; return { repo: 'SoftwareProject' }[k] || k.charAt(0).toUpperCase() + k.slice(1); }
function tieTake(links, me) {
  if (!gmWide()) mpSideClose(); gmGhost(true); Object.assign(TIE, me); TIE.links = links; TIE.placed = '';
  GM.hover = null; var tip = document.getElementById('gm-tip'); if (tip) tip.hidden = true;
  document.querySelectorAll('[data-mp="ties"]').forEach(function(b) { b.hidden = b.dataset.ref === me.ref; });
  GM.chosen = 'k:' + me.ref; GM.view = tieGoal(0.8); gmBar(); gmTimeRow(); gmSay(); mpHead(); gmFit(false);
}
function tieGoal(part) { var to = gmGoal(), el = document.getElementById('gm-stage'), cx = el.clientWidth / 2, cy = el.clientHeight / 2; return { z: to.z * part, x: cx - (cx - to.x) * part, y: cy - (cy - to.y) * part }; }
function tieBack() { var to = TIE.trail.pop(); if (!to) { tieLeave(); return; } if (document.getElementById('story-page')) storyOpen(to.ref); return tieEnter(to.id, to.ref, to.title, to.kind, true); }
function tieLeave() {
  TIE.seq++; if (!TIE.ref) return; document.querySelectorAll('[data-mp="ties"]').forEach(function(b) { b.hidden = false; }); gmGhost(false); TIE.ref = ''; TIE.trail = []; TIE.nodes = []; GM.hover = null; GM.chosen = '';
  if (GM.inside) imSet(); else if (GM.data) gmTake(GM.data, GM.at);
  if (TIE.from && TIE.from.view) GM.view = TIE.from.view; TIE.from = null; gmBar(); gmTimeRow(); gmSay(); mpHead(); gmDraw();
}
// A title belongs to its mark: a press on it is a press on the thing.
function tieRow(px, py) {
  var V = GM.view, z = V.z; return TIE.nodes.find(function(n) { var x = n.x * z + V.x, y = n.y * z + V.y; return !n.mid && Math.abs(y - py) < TIE.space.row * z / 2 && (n.side === 'left' ? px < x && px > x - (TIE.space.wide + 14) * z : px > x && px < x + (TIE.space.wide + 14) * z); }) || null;
}
// What is pressed becomes the middle, with its own ties around it, and its story stands at the side.
async function tiePress(n) {
  if (!n) { if (gmWide() && !mpSideClose()) mpBack(); return; }
  if (n.mid) { storyOpen(n.ref, document.getElementById('gm-canvas')); return; }
  if (!gmWide()) {   // a story would lie over the picture: it opens when the middle is pressed
    try { var d = await netJson('/story?ref=' + encodeURIComponent(n.ref)); if (d && d.id && TIE.ref) await tieEnter(d.id, n.ref, n.name, n.kind.type); } catch (e) { GM.failed = 'What this is tied to could not be read just now.'; gmSay(); GM.failed = ''; } return;
  }
  STORY.data = null; await storyOpen(n.ref, document.getElementById('gm-canvas'));
  if (STORY.ref === n.ref && STORY.data && STORY.data.id) await tieEnter(STORY.data.id, n.ref, n.name, n.kind.type);
}
// The same as a list, for who does not see the picture
function tieHearHtml() {
  return TIE.nodes.map(function(n) { return '<li><button type="button" tabindex="-1" data-story="' + gmText(n.ref) + '">' + gmText((n.mid ? '' : n.tie + ': ') + n.name) + '</button></li>'; }).join('');
}
function tieTipHtml(n) { return '<b>' + gmText(n.name) + '</b><span>' + gmText((n.tie ? n.tie + '. ' : '') + tieIs(n)) + '</span>'; }
// Words in so many lines at most, the last one cut with a mark when there is more
function tieRows(x, words, font, space, most) {
  var rows = [], word = ''; words.split(' ').forEach(function(p) { var next = word ? word + ' ' + p : p; if (word && gmWidth(x, next, font) > space) { rows.push(word); word = p; } else word = next; }); rows.push(word);
  if (rows.length > most) { rows = rows.slice(0, most); while (rows[most - 1].length > 6 && gmWidth(x, rows[most - 1] + '\u2026', font) > space) rows[most - 1] = rows[most - 1].slice(0, -2); rows[most - 1] += '\u2026'; } return rows;
}
function tiePaint(x, C, V, w, h) {
  var z = V.z, H = GM.hover, X = function(n) { return n.x * z + V.x; }, Y = function(n) { return n.y * z + V.y; }, ink = function(a) { return 'rgb(' + C.ink + ' / ' + a + ')'; }, tall = TIE.space.row >= 42, two = TIE.space.row >= 60, size = Math.max(11, (tall ? 15 : 13) * z), wide = TIE.space.wide * z;
  if (TIE.space.one && TIE.lines.length) {
    var m0 = TIE.nodes[0]; x.strokeStyle = ink(0.25); x.lineWidth = 1.2; x.beginPath();
    TIE.lines.forEach(function(l) { var ax = X(m0), by = Y(l.b); x.moveTo(ax, Y(m0)); x.lineTo(ax, by - 12 * z); x.quadraticCurveTo(ax, by, ax + 12 * z, by); x.lineTo(X(l.b), by); }); x.stroke();
  } else TIE.lines.forEach(function(l) {
    var on = H === l.b || GM.chosen === l.b.id, ax = X(l.a), ay = Y(l.a), bx = X(l.b), by = Y(l.b); x.strokeStyle = ink(on ? 0.7 : 0.2); x.lineWidth = on ? 2 : 1.2;
    x.beginPath(); x.moveTo(ax, ay); x.bezierCurveTo(ax + (bx - ax) * 0.55, ay, ax + (bx - ax) * 0.45, by, bx, by); x.stroke();
  });
  TIE.nodes.forEach(function(n) {
    var look = imLook(n.kind), r = n.r * Math.min(1.5, z), hollow = look[0] === 'ring' || look[0] === 'frame', col = C[look[1]] || C.text;
    x.fillStyle = C.bg; x.beginPath(); x.arc(X(n), Y(n), r + 3, 0, 7); x.fill(); x.beginPath(); imShape(x, look[0], X(n), Y(n), r);
    if (hollow) { x.strokeStyle = col; x.lineWidth = Math.max(1.5, r * 0.4); x.stroke(); } else { x.fillStyle = col; x.fill(); }
    if (H === n || GM.chosen === n.id) { x.strokeStyle = C.text; x.lineWidth = 1.5; x.beginPath(); x.arc(X(n), Y(n), r + 5, 0, 7); x.stroke(); }
  });
  x.textBaseline = 'middle';
  var fit = function(words, font, space) { if (gmWidth(x, words, font) <= space) return words; var s = words; while (s.length > 6 && gmWidth(x, s + '\u2026', font) > space) s = s.slice(0, Math.max(6, Math.floor(s.length * 0.92))); return s.replace(/\s+\S*$/, '') + '\u2026'; };
  var put = function(words, px, py, side, font, col) { x.font = font; x.fillStyle = col; x.textAlign = side === 'left' ? 'right' : side === 'right' ? 'left' : 'center'; x.fillText(words, px, py); };
  if (size * z >= 7) TIE.heads.forEach(function(g) { var bold = '600 ' + size + 'px ' + C.font, px = X(g) + (g.side === 'left' ? -14 : 14) * z;
    if (two) { var rows = tieRows(x, g.words + g.more, bold, wide, 2); rows.forEach(function(t, i) { put(t, px, Y(g) - (rows.length - 1 - i) * 19 * z, g.side, bold, C.muted); }); return; }   // a second line where one is too short
    put(fit(g.words, '600 ' + size + 'px ' + C.font, wide - gmWidth(x, g.more, '600 ' + size + 'px ' + C.font)) + g.more, X(g) + (g.side === 'left' ? -14 : 14) * z, Y(g), g.side, '600 ' + size + 'px ' + C.font, C.muted); });
  if (size * z >= 7) TIE.nodes.forEach(function(n) {
    if (n.mid) return; var font = '400 ' + size + 'px ' + C.font, px = X(n) + (n.side === 'left' ? -14 : 14) * Math.max(1, z); var rows = two ? tieRows(x, n.name, font, wide, 2) : [fit(n.name, font, wide)]; rows.forEach(function(t, i) { put(t, px, Y(n) + i * 19 * z, n.side, font, C.text); });
    if (tall) put(tieIs(n), px, Y(n) + rows.length * 19 * z, n.side, '400 12px ' + C.font, C.muted);   // there is space for what it is and when
  });
  var m = TIE.nodes[0]; if (!m) return; var bold = '600 ' + Math.max(13, size + 1) + 'px ' + C.font, rows;
  if (TIE.space.one) {
    rows = tieRows(x, m.name, bold, TIE.space.wide, 2); rows.forEach(function(s, i) { put(s, X(m) + 24, Y(m) + (i - (rows.length - 1) / 2) * 18, 'right', bold, C.text); });
    if (TIE.nodes.length === 1) put('Nothing is recorded as tied to this.', X(m) + 24, Y(m) + 44, 'right', '400 13px ' + C.font, C.muted); return;
  }
  rows = tieRows(x, m.name, bold, Math.min(250, TIE.space.reach * 2 - 40) * Math.max(0.8, z), 3);
  x.lineJoin = 'round'; x.lineWidth = 5; x.strokeStyle = C.bg; rows.forEach(function(s, i) { var py = Y(m) + 26 + i * 18; x.font = bold; x.textAlign = 'center'; x.strokeText(s, X(m), py); put(s, X(m), py, '', bold, C.text); });
  if (TIE.nodes.length === 1) put('Nothing is recorded as tied to this.', X(m), Y(m) + 40 + rows.length * 18, '', '400 13px ' + C.font, C.muted);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { TIE, tiePlace, tieBuild, tieOnce, tieWords, tieKind, tieHearHtml };
