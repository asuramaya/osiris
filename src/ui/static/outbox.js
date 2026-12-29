/* Words on their way out. A message that finds no console (it restarts, the link drops) or a 502, 503 or 504 while it
 * restarts is never an error: it stands at once as sent by the person, says "Waits, goes out when the console is back",
 * and goes out by itself, in order, when the console answers again. It is kept in the browser, so a reload of the page
 * does not lose it. While it waits the person can take it back, and the words are theirs again.
 *
 * Never twice: each is sent with an id made here (X-Client-Id). The server knows the id for some minutes (src/api/
 * sent_once.py): a message that did arrive before the answer was lost is not done again, the first answer is given again.
 *
 * A message to an agent that is condensing its memory is held the same way, and goes out when that is over.
 * Which posts are messages is told by outboxIs: the places that write (chat, project, Messages, For you). */
const OUTBOX_KEY = 'osiris.outbox', OUTBOX_EVERY_MS = 2500;
const OUTBOX = { items: null, busy: false, timer: 0, maybe: 60000 };   // `maybe`: how long (ms) words not seen in a working agent's conversation are still thought to be on their way
// what is said of a message that waits, and why
const OUTBOX_WORDS = { away: 'Waits, goes out when the console is back', condensing: 'Goes out when its memory is condensed' };
const OUTBOX_PATHS = [/^\/home\/send$/, /^\/home\/answer$/, /^\/conversations$/, /^\/conversations\/[^/]+\/write$/, /^\/talks\/[^/]+\/write$/,
  /^\/messages\/send$/, /^\/sessions\/[^/]+\/helper\/[^/]+\/say$/];

