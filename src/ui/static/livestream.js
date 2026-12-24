// The page's open streams, and how few of them there may be.
//
// A browser keeps at most six connections to one address, for ALL its tabs together, and a stream
// holds its connection for as long as it is open. Three streams a page meant that two or three
// open console tabs used up all six: from then on no tab could load anything, not even itself.
// So: a stream is open only while its tab is on screen and somebody looks at what it feeds, and
// all tabs together hold at most three (a lock per place, shared between the tabs, released by the
// browser when a tab closes). The tab in front gets a place first. A paused stream goes on from the
// last message it had, so nothing is missed and nothing comes twice.
const LIVE_PLACES = 3, LIVE_EVERY_MS = 2000;
const LIVE = { all: new Set(), timer: 0 };

// liveStream(url, on, opts) -> { close() }
//   url:  function(lastId): the address, going on after lastId ('' at the start)
//   on:   { eventName: function(event) }
//   opts: wanted() false = nobody looks at it now; refused() = the server ended it for good
function liveStream(url, on, opts) {
  var s = { url: url, on: on, wanted: (opts || {}).wanted, refused: (opts || {}).refused, source: null, last: '', place: null, asking: false, closed: false };
  s.close = function() { s.closed = true; LIVE.all.delete(s); livePause(s); };
  LIVE.all.add(s);
  liveTick();
  if (!LIVE.timer) LIVE.timer = setInterval(liveTick, LIVE_EVERY_MS);
  return s;
}
function liveWanted(s) { return !s.closed && !document.hidden && (!s.wanted || !!s.wanted()); }
function liveTick() {
  LIVE.all.forEach(function(s) {
    if (!liveWanted(s)) livePause(s);
    else if (!s.source && !s.asking) liveTake(s);
  });
}
function livePause(s) {
  if (s.source) { s.source.close(); s.source = null; }
  if (s.place) { var leave = s.place; s.place = null; leave(); }
}
// Ask for a place, one after the other; `front` takes the last one from a tab that is not in front.
async function liveTake(s, front) {
  var locks = typeof navigator !== 'undefined' && navigator.locks;
  if (!locks) { liveOpen(s, null); return; }
  s.asking = true;
  try {
    for (var i = 0; i < LIVE_PLACES && !s.source && liveWanted(s); i++) {
      await liveTry(s, locks, 'osiris-live-' + i, front && i === LIVE_PLACES - 1 ? { steal: true } : { ifAvailable: true });
    }
  } finally { s.asking = false; }
}
// Resolves as soon as it is known whether the place is ours; the lock itself is held until `leave`.
function liveTry(s, locks, name, how) {
  return new Promise(function(known) {
    var mine = null;
    locks.request(name, how, function(lock) {
      if (!lock || s.source || !liveWanted(s)) { known(); return null; }
      return new Promise(function(leave) { mine = leave; liveOpen(s, leave); known(); });
    }).catch(function() {
      // another tab came to the front and took it: wait for the next free place
      if (mine && s.place === mine) { s.place = null; livePause(s); }
      known();
    });
  });
}
function liveOpen(s, leave) {
  var source = s.source = new EventSource(s.url(s.last));
  s.place = leave;
  Object.keys(s.on).forEach(function(name) {
    source.addEventListener(name, function(ev) {
      if (s.source !== source) return;
      if (ev.lastEventId) s.last = ev.lastEventId;
      s.on[name](ev);
    });
  });
  // The browser reconnects by itself and says where it was; only a refusal ends it for good.
  source.onerror = function() {
    if (s.source !== source || source.readyState !== EventSource.CLOSED) return;
    s.close(); if (s.refused) s.refused();
  };
}
function liveFront() { if (!document.hidden) LIVE.all.forEach(function(s) { if (liveWanted(s) && !s.source && !s.asking) liveTake(s, true); }); }
if (typeof document !== 'undefined' && document.addEventListener) {
  document.addEventListener('visibilitychange', liveTick);
  if (typeof window !== 'undefined' && window.addEventListener) window.addEventListener('focus', liveFront);
}
if (typeof module !== 'undefined') module.exports = { liveStream, liveTick, liveFront, LIVE, LIVE_PLACES };
