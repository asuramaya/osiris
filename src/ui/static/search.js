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
const SEARCH = { settings: null, loading: false, words: null };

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

// the open conversation's own lines
function searchLines(words, cat) {
  if (typeof TALK === 'undefined' || !TALK.job || TALK.project || !TALK.items) return [];
  var here = searchHere();
  return TALK.items.filter(function(it) {
    var said = it.who === 'tool' && !it.out ? [it.tool && it.tool.name, it.tool && it.tool.summary].join(' ') : it.text;
    return it.who !== 'note' && searchHas(said, words);
  }).slice(-5).reverse().map(function(it) {
    var said = it.who === 'tool' && !it.out ? [it.tool && it.tool.name, it.tool && it.tool.summary].join(' ') : it.text;
    return { cat: cat, label: searchSnippet(said, words, 90), hint: it.who === 'you' ? 'You' : it.who === 'tool' && !it.out ? 'A step' : searchOpenName(),
      run: function() { return openAddress({ open: here.open, v: 'chat', at: it.id, sub: TALK.sub ? TALK.sub.kind + ':' + TALK.sub.id : null }); } };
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
    out.push({ cat: 'In mail', label: m.text, hint: (m.people || []).slice(0, 2).join(', '), mailId: m.id, run: function() { return searchOpenMail(m.id); } });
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
  Promise.resolve(read).then(function(got) { SEARCH.settings = { items: got.settings || [], groups: got.groups || [] }; if (typeof omniRefresh === 'function') omniRefresh(); })
    .catch(function() { /* tried again the next time the search opens */ }).then(function() { SEARCH.loading = false; });
}
function searchSettings(words) {
  var held = SEARCH.settings || (typeof PREFS !== 'undefined' && PREFS.items ? { items: PREFS.items, groups: PREFS.groups || [] } : null);
  var items = [{ key: 'theme', label: 'Colours', help: 'Light, dark (night mode), or the same as this device', group: 'look' }].concat(held ? held.items : []);
  var groupName = function(k) { var g = held && held.groups.find(function(x) { return x.key === k; }); return k === 'look' ? 'Settings' : g ? g.name : 'Settings'; };
  return items.filter(function(s) { return searchHas([s.label, s.help].join(' '), words); })
    .slice(0, 6).map(function(s) { return { cat: 'Everything', label: s.label, hint: 'Setting · ' + groupName(s.group), run: function() { return openSettingAt(s); } }; });
}
// ── Pages ───────────────────────────────────────────────────────────────────
// The pages and the two that open over them, found by their names (every word, in any order).
function searchPages(words) {
  var pages = typeof SURFACE_PAGES !== 'undefined' ? SURFACE_PAGES.concat(typeof SURFACE_OVERLAYS !== 'undefined' ? SURFACE_OVERLAYS : []) : [];
  return pages.filter(function(p) { return searchHas(p[1] + ' page', words); })
    .map(function(p) { return { cat: 'Everything', label: p[1], hint: 'Page', sign: surfaceSign(p[0], 16), run: function() { return switchSurface(p[0]); } }; });
}
// Settings opens over the page at that setting: its section, the row in view and marked for a moment.
async function openSettingAt(s) {
  await switchSurface('settings');
  if (typeof PREFS === 'undefined') return;
  PREFS.at = s.group || 'look';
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
    agents: searchAgents(q), memory: searchPages(words).concat(searchSettings(words), searchCommands(words)) };
}
// What the server added: threads, decisions and messages not already shown as mail.
function searchEverything(found, shownMail) {
  var out = [], mine = {};
  (shownMail || []).forEach(function(m) { if (m.mailId) mine[m.mailId] = 1; });
  var list = (found && found.threads) || [];
  list.filter(function(t) { return t.state === 'open'; }).concat(list.filter(function(t) { return t.state !== 'open'; })).forEach(function(t) {
    out.push({ cat: 'Everything', label: t.title, hint: 'Thread · ' + (t.state === 'open' ? 'open' : 'closed') + (searchDate(t.at) ? ' · ' + searchDate(t.at) : ''),
      run: function() { return t.state === 'open' ? openAddress({ open: t.project ? 'project:' + t.project : 'global', v: 'details', f: 'work', i: 'w:' + t.id }) : searchOpenThing({ id: t.id, type: 'Thread' }); } });
  });
  ((found && found.decisions) || []).forEach(function(d) {
    out.push({ cat: 'Everything', label: d.title, hint: 'Decision' + (searchDate(d.at) ? ' · ' + searchDate(d.at) : ''), run: function() { return searchOpenThing({ id: d.id, type: 'Decision' }); } });
  });
  ((found && found.messages) || []).filter(function(m) { return !mine[m.id]; }).forEach(function(m) {
    out.push({ cat: 'Everything', label: m.text, hint: 'Message' + (searchDate(m.at) ? ' · ' + searchDate(m.at) : ''), run: function() { return searchOpenMail(m.id); } });
  });
  return out;
}
// ── What a graph hit says ───────────────────────────────────────────────────
// A hit used to be its raw name ("commit:7cd078d16a85"). Say what it is: a commit's first line, a
// file's path, a decision's summary; the kind small at the right, in our words, with the date.
const SEARCH_KINDS = { Commit: 'Commit', File: 'File', Decision: 'Decision', Thread: 'Thread', SoftwareProject: 'Project', Agent: 'Agent', Person: 'Person', Reference: 'Reference', Message: 'Message', Organization: 'Organization' };
function searchKind(type) { return SEARCH_KINDS[type] || String(type || 'Item').replace(/([a-z])([A-Z])/g, '$1 $2'); }
function searchFirstLine(text) { var t = String(text || '').replace(/<\/?b>/g, '').split('\n').map(function(l) { return l.trim(); }).filter(Boolean)[0] || ''; return t.length > 160 ? t.slice(0, 159) + '…' : t; }
function searchDate(iso) {
  var t = Date.parse(iso || ''); if (isNaN(t)) return '';
  return new Date(t).toLocaleDateString([], { day: 'numeric', month: 'short', year: new Date(t).getFullYear() === new Date().getFullYear() ? undefined : 'numeric' });
}
// A thing that is found opens its story. A project opens its own page, as it was last looked at; an agent that is here is shown on the
// map of its project, and one that is gone has a story like everything else.
function searchOpenThing(h) {
  var name = h.type === 'SoftwareProject' && /^repo:/.test(h.canonical || '') ? h.canonical.slice(5) : '';
  if (name) return openAddress({ open: 'project:' + name });
  var here = h.type === 'Agent' && typeof talkSessions === 'function' && talkSessions().find(function(s) { return s.object === h.id; });
  if (here) { if (typeof closeOverlay === 'function') closeOverlay(true); return homeOnMap(h.id, here); }
  if (typeof storyOpen !== 'function') { switchSurface('browse'); return focusThing(h.id); }
  if (typeof closeAllDropdowns === 'function') closeAllDropdowns();
  if (typeof closeOverlay === 'function') closeOverlay(true);   // a page open over this one gives way
  return storyOpen(h.id);
}
// A mail that is found has a story too: what it answers, what came of it.
function searchOpenMail(id) { return typeof storyOpen === 'function' ? searchOpenThing({ id: 'message:' + id, type: 'Message' }) : openMail(id); }
function searchGraphHit(h) {
  var canon = String(h.canonical || ''), plain = canon.replace(/^[a-z]+:/i, '');
  // the record's own title when the server sent one; the passage around the found word only without it
  var named = h.label && h.label_source !== 'canonical' ? searchFirstLine(h.label) : '';
  var label = h.type === 'File' ? plain : named || searchFirstLine(h.snippet) || (typeof Osiris !== 'undefined' && Osiris.objectDisplayLabel(h)) || h.name || plain || h.id;
  if (/^[a-z]+:[0-9a-f]{8,}$/i.test(label)) label = searchFirstLine(h.snippet) || label;
  return { label: label, kind: searchKind(h.type), when: searchDate(h.when || (h.testimony && h.testimony.when) || h.at) };
}
// a commit that was moved to another branch is in the graph twice, word for word: one row is enough
function searchOnce() {
  var seen = {};
  return function(row) { var k = row.hint + '|' + row.label; if (seen[k]) return false; seen[k] = true; return true; };
}
// ── In conversations ─────────────────────────────────────────────────────────
// What was said in a conversation is read from the transcript files by the server, newest first, in
// pieces of about a second. The box asks for the next piece by itself while it is open; a new word, or
// the box closing, ends the search (here by aborting the read, which the server notices and stops on).
// The words go in the body of a POST, never in an address.
const TALKFIND = { run: '', q: '', hits: [], next: null, done: true, started: false, note: '', cap: 20, ctl: null, failed: false, ended: false };
// the same search through the conversation of the open agent that does not run: its sessions, one after the other, the file or the store
const SEATFIND = { hits: [], next: null, done: true, run: '' };
async function seatFindMore(run, repaint, seat, q) {
  var S = SEATFIND;
  while (TALKFIND.run === run && S.run === run && !S.done && S.hits.length < 20) {
    var out = null;
    try { var res = await fetch('/seats/' + encodeURIComponent(seat) + '/conversation/find', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ q: q, next: S.next }), signal: TALKFIND.ctl ? TALKFIND.ctl.signal : undefined }); out = res.ok ? await res.json() : null; } catch (e) { out = null; }
    if (TALKFIND.run !== run || S.run !== run) return;
    if (!out) { S.done = true; break; }
    S.hits = S.hits.concat(out.hits || []); S.next = out.next; S.done = !out.next;
    if (typeof repaint === 'function') repaint();
  }
  if (typeof repaint === 'function' && TALKFIND.run === run) repaint();
}
function seatFindRows() {
  var S = SEATFIND, A = typeof TALK !== 'undefined' && TALK.about, rows = [];
  if (!A || !A.seat || !S.run) return rows;
  S.hits.forEach(function(h) {
    rows.push({ cat: 'In this conversation', label: h.hidden ? 'A line here is hidden, it looks like it holds a key.' : h.line, hint: A.name + ' \u00b7 ' + talkFindWhen(h.at) + (h.who === 'you' ? ' \u00b7 you' : ''),
      run: function() { return talkOpenSeat(A.seat, A.name, A.project, null, { cursor: h.cursor, at: h.at_item }); } });
  });
  if (!S.done) rows.push({ cat: 'In this conversation', label: 'Looking further back\u2026', hint: '', keep: true, run: function() {} });
  return rows;
}
function talkFindStop() { if (TALKFIND.ctl) { try { TALKFIND.ctl.abort(); } catch (e) { /* already over */ } } TALKFIND.ctl = null; TALKFIND.run = ''; }
function talkFindReset() { talkFindStop(); Object.assign(SEATFIND, { hits: [], next: null, done: true, run: '' }); Object.assign(TALKFIND, { q: '', hits: [], next: null, done: true, started: false, note: '', cap: 20, failed: false, ended: false }); }
function talkFindDay(iso) {
  var t = Date.parse(iso || ''); if (isNaN(t)) return '';
  var days = (Date.now() - t) / (24 * 3600 * 1000);
  return days < 6 ? new Date(t).toLocaleDateString([], { weekday: 'long' }) : searchDate(iso);
}
function talkFindWhen(iso) {
  var t = Date.parse(iso || ''); if (isNaN(t)) return '';
  var d = new Date(t), today = new Date();
  var time = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  return d.toDateString() === today.toDateString() ? 'today ' + time : searchDate(iso) + ' ' + time;
}
async function talkFindRun(q, repaint) {
  if (TALKFIND.q === q && TALKFIND.started) return;
  talkFindReset(); TALKFIND.q = q; TALKFIND.started = true; TALKFIND.done = false;
  var run = Math.random().toString(36).slice(2) + Date.now().toString(36);
  TALKFIND.run = run; TALKFIND.ctl = typeof AbortController !== 'undefined' ? new AbortController() : null;
  var open = typeof TALK !== 'undefined' && TALK.about && TALK.about.seat && TALK.job;
  if (open) { Object.assign(SEATFIND, { hits: [], next: null, done: false, run: run }); seatFindMore(run, repaint, open, q); }
  await talkFindMore(run, repaint);
}
async function talkFindMore(run, repaint) {
  var T = TALKFIND;
  while (T.run === run && !T.done && T.hits.length < T.cap) {
    var out = null;
    try {
      var res = await fetch('/find/conversations', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ q: T.q, run: run, next: T.next }), signal: T.ctl ? T.ctl.signal : undefined });
      out = res.ok ? await res.json() : null;
    } catch (e) { out = null; }
    if (T.run !== run) return;
    if (!out || out.ended) { T.failed = !out; T.ended = !!(out && out.ended); T.done = true; T.note = ''; break; }
    var seen = {}; T.hits.forEach(function(h) { seen[h.job + ':' + h.at_item] = 1; });
    (out.hits || []).forEach(function(h) { if (!seen[h.job + ':' + h.at_item]) T.hits.push(h); });
    T.hits.sort(function(a, b) { return String(b.at || '') < String(a.at || '') ? -1 : 1; });
    T.next = out.next; T.done = !out.next;
    T.note = out.at ? 'Looking further back, now at ' + talkFindDay(out.at) : 'Looking further back';
    if (typeof repaint === 'function') repaint();
  }
  if (T.run === run) { if (T.done) T.note = ''; if (typeof repaint === 'function') repaint(); }
}
function talkFindRows(repaint) {
  var T = TALKFIND, rows = seatFindRows();
  if (!T.started) return rows;
  var cat = 'In conversations';
  T.hits.forEach(function(h) {
    rows.push({ cat: cat, label: h.hidden ? 'A line here is hidden, it looks like it holds a key.' : h.line,
      hint: h.name + ' \u00b7 ' + talkFindWhen(h.at) + (h.who === 'you' ? ' \u00b7 you' : ''),
      run: function() {
        if (!h.seat) return openAddress({ open: 'agent:' + h.job, v: 'chat', at: h.at_item });
        // an agent that does not run: its page opens with the place found on it
        return Promise.resolve(openAddress({ open: 'agent:' + h.seat, v: 'chat' })).then(function() { return talkOpenSeat(h.seat, h.name, h.project || '', null, { cursor: h.cursor, at: h.at_item }); });
      } });
  });
  if (!T.done && T.hits.length >= T.cap) {
    rows.push({ cat: cat, label: 'Keep looking', hint: 'Older conversations', keep: true,
      run: function() { T.cap += 20; talkFindMore(T.run, repaint); } });
  } else if (!T.done) {
    rows.push({ cat: cat, label: (T.note || 'Looking in conversations') + '\u2026', hint: '', keep: true, run: function() {} });
  } else if (T.ended) {
    // another tab began a search and ended this one: not "nothing matches"
    rows.push({ cat: cat, label: 'This search stopped, another one began. Search again', hint: '', keep: true,
      run: function() { var q = T.q; talkFindReset(); talkFindRun(q, repaint); } });
  } else if (!T.hits.length) {
    rows.push({ cat: cat, label: T.failed ? 'Conversations could not be searched just now.' : 'Nothing said in a conversation matches.', none: !T.failed, hint: '', keep: true, run: function() {} });
  }
  return rows;
}
// ── Nothing found ───────────────────────────────────────────────────────────
// One sentence for the whole search, said only when every part has answered and none has a hit. A part that
// could not be read is never counted as "nothing". `s`: q, hits (how many records were found), pending (the
// server has not answered yet), failed (it could not).
function searchNone(s) {
  var T = TALKFIND, q = '\u201c' + String(s.q).trim() + '\u201d';
  if (s.hits || s.pending || String(s.q).trim().length < 2 ||   // one letter is not looked up in the records
    !T.started || !T.done) return '';
  if (s.failed) return 'The records could not be searched just now.';
  if (T.failed || T.ended) return 'Nothing recorded in agents, work, decisions or messages matches ' + q + '.';
  return 'Nothing recorded matches ' + q + ', in agents, work, decisions, messages or conversations.';
}
// Where only the words are compared the empty answer says so, with what adds search by meaning. The server
// is asked the first time nothing is found, never before.
function searchWordsOnly(repaint) {
  if (SEARCH.words === null && typeof netJson === 'function') {
    SEARCH.words = '';
    netJson('/readiness').then(function(got) { SEARCH.words = got.words_only || ''; if (SEARCH.words) repaint(); }, function() { SEARCH.words = null; });
  }
  return SEARCH.words || '';
}
if (typeof module !== 'undefined' && module.exports) module.exports = { searchNone, searchWordsOnly, talkFindRows, talkFindDay, TALKFIND, searchOnce, searchPages, searchGraphHit, searchKind, searchDate, searchWords, searchHas, searchName, searchSnippet, searchMailInScope, searchInstant, searchEverything, searchAgents, searchSettings, SEARCH };
