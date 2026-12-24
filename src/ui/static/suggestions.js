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
var SUG = { ticked: new Set(), said: null, laterFor: null, busy: false, undo: [], shown: null };

function sugFoldedTitle(source, n) {
  return source === 'notes' ? n + (n === 1 ? ' note' : ' notes') + ' to file' : n + ' possible ' + (n === 1 ? 'duplicate' : 'duplicates');
}

// The folded rows for the scope the details view is in. Global: as the server sent them. A project:
// only the notes that would be filed there (a duplicate has no project of its own, so none). An agent:
// none. A row with nothing left in scope is dropped; one with fewer keeps its true count.
function sugScoped(needs, scope) {
  var kind = scope && scope.kind || 'global';
  return (needs || []).map(function(n) {
    if (!n || !n.folded || kind === 'global') return n;
    if (kind !== 'project') return null;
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
  return '<div class="sug-card"><span class="sug-kind">' + homeText(x.kind) + '</span><span class="sug-name">' + homeText(x.label) + '</span></div>';
}
function sugDupHtml(c) {
  var can = !c.person, host = c.a && c.b;
  return '<li class="sug-row sug-dup"><div class="sug-main"><div class="sug-pair">' + (host ? sugSide(c.a) + '<span class="sug-vs" aria-hidden="true">and</span>' + sugSide(c.b) : '') + '</div>' +
    '<p class="home-quiet">' + homeText(c.plain || '') + '</p>' +
    (c.person ? '<p class="home-quiet">These are people. A person is never merged from here.</p>' : '') + '</div>' +
    '<div class="sug-acts"><button type="button" class="home-act" data-sug-same="' + homeText(c.candidate) + '">Not the same</button>' +
    (can ? ' <button type="button" class="home-act" data-sug-merge="' + homeText(c.a.id) + ':' + homeText(c.b.id) + ':' + homeText(c.candidate) + '">Compare and merge</button>' : '') + '</div></li>';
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
  var raw = r.raw || r, kids = raw.children || [], notes = raw.source === 'notes';
  // what was said, ticked or asked belongs to the list it was done in: another list starts clean
  if (SUG.shown !== raw.source) { SUG.shown = raw.source; SUG.said = null; SUG.undo = []; SUG.laterFor = null; SUG.ticked = new Set(); }
  var head = '<h3 class="det-h">' + homeText(raw.title) + '</h3>' +
    '<p class="home-quiet">' + (notes ? 'These notes belong to no project yet; this is where they seem to belong. Yes files it, No leaves it out, Later asks again.' :
      'These records may be the same one. Nothing is merged from this list.') + '</p>';
  var list = '<ul class="sug-list">' + kids.map(notes ? sugNoteHtml : sugDupHtml).join('') + '</ul>';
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
function sugClick(e) {
  var t = e.target && e.target.closest ? e.target.closest('[data-sug-one],[data-sug-bulk],[data-sug-when],[data-sug-undo],[data-sug-same],[data-sug-merge],[data-sug-tick],[data-sug-all]') : null;
  if (!t) return;
  var d = t.dataset;
  if (d.sugTick != null) { if (t.checked) SUG.ticked.add(d.sugTick); else SUG.ticked.delete(d.sugTick); if (typeof detPaint === 'function') detPaint(true); return; }
  if (d.sugAll != null) {
    var cur = typeof detCurrent === 'function' ? detCurrent() : null, kids = cur && cur.raw && cur.raw.children || [];
    SUG.ticked = t.checked ? new Set(kids.map(function(k) { return k.id; })) : new Set(); if (typeof detPaint === 'function') detPaint(true); return;
  }
  e.preventDefault();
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
if (typeof module !== 'undefined' && module.exports) module.exports = { SUG, SUG_LATER, sugFoldedTitle, sugScoped, sugNoteHtml, sugDupHtml, sugBarHtml, sugLowerHtml, sugSaidHtml };
