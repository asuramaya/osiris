/* A tab older than the server. After a deploy an open tab keeps running the scripts it loaded.
 * The page carries the build it was loaded with (a meta tag the server fills in), GET /global
 * says which build runs now, and when they differ:
 *   - a hidden tab with nothing typed and nothing open reloads itself, on the same address;
 *   - a visible tab shows one quiet item at the left of the bottom bar, "New version, reload",
 *     and never reloads by itself (it may be mid-sentence).
 * Never a reload while a text box holds words, a menu or dialog is open, or a code is on screen.
 * The one hook with the bottom bar (chin.js): chinRead() calls staleSeen(build) after each good
 * answer, and chinBarHtml() puts staleItemHtml() first. */
var STALE = { mine: null, now: null, reloading: false };

// pure
function staleDiffers(mine, now) {
  var ok = function(b) { return typeof b === 'string' && b !== '' && b !== 'unknown'; };
  return ok(mine) && ok(now) && mine !== now;
}

// What is in the way of a reload, in words; '' when nothing is. `doc` is the document.
function staleBusy(doc) {
  var shown = function(el) { return !el.hidden && !(el.closest && el.closest('[hidden]')); };
  var q = function(sel) { return Array.prototype.slice.call(doc.querySelectorAll(sel)).filter(shown); };
  var typed = q('textarea, input:not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]):not([type=hidden]):not([type=range]):not([type=color])').filter(function(e) { return String(e.value || '').trim() !== ''; });
  if (typed.length) return 'something is typed in a box';
  if (q('[contenteditable=""], [contenteditable="true"]').filter(function(e) { return String(e.textContent || '').trim() !== ''; }).length) return 'something is typed in a box';
  if (q('dialog[open], [role=dialog], [aria-modal=true]').length) return 'a dialog is open';
  if (q('details[open], [role=menu]').length) return 'a menu is open';
  if (q('[data-no-reload], #athome-code-value').length || (typeof ATHOME_CODE_SHOWN !== 'undefined' && ATHOME_CODE_SHOWN)) return 'a code is on screen';
  return '';
}

// 'reload' (hidden tab, safe), 'offer' (visible tab, or something in the way), or '' (current)
function staleAction(mine, now, hidden, busy) {
  if (!staleDiffers(mine, now)) return '';
  return hidden && !busy ? 'reload' : 'offer';
}

function staleItemHtml() {
  if (!staleDiffers(STALE.mine, STALE.now)) return '';
  return '<button type="button" class="chin-item chin-stale" data-stale="reload" title="A new version of this page is ready. Reload to use it." aria-label="A new version of this page is ready. Reload to use it.">' +
    '<span class="chin-glyph" aria-hidden="true">\u21BB</span><span class="chin-text">New version, reload</span></button>';
}

function staleReload() {
  if (STALE.reloading) return;
  STALE.reloading = true;
  location.reload();                       // the same address, hash and query included
}

function staleSeen(now) {
  if (typeof now !== 'string') return;
  STALE.now = now;
  if (STALE.mine === null) return;
  var action = staleAction(STALE.mine, now, typeof document !== 'undefined' && document.hidden, typeof document !== 'undefined' ? staleBusy(document) : '');
  if (action === 'reload') staleReload();
  else if (typeof chinPaint === 'function') chinPaint();
}

async function staleCheck() {
  try {
    var r = await fetch('/global', { headers: { Accept: 'application/json' } });
    if (r.ok) staleSeen((await r.json()).build);
  } catch (e) { /* the next look will do */ }
}

if (typeof window !== 'undefined' && typeof document !== 'undefined') {
  var staleMeta = document.querySelector('meta[name=osiris-build]');
  STALE.mine = staleMeta ? (staleMeta.getAttribute('content') || '') : '';
  document.addEventListener('click', function(e) {
    var t = e.target && e.target.closest ? e.target.closest('[data-stale=reload]') : null;
    if (t) { e.preventDefault(); staleReload(); }
  });
  // a tab nobody is looking at is not polled by the bottom bar: look once as it goes out of
  // sight, then now and then while it stays hidden (one small answer each)
  document.addEventListener('visibilitychange', function() { if (document.hidden) staleCheck(); });
  setInterval(function() { if (document.hidden) staleCheck(); }, 90000);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { STALE, staleDiffers, staleBusy, staleAction, staleItemHtml, staleSeen };
