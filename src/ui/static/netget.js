// ── The one way the console reads (every GET) ───────────────────────────────────────────────────
// A browser drops every open request when the computer's network changes (a container starting or
// stopping): fetch then THROWS at once, with no HTTP answer, though the server is well. So a read
// that throws is tried again quietly, after 300 ms, 1 s and 3 s, before any words appear; the last
// good answer stays on screen meanwhile and is never replaced by "could not be read" while an older
// good one exists (it is marked old after a minute); on focus and when the browser says it is online
// again the page reads at once; and a read never waits longer than 10 s in all. A POST is never
// repeated by itself: it goes straight to fetch.
//
//   netFetch(url, init)  a drop-in for fetch(): the same Response; GETs are retried as above
//   netJson(url, init)   netFetch + the JSON; keeps the last good answer per url and gives it back when
//                        every try failed (throws only when there never was one, or on a real 4xx)
//                        two that ask for one address within NET.join ms, with nothing written in between, share
//                        one request
//   netOld(url)          true when the data last given for url is older than a minute and fresh reads fail
//   netWake(fn)          fn is called at once on window focus, on returning to the tab and on "online"

var NET = { retry: [300, 1000, 3000], total: 10000, oldAfter: 60000, good: {}, stamp: {}, failing: {}, wakers: [], at: 0, going: {}, wrote: 0, join: 400, most: 200, side: 3, busy: 0, line: [] };

// The phone's clock may be an hour off. The server's own clock comes with every answer (its Date header);
// the difference, when it is more than two minutes, is kept and every "x minutes ago" is worked out
// on the server's time: netNow() is the time on the server's clock, Date.now() stays for timers and waits.
NET.skew = 0;
// A difference is kept only when two different answers in a row agree on it, and an answer that a cache sent (it has
// an Age) or whose date is its own, three days old, is never taken for the server's clock: it would turn every "x ago"
// on the page by days until the next fresh answer.
function netSkew(res) {
  try {
    if (!res || !res.headers || typeof res.headers.get !== 'function' || res.headers.get('age')) return;
    var said = res.headers.get('date'), at = said ? Date.parse(said) : NaN;
    if (isNaN(at)) return;
    var d = at - Date.now();
    if (Math.abs(d) <= 120000) { NET.skew = 0; NET.skewSeen = null; return; }   // the phone's clock is right
    var was = NET.skewSeen;
    if (was && at !== was.at && Math.abs(d - was.d) <= 5000) NET.skew = d;     // two answers agree: it is the clock
    NET.skewSeen = { at: at, d: d };
  } catch (e) { /* no header: the phone's own clock stands */ }
}
function netNow() { return Date.now() + NET.skew; }

function netSleep(ms) { return new Promise(function(done) { setTimeout(done, ms); }); }

