/* What the console has read is held for a while, so a page seen before stands at once and is then read again quietly.
 *
 *   heldRead(url, draw)     draws what is held in the same moment, asks the server, and draws again only when the answer is
 *                           another one. draw(data, old): old is true for what was held. Gives back the fresh answer, or
 *                           undefined when the page was left before it came (nothing is drawn then).
 *   heldLeave()             the page is left: every read it still waits for is ended. conversation.js calls it.
 *   heldAhead(what, read)   while the pointer rests on an element that matches the selector `what`, read(element, ask) may ask
 *                           for its page ahead: await ask(url). Two at a time, and ended when the pointer goes on.
 *   heldPut(key, data) and heldGet(key)   the same place for what a page wants back as it was left (never half-written
 *                           words alone: those also live where the page keeps its drafts).
 *
 * It lives in this tab's memory only and has a limit. Two readers of one address at the same time share one request.
 * What asks something of the person is never shown from here: such addresses are always asked afresh (heldNever), and in
 * the others whatever says that somebody waits is taken out of the held answer (heldCalm). */
const HELD = { most: 60, letters: 24e6, size: 0, got: new Map(), going: new Map(), page: {}, rest: 90, ahead: [], over: null, busy: 0 };

function heldNever(url) { return /^\/(needs|permissions|home|global)(\/|\?|$)/.test(url); }
// A held answer without what was only true when it was read: who is waited for, what is new for you, an open question.
const HELD_NOW = { waiting: 1, waits_for_you: 1, unread_for_you: 1, open_for: 1 };
function heldOpen(v) { return !!v && typeof v === 'object' && ((v.kind === 'question' && 'who' in v && (!v.tool || v.tool.ok == null)) || v.pile === 'yours'); }
function heldCalm(v) {
  if (Array.isArray(v)) return v.filter(function(x) { return !heldOpen(x); }).map(heldCalm);
  if (!v || typeof v !== 'object') return v;
  var out = {}; Object.keys(v).forEach(function(k) { if (!HELD_NOW[k]) out[k] = heldCalm(v[k]); });
  return out;
}

function heldDrop(key) { var h = HELD.got.get(key); if (h) { HELD.size -= h.size; HELD.got.delete(key); } }
function heldKeep(key, text, tag) {
  heldDrop(key); if (text.length > HELD.letters / 4) return;   // one very long answer never pushes all the others out
  HELD.got.set(key, { text: text, size: text.length, tag: tag || null }); HELD.size += text.length;
  while (HELD.got.size > HELD.most || HELD.size > HELD.letters) heldDrop(HELD.got.keys().next().value);   // the one not used for longest goes
}
function heldPut(key, data) { if (!heldNever(key)) heldKeep(key, JSON.stringify(data)); }
function heldGet(key) {
  var h = HELD.got.get(key); if (!h || heldNever(key)) return null;
  HELD.got.delete(key); HELD.got.set(key, h);
  return heldCalm(JSON.parse(h.text));
}
// Something was changed from this page: what begins so is not shown from before it any more.
function heldForget(start) { Array.from(HELD.got.keys()).forEach(function(k) { if (k.indexOf(start) === 0) heldDrop(k); }); }

