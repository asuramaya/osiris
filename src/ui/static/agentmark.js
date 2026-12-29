/* How an agent's state looks and reads, in one place: the list, the header, the side, the foot, a project's page and the Map
 * all take their mark and their words from here, so that a state is never drawn two ways.
 *   working   a full green dot       "Working"
 *   awaiting  a half-full blue dot   "Waiting for its tests" (its turn is over, a command it started still runs: not asleep)
 *   condensing a ring with a small dot "Condensing its memory, 1 min" (it is busy with itself: nobody is asked, nothing is typed)
 *   waiting   a full amber dot       "Needs you"
 *   idle      a hollow ring          "Idle, 4 min" (the session is there, nothing runs)
 *   off       a short dash           "Not running" (nothing is there to message: Start), or "Not running, it asked you something"
 * The shape tells them apart as well as the colour. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeAgo } = require('./home.js');
}
const MARK_WORDS = { working: 'Working', awaiting: 'Waiting for a running command', condensing: 'Condensing its memory', waiting: 'Needs you', idle: 'Idle', off: 'Not running' };
// An agent (a session of the list) or a plain state word, as one of the six
function markKey(s) {
  var st = typeof s === 'string' ? s : s && s.state, open = typeof s === 'string' ? false : !(s && s.open === false);
  if (st === 'working' || st === 'condensing' || st === 'awaiting' || st === 'waiting' || st === 'idle') return st;
  if (st === 'finished') return open ? 'idle' : 'off';
  return 'off';
}
const MARK_SHAPES = {
  working: '<circle cx="6" cy="6" r="4"/>',
  waiting: '<circle cx="6" cy="6" r="4"/>',
  awaiting: '<circle cx="6" cy="6" r="3.4" fill="none" stroke-width="1.2"/><path d="M6 2.6A3.4 3.4 0 0 1 6 9.4Z"/>',
  condensing: '<circle cx="6" cy="6" r="4.2" fill="none" stroke-width="1.2"/><circle cx="6" cy="6" r="1.6"/>',
  idle: '<circle cx="6" cy="6" r="3.4" fill="none" stroke-width="1.2"/>',
  off: '<path d="M3.2 6h5.6" fill="none" stroke-width="1.6" stroke-linecap="round"/>',
};
function markSvg(key, extra) {
  return '<svg class="crew-sym ' + key + (extra ? ' ' + extra : '') + '" viewBox="0 0 12 12" aria-hidden="true">' + MARK_SHAPES[key] + '</svg>';
}
// The words, with since when where there is a since: "Idle, 4 min", "Waiting for its tests, 12 min", "Not running"
// `short`: the form for a narrow row of the list ("Running tests, 24 min", "Idle, 9 min"): the name never gives way to the words
const MARK_SHORT = { 'Waiting for its tests': 'Running tests', 'Waiting for its build': 'Running build', 'Waiting for a helper': 'Helper running', 'Waiting for a running command': 'Running a command' };
function markWords(s, now, short) {
  var key = markKey(s), base = key === 'awaiting' && s && s.waits ? s.waits : MARK_WORDS[key], at = s && typeof s === 'object' ? (key === 'awaiting' || key === 'condensing' ? s.since : s.at) : null;
  if (short && MARK_SHORT[base]) base = MARK_SHORT[base];
  if (key === 'off' && s && s.asked) return base + ', it asked you something';
  var ago = at && (key === 'idle' || key === 'awaiting' || key === 'condensing') && typeof homeAgo === 'function' ? homeAgo(at, now || (typeof netNow === 'function' ? netNow() : Date.now())) : '';
  if (short) ago = ago.replace(/ minutes?/, ' min').replace(/ hours?/, ' h').replace(/ days?/, ' d');
  return ago && !/^(now|just)/i.test(ago) ? base + ', ' + ago.replace(/ ago$/, '') : base;
}
// In a row of the list the name needs the room: the whole words are its hover
function markShort(s, now) { return markWords(s, now, true).replace(' its memory', '').replace(', it asked you something', ', asked you'); }
if (typeof module !== 'undefined' && module.exports) module.exports = { markShort, MARK_WORDS, markKey, markSvg, markWords };
