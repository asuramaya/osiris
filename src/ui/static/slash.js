// Slash commands in the message box: while the first word is being typed after a "/", the ones that fit
// stand above it. Arrows choose, Tab or Enter fills in, Escape closes. A full command is sent by Enter like
// any other message: the session's own harness runs it.
var SLASH = { job: null, list: null, shown: [], at: 0, shut: '' };

// The page's own: chosen here, never sent. A phone has no other way to give a picture.
const SLASH_HERE = [{ name: 'picture', about: 'Add a picture to this message, or paste or drop one', of: 'this page', run: function() { pasteChoose(); } }];

// The commands that fit what is typed: those that start with it first, then those that hold it.
function slashMatches(list, typed) {
  var m = /^\/([^\s]*)$/.exec(typed || ''); if (!m) return [];
  var q = m[1].toLowerCase(), first = [], then = [];
  (list || []).forEach(function(c) {
    var n = c.name.toLowerCase(), i = n.indexOf(q);
    if (i === 0 || n.split(/[:-]/).some(function(w) { return q && w.indexOf(q) === 0; })) first.push(c);
    else if (i > 0 || (q.length > 2 && c.about.toLowerCase().indexOf(q) >= 0)) then.push(c);
  });
  var rank = function(c) { return c.name.toLowerCase().indexOf(q) === 0 ? 0 : 1; };
  return first.sort(function(a, b) { return rank(a) - rank(b); }).concat(then);
}
function slashHtml(shown, at) {
  return shown.map(function(c, i) {
    return '<div class="slash-row" role="option" id="slash-' + i + '" data-slash="' + homeText(c.name) + '" aria-selected="' + (i === at) + '"><span class="slash-name">/' + homeText(c.name) + '</span><span class="slash-about">' + homeText(c.about) + '</span><span class="slash-of">' + homeText(c.of) + '</span></div>';
  }).join('');
}
function slashBox() { return document.getElementById('talk-text'); }
function slashOpen() { return SLASH.shown.length > 0; }
async function slashRead(job) {
  if (SLASH.job === job && SLASH.list) return;
  SLASH.job = job; SLASH.list = null;
  try {
    var res = await (typeof netFetch === 'function' ? netFetch : fetch)('/sessions/' + encodeURIComponent(job) + '/commands'), out = await res.json();
    if (SLASH.job === job) { SLASH.list = res.ok ? SLASH_HERE.concat(out.commands) : null; slashPaint(); }
  } catch (e) { if (SLASH.job === job) SLASH.job = null; /* asked again at the next key */ }
}
function slashPaint() {
  var t = slashBox(), host = document.getElementById('slash-list'); if (!t || !host) { SLASH.shown = []; return; }
  var typed = t.value, job = typeof TALK !== 'undefined' && TALK.about && TALK.about.id;
  if (typed.charAt(0) === '/' && job) slashRead(job);
  var was = SLASH.shown[SLASH.at] && SLASH.shown[SLASH.at].name;
  SLASH.shown = SLASH.job === job && document.activeElement === t && typed !== SLASH.shut ? slashMatches(SLASH.list, typed) : [];
  if (typed !== SLASH.shut) SLASH.shut = '';
  SLASH.at = typed === SLASH.typed ? Math.max(0, SLASH.shown.findIndex(function(c) { return c.name === was; })) : 0; SLASH.typed = typed;
  host.hidden = !slashOpen(); host.innerHTML = slashHtml(SLASH.shown, SLASH.at);
  t.setAttribute('aria-expanded', String(slashOpen()));
  if (slashOpen()) { t.setAttribute('aria-activedescendant', 'slash-' + SLASH.at); var row = host.children[SLASH.at]; if (row) row.scrollIntoView({ block: 'nearest' }); } else t.removeAttribute('aria-activedescendant');
}
function slashTake(name) {
  var t = slashBox(); if (!t) return;
  var here = SLASH_HERE.find(function(c) { return c.name === name; });
  if (here) { t.value = ''; t.dispatchEvent(new Event('input', { bubbles: true })); here.run(); return; }
  t.value = '/' + name + ' '; t.focus({ preventScroll: true }); t.setSelectionRange(t.value.length, t.value.length);
  t.dispatchEvent(new Event('input', { bubbles: true }));
}
function slashKey(e) {
  if (e.target.id !== 'talk-text' || !slashOpen() || e.isComposing || e.ctrlKey || e.metaKey || e.altKey) return;
  var n = SLASH.shown.length, one = SLASH.shown[SLASH.at];
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') SLASH.at = (SLASH.at + (e.key === 'ArrowDown' ? 1 : n - 1)) % n;
  else if (e.key === 'Escape') SLASH.shut = e.target.value;
  else if (e.key === 'Tab' && !e.shiftKey) { slashTake(one.name); }
  else if (e.key === 'Enter' && !e.shiftKey) { if (e.target.value === '/' + one.name && SLASH_HERE.indexOf(one) < 0) return; slashTake(one.name); }   // typed in full: Enter sends it
  else return;
  e.preventDefault(); e.stopPropagation(); slashPaint();
}
if (typeof document !== 'undefined') {
  document.addEventListener('keydown', slashKey, true);
  document.addEventListener('input', function(e) { if (e.target.id === 'talk-text') slashPaint(); });
  document.addEventListener('focusout', function(e) { if (e.target.id === 'talk-text') setTimeout(slashPaint, 0); });
  document.addEventListener('focusin', function(e) { if (e.target.id === 'talk-text') slashPaint(); });
  // mousedown, so the box keeps its focus and the list does not close under the pointer
  document.addEventListener('mousedown', function(e) { var row = e.target.closest && e.target.closest('[data-slash]'); if (row) { e.preventDefault(); slashTake(row.dataset.slash); } });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { slashMatches: slashMatches, slashHtml: slashHtml };
