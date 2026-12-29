/* How an agent's state looks and reads, in one place: the list, the header, the side, the foot, a project's page and the Map
 * all take their mark and their words from here, so that a state is never drawn two ways.
 *   working   a full green dot       "Working"
 *   awaiting  a half-full blue dot   "Waiting for its tests" (its turn is over, a command it started still runs: not asleep)
 *   waiting   a full amber dot       "Waits for you"
 *   idle      a hollow ring          "Idle, 4 min" (the session is there, nothing runs)
 *   off       a short dash           "Not running" (nothing is there to message: Start)
 * The shape tells them apart as well as the colour. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeAgo } = require('./home.js');
}
const MARK_WORDS = { working: 'Working', awaiting: 'Waiting for a running command', waiting: 'Waits for you', idle: 'Idle', off: 'Not running' };
// An agent (a session of the list) or a plain state word, as one of the five
function markKey(s) {
  var st = typeof s === 'string' ? s : s && s.state, open = typeof s === 'string' ? false : !(s && s.open === false);
  if (st === 'working' || st === 'awaiting' || st === 'waiting' || st === 'idle') return st;
  if (st === 'finished') return open ? 'idle' : 'off';
  return 'off';
}
const MARK_SHAPES = {
  working: '<circle cx="6" cy="6" r="4"/>',
  waiting: '<circle cx="6" cy="6" r="4"/>',
  awaiting: '<circle cx="6" cy="6" r="3.4" fill="none" stroke-width="1.2"/><path d="M6 2.6A3.4 3.4 0 0 1 6 9.4Z"/>',
  idle: '<circle cx="6" cy="6" r="3.4" fill="none" stroke-width="1.2"/>',
  off: '<path d="M3.2 6h5.6" fill="none" stroke-width="1.6" stroke-linecap="round"/>',
};
function markSvg(key, extra) {
  return '<svg class="crew-sym ' + key + (extra ? ' ' + extra : '') + '" viewBox="0 0 12 12" aria-hidden="true">' + MARK_SHAPES[key] + '</svg>';
}
// The words, with since when where there is a since: "Idle, 4 min", "Waiting for its tests, 12 min", "Not running"
function markWords(s, now) {
  var key = markKey(s), base = key === 'awaiting' && s && s.waits ? s.waits : MARK_WORDS[key], at = s && typeof s === 'object' ? (key === 'awaiting' ? s.since : s.at) : null;
  var ago = at && (key === 'idle' || key === 'awaiting') && typeof homeAgo === 'function' ? homeAgo(at, now || (typeof netNow === 'function' ? netNow() : Date.now())) : '';
  return ago && !/^(now|just)/i.test(ago) ? base + ', ' + ago.replace(/ ago$/, '') : base;
}
if (typeof module !== 'undefined' && module.exports) module.exports = { MARK_WORDS, markKey, markSvg, markWords };