// One request for an address, however many ask for it at the moment. It ends when all who asked have left.
function heldAsk(url, page) {
  var on = HELD.going.get(url);
  if (!on) {
    on = { ctl: new AbortController(), pages: new Set() }; HELD.going.set(url, on);
    // it says which answer it holds, and gets 304 and no words when that is still the answer (see netget.js)
    var had = heldNever(url) ? null : HELD.got.get(url), ask = { signal: on.ctl.signal };
    if (!heldNever(url)) ask.headers = { 'If-None-Match': had && had.tag ? had.tag : '""' };
    var over = function() { if (HELD.going.get(url) === on) HELD.going.delete(url); };
    on.text = (typeof netFetch === 'function' ? netFetch : fetch)(url, ask).then(async function(res) {
      if (res.status === 304 && had) { heldKeep(url, had.text, had.tag); return had.text; }
      var text = await res.text(), out = null; try { out = JSON.parse(text); } catch (e) { /* not JSON */ }
      if (!res.ok || out === null) throw Object.assign(new Error((out && typeof out.detail === 'string' && out.detail) || (typeof homeFailWords === 'function' ? homeFailWords(res.status) : 'The console did not accept that. Try again.')), { status: res.status });
      if (!heldNever(url)) heldKeep(url, text, res.headers && typeof res.headers.get === 'function' ? res.headers.get('etag') : null);
      return text;
    });
    on.text.then(over, over);
  }
  on.pages.add(page);
  return on.text;
}
function heldEnd(page) {
  HELD.going.forEach(function(on, url) { if (on.pages.delete(page) && !on.pages.size) { HELD.going.delete(url); on.ctl.abort(); } });
}
function heldLeave() { var was = HELD.page; HELD.page = {}; heldEnd(was); }

async function heldRead(url, draw) {
  var page = HELD.page, had = HELD.got.get(url), old = heldGet(url), before = had && old ? had.text : null;
  if (old && draw) draw(old, true);
  var text;
  try { text = await heldAsk(url, page); } catch (e) { if (page !== HELD.page) return undefined; throw e; }
  if (page !== HELD.page) return undefined;
  var now = JSON.parse(text);
  // the same as what stands there already: nothing is drawn, so nothing can move
  if (draw && !(old && text === before && JSON.stringify(old) === JSON.stringify(now))) draw(now, false);
  return now;
}

// ── The likely next page ────────────────────────────────────────────────────
function heldAhead(what, read) { HELD.ahead.push({ what: what, read: read }); }
function heldOver(el) {
  if (HELD.over && HELD.over.el === el) return;
  heldOff(); if (!el) return;
  var over = HELD.over = { el: el, page: {} };
  over.timer = setTimeout(function() {
    HELD.ahead.forEach(function(a) {
      if (!el.matches(a.what)) return;
      var ask = async function(url) {
        if (HELD.over !== over || HELD.busy >= 2) throw new Error('not now');
        HELD.busy++;
        try { return JSON.parse(await heldAsk(url, over.page)); } finally { HELD.busy--; }
      };
      // what is not read ahead is read when it is opened
      Promise.resolve().then(function() { return a.read(el, ask); }).catch(function() { /* read when it is opened */ });
    });
  }, HELD.rest);
}
function heldOff() {
  var over = HELD.over; HELD.over = null; if (!over) return;
  clearTimeout(over.timer);
  // a press opens the page in the same moment and shares the request, so the end waits for that
  setTimeout(function() { heldEnd(over.page); }, 0);
}

