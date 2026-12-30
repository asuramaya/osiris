/* The poller and the small helpers the page shares. Home, as a page, is gone: Agents and Details hold
 * what it showed (see homeitems.js). What is here is what other things use: the poll that keeps HOME_DATA
 * fresh (homeLoad, homeTick, homeStart; it feeds the agent list, the bar, the search and the map's rings),
 * the helpers (homeText, homeAgo, homeSince, homeCount, homeCan,
 * homePost, homeCopy, homeOnMap), and the first page that opens when the console starts. The server side of
 * the numbers is src/orchestrator/home.py. */
const HOME_URL = '/home?happened=no';   // the list shows who runs and what waits, not what happened
const HOME_POLL_MS = 2000, HOME_POLL_AWAY_MS = 32000; // on Agents (a state that changes shows within two seconds), and on any other page
const HOME_SEATS_EVERY = 5000;   // the seats that are not running change slowly: read them every few seconds, not at each look
var HOME_SEATS_AT = 0;
let HOME_TIMER = null, HOME_READ = 0, HOME_DATA = null;

function homeText(t) {
  return String(t == null ? '' : t).replace(/[&<>"']/g, function(c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
  });
}
// One scale for every percentage in the console: green, amber from 50, red from 70 (an agent sums up its memory
// at 70). The style is `.pct` in osiris.css; nothing else decides a percentage's colour.
function pctLevel(pct) { return pct >= 70 ? 'red' : pct >= 50 ? 'amber' : 'green'; }
function pctHtml(pct, cls, title) { return '<span class="pct ' + pctLevel(pct) + (cls ? ' ' + cls : '') + '"' + (title ? ' title="' + homeText(title) + '"' : '') + '>' + pct + '%</span>'; }
// Colours each "14%" in words that are already html.
function pctWords(html) { return String(html).replace(/(\d+)%/g, function(all, n) { return pctHtml(Number(n)); }); }
function homeAgo(iso, now) {
  if (!iso) return '';
  var m = Math.max(0, Math.round((now - Date.parse(iso)) / 60000));
  var n = function(k, w) { return k + ' ' + w + (k === 1 ? '' : 's') + ' ago'; };
  return m < 1 ? 'just now' : m < 60 ? n(m, 'minute') : m < 1440 ? n(Math.floor(m / 60), 'hour') : n(Math.floor(m / 1440), 'day');
}
// "Since 14:05", "Since yesterday 14:05", "Since Sunday 14:05"
function homeSince(iso, now) {
  var at = new Date(iso), days = Math.round((new Date(now).setHours(0, 0, 0, 0) - new Date(iso).setHours(0, 0, 0, 0)) / 864e5);
  var day = days === 0 ? '' : days === 1 ? 'yesterday ' : at.toLocaleDateString([], { weekday: 'long' }) + ' ';
  return day + at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}
function homeCount(n, one, many) { return n + ' ' + (n === 1 ? one : many || one + 's'); }

// What a person is told when the console itself could not do something: no code, no browser message, a next step.
function homeFailWords(status) {
  if (!status) return 'The console did not answer. Check that it is running, then try again.';
  return status >= 500 ? 'The console ran into a problem with that. Try again in a moment.' : 'The console did not accept that. Reload the page and try again.';
}
function homeCan(item, what) { return Array.isArray(item.can) && item.can.indexOf(what) >= 0; }

