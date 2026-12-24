/* The one search for the whole page (the box in the top bar, Ctrl+K, and "/" when no field has focus).
 * Groups, in this order:
 *   In <what is open>  this conversation's own lines, its work, its mail: from what the page holds, at once
 *   In mail            mail of the open scope (held rows, then the server's hits for that scope)
 *   Agents             agent names by a few letters, from the agent list in memory
 *   Everything         settings (from the settings list kept in memory), commands, then, as the server
 *                      answers, threads, decisions and messages; the graph's own hits and the tools
 * Every hit opens where it lives, by the address of the page (?open=<scope>&v=&f=&i=&at=). The
 * instant groups never wait for the server. Drawing and the keys are in console.js (the Omni list). */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homeAgo } = require('./home.js');
}
const SEARCH = { settings: null, loading: false };

function searchWords(q) { return String(q || '').toLowerCase().split(/\s+/).filter(Boolean); }
// every word of the query is somewhere in the text
function searchHas(text, words) { var t = String(text || '').toLowerCase(); return words.length > 0 && words.every(function(w) { return t.indexOf(w) >= 0; }); }
// a few letters of a name, in order: "abt" finds "Alphabet"; a plain piece of it ranks first
function searchName(name, q) {
  var n = String(name || '').toLowerCase(), s = String(q || '').toLowerCase().replace(/\s+/g, '');
  if (!s) return -1;
  if (n.indexOf(s) === 0) return 0;
  if (n.indexOf(s) > 0) return 1;
  var at = 0;
  for (var i = 0; i < n.length && at < s.length; i++) if (n.charAt(i) === s.charAt(at)) at++;
  return at === s.length && s.length >= 2 ? 2 : -1;
}
function searchSnippet(text, words, width) {
  var t = String(text || '').replace(/\s+/g, ' ').trim(), low = t.toLowerCase(), at = Math.max(0, low.indexOf(words[0] || ''));
  var from = Math.max(0, at - 20), out = t.slice(from, from + width);
  return (from > 0 ? '…' : '') + out + (from + width < t.length ? '…' : '');
}

// ── What is open ────────────────────────────────────────────────────────────
function searchOpenName() {
  if (typeof TALK === 'undefined') return '';
  if (TALK.project) return TALK.project === '*' ? 'Global' : (TALK.about && TALK.about.name) || TALK.project;
  return TALK.about && TALK.about.name || '';
}
function searchHere() { return typeof talkAddressHere === 'function' ? talkAddressHere() : { open: '' }; }
function searchOnPage() { return typeof talkOpenNow === 'function' && talkOpenNow() && !!document.getElementById('talk-list'); }

// the open conversation's own lines
function searchLines(words, cat) {
  if (typeof TALK === 'undefined' || !TALK.job || TALK.project || !TALK.items) return [];
  var here = searchHere();
  return TALK.items.filter(function(it) {
    var said = it.who === 'tool' ? [it.tool && it.tool.name, it.tool && it.tool.summary].join(' ') : it.text;
    return it.who !== 'note' && searchHas(said, words);
  }).slice(-5).reverse().map(function(it) {
    var said = it.who === 'tool' ? [it.tool && it.tool.name, it.tool && it.tool.summary].join(' ') : it.text;
    return { cat: cat, label: searchSnippet(said, words, 90), hint: it.who === 'you' ? 'You' : it.who === 'tool' ? 'A step' : searchOpenName(),
      run: function() { return openAddress({ open: here.open, v: 'chat', at: it.id, sub: TALK.sub && TALK.sub.kind === 'helper' ? TALK.sub.id : null }); } };
  });
}
// its work, needs, running things: the rows Details holds for the open scope (everything, one project, one agent)
function searchRows(words, cat) {
  if (typeof DET === 'undefined' || !DET.scope || typeof detRowsFor !== 'function' || !DET.data) return [];
  var here = searchHere(), out = [], sc = DET.scope;
  var groups = typeof detGroupsOf === 'function' ? detGroupsOf(sc) : [];
  groups.forEach(function(g) {
    if (g[0] === 'mail') return; // mail is its own group
    var rows = [];
    try { rows = detRowsFor(Object.assign({}, DET, { filter: g[0], q: '', pile: '' }), typeof detCtx === 'function' ? detCtx() : {}); } catch (e) { rows = []; }
    rows.filter(function(r) { return searchHas([r.title, r.who, r.project].join(' '), words); }).slice(0, 4).forEach(function(r) {
      out.push({ cat: cat, label: r.title, hint: g[1] + (r.who ? ' · ' + r.who : ''), run: function() { return openAddress({ open: here.open, v: 'details', f: g[0], i: r.key }); } });
    });
  });
  return out;
}
// the open scope's mail, held rows first, then (when the server answers) its own hits for the scope
function searchMailInScope(items, scope) {
  if (!scope || scope.kind === 'global') return items;
  var name = String(scope.name || '').toLowerCase();
  return items.filter(function(m) {
    if (scope.kind === 'project') return m.project === scope.id;
    return (m.people || []).some(function(p) { return String(p).toLowerCase() === name; });
  });
}
function searchMail(words, found) {
  var sc = typeof DET !== 'undefined' ? DET.scope : null, held = [], seen = {}, out = [];
  if (typeof DET !== 'undefined' && DET.data && DET.data.mail) held = (DET.data.mail.items || []).filter(function(m) { return searchHas([m.text, (m.people || []).join(' '), m.project].join(' '), words); });
  held = searchMailInScope(held, sc);
  var theirs = searchMailInScope((found && found.messages) || [], sc);
  held.concat(theirs).forEach(function(m) {
    if (seen[m.id]) return; seen[m.id] = 1;
    out.push({ cat: 'In mail', label: m.text, hint: (m.people || []).slice(0, 2).join(', '), mailId: m.id, run: function() { return openMail(m.id); } });
  });
  return out.slice(0, 4);
}

