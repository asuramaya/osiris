/* Global, "Now": one row for each agent, the name and the one sentence on what it does now. The sentence comes from the server
 * (home.says: {before, words, at, kind}) and is printed as it is; nothing here puts words together. Where the agent's own question
 * stands in "For you" on the same page, its row says only that it asks, and since when. A row opens that agent. The agents that
 * nobody runs stand in a fold of their own at the foot. */
const GN_ORDER = { asks: 0, works: 1, begins: 1, waits: 2, condenses: 3, paused: 4, last: 5, none: 5, off: 6 };

function gnEsc(s) { return typeof homeText === 'function' ? homeText(s) : String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'); }
function gnShortAgo(at, now) {
  if (!at) return '';
  var m = Math.max(0, Math.round((now - Date.parse(at)) / 60000));
  return m < 1 ? 'now' : m < 60 ? m + ' min' : m < 1440 ? Math.floor(m / 60) + ' h' : Math.floor(m / 1440) + ' d';
}
// the words of a row: the state word with its age, then the agent's own words
function gnSays(says, asked, now) {
  if (!says) return '';
  var age = says.at ? gnShortAgo(says.at, now) : '';
  if (asked && says.kind === 'asks') return '<span class="gn-state">Asks you' + (age ? ', ' + gnEsc(age) : '') + '</span>';
  var before = String(says.before || '').replace(/:$/, '');
  return (before ? '<span class="gn-state">' + gnEsc(before) + (age ? ', ' + gnEsc(age) : '') + (says.words ? ':' : '') + '</span> ' : '') + (says.words ? '<span class="gn-words">' + gnEsc(says.words) + '</span>' : '');
}
function gnRows(sessions, startable) {
  // a session that is over and closed is nobody's work now: the agents' list leaves it out too (agentlist.js, listGone)
  var run = (sessions || []).filter(function(s) { return s && !((s.state === 'finished' || s.state === 'stopped') && !s.open); });
  var ids = {}; run.forEach(function(s) { ids[s.id] = true; });
  var rank = function(r) { var k = GN_ORDER[(r.says || {}).kind]; return k === undefined ? 5 : k; };
  run.sort(function(a, b) { return rank(a) - rank(b) || String(a.name).localeCompare(String(b.name)); });
  var off = (startable || []).filter(function(x) { return x && !ids[x.id]; }).sort(function(a, b) { return String(b.last_worked || '').localeCompare(String(a.last_worked || '')); });
  return { run: run, off: off };
}
function gnRowHtml(r, asked, now, seat) {
  return '<button type="button" class="gn-row" data-ov="' + (seat ? 'seat' : 'conversation') + '" data-id="' + gnEsc(r.id) + '"' + (seat ? ' data-name="' + gnEsc(r.name) + '" data-project="' + gnEsc(r.project || '') + '"' : '') + '>' +
    '<span class="gn-name">' + gnEsc(r.name) + (r.project ? ' <small>' + gnEsc(r.project) + '</small>' : '') + '</span><span class="gn-says">' + gnSays(r.says, !!asked[r.id], now) + '</span></button>';
}
// `qs` are the questions standing in For you: an agent that has one there is not told of it twice
function gnHtml(sessions, startable, qs, now, foldOpen) {
  var rows = gnRows(sessions, startable), asked = {};
  (qs || []).forEach(function(n) { if (n && n.session) asked[n.session] = true; });
  if (!rows.run.length && !rows.off.length) return '';
  return '<div class="gn" id="gn"><h2 class="tb-h">Now</h2>' + rows.run.map(function(r) { return gnRowHtml(r, asked, now, false); }).join('') +
    (rows.off.length ? '<button type="button" class="mb-fold gn-fold" data-ov="gnfold" aria-expanded="' + !!foldOpen + '">Not running, ' + rows.off.length + '</button>' + (foldOpen ? rows.off.map(function(r) { return gnRowHtml(r, asked, now, true); }).join('') : '') : '') + '</div>';
}
if (typeof module !== 'undefined' && module.exports) module.exports = { GN_ORDER, gnRows, gnSays, gnHtml, gnShortAgo };