// The first screen's reads start with the page, beside the scripts, and the first real read of the same address
// takes the answer already on its way (once; an answer that is not good is read again the usual way). Over a slow
// link this saves the wait for the last script.
var NET_EARLY = {};
function netEarlyStart() {
  var now = Date.now();
  // an address that names an agent is opened for its conversation: that is asked for first of all
  var open = null; try { open = new URLSearchParams(location.search); } catch (e) { /* no address to read */ }
  var job = open && !open.get('sub') && (/^agent:([\w-]+)$/.exec(open.get('open') || '') || [])[1], talk = job ? ['/sessions/' + job + '/conversation?limit=60', '/sessions/' + job + '/looked'] : [];
  talk.concat(['/home?happened=no', '/console/list', '/home/startable', '/agents/status', '/agents/roles', '/needs', '/permissions', '/global']).forEach(function(u) {
    var ctl = typeof AbortController === 'function' ? new AbortController() : null;
    NET_EARLY[u] = { at: now, ctl: ctl, res: fetch(u, ctl ? { signal: ctl.signal } : undefined).catch(function() { return null; }) };
  });
}
if (typeof window !== 'undefined' && typeof location !== 'undefined' && /^\/ui\//.test(location.pathname)) { try { netEarlyStart(); } catch (e) { /* the reads start later, as they always did */ } }

async function netFetch(url, init) {
  init = init || {};
  if (String(init.method || 'GET').toUpperCase() !== 'GET') return fetch(url, init); // never repeated
  var early = NET_EARLY[url];
  var started = Date.now(), last = null;
  if (early) {   // the early answer has the same time as any read, counted from when it was asked; it is then given up
    delete NET_EARLY[url];
    var spare = NET.total - (Date.now() - early.at), clock = null;
    if (spare > 0) {
      var got = await Promise.race([early.res, new Promise(function(late) { clock = setTimeout(function() { late('late'); }, spare); })]);
      clearTimeout(clock);
      if (got === 'late') { if (early.ctl) early.ctl.abort(); throw new TypeError('The console did not answer.'); }
      if (got && got.ok) { netSkew(got); return got; }   // it goes on to netJson's own bookkeeping like any good answer
      started = early.at;              // not good: read again the usual way, with what is left of the time
    } else if (early.ctl) early.ctl.abort();
  }
  for (var i = 0; i <= NET.retry.length; i++) {
    var left = NET.total - (Date.now() - started);
    if (left <= 0) break;
    var ctl = new AbortController(), timer = setTimeout(function() { ctl.abort(); }, left);
    var outer = init.signal, onAbort = function() { ctl.abort(); };
    if (outer) { if (outer.aborted) { clearTimeout(timer); return fetch(url, init); } outer.addEventListener('abort', onAbort, { once: true }); }
    try {
      var res = await fetch(url, Object.assign({}, init, { signal: ctl.signal }));
      clearTimeout(timer); netSkew(res); return res;
    } catch (e) {
      clearTimeout(timer);
      if (outer && outer.aborted) throw e; // the caller itself gave up: not a dropped read
      last = e;
    } finally { if (outer) outer.removeEventListener('abort', onAbort); }
    if (i < NET.retry.length && Date.now() - started + NET.retry[i] < NET.total) await netSleep(NET.retry[i]);
  }
  throw last || new TypeError('The console did not answer.');
}

// A browser has six connections to one address, and every eight seconds the page reads seven things about itself. Three of
// those go at a time and the rest wait in line, so what a person opens (any other address) never waits for them. `sent` is called when
// the request goes out.
var NET_OWN = /^\/(home(\?|\/startable)|agents\/(status|roles)$|needs$|permissions$|console(\/list)?$|global$|work\?|conversations\?level=|sessions\/[^/]+\/harness$)/;
async function netSide(url, init, sent) {
  if (!NET_EARLY[url] && NET.busy >= NET.side) await new Promise(function(go) { NET.line.push(go); });
  else NET.busy++;
  if (sent) sent();
  try { return await netFetch(url, init); } finally { var next = NET.line.shift(); if (next) next(); else NET.busy--; }
}
// The answer of one request for all who ask at almost the same moment: {ok, status, text}. Each reads the words for itself,
// so what one does to its copy is not seen by the other.
function netShared(url) {
  var on = NET.going[url];
  if (on && (on.waits || (on.wrote === NET.wrote && Date.now() - on.at < NET.join))) return on.res;   // one that still waits has not been sent: it is as new as any
  var mine = on = NET.going[url] = { at: Date.now(), wrote: NET.wrote, waits: true };
  var sent = function() { mine.waits = false; mine.at = Date.now(); mine.wrote = NET.wrote; };
  on.res = (NET_OWN.test(url) ? netSide(url, undefined, sent) : (sent(), netFetch(url))).then(async function(res) {
    return { ok: res.ok, status: res.status, text: typeof res.text === 'function' ? await res.text() : JSON.stringify(await res.json()) }; });
  var over = function() { if (NET.going[url] === mine) delete NET.going[url]; };
  on.res.then(over, over); return on.res;
}
function netKeep(url, out) {
  if (!Object.prototype.hasOwnProperty.call(NET.good, url)) { var all = Object.keys(NET.good); if (all.length >= NET.most) { delete NET.good[all[0]]; delete NET.stamp[all[0]]; delete NET.failing[all[0]]; } }
  NET.good[url] = out;
}

async function netJson(url, init) {
  var failed = null, out = null;
  try {
    var res = init ? await netFetch(url, init) : await netShared(url);
    try { out = init ? await res.json() : JSON.parse(res.text); } catch (e) { out = null; }
    if (res.ok && out !== null) { netKeep(url, out); NET.stamp[url] = Date.now(); NET.failing[url] = false; return out; }
    if (res.status < 500) { // a real answer (4xx): said as it is, never hidden behind an older one
      throw new Error((out && typeof out.detail === 'string' && out.detail) || (out && typeof out.error === 'string' && out.error) || 'The console answered with error ' + res.status + '.');
    }
    failed = new Error('The console answered with error ' + res.status + '.');
  } catch (e) {
    if (!(e instanceof TypeError) && !(e && e.name === 'AbortError')) throw e; // not a dropped read
    failed = e;
  }
  if (Object.prototype.hasOwnProperty.call(NET.good, url)) { NET.failing[url] = true; return NET.good[url]; }
  throw failed;
}
function netOld(url) { return !!NET.failing[url] && Date.now() - (NET.stamp[url] || 0) > NET.oldAfter; }

function netWake(fn) { NET.wakers.push(fn); }
function netWakeAll() {
  var now = Date.now(); if (now - NET.at < 1000) return; NET.at = now;
  NET.wakers.forEach(function(fn) { try { fn(); } catch (e) { /* one refresher never stops the others */ } });
}
if (typeof window !== 'undefined') {
  window.addEventListener('online', netWakeAll);
  window.addEventListener('focus', netWakeAll);
  document.addEventListener('visibilitychange', function() { if (!document.hidden) netWakeAll(); });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { netFetch, netSide, NET_OWN, netJson, netOld, netWake, NET, NET_EARLY, netNow, netSkew };
