/* The poller and the small helpers the page shares. Home, as a page, is gone: Agents and Details hold
 * what it showed (see homeitems.js). What is here is what other things use: the poll that keeps HOME_DATA
 * fresh (homeLoad, homeTick, homeStart; it feeds the agent list, the bar, the search and the map's rings),
 * the last-look mark (homeLook, homePeriod), the helpers (homeText, homeAgo, homeSince, homeCount, homeCan,
 * homePost, homeCopy, homeOnMap), and the first page that opens when the console starts. The server side of
 * the numbers is src/orchestrator/home.py. */
const HOME_LOOK_KEY = 'osiris.home.look';
const HOME_POLL_MS = 8000, HOME_POLL_AWAY_MS = 32000; // on Agents, and on any other page
let HOME_TIMER = null, HOME_READ = 0, HOME_DATA = null, HOME_SINCE = null;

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

function homeCan(item, what) { return Array.isArray(item.can) && item.can.indexOf(what) >= 0; }

// What counts as new is everything since the last visit. A visit lasts until Home has gone
// unopened for half an hour, so glancing away and back does not empty the list.
function homePeriod(saved, now) {
  var gap = 30 * 60000, day = 24 * 3600000;
  if (!saved || !saved.seen) return { since: now - day, seen: now };
  return { since: now - saved.seen > gap ? saved.seen : saved.since, seen: now };
}
function homeLook() {
  var saved = null;
  try { saved = JSON.parse(localStorage.getItem(HOME_LOOK_KEY)); } catch (e) { /* first visit */ }
  var look = (typeof NET !== 'undefined' && NET.look) || homePeriod(saved, Date.now());   // the period netget.js already read the home page for
  if (typeof NET !== 'undefined') NET.look = null;
  try { localStorage.setItem(HOME_LOOK_KEY, JSON.stringify(look)); } catch (e) { /* private window */ }
  HOME_SINCE = look.since;
}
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
  var get = typeof netFetch === 'function' ? netFetch : fetch, prevStartable = (typeof HOME_DATA !== 'undefined' && HOME_DATA && HOME_DATA.startable) || null;
  var startable = get('/home/startable').then(function(st) { return st.ok ? st.json() : null; }).catch(function() { return null; });
  var res = await get('/home?since=' + encodeURIComponent(new Date(HOME_SINCE || Date.now() - 864e5).toISOString()));
  if (!res.ok) throw new Error('error ' + res.status);
  HOME_DATA = await res.json();
  // agents that are not running: a failure here never takes the page down with it
  // the first screen never waits for it longer than a moment: it fills in, and the next read shows it
  var data = HOME_DATA; data.startable = prevStartable;
  var late = startable.then(function(st) { if (st && st.seats) data.startable = st.seats; else if (!st) data.startable = prevStartable; });
  await Promise.race([late, new Promise(function(done) { setTimeout(done, 400); })]);
  HOME_READ = Date.now();
}
// One POST. Never throws: whatever happens comes back as {ok, detail} so the page can show it.
async function homePost(path, body) {
  try {
    if (typeof NET !== 'undefined') NET.wrote++;   // what is being read now may be from before this: nobody else joins it
    var res = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (typeof NET !== 'undefined') NET.wrote++;
    if (typeof heldForget === 'function') heldForget('/work');   // a thread closed or given away is not shown from before
    var out = null;
    try { out = await res.json(); } catch (e) { /* not JSON */ }
    if (!out || typeof out !== 'object') return { ok: false, detail: 'The console answered with error ' + res.status + '.' };
    return res.ok ? out : { ...out, ok: false, detail: out.detail || 'The console answered with error ' + res.status + '.' };
  } catch (e) {
    return { ok: false, detail: 'Could not reach the console: ' + (e && e.message || e) + '.' };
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
async function homeOnMap(object) {
  await switchSurface('browse');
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
    var first = firstSurface(), place = surfaceTarget(first);
    if (place && place.page === 'conversations') switchSurface(first);
    else markSurface(place ? place.page : first); // still loading, but say which page is coming
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', homeFirstPage); else homeFirstPage();
}

if (typeof module !== 'undefined' && module.exports) module.exports = { pctLevel, pctHtml, pctWords, homeLook, homeText, homeCan, homeCount, homeSince, homePeriod, homeAgo, homePost };