// ── Agents ──────────────────────────────────────────────────────────────────
function searchAgents(q) {
  if (typeof HOME_DATA === 'undefined' || !HOME_DATA) return [];
  var all = (HOME_DATA.sessions || []).filter(function(s) { return s.state !== 'finished' && s.state !== 'stopped'; }).map(function(s) { return { name: s.name, project: s.project, state: s.state, run: function() { return openConversation(s.id); } }; });
  var idle = (HOME_DATA.sessions || []).filter(function(s) { return s.state === 'finished' || s.state === 'stopped'; }).map(function(s) { return { name: s.name, project: s.project, state: 'stopped', run: function() { return openConversation(s.id); } }; });
  var off = ((HOME_DATA.startable) || []).map(function(a) { return { name: a.name, project: a.project, state: 'not running', run: function() { return openAddress({ open: 'global', v: 'details', f: 'running' }); } }; });
  var seen = {};
  return all.concat(idle, off).map(function(a) { return { a: a, rank: searchName(a.name, q) }; }).filter(function(x) {
    var k = x.a.name.toLowerCase(); if (x.rank < 0 || seen[k]) return false; seen[k] = 1; return true;
  }).sort(function(x, y) { return x.rank - y.rank; }).slice(0, 8).map(function(x) {
    return { cat: 'Agents', label: x.a.name, hint: [x.a.project, x.a.state].filter(Boolean).join(' · '), run: x.a.run };
  });
}

// ── Settings, from the list the page already reads ──────────────────────────
// (GET /settings, kept in memory the first time the search is used; the colours are not in that list)
function searchSettingsLoad() {
  if (SEARCH.settings || SEARCH.loading || typeof fetch !== 'function') return;
  if (typeof PREFS !== 'undefined' && PREFS.items) { SEARCH.settings = { items: PREFS.items, groups: PREFS.groups || [] }; return; }
  SEARCH.loading = true;
  var read = typeof netJson === 'function' ? netJson('/settings') : fetch('/settings').then(function(r) { return r.json(); });
  Promise.resolve(read).then(function(got) { SEARCH.settings = { items: got.settings || [], groups: got.groups || [] }; })
    .catch(function() { /* tried again the next time the search opens */ }).then(function() { SEARCH.loading = false; });
}
function searchSettings(words) {
  var held = SEARCH.settings || (typeof PREFS !== 'undefined' && PREFS.items ? { items: PREFS.items, groups: PREFS.groups || [] } : null);
  var items = [{ key: 'theme', label: 'Colours', help: 'Light, dark (night mode), or the same as this device', group: 'look' }].concat(held ? held.items : []);
  var groupName = function(k) { var g = held && held.groups.find(function(x) { return x.key === k; }); return k === 'look' ? 'Settings' : g ? g.name : 'Settings'; };
  return items.filter(function(s) { return searchHas([s.label, s.help].join(' '), words); })
    .slice(0, 6).map(function(s) { return { cat: 'Everything', label: s.label, hint: 'Setting · ' + groupName(s.group), run: function() { return openSettingAt(s); } }; });
}
// Settings opens over the page at that setting: its section, the row in view and marked for a moment.
async function openSettingAt(s) {
  await switchSurface('settings');
  if (typeof PREFS === 'undefined') return;
  PREFS.at = s.group || 'look'; PREFS.q = '';
  try { sessionStorage.setItem(SET_KEY, PREFS.at); } catch (e) { /* private window */ }
  if (typeof setPaint === 'function') setPaint();
  var row = s.key === 'theme' ? document.getElementById('set-theme') : document.querySelector('.set-row[data-row="' + CSS.escape(s.key) + '"]');
  if (row) { row.scrollIntoView({ block: 'center' }); var mark = row.closest('.set-row') || row; mark.classList.add('set-flash'); setTimeout(function() { mark.classList.remove('set-flash'); }, 2200); }
}

