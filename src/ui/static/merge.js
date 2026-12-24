/* Merge two duplicates, by hand: the plan first (what each one is, what the result will be, how to
 * undo it), then one click, then Undo. One pair at a time; there is no bulk form. The routes are
 * src/api/merge_ui.py. Pages that offer a merge give this a place to draw (an element id) and
 * embed mergeHtmlFor(id) in what they paint, so a repaint never loses the plan being read. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homePost } = require('./home.js');
}
// host: where it draws. w, l: the one that stays and the one folded in. plan: the server's reading.
// said: what happened. done: the folded record's id, kept so Undo knows what to put back.
const MERGE = { host: null, w: null, l: null, plan: null, error: '', reason: '', busy: false, said: null, done: null, turn: 0, opts: {} };

function mergeCard(role, s) {
  return '<div class="merge-card"><div class="merge-role">' + homeText(role) + '</div>' +
    '<div class="merge-label">' + homeText(s.label) + '</div>' +
    '<div class="merge-meta">' + homeText(s.kind.charAt(0).toUpperCase() + s.kind.slice(1)) + ' · ' + homeText(s.state) + ' · ' +
    s.links + (s.links === 1 ? ' link' : ' links') + ' · ' + s.facts + (s.facts === 1 ? ' fact' : ' facts') + '</div>' +
    (s.text ? '<div class="merge-text">' + homeText(s.text) + '</div>' : '') + '</div>';
}
function mergeHtml(m) {
  if (!m.w) return '';
  var head = '<section class="merge" role="group" aria-labelledby="merge-h" tabindex="-1">';
  var close = '<button type="button" class="home-act" data-merge="close">Close</button>';
  if (m.done) {
    return head + '<h3 id="merge-h">Merged</h3><p role="status">' + homeText(m.said || '') + '</p>' +
      (m.done.undone ? '' : '<button type="button" class="home-act" data-merge="undo"' + (m.busy ? ' disabled aria-busy="true"' : '') + '>' + (m.busy ? 'Working…' : 'Undo') + '</button> ') + close + '</section>';
  }
  if (m.error) return head + '<h3 id="merge-h">Merge</h3><p class="merge-bad" role="alert">' + homeText(m.error) + '</p>' + close + '</section>';
  if (!m.plan) return head + '<h3 id="merge-h">Merge</h3><p role="status">Reading both…</p></section>';
  var p = m.plan, needs = p.needs_reason;
  return head + '<h3 id="merge-h">Merge these two?</h3>' +
    '<div class="merge-pair">' + mergeCard('Stays', p.winner) + mergeCard('Folded in', p.loser) + '</div>' +
    '<button type="button" class="home-act" data-merge="swap"' + (m.busy ? ' disabled' : '') + '>Keep the other one instead</button>' +
    (p.refused ? '<p class="merge-bad" role="alert">' + homeText(p.refused) + '</p>' :
      '<ul class="merge-result">' + p.result.map(function(x) { return '<li>' + homeText(x) + '</li>'; }).join('') + '</ul>' +
      '<p class="merge-undo">' + homeText(p.undo) + '</p>' +
      '<label class="merge-why">Why are these the same' + (needs ? '' : ' (optional)') + '? <input type="text" data-merge-why value="' + homeText(m.reason) + '" autocomplete="off"' + (needs ? ' required' : '') + '></label>') +
    (m.said ? '<p class="merge-bad" role="alert">' + homeText(m.said) + '</p>' : '') +
    '<div class="merge-acts">' + (p.refused ? '' : '<button type="button" class="home-act merge-go" data-merge="go"' + (m.busy ? ' disabled aria-busy="true"' : '') + '>' + (m.busy ? 'Merging…' : 'Merge these two') + '</button> ') +
    '<button type="button" class="home-act" data-merge="cancel"' + (m.busy ? ' disabled' : '') + '>Cancel</button></div></section>';
}
// pages call this inside what they paint
function mergeHtmlFor(host) { return MERGE.host === host ? mergeHtml(MERGE) : ''; }
function mergePaint(focus) {
  if (typeof document === 'undefined' || !MERGE.host) return;
  var el = document.getElementById(MERGE.host); if (!el) return;
  var typing = document.activeElement && document.activeElement.matches && document.activeElement.matches('[data-merge-why]');
  if (typing && !focus) return;
  el.innerHTML = mergeHtml(MERGE);
  // focus lands on the panel itself, never on the Merge button, so a stray Enter cannot merge
  if (focus === 'plan') { var g = el.querySelector('.merge'); if (g) g.focus({ preventScroll: false }); }
  if (focus === 'why') { var w = el.querySelector('[data-merge-why]'); if (w) { w.focus(); w.setSelectionRange(w.value.length, w.value.length); } }
}
async function mergeRead() {
  var turn = ++MERGE.turn;
  MERGE.plan = null; MERGE.error = ''; MERGE.said = null; mergePaint();
  try {
    var res = await fetch('/merge/plan?winner=' + encodeURIComponent(MERGE.w) + '&loser=' + encodeURIComponent(MERGE.l));
    var out = await res.json();
    if (turn !== MERGE.turn) return;
    if (!res.ok || !out.ok) MERGE.error = out.detail || 'The plan could not be read (error ' + res.status + ').';
    else MERGE.plan = out;
  } catch (e) {
    if (turn !== MERGE.turn) return;
    MERGE.error = 'Could not reach the console: ' + ((e && e.message) || e) + '.';
  }
  mergePaint('plan');
}
function mergeOpen(host, winner, loser, opts) {
  Object.assign(MERGE, { host: host, w: winner, l: loser, plan: null, error: '', reason: '', busy: false, said: null, done: null, opts: opts || {} });
  mergeRead();
}
function mergeClose() {
  var el = typeof document !== 'undefined' && MERGE.host && document.getElementById(MERGE.host);
  MERGE.turn++; Object.assign(MERGE, { host: null, w: null, l: null, plan: null, error: '', reason: '', busy: false, said: null, done: null });
  if (el) el.innerHTML = '';
}
// One merge, once: a second click while it is in flight does nothing.
async function mergeGo(post) {
  if (MERGE.busy || !MERGE.plan || MERGE.plan.refused) return;
  if (MERGE.plan.needs_reason && !MERGE.reason.trim()) { MERGE.said = 'Say why these are the same first.'; mergePaint('why'); return; }
  MERGE.busy = true; MERGE.said = null; mergePaint();
  var out = await (post || homePost)('/merge/do', { winner: MERGE.w, loser: MERGE.l, because: MERGE.reason.trim(), candidate: MERGE.opts.candidate == null ? null : MERGE.opts.candidate });
  MERGE.busy = false;
  if (out && out.ok === true) {
    MERGE.done = { loser: out.loser || MERGE.l }; MERGE.said = out.detail || 'Merged.';
    if (MERGE.opts.after) MERGE.opts.after();
  } else MERGE.said = (out && out.detail) || 'It was not merged, and nothing was changed.';
  mergePaint('plan');
  return MERGE.done;
}
async function mergeUndo(post) {
  if (MERGE.busy || !MERGE.done || MERGE.done.undone) return;
  MERGE.busy = true; mergePaint();
  var out = await (post || homePost)('/merge/undo', { loser: MERGE.done.loser, because: MERGE.reason.trim() });
  MERGE.busy = false;
  if (out && out.ok === true) { MERGE.done.undone = true; MERGE.said = out.detail || 'Put back.'; if (MERGE.opts.after) MERGE.opts.after(); }
  else MERGE.said = (out && out.detail) || 'It could not be undone.';
  mergePaint('plan');
}
function mergeClick(e) {
  var b = e.target.closest && e.target.closest('[data-merge]');
  if (!b || !b.closest('.merge')) return;
  var what = b.dataset.merge;
  if (what === 'swap') { var t = MERGE.w; MERGE.w = MERGE.l; MERGE.l = t; mergeRead(); }
  else if (what === 'go') mergeGo();
  else if (what === 'undo') mergeUndo();
  else mergeClose();
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', mergeClick);
  document.addEventListener('input', function(e) { if (e.target.matches && e.target.matches('[data-merge-why]')) MERGE.reason = e.target.value; });
  document.addEventListener('keydown', function(e) {
    if (e.key === 'Escape' && MERGE.host && e.target.closest && e.target.closest('.merge') && !MERGE.busy) mergeClose();
    if (e.key === 'Enter' && e.target.matches && e.target.matches('[data-merge-why]')) { e.preventDefault(); mergeGo(); }
  });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { mergeHtml, mergeHtmlFor, mergeOpen, mergeGo, mergeUndo, MERGE };
