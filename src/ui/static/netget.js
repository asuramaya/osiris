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
//   netOld(url)          true when the data last given for url is older than a minute and fresh reads fail
//   netWake(fn)          fn is called at once on window focus, on returning to the tab and on "online"

var NET = { retry: [300, 1000, 3000], total: 10000, oldAfter: 60000, good: {}, stamp: {}, failing: {}, wakers: [], at: 0 };

function netSleep(ms) { return new Promise(function(done) { setTimeout(done, ms); }); }

async function netFetch(url, init) {
  init = init || {};
  if (String(init.method || 'GET').toUpperCase() !== 'GET') return fetch(url, init); // never repeated
  var started = Date.now(), last = null;
  for (var i = 0; i <= NET.retry.length; i++) {
    var left = NET.total - (Date.now() - started);
    if (left <= 0) break;
    var ctl = new AbortController(), timer = setTimeout(function() { ctl.abort(); }, left);
    var outer = init.signal, onAbort = function() { ctl.abort(); };
    if (outer) { if (outer.aborted) { clearTimeout(timer); return fetch(url, init); } outer.addEventListener('abort', onAbort, { once: true }); }
    try {
      var res = await fetch(url, Object.assign({}, init, { signal: ctl.signal }));
      clearTimeout(timer); return res;
    } catch (e) {
      clearTimeout(timer);
      if (outer && outer.aborted) throw e; // the caller itself gave up: not a dropped read
      last = e;
    } finally { if (outer) outer.removeEventListener('abort', onAbort); }
    if (i < NET.retry.length && Date.now() - started + NET.retry[i] < NET.total) await netSleep(NET.retry[i]);
  }
  throw last || new TypeError('The console did not answer.');
}

async function netJson(url, init) {
  var failed = null, out = null;
  try {
    var res = await netFetch(url, init);
    try { out = await res.json(); } catch (e) { out = null; }
    if (res.ok && out !== null) { NET.good[url] = out; NET.stamp[url] = Date.now(); NET.failing[url] = false; return out; }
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
if (typeof module !== 'undefined' && module.exports) module.exports = { netFetch, netJson, netOld, netWake, NET };