// The first reading is one for everybody who asks while it is under way (the list and the page both do at the start).
var HOME_FIRST = null;
function homeLoad() {
  if (HOME_DATA) return homeRead();
  if (!HOME_FIRST) { HOME_FIRST = homeRead(); var done = function() { HOME_FIRST = null; }; HOME_FIRST.then(done, done); }
  return HOME_FIRST;
}
async function homeRead() {
  // both reads at once, through the helper that survives a dropped network (netget.js): the second
  // used to wait for the first, and the first screen waited for both
  var get = typeof netHeld === 'function' ? netHeld : typeof netFetch === 'function' ? netFetch : fetch, prevStartable = (typeof HOME_DATA !== 'undefined' && HOME_DATA && HOME_DATA.startable) || null;
  var seats = !prevStartable || Date.now() - HOME_SEATS_AT > HOME_SEATS_EVERY;
  if (seats) HOME_SEATS_AT = Date.now();
  var startable = seats ? get('/home/startable').then(function(st) { return st.ok ? st.json() : null; }).catch(function() { return null; }) : Promise.resolve({ seats: prevStartable });
  var res = await get(HOME_URL);
  if (!res.ok) throw new Error('error ' + res.status);
  HOME_DATA = await res.json();
  // agents that are not running: a failure here never takes the page down with it
  // the first screen never waits for it longer than a moment: it fills in, and the next read shows it
  var data = HOME_DATA; data.startable = prevStartable;
  var late = startable.then(function(st) { if (st && st.seats) data.startable = st.seats; else if (!st) data.startable = prevStartable; if (st && st.seats && typeof TALK !== 'undefined' && TALK.project === '*' && typeof overviewPaint === 'function') setTimeout(overviewPaint, 0); });   // Global's Now has the agents nobody runs too
  await Promise.race([late, new Promise(function(done) { setTimeout(done, 400); })]);
  HOME_READ = Date.now();
}
// One POST. Never throws: whatever happens comes back as {ok, detail} so the page can show it.
// A post that is a message (outbox.js) never ends as an error when the console is away: it waits and goes out by itself.
// `opts.session` names the agent it is for, `opts.hold` says it waits for something ('condensing') before it is tried.
async function homePost(path, body, opts) {
  var send = typeof outboxIs === 'function' && outboxIs(path, body), cid = send ? outboxId() : '';
  if (send && opts && opts.hold) return outboxHold(cid, path, body, opts.hold, opts);
  try {
    if (typeof NET !== 'undefined') NET.wrote++;   // what is being read now may be from before this: nobody else joins it
    var res = await fetch(path, { method: 'POST', headers: cid ? { 'Content-Type': 'application/json', 'X-Client-Id': cid } : { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (typeof NET !== 'undefined') NET.wrote++;
    if (send && outboxLostStatus(res.status)) return outboxHold(cid, path, body, 'away', opts);
    if (typeof heldForget === 'function') heldForget('/work');   // a thread closed or given away is not shown from before
    var out = null;
    try { out = await res.json(); } catch (e) { /* not JSON */ }
    if (!out || typeof out !== 'object') return { ok: false, detail: homeFailWords(res.status) };
    return res.ok ? out : { ...out, ok: false, detail: out.detail || homeFailWords(res.status) };
  } catch (e) {
    if (send) return outboxHold(cid, path, body, 'away', opts);
    return { ok: false, detail: homeFailWords(0) };
  }
}
async function homeTick() {
  if (document.hidden) return;
  if (ACTIVE_SURFACE !== 'conversations' && Date.now() - HOME_READ < HOME_POLL_AWAY_MS) return;
  try {
    await homeLoad();
    talkFromHome();
  } catch (e) { /* the next poll will say; what is on screen stays */ }
}
function homeStart() {
  if (HOME_TIMER) return;
  if (typeof netWake === 'function') netWake(function() { homeTick(); }); // focus and "online": read at once
  HOME_TIMER = setInterval(homeTick, HOME_POLL_MS);
  document.addEventListener('visibilitychange', homeTick);
  homeTick();
}
// A row's link to its agent on the map, and (from space.js) the ring's link back to the row.
// Its project is opened from the inside with the agent chosen; where that cannot be (no project of that name) the dots show it, on a phone the picture of everything.
async function homeOnMap(object, session) {
  if (session && typeof imShowAgent === 'function' && await imShowAgent(session)) return;
  if (!object) return;
  if (typeof gmWide === 'function' && !gmWide()) return mapGlobal();
  if (typeof mapDots === 'function') await mapDots(); else await switchSurface('browse');
  var space = window.OsirisSpace || (window.osirisMapStart && await window.osirisMapStart());
  if (space) space.showAgent(object);
}
async function homeCopy(b) {
  try { await navigator.clipboard.writeText(b.dataset.copy); b.textContent = 'Copied'; } catch (e) { b.textContent = b.dataset.copy; }
}

// Agents needs none of the lists the graph loads first, so it does not wait for them.
// Once every script of the page has run (it uses all of them), not before the graph's lists.
if (typeof document !== 'undefined') {
  var homeFirstPage = function() {
    if (ACTIVE_SURFACE) return;   // the first page is up already
    var first = firstSurface(), place = surfaceTarget(first);
    if (place && place.page === 'conversations') switchSurface(first);
    else markSurface(place ? place.page : first); // still loading, but say which page is coming
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', homeFirstPage); else homeFirstPage();
}

if (typeof module !== 'undefined' && module.exports) module.exports = { pctLevel, pctHtml, pctWords, homeText, homeCan, homeCount, homeSince, homeAgo, homePost };
