/* Filing suggestions and possible duplicates inside Needs you. The server (orchestrator/needs.py)
 * gives two FOLDED rows, "14 notes to file" and "3 possible duplicates", each with its children;
 * a folded row counts once everywhere. This file draws what opens in place when one is chosen, and
 * does the person's own clicks: Yes / No / Later on notes (one at a time or ticked together), Undo
 * after a No, and on a duplicate "Not the same" or "Compare and merge" (which opens merge.js for
 * that pair: nothing is ever merged from the list itself, and a pair of people never offers it).
 *
 * details.js uses three things from here: sugScoped(needs, scope) when it builds rows,
 * sugLowerHtml(row) for the open row, and the click handler this file adds itself. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText } = require('./home.js');
}
const SUG_LATER = [['evening', 'This evening'], ['tomorrow', 'Tomorrow morning'], ['week', 'Next week'], ['change', 'When it changes']];
// ticked: ids ticked in the open list. said: what the last act answered. laterFor: ids waiting for a time.
var SUG = { ticked: new Set(), said: null, laterFor: null, busy: false, undo: [], shown: null, open: new Set() };

function sugFoldedTitle(source, n) {
  return source === 'notes' ? n + (n === 1 ? ' note' : ' notes') + ' to file' : n + ' possible ' + (n === 1 ? 'duplicate' : 'duplicates');
}

// The folded rows for the scope the details view is in. Global: as the server sent them. A project:
// only the notes that would be filed there (a duplicate has no project of its own, so none). An agent:
// none. A row with nothing left in scope is dropped; one with fewer keeps its true count.
// The words of a folded row are not in the first answer of Needs you (its count only, children_pending): they are
// read when the row is opened, kept for a minute, and put into the row wherever it is drawn.
var SUGKIDS = {};
function sugFill(n) {
  var k = n && n.children_pending && SUGKIDS[n.source];
  if (!k || !k.row || Date.now() - k.at > 60000) return n;
  return Object.assign({}, n, { children: k.row.children || [], children_pending: false, title: k.row.title || n.title });
}
async function sugLoad(source) {
  var k = SUGKIDS[source] || (SUGKIDS[source] = {});
  if (k.loading || (k.row && Date.now() - k.at < 60000)) return;
  k.loading = true;
  try { var got = await netJson('/needs/children?kind=' + encodeURIComponent(source)); if (got && got.row) { k.row = got.row; k.at = Date.now(); } }
  catch (e) { k.error = (e && e.message) || 'It could not be read.'; }
  k.loading = false;
  if (typeof detPaint === 'function') detPaint(true);
}
function sugScoped(needs, scope) {
  var kind = scope && scope.kind || 'global';
  return (needs || []).map(function(n0) {
    var n = sugFill(n0);
    if (!n || !n.folded || kind === 'global') return n;
    // only a count is known: a project shows no row for it, and arriving on a page never reads the words
    if (kind !== 'project' || n.children_pending) return null;
    var kids = (n.children || []).filter(function(c) { return c.project && String(c.project).toLowerCase() === String(scope.id).toLowerCase(); });
    return kids.length ? Object.assign({}, n, { children: kids, title: sugFoldedTitle(n.source, kids.length) }) : null;
  }).filter(Boolean);
}

function sugCheck(id) {
  return '<input type="checkbox" class="det-tick" data-sug-tick="' + homeText(id) + '"' + (SUG.ticked.has(id) ? ' checked' : '') + ' aria-label="Select this one">';
}
function sugNoteHtml(c) {
  var later = SUG.laterFor && SUG.laterFor.indexOf(c.id) >= 0;
  return '<li class="sug-row">' + sugCheck(c.id) + '<div class="sug-main"><p class="sug-say">' + homeText(c.title) + '</p><p class="home-quiet">' + homeText(c.stands) + '</p></div>' +
    '<div class="sug-acts"><button type="button" class="home-act" data-sug-one="yes:' + homeText(c.id) + '">Yes</button> ' +
    '<button type="button" class="home-act" data-sug-one="no:' + homeText(c.id) + '">No</button> ' +
    '<button type="button" class="home-act" data-sug-one="later:' + homeText(c.id) + '"' + (later ? ' aria-expanded="true"' : '') + '>Later</button></div></li>';
}
function sugSide(x) {
  var lines = x.lines || [x.label];
  return '<div class="sug-card"><span class="sug-kind">' + homeText(x.kind) + '</span><span class="sug-name">' + homeText(lines[0] || x.label) + '</span>' +
    lines.slice(1).map(function(l) { return '<span class="sug-line">' + homeText(l) + '</span>'; }).join('') + '</div>';
}
function sugDupHtml(c) {
  var can = !c.person, host = c.a && c.b;
  return '<li class="sug-row sug-dup">' + sugCheck(c.id) + '<div class="sug-main"><div class="sug-pair">' + (host ? sugSide(c.a) + '<span class="sug-vs" aria-hidden="true">and</span>' + sugSide(c.b) : '') + '</div>' +
    (c.differs ? '<p class="home-quiet">' + homeText(c.differs) + '</p>' : '') +
    '<p class="home-quiet">' + homeText(c.plain || '') + '</p>' +
    (c.check ? '<p class="sug-check"><strong>To check:</strong> ' + homeText(c.check) + '</p>' : '') +
    (c.person ? '<p class="home-quiet">These are people. A person is never merged from here.</p>' : '') + '</div>' +
    '<div class="sug-acts"><button type="button" class="home-act" data-sug-same="' + homeText(c.candidate) + '">Not the same</button>' +
    (can ? ' <button type="button" class="home-act" data-sug-merge="' + homeText(c.a.id) + ':' + homeText(c.b.id) + ':' + homeText(c.candidate) + '">Compare and merge</button>' : '') + '</div></li>';
}
// What each group is called on its line; the count comes first.
const SUG_GROUPS = { view: function(n) { return n + (n === 1 ? ' looks' : ' look') + ' like another view of the same session'; },
  check: function(n) { return n + ' where several agents work: check by hand'; },
  probably: function(n) { return n + (n === 1 ? ' is' : ' are') + ' probably that one'; } };
function sugGroups(kids) {
  var order = ['view', 'check', 'probably'], out = [];
  order.forEach(function(k) { var m = kids.filter(function(c) { return c.group === k; }); if (m.length) out.push({ key: k, kids: m }); });
  var rest = kids.filter(function(c) { return !SUG_GROUPS[c.group]; });
  return { groups: out, rest: rest };
}
function sugGroupHtml(g) {
  var open = SUG.open.has(g.key), ids = g.kids.map(function(c) { return c.id; });
  var n = ids.filter(function(i) { return SUG.ticked.has(i); }).length;
  var head = '<button type="button" class="sug-gh" data-sug-group="' + g.key + '" aria-expanded="' + open + '"><span aria-hidden="true">' + (open ? '\u25BE' : '\u25B8') + '</span> ' + homeText(SUG_GROUPS[g.key](g.kids.length)) + '</button>';
  if (!open) return '<section class="sug-group">' + head + '</section>';
  var bar = '<div class="sug-bar" role="group" aria-label="For the ones ticked in this group"><label><input type="checkbox" data-sug-allgroup="' + g.key + '"' + (n === ids.length ? ' checked' : '') + '> Select all ' + ids.length + '</label> ' +
    '<button type="button" class="home-act" data-sug-samebulk="' + g.key + '"' + (n ? '' : ' disabled') + '>Not the same</button> <span class="home-quiet">' + (n ? n + ' ticked' : 'Tick the ones that are not the same') + '</span></div>';
  return '<section class="sug-group">' + head + bar + '<ul class="sug-list">' + g.kids.map(sugDupHtml).join('') + '</ul></section>';
}
function sugBarHtml(kids) {
  var n = SUG.ticked.size;
  return '<div class="sug-bar" role="group" aria-label="For the ones ticked"><label><input type="checkbox" data-sug-all' + (kids.length && n === kids.length ? ' checked' : '') + '> Select all</label> ' +
    '<button type="button" class="home-act" data-sug-bulk="yes"' + (n ? '' : ' disabled') + '>Yes</button> <button type="button" class="home-act" data-sug-bulk="no"' + (n ? '' : ' disabled') + '>No</button> ' +
    '<button type="button" class="home-act" data-sug-bulk="later"' + (n ? '' : ' disabled') + '>Later</button> <span class="home-quiet">' + (n ? n + ' ticked' : 'Tick several to answer them together') + '</span></div>';
}
function sugLaterHtml() {
  if (!SUG.laterFor) return '';
  return '<div class="det-later" role="group" aria-label="Put it off until">' + SUG_LATER.map(function(w) { return '<button type="button" class="home-act" data-sug-when="' + w[0] + '">' + w[1] + '</button>'; }).join(' ') +
    ' <button type="button" class="home-act" data-sug-when="cancel">Not now</button></div>';
}
function sugSaidHtml() {
  if (!SUG.said) return '';
  return '<div class="home-result ' + (SUG.said.ok ? 'ok' : 'bad') + '" role="' + (SUG.said.ok ? 'status' : 'alert') + '">' + homeText(SUG.said.text) +
    (SUG.undo.length ? ' <button type="button" class="home-act" data-sug-undo="1">Undo</button>' : '') + '</div>';
}

// The lower part for a folded row: its children, in place.
function sugLowerHtml(r) {
  var raw = sugFill(r.raw || r), kids = raw.children || [], notes = raw.source === 'notes';
  if (raw.children_pending) {      // opened: now its words are read
    sugLoad(raw.source);
    var err = SUGKIDS[raw.source] && SUGKIDS[raw.source].error;
    return '<h3 class="det-h">' + homeText(raw.title) + '</h3>' + (err ?
      '<p class="home-result bad" role="alert">' + homeText(err) + ' <button type="button" class="home-act" data-sug-retry>Try again</button></p>' :
      '<p class="home-quiet" role="status">Reading them\u2026</p>');
  }
  // what was said, ticked or asked belongs to the list it was done in: another list starts clean
  if (SUG.shown !== raw.source) { SUG.shown = raw.source; SUG.said = null; SUG.undo = []; SUG.laterFor = null; SUG.ticked = new Set(); }
  var head = '<h3 class="det-h">' + homeText(raw.title) + '</h3>' +
    '<p class="home-quiet">' + (notes ? 'These notes belong to no project yet; this is where they seem to belong. Yes files it, No leaves it out, Later asks again.' :
      'These records may be the same one. Nothing is merged from this list.') + '</p>';
  var list;
  if (notes) list = '<ul class="sug-list">' + kids.map(sugNoteHtml).join('') + '</ul>';
  else { var g = sugGroups(kids); list = g.groups.map(sugGroupHtml).join('') + (g.rest.length ? (g.groups.length ? '<h4 class="det-h">The others</h4>' : '') + '<ul class="sug-list">' + g.rest.map(sugDupHtml).join('') + '</ul>' : ''); }
  return head + (notes ? sugBarHtml(kids) : '') + sugLaterHtml() + list + sugSaidHtml() +
    '<div id="det-merge">' + (typeof mergeHtmlFor === 'function' ? mergeHtmlFor('det-merge') : '') + '</div>';
}

// ── The person's clicks ─────────────────────────────────────────────────────
function sugRefresh() {
  if (typeof detLoad === 'function') detLoad();
  if (typeof detPaint === 'function') detPaint(true);
}
function sugZone() { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'; } catch (e) { return 'UTC'; } }
function sugCount(out, verb) {
  var done = out && typeof out.done === 'number' ? out.done : (out && Array.isArray(out.done) ? out.done.length : 0), asked = out && out.asked != null ? out.asked : done;
  return done === asked ? verb + ' ' + done + '.' : verb + ' ' + done + ' of ' + asked + '; the rest could not be.';
}
async function sugJudge(decision, ids) {
  if (!ids.length || SUG.busy) return;
  SUG.busy = true;
  var out = await homePost('/proposals/judge', { decision: decision === 'yes' ? 'accept' : 'reject', refs: ids });
  SUG.busy = false;
  var ok = out && !out.error && out.done > 0;
  SUG.undo = decision === 'no' && ok ? (out.results || []).filter(function(x) { return x.ok; }).map(function(x) { return x.ref; }) : [];
  SUG.said = { ok: !!ok, text: ok ? sugCount(out, decision === 'yes' ? 'Filed' : 'Left out') : ((out && (out.error || out.detail)) || 'That could not be done.') };
  ids.forEach(function(i) { SUG.ticked.delete(i); });
  sugRefresh();
}
async function sugLater(when, ids) {
  if (!ids.length || SUG.busy) return;
  SUG.busy = true;
  var out = await homePost('/needs/later', { items: ids.map(function(i) { return { source: 'note', id: i }; }), when: when, tz: sugZone(), date: null });
  SUG.busy = false; SUG.laterFor = null; SUG.undo = [];
  var n = out && Array.isArray(out.done) ? out.done.length : 0;
  SUG.said = { ok: n > 0, text: n > 0 ? 'Put off ' + (out.words || '') + ' (' + n + ').' : ((out && out.failed && out.failed[0] && out.failed[0].why) || (out && out.detail) || 'That could not be done.') };
  ids.forEach(function(i) { SUG.ticked.delete(i); });
  sugRefresh();
}
async function sugReopen() {
  var refs = SUG.undo.slice(); if (!refs.length || SUG.busy) return;
  SUG.busy = true; var back = 0;
  for (var i = 0; i < refs.length; i++) { var out = await homePost('/proposals/reopen', { ref: refs[i] }); if (out && out.ok) back++; }
  SUG.busy = false; SUG.undo = [];
  SUG.said = { ok: back > 0, text: back ? 'Brought back ' + back + '.' : 'That could not be undone.' };
  sugRefresh();
}
async function sugNotSame(candidate) {
  if (SUG.busy) return; SUG.busy = true;
  var out = await homePost('/merge-candidates/' + encodeURIComponent(candidate) + '/resolve', { decision: 'rejected' });
  SUG.busy = false; SUG.undo = [];
  var ok = out && out.resolved === 'rejected';
  SUG.said = { ok: !!ok, text: ok ? 'Marked as not the same.' : ((out && out.detail) || 'That could not be done.') };
  sugRefresh();
}
async function sugNotSameMany(kids) {
  if (!kids.length || SUG.busy) return; SUG.busy = true; var done = 0;
  for (var i = 0; i < kids.length; i++) {
    var out = await homePost('/merge-candidates/' + encodeURIComponent(kids[i].candidate) + '/resolve', { decision: 'rejected' });
    if (out && out.resolved === 'rejected') { done++; SUG.ticked.delete(kids[i].id); }
  }
  SUG.busy = false; SUG.undo = [];
  SUG.said = { ok: done === kids.length, text: done === kids.length ? 'Marked ' + done + ' as not the same.' : 'Marked ' + done + ' of ' + kids.length + '; the rest could not be.' };
  sugRefresh();
}
function sugClick(e) {
  var t = e.target && e.target.closest ? e.target.closest('[data-sug-retry],[data-sug-one],[data-sug-bulk],[data-sug-when],[data-sug-undo],[data-sug-same],[data-sug-merge],[data-sug-tick],[data-sug-all],[data-sug-group],[data-sug-allgroup],[data-sug-samebulk]') : null;
  if (!t) return;
  var d = t.dataset;
  if (d.sugRetry != null) { Object.keys(SUGKIDS).forEach(function(k) { SUGKIDS[k].error = ''; }); Object.keys(SUGKIDS).forEach(function(k) { sugLoad(k); }); if (typeof detPaint === 'function') detPaint(true); return; }
  if (d.sugTick != null) { if (t.checked) SUG.ticked.add(d.sugTick); else SUG.ticked.delete(d.sugTick); if (typeof detPaint === 'function') detPaint(true); return; }
  if (d.sugAll != null) {
    var cur = typeof detCurrent === 'function' ? detCurrent() : null, kids = cur && cur.raw && cur.raw.children || [];
    SUG.ticked = t.checked ? new Set(kids.map(function(k) { return k.id; })) : new Set(); if (typeof detPaint === 'function') detPaint(true); return;
  }
  if (d.sugAllgroup != null) {
    var cur2 = typeof detCurrent === 'function' ? detCurrent() : null, kids2 = ((cur2 && cur2.raw && cur2.raw.children) || []).filter(function(k) { return k.group === d.sugAllgroup; });
    kids2.forEach(function(k) { if (t.checked) SUG.ticked.add(k.id); else SUG.ticked.delete(k.id); }); if (typeof detPaint === 'function') detPaint(true); return;
  }
  e.preventDefault();
  if (d.sugGroup) { if (SUG.open.has(d.sugGroup)) SUG.open.delete(d.sugGroup); else SUG.open.add(d.sugGroup); if (typeof detPaint === 'function') detPaint(true); return; }
  if (d.sugSamebulk) {
    var cur3 = typeof detCurrent === 'function' ? detCurrent() : null;
    var inGroup = ((cur3 && cur3.raw && cur3.raw.children) || []).filter(function(k) { return k.group === d.sugSamebulk && SUG.ticked.has(k.id); });
    sugNotSameMany(inGroup); return;
  }
  if (d.sugOne) {
    var p = d.sugOne.indexOf(':'), act = d.sugOne.slice(0, p), id = d.sugOne.slice(p + 1);
    if (act === 'later') { SUG.laterFor = [id]; if (typeof detPaint === 'function') detPaint(true); } else sugJudge(act, [id]);
  } else if (d.sugBulk) {
    var ids = Array.from(SUG.ticked);
    if (d.sugBulk === 'later') { SUG.laterFor = ids; if (typeof detPaint === 'function') detPaint(true); } else sugJudge(d.sugBulk, ids);
  } else if (d.sugWhen) {
    if (d.sugWhen === 'cancel') { SUG.laterFor = null; if (typeof detPaint === 'function') detPaint(true); } else sugLater(d.sugWhen, SUG.laterFor || []);
  } else if (d.sugUndo) sugReopen();
  else if (d.sugSame) sugNotSame(d.sugSame);
  else if (d.sugMerge && typeof mergeOpen === 'function') {
    var parts = d.sugMerge.split(':');
    mergeOpen('det-merge', parts[0], parts[1], { after: function() { sugRefresh(); } });
  }
}
if (typeof document !== 'undefined' && document.addEventListener) document.addEventListener('click', sugClick);
if (typeof module !== 'undefined' && module.exports) module.exports = { SUGKIDS, sugFill, sugLoad, SUG, SUG_LATER, SUG_GROUPS, sugGroups, sugGroupHtml, sugFoldedTitle, sugScoped, sugNoteHtml, sugDupHtml, sugBarHtml, sugLowerHtml, sugSaidHtml };