function outboxIs(path, body) { return OUTBOX_PATHS.some(function(re) { return re.test(path); }) || (path === '/work/act' && !!body && body.act === 'answer'); }
function outboxLostStatus(status) { return status === 502 || status === 503 || status === 504; }
function outboxId() {
  try { if (typeof crypto !== 'undefined' && crypto.randomUUID) return 'c' + crypto.randomUUID().replace(/-/g, ''); } catch (e) { /* the other way */ }
  return 'c' + Date.now().toString(36) + Math.random().toString(36).slice(2, 12) + Math.random().toString(36).slice(2, 8);
}
function outboxLoad() {
  if (OUTBOX.items) return OUTBOX.items;
  try { OUTBOX.items = JSON.parse(localStorage.getItem(OUTBOX_KEY) || '[]'); } catch (e) { OUTBOX.items = []; }
  if (!Array.isArray(OUTBOX.items)) OUTBOX.items = [];
  OUTBOX.items.forEach(function(it) { if (it.state === 'sending') it.state = 'waiting'; });   // a reload in the middle of a send: it is sent again, with its id
  return OUTBOX.items;
}
function outboxSave() { try { localStorage.setItem(OUTBOX_KEY, JSON.stringify(OUTBOX.items || [])); } catch (e) { /* not kept */ } }
// Is this agent condensing its memory? (the list of sessions says so: state 'condensing', with `condensing: {since, by, at}`)
function outboxCondensing(session) {
  var list = typeof talkSessions === 'function' ? talkSessions() : [];
  var s = list.find(function(x) { return String(x.id) === String(session); });
  return !!s && (s.state === 'condensing' || !!s.condensing);
}
// Take the words in: they wait. `why` is 'away' (no console) or 'condensing'.
function outboxHold(cid, path, body, why, opts) {
  var items = outboxLoad();
  if (!items.some(function(i) { return i.cid === cid; })) {
    items.push({ cid: cid, path: path, body: body, text: String((body && body.text) || ''), session: (opts && opts.session) || (body && body.session) || '', at: Date.now(),
      state: 'waiting', why: why || 'away', until: why === 'condensing' ? 'condensing' : '', tried: (why || 'away') === 'away', place: (opts && opts.place) || '' });   // `tried`: a first try was made, which may have arrived
    outboxSave();
  }
  outboxPaint(); outboxStart();
  return { ok: true, queued: true, cid: cid, why: why || 'away', detail: OUTBOX_WORDS[why || 'away'] + '.' };
}
function outboxTell(name, detail) { if (typeof document !== 'undefined' && typeof CustomEvent !== 'undefined') document.dispatchEvent(new CustomEvent(name, { detail: detail })); }
function outboxFind(cid) { return outboxLoad().find(function(i) { return i.cid === cid; }) || null; }
// The words are the person's again. A message being sent at this moment cannot be taken back.
function outboxBack(cid) {
  var items = outboxLoad(), at = items.findIndex(function(i) { return i.cid === cid; });
  if (at < 0 || items[at].state === 'sending') return null;
  var it = items.splice(at, 1)[0]; outboxSave(); outboxPaint(); outboxTell('osiris-outbox-back', it);
  return it;
}
// One at a time, in the order they were written; what is still away stops the rest. An answer that is a refusal stays,
// said in words, until it is taken back.
async function outboxFlush() {
  if (OUTBOX.busy) return; var items = outboxLoad(); if (!items.some(function(i) { return i.state !== 'failed'; })) return;
  OUTBOX.busy = true;
  try {
    var held = {};
    for (var n = 0; n < items.length; n++) {
      var it = items[n], key = it.session || it.path;
      if (it.state === 'failed') continue;
      if (held[key]) continue;                                            // an earlier one to the same place waits: this one stays behind it
      if (it.until === 'condensing' && outboxCondensing(it.session)) { held[key] = true; continue; }
      if (it.until === 'condensing') { it.until = ''; it.why = 'away'; }
      if (it.tried && it.path === '/home/send' && it.session) {      // typed into a running session: the conversation says whether the words got there
        var seen = await outboxSeen(it);
        if (seen === null) { it.state = 'waiting'; break; }          // it cannot be read yet: the console may still be starting
        if (seen === 'maybe') { held[key] = true; continue; }        // in the middle of a step an agent takes words in after it: not seen is not lost, for a minute
        if (seen === true) { var gone = items.indexOf(it); if (gone >= 0) { items.splice(gone, 1); n--; outboxSave(); outboxTell('osiris-outbox-sent', { item: it, out: { ok: true, arrived_before: true } }); } continue; }
      }
      it.state = 'sending'; outboxPaint();
      var res = null, out = null;
      try { res = await fetch(it.path, { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json', 'X-Client-Id': it.cid }, it.tried ? { 'X-Client-Since': String(it.at) } : {}), body: JSON.stringify(it.body) }); } catch (e) { res = null; }
      if (!res || outboxLostStatus(res.status)) { it.state = 'waiting'; break; }   // the console is still away: the order stays
      try { out = await res.json(); } catch (e) { out = null; }
      var at = items.indexOf(it); if (at < 0) continue;
      if (res.ok) { items.splice(at, 1); n--; outboxSave(); if (typeof heldForget === 'function') heldForget('/work'); outboxTell('osiris-outbox-sent', { item: it, out: out }); }
      else { it.state = 'failed'; it.detail = (out && out.detail) || 'The console answered with error ' + res.status + '.'; outboxSave(); }
    }
  } finally { OUTBOX.busy = false; outboxSave(); outboxPaint(); if (!outboxLoad().some(function(i) { return i.state !== 'failed'; })) outboxStop(); }
}
// Did the words stand in the conversation of the agent since the first try? true, false, null (could not be read) or 'maybe'
async function outboxSeen(it) {
  var got; try { var res = await fetch('/sessions/' + encodeURIComponent(it.session) + '/conversation?limit=60', { cache: 'no-store' }); if (!res.ok) return null; got = await res.json(); } catch (e) { return null; }
  var text = String(it.text || '').trim();
  var found = ((got && got.items) || []).some(function(i) { return (i.kind === 'operator' || i.who === 'you') && String(i.text || '').trim() === text && (!i.at || Date.parse(i.at) >= it.at - 5000); });
  if (found) return true;
  var list = typeof talkSessions === 'function' ? talkSessions() : [], s = list.find(function(x) { return String(x.id) === String(it.session); });
  return s && s.state === 'working' && Date.now() - it.at < OUTBOX.maybe ? 'maybe' : false;
}
function outboxStart() {
  if (OUTBOX.timer || typeof setInterval === 'undefined') return;
  OUTBOX.timer = setInterval(outboxFlush, OUTBOX_EVERY_MS);
}
function outboxStop() { if (OUTBOX.timer) { clearInterval(OUTBOX.timer); OUTBOX.timer = 0; } }
// ── The line that says what waits ────────────────────────────────────────────
function outboxEsc(s) { return typeof homeText === 'function' ? homeText(s) : String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'); }
function outboxLine(it) {
  var words = String(it.text || '').split('\n').map(function(l) { return l.trim(); }).filter(Boolean)[0] || 'A message';
  return words.length > 60 ? words.slice(0, 58) + '\u2026' : words;
}
function outboxStateWords(it) {
  return it.state === 'failed' ? 'Not sent. ' + (it.detail || '') : it.state === 'sending' ? 'Sending\u2026' : OUTBOX_WORDS[it.why === 'condensing' ? 'condensing' : 'away'];
}
function outboxHtml() {
  var items = outboxLoad(); if (!items.length) return '';
  return items.map(function(it) {
    return '<p class="ob-item" data-ob="' + outboxEsc(it.cid) + '"><span class="ob-words" title="' + outboxEsc(it.text) + '">' + outboxEsc(outboxLine(it)) + '</span><span class="ob-state">' + outboxEsc(outboxStateWords(it)) + '</span>' +
      (it.state === 'sending' ? '' : '<button type="button" class="ob-back" data-ob-back="' + outboxEsc(it.cid) + '">Take back</button>') + '</p>';
  }).join('');
}
function outboxPaint() {
  if (typeof document === 'undefined' || !document.body) return;
  var el = document.getElementById('outbox');
  var html = outboxHtml();
  if (!html) { if (el) el.remove(); return; }
  if (!el) { el = document.createElement('div'); el.id = 'outbox'; el.className = 'outbox'; el.setAttribute('role', 'status'); el.setAttribute('aria-live', 'polite'); document.body.appendChild(el); }
  if (el.dataset.drawn !== html) { el.dataset.drawn = html; el.innerHTML = html; }
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', function(e) { var b = e.target.closest && e.target.closest('[data-ob-back]'); if (b) { e.preventDefault(); outboxBack(b.dataset.obBack); } });
  if (typeof window !== 'undefined') window.addEventListener('online', function() { outboxFlush(); });
  var outboxBoot = function() { if (outboxLoad().length) { outboxPaint(); outboxStart(); outboxFlush(); } };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', outboxBoot); else outboxBoot();
}
if (typeof module !== 'undefined' && module.exports) module.exports = { OUTBOX, OUTBOX_WORDS, outboxIs, outboxLostStatus, outboxHold, outboxFlush, outboxBack, outboxLoad, outboxHtml, outboxId, outboxCondensing, outboxFind };