// ── Commands running now ────────────────────────────────────────────────────
function searchCommands(words) {
  if (typeof CREW === 'undefined' || !CREW.live || !CREW.live.sessions) return [];
  var out = [];
  Object.keys(CREW.live.sessions).forEach(function(job) {
    var s = ((typeof HOME_DATA !== 'undefined' && HOME_DATA && HOME_DATA.sessions) || []).find(function(x) { return x.id === job; }) || {};
    ((CREW.live.sessions[job] || {}).children || []).forEach(function(c) {
      if (c.kind !== 'shell' || !searchHas([c.name, c.command].join(' '), words)) return;
      out.push({ cat: 'Everything', label: c.name || c.command, hint: 'Command · ' + (s.name || ''), run: function() { return openAddress({ open: 'agent:' + job, v: 'details', f: 'running', i: 'c:' + job + ':' + c.id }); } });
    });
  });
  return out.slice(0, 4);
}

// ── Put together ────────────────────────────────────────────────────────────
// What is known without asking the server: the groups in their order.
function searchInstant(q, found) {
  var words = searchWords(q);
  if (!words.length) return { open: [], mail: [], agents: [], memory: [] };
  var name = searchOpenName(), cat = name ? 'In ' + name : 'In what is open';
  return { open: searchLines(words, cat).concat(searchRows(words, cat)).slice(0, 6), mail: searchMail(words, found),
    agents: searchAgents(q), memory: searchSettings(words).concat(searchCommands(words)) };
}
// What the server added: threads, decisions and messages not already shown as mail.
function searchEverything(found, shownMail) {
  var out = [], mine = {};
  (shownMail || []).forEach(function(m) { if (m.mailId) mine[m.mailId] = 1; });
  var list = (found && found.threads) || [];
  list.filter(function(t) { return t.state === 'open'; }).concat(list.filter(function(t) { return t.state !== 'open'; })).forEach(function(t) {
    out.push({ cat: 'Everything', label: t.title, hint: (t.state === 'open' ? 'Open thread' : 'Closed thread') + (t.project ? ' · ' + t.project : ''),
      run: function() { return t.state === 'open' ? openAddress({ open: t.project ? 'project:' + t.project : 'global', v: 'details', f: 'work', i: 'w:' + t.id }) : homeitemsOpenClosed(t); } });
  });
  ((found && found.decisions) || []).forEach(function(d) {
    out.push({ cat: 'Everything', label: d.title, hint: 'Decision' + (d.project ? ' · ' + d.project : ''), run: function() { switchSurface('browse'); focus(d.id); } });
  });
  ((found && found.messages) || []).filter(function(m) { return !mine[m.id]; }).forEach(function(m) {
    out.push({ cat: 'Everything', label: m.text, hint: 'Message · ' + (m.people || []).slice(0, 2).join(', '), run: function() { return openMail(m.id); } });
  });
  return out;
}
if (typeof module !== 'undefined' && module.exports) module.exports = { searchWords, searchHas, searchName, searchSnippet, searchMailInScope, searchInstant, searchEverything, searchAgents, searchSettings, SEARCH };