// ── An agent's chat ─────────────────────────────────────────────────────────
// It is held as it was left, from a few screens above the place where the reader stood: with every line that was read
// (some 400) coming back took longer than opening it the first time. What is further up is read again when they go there.
function heldChatUrl(job) { return '/sessions/' + encodeURIComponent(job) + '/conversation?limit=60'; }
// Where a chat can be cut, at the line number `last` or the nearest before it: only at a line whose id says its place in the
// record ("1234.0": the first of the line at 1234), which is also the address of what is before it, and only if nothing
// that stands above it was written after it.
function heldChatCut(items, last) {
  for (var n = 0, from = 0, top = -1; n <= last && n < items.length; n++) {
    var id = String(items[n].id), at = /^\d+\.\d+$/.test(id) ? parseInt(id, 10) : -1;
    if (n && at > top && !items[n].midway && /\.0$/.test(id)) from = n;
    top = Math.max(top, at);
  }
  return from;
}
// The first line to hold: two screens above a reader at the end, four above one on the way up.
function heldChatFrom(t) {
  var box = typeof document !== 'undefined' && document.getElementById('talk-body'); if (!box || !box.clientHeight) return 0;
  var high = box.getBoundingClientRect().top - box.clientHeight * (t.follow ? 2 : 4);
  for (var r = box.lastElementChild; r; r = r.previousElementSibling) {
    if (r.getBoundingClientRect().bottom > high) continue;
    var e = r.matches('[data-item]') ? r : r.querySelector('[data-item]'), id = e && e.dataset.item, at = id ? t.items.findIndex(function(i) { return String(i.id) === id; }) : -1;
    if (at >= 0) return heldChatCut(t.items, at);
  }
  return 0;
}
function heldChatOlder(t, from) { return from ? String(parseInt(t.items[from].id, 10)) : t.older; }
// Somebody who stays at the end of a chat for hours: what is far above is let go, or every line and every key takes longer.
// (While lines stream in the end is being held nearly all the time: that hinders nothing, a place further up does.)
function heldChatTrim(t) {
  if (!t.follow || t.sub || t.project || t.reading || (t.holding && !t.holdsEnd) || t.items.length < Math.max(300, t.trimAt || 0)) return;
  var from = heldChatFrom(t); t.trimAt = t.items.length - from + 100; if (!from) return;
  Object.assign(t, { ownFar: heldChatOwn(t, from), older: heldChatOlder(t, from), items: t.items.slice(from), memo: null });
}
// The person's own message all this work belongs to, when it is further up than what is held: the line at the top names it
// at once and is not looked for again, page by page.
function heldChatOwn(t, from) {
  var box = from && document.getElementById('talk-body'), own = box ? new Set(Array.from(box.querySelectorAll('.talk-turn.you[data-item]')).map(function(e) { return e.dataset.item; })) : null;
  for (var n = from - 1; own && n >= 0; n--) if (own.has(String(t.items[n].id))) return t.items[n];
  return t.ownFar || null;
}
function heldChatKeep(t) {
  if (!t.job || t.sub || t.project || !t.drawn || t.drawn.job !== t.job || !(t.items || []).length) return;
  var from = heldChatFrom(t), items = t.items.slice(from); if (items.length > 600) return;
  heldPut(heldChatUrl(t.job), { items: items, older: heldChatOlder(t, from), own: heldChatOwn(t, from), ownLooked: t.ownLook && t.ownLook.turn === t.turn ? t.ownLook.n : 0, looked: t.looked, about: t.about });
}
function heldChatGet(job) {
  var h = HELD.got.get(heldChatUrl(job)), old = heldGet(heldChatUrl(job)); if (!old || !(old.items || []).length) return null;
  old.whole = JSON.parse(h.text).items.length === old.items.length; return old;
}
// What is on the page and the newest page of it as it is now. Lines further up stay only where the two meet, and only if
// nothing was taken out of the held ones: a gap would hide what was said.
function heldChatJoin(t, whole, got) {
  var at = whole && got.items.length ? t.items.findIndex(function(i) { return i.id === got.items[0].id; }) : -1;
  return at > 0 ? { items: t.items.slice(0, at).concat(got.items), older: t.older } : { items: got.items, older: got.older };
}
heldAhead('.talk-pick[data-job]', function(el, ask) {
  var url = heldChatUrl(el.dataset.job); return HELD.got.has(url) || (typeof TALK !== 'undefined' && TALK.job === el.dataset.job) ? null : ask(url);
});

if (typeof document !== 'undefined') {
  document.addEventListener('pointerover', function(e) {
    if (e.pointerType === 'touch' || !HELD.ahead.length || !e.target.closest) return;
    heldOver(e.target.closest(HELD.ahead.map(function(a) { return a.what; }).join(',')));
  });
  document.addEventListener('pointerleave', function() { heldOver(null); });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { HELD, heldRead, heldLeave, heldAhead, heldPut, heldGet, heldForget, heldCalm, heldNever, heldOver, heldChatUrl, heldChatCut, heldChatOlder, heldChatTrim, heldChatKeep, heldChatGet, heldChatJoin };
