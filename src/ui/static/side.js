/* The right side: one pane with tabs (Files, Work, Mail, Running, History) at three levels
 * (everything, a project, an agent). A path at the top changes the level without leaving what is open
 * beside it. No tab scrolls through a long list: a page holds as many entries as fit, and arrows turn
 * it. An entry that is opened takes the place of the list and is answered there.
 * What is shown is read and acted on in details.js (DET); this file only draws and turns pages. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  // on the page these are the other files' own names; a test gets them here
  Object.assign(globalThis, require('./home.js'), require('./details.js'), require('./lineage.js'));
}
// Messages are not a tab here: they have one home, the middle (messages.js), at Global, a project and an agent
const SIDE_TABS = [['files', 'Files'], ['work', 'Work'], ['running', 'Running'], ['history', 'History']];
// the parts of a tab, in the order they stand; an empty part is not drawn
const SIDE_PARTS = {
  work: [['yours', 'for you'], ['working', 'going on'], ['waiting', 'waiting'], ['finished', 'maybe done'], ['off', 'put off']],
  mail: [['mine', 'With you'], ['agents', 'Between agents'], ['auto', 'Automatic']],
  running: [['on', 'helpers and commands']],   // an agent that does not run has its row in the list, with Start there and nowhere else
};
// part: the chosen part by tab. limit: how many entries are drawn so far (more is drawn as the end of the list comes into view).
const SIDE = { open: {}, undo: null, part: {}, limit: 40, watch: null, at: '', person: null, drawn: {}, files: null, filesJob: '', tabbed: '' };

function sideTabOf(f) { return f === 'mail' ? 'mail' : f === 'needs' ? 'work' : f === 'happened' || f === 'lineage' ? 'history' : f === 'helpers' || f === 'commands' ? 'running' : SIDE_TABS.some(function(t) { return t[0] === f; }) ? f : ''; }
function sideTab(st) { return sideTabAsked(st); }
function sideTabAsked(st) { return sideTabOf(st.filter) || sideTabOf(detGroupOfKey(st.sel)) || 'work'; }
// The same four tabs, in the same order, at every level, so a tab never moves. Files: for an agent its folder, for a project the
// worktrees its agents work in, for everything each project's folders.
function sideTabs() { return SIDE_TABS; }

// Messages are conversations (convos.js) where the server has them, else the letters by person.
function sideConvos() { return typeof CONVOS !== 'undefined' && CONVOS.on === true; }
function sideConvoPart(st) { var own = SIDE.part.mail, by = convosBy(st.scope); return by[own] && (by[own].length || own === 'open') ? own : 'open'; }
// ── What each tab holds ─────────────────────────────────────────────────────
function sideRows(st, ctx, filter) { return detRowsFor(Object.assign({}, st, { filter: filter, filed: false }), ctx); }
// Work: what waits for the operator (asked by someone), and the open pieces of work by how they stand: going on, waiting, maybe done.
// A piece nobody has taken is ordinary work that waits for somebody: it stands under waiting and says "nobody yet" where a name would
// stand (detWorkState). What a program wrote is not work of the operator's: it is left out here, it is a notice.
// What waits for you stands once: where the middle draws it (Global's For you, a project's With you page) the Work tab does not list it, and does not count it.
function sideYoursInMiddle(st) {
  var k = st && st.scope && st.scope.kind;
  return typeof document !== 'undefined' && !!document.getElementById && ((k === 'global' && !!document.getElementById('ov-flow')) || (k === 'project' && !!document.getElementById('pp')));
}
function sideWork(st, ctx) {
  var needs = sideRows(st, ctx, 'needs'), asked = {}, out = { yours: [], working: [], waiting: [], finished: [], off: [] };
  needs.forEach(function(r) { if (r.raw.source === 'thread') asked[r.raw.id] = true; if (!r.raw.automatic) out.yours.push(r); });   // asked of the operator: for you
  // what was put off stands under "put off" only: it is not asked now
  var offIds = {}; ((st.data && st.data.putOff) || []).forEach(function(i) { offIds[i.id] = true; });
  sideRows(st, ctx, 'work').forEach(function(r) {
    if (asked[r.raw.id] || offIds[r.raw.id] || (r.pile === 'yours' && typeof needsGone === 'function' && needsGone({ source: 'thread', id: r.raw.id }))) return;   // answered a moment ago: gone here too
    var w = detWorkState(r.raw); if (w.hidden) return;
    if (w.state === 'yours') { w.state = 'waiting'; w.nobody = true; }   // the operator's own, and not among what is asked: nobody asked, nobody has it
    if (w.nobody) r.nobody = true;
    out[w.state].push(r);
  });
  out.off = ((st.data && st.data.putOff) || []).map(function(i) { return { key: 'n:' + i.source + ':' + i.id, kind: 'off', title: i.headline || i.title, project: i.project, who: i.who, raw: i }; });
  if (sideYoursInMiddle(st)) out.yours = [];
  if (st.scope && st.scope.kind !== 'global') out.off = out.off.filter(function(r) { return st.scope.kind === 'project' ? r.project === st.scope.id : false; });
  return out;
}
function sideConvoPart(st) { var own = SIDE.part.mail, by = convosBy(st.scope); return by[own] && (by[own].length || own === 'open') ? own : 'open'; }
// ── What each tab holds ─────────────────────────────────────────────────────
function sideRows(st, ctx, filter) { return detRowsFor(Object.assign({}, st, { filter: filter, filed: false }), ctx); }
// Work: what waits for the operator (asked by someone), and the open pieces of work by how they stand. A piece that
// is the operator's only because nobody else was named stands under "unassigned": nobody asked anything.
// What a program wrote stands apart ("written by programs"): it is not counted, in the bar or on a number, and not as waiting for anyone.
// Helpers and commands: the running ones first, then the finished ones under their own heading. A finished one the operator cleared, or that ended
// over a day ago, is left out here (it only hides: History keeps what happened). The mark is kept per agent in this browser, so it lasts a reload.
const SIDE_CLEARED = 'osiris.helperCleared', SIDE_FINISHED_MS = 36e5;   // a finished helper or command goes from this list by itself after an hour
function sideClearedRead() { try { return JSON.parse(localStorage.getItem(SIDE_CLEARED)) || {}; } catch (e) { return {}; } }
function sideClearedHas(job, id) { var all = sideClearedRead(); return !!(all[job] && all[job][id]); }
function sideClear(pairs) {
  var all = sideClearedRead(), at = Date.now() / 1000;
  pairs.forEach(function(p) { (all[p[0]] = all[p[0]] || {})[p[1]] = at; });
  SIDE.undo = (SIDE.undo || []).concat(pairs);   // taken back by Undo, until the tab is left
  Object.keys(all).forEach(function(j) { Object.keys(all[j]).forEach(function(i) { if (at - all[j][i] > 8 * 86400) delete all[j][i]; }); if (!Object.keys(all[j]).length) delete all[j]; });
  try { localStorage.setItem(SIDE_CLEARED, JSON.stringify(all)); } catch (e) { /* private window: kept while this page is open */ }
}
// A helper that another helper started stands right under it, when both are in the same list
function sideNest(rows) {
  var ids = {}; rows.forEach(function(r) { ids[r.raw.id] = true; });
  var kids = {}, top = [];
  rows.forEach(function(r) { var up = r.raw.parent; if (up && up !== r.raw.id && ids[up]) (kids[up] = kids[up] || []).push(r); else top.push(r); });
  var out = [], put = function(r, depth) { out.push(r); (kids[r.raw.id] || []).forEach(function(k) { if (depth < 6) put(k, depth + 1); }); };
  top.forEach(function(r) { put(r, 0); });
  return out.length === rows.length ? out : rows;
}
function sideUndo() {
  var all = sideClearedRead(); (SIDE.undo || []).forEach(function(p) { if (all[p[0]]) { delete all[p[0]][p[1]]; if (!Object.keys(all[p[0]]).length) delete all[p[0]]; } });
  try { localStorage.setItem(SIDE_CLEARED, JSON.stringify(all)); } catch (e) { /* private window */ }
  SIDE.undo = null;
}
function sideRunning(st, ctx) {
  var all = sideRows(st, ctx, 'running'), sc = st.scope || {}, now = typeof netNow === 'function' ? netNow() : Date.now();
  var live = sideNest(all.filter(function(r) { return r.running; }));
  var done = sideNest(all.filter(function(r) { return !r.running && !sideClearedHas(r.raw.job, r.raw.id) && !(r.raw.ended && now - r.raw.ended * 1000 > SIDE_FINISHED_MS); }));
  var undo = (SIDE.undo || []).length, head = done.length || undo ? [{ key: 'h:finished', kind: 'heading', title: 'Finished', count: done.length, cleared: undo }] : [];
  var out = { on: live.concat(typeof leftRows === 'function' ? leftRows(sc) : [], head, done), runN: live.filter(function(r) { return !(typeof inplaceStale === 'function' && inplaceStale(r.raw)); }).length, done: done, start: [] };
  return out;
}
// Mail by the people written with: one entry for one person (or one group of them), the newest first.
function sidePeople(items) {
  var by = {}, out = [];
  (items || []).forEach(function(m) {
    var names = (m.people || []).filter(function(p) { return p !== 'You'; }).map(detWho), key = names.slice().sort().join(', ') || 'You';
    var p = by[key]; if (!p) { p = by[key] = { key: key, name: names.join(', ') || 'You', items: [], waiting: 0, asks: false, at: '' }; out.push(p); }
    p.items.push(m); p.waiting += Number(m.waiting) || 0; p.asks = p.asks || (!!m.asks && !!m.waiting); if (String(m.at) > p.at) { p.at = String(m.at); p.last = m; }
  });
  return out.sort(function(a, b) { return a.at < b.at ? 1 : -1; });
}
function sideMailItems(st) {
  var part = sidePart(st, 'mail'), sc = st.scope || {}, read = part === 'mine' ? st.data.mail : (st.data.letters || {})[part];
  return detOneRowEach((read && read.items) || []).filter(function(m) {
    return sc.kind === 'project' ? m.project === sc.id : sc.kind === 'agent' ? (m.people || []).some(function(p) { return String(p).toLowerCase() === String(sc.name || '').toLowerCase(); }) : true;
  });
}
// Global and a project ask their questions in the middle of the page: beside it the same ones do not come first again.
function sideAsked(st) { var b = st.base, s = st.scope; return typeof overviewPaint === 'function' && !!b && !!s && b.kind !== 'agent' && b.kind === s.kind; }
// The part shown: the one chosen, else what waits for the operator, else the first that holds anything
function sidePart(st, tab, lists) {
  var parts = SIDE_PARTS[tab], own = SIDE.part[tab]; if (!parts) return '';
  if (!lists) return own || parts[0][0];
  if (own && lists[own] && lists[own].length) return own;
  var first = parts.find(function(p) { return p[0] !== 'off' && !(p[0] === 'yours' && sideAsked(st)) && lists[p[0]] && lists[p[0]].length; }) || parts.find(function(p) { return lists[p[0]] && lists[p[0]].length; });
  return first ? first[0] : parts[0][0];
}
// The entries of the open tab, in the order of the pages.
// Going on and waiting are grouped by who it is with (an agent, or a project, or nobody yet): each group is one line with its number, open
// and whole; the list loads further as it is scrolled.
const SIDE_OLD_DAYS = 14;
function sideGroup(part, rows, one) {
  if (part !== 'waiting' && part !== 'working') return rows;
  var groups = {}, order = [];
  rows.forEach(function(r) {
    var who = part === 'waiting' && r.nobody ? 'nobody yet' : detWho(r.who || (r.raw && r.raw.who) || '') || (part === 'waiting' ? r.project : '') || 'nobody yet';
    if (!groups[who]) { groups[who] = []; order.push(who); }
    groups[who].push(r);
  });
  // the group that moved last first, and the pieces nobody has taken last
  var newest = function(who) { return Math.max.apply(null, groups[who].map(function(r) { return Date.parse((r.raw && (r.raw.touched || r.raw.opened)) || r.at || '') || 0; })); };
  order.sort(function(a, b) { return (a === 'nobody yet') - (b === 'nobody yet') || newest(b) - newest(a); });
  if (one && order.length === 1) return groups[order[0]];   // an agent's own page: the list is that agent's, a heading would say its name again
  var out = [];
  order.forEach(function(who) {
    var key = 'g:' + part + ':' + who, list = groups[who], open = SIDE.open[key] !== false;   // a group stands open and whole; a press folds it
    out.push({ key: key, kind: 'group', title: who, count: list.length, open: open, raw: {} });
    if (open) list.forEach(function(r) { out.push(r); });
  });
  return out;
}
function sideList(st, ctx) {
  var tab = sideTab(st);
  if (tab === 'work') { var w = sideWork(st, ctx), part = sidePart(st, 'work', w); return sideGroup(part, w[part], (st.scope || {}).kind === 'agent'); }
  if (tab === 'running') { var r = sideRunning(st, ctx); return r[sidePart(st, 'running', r)]; }
  if (tab === 'mail' && sideConvos()) return convosBy(st.scope)[sideConvoPart(st)].map(function(c) { return { key: 'c:' + c.id, kind: 'convo', title: convoTitle(c), at: (c.last || {}).at, raw: c }; });
  if (tab === 'mail') {
    var people = sidePeople(sideMailItems(st)), one = SIDE.person && people.find(function(p) { return p.key === SIDE.person; });
    return one ? one.items.map(function(m) { return { key: 'm:' + m.id, kind: 'letter', title: m.text, at: m.at, raw: m }; }) : people.map(function(p) { return { key: 'p:' + p.key, kind: 'person', title: p.name, at: p.at, raw: p }; });
  }
  // History is one timeline in the rows of Work: under each generation of an agent, what the helpers that finished in its time did; and, for each
  // day, what programs wrote as one quiet folded line.
  if (st.scope && st.scope.kind === 'agent') {
    var gens = sideRows(st, ctx, 'lineage'), helpers = sideRows(st, ctx, 'running').filter(function(r) { return r.kind === 'helper' && !r.running && r.raw.ended; }), out = [], now = typeof netNow === 'function' ? netNow() : Date.now();
    gens.forEach(function(g) {
      out.push(g);
      var from = Date.parse(g.raw.since) || 0, to = g.raw.holds_now || !g.raw.until ? now + 1 : Date.parse(g.raw.until);
      helpers.filter(function(h) { var at = h.raw.ended * 1000; return at >= from && at <= to; }).sort(function(a, b) { return b.raw.ended - a.raw.ended; })
        .forEach(function(h) { out.push({ key: 'd:' + h.raw.job + ':' + h.raw.id, kind: 'did', title: h.title, at: new Date(h.raw.ended * 1000).toISOString(), raw: h.raw }); });
    });
    return out;
  }
  var sc = st.scope || {};
  var made = ((st.data.since && st.data.since.projects) || []).filter(function(p) { return sc.kind === 'global' || p.project === sc.id; }).filter(function(p) { return p.commits || p.decisions || p.closed; })
    .map(function(p) { return { key: 'h:' + p.project, kind: 'happened', title: p.project, project: p.project, raw: p }; });
  return made.concat(sideProgramDays(st, sc));
}

// What programs wrote, one quiet line for each day: [{key, kind:'prog', day, items:[titles]}], the newest day first.
function sideProgramDays(st, sc) {
  var by = {};
  ((st.data && st.data.work && st.data.work.items) || []).forEach(function(i) {
    if (!i.automatic || (sc.kind === 'project' && i.project !== sc.id)) return;
    var at = i.touched || i.opened, d = new Date(at); if (isNaN(d.getTime())) return;
    var day = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
    (by[day] = by[day] || []).push(i.headline || i.title);
  });
  return Object.keys(by).sort().reverse().map(function(day) { return { key: 'p:' + day, kind: 'prog', title: day, day: day, items: by[day], raw: {} }; });
}
// ── Words ───────────────────────────────────────────────────────────────────
function sideCount(n, one, many) { return n + ' ' + (n === 1 ? one : many || one + 's'); }
// "2 min", "3 h 42", "4 days": how long a thing took or has run
function sideLong(from, to) {
  var m = Math.round((Date.parse(to) - Date.parse(from)) / 60000); if (!isFinite(m) || m < 0) return '';
  return m < 1 ? 'under a minute' : m < 60 ? m + ' min' : m < 1440 ? Math.floor(m / 60) + ' h' + (m % 60 ? ' ' + String(m % 60).padStart(2, '0') : '') : sideCount(Math.floor(m / 1440), 'day');
}
// When something began, as a person says it: "Today 5:39 PM", "Yesterday 11:02 AM", "25 Dec, 8:15 PM".
function sideDayWord(day, now) {
  var d = new Date(day + 'T12:00:00'), n = new Date(now), gone = Math.round((new Date(n.getFullYear(), n.getMonth(), n.getDate()) - new Date(d.getFullYear(), d.getMonth(), d.getDate())) / 864e5);
  return gone === 0 ? 'Today' : gone === 1 ? 'Yesterday' : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
}
function sideWhen(iso, now) {
  var d = new Date(iso), n = new Date(now); if (isNaN(d.getTime())) return '';
  var day = function(x) { return new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime(); }, gone = Math.round((day(n) - day(d)) / 864e5);
  var clock = d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
  return (gone === 0 ? 'Today' : gone === 1 ? 'Yesterday' : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) + ',') + ' ' + clock;
}
// A long text cut where its first thought ends: the first part is the heading, the rest is read under it, nothing twice.
function sideSplit(text) {
  var t = String(text || '').trim(), line = t.split('\n')[0], end = -1;
  if (line.length <= 170) return [line, t.slice(line.length).trim()];
  var m = /^.{30,170}?[.!?:;](?=\s)/.exec(line); if (m) end = m[0].length;
  else { var cut = line.slice(0, 170), at = Math.max(cut.lastIndexOf(', '), cut.lastIndexOf(' (')); if (at > 40) end = at; }
  if (end < 0) return ['', t];
  return [t.slice(0, end).replace(/[;:,]$/, ''), t.slice(end).replace(/^[,\s]+/, '').trim()];
}
// What is asked, and by whom, from a row: an agent that waits is named beside its own words, not as someone who needs input.
function sideAsk(r) {
  var raw = r.raw || {}, title = r.title, who = r.who;
  if (raw.source === 'session' && raw.text) { who = String(raw.title || '').replace(/ needs your input$/, ''); title = raw.text; }
  var m = raw.source === 'request' && /^([A-Za-z][\w-]{1,24}): (.+)/s.exec(title); if (m) { who = m[1].charAt(0).toUpperCase() + m[1].slice(1); title = m[2]; }
  if (raw.headline) title = raw.headline;   // the writer's own plain sentence
  if (/^agent:/.test(String(who || ''))) who = '';
  title = String(title == null ? '' : title).replace(/^\s*(?:[-*\u2022\u2013\u2014]\s+)+/, '');   // a list mark before the first word is not part of the question
  return { title: title, who: detWho(who) };
}
function sideWhere(st, who, project) {
  var k = st.scope && st.scope.kind; return (k === 'agent' ? [] : k === 'project' ? [who] : [who, project]).filter(function(x, i, a) { return x && a.indexOf(x) === i; });
}
// The first thing a generation's note says, without what such notes begin with: a heading, a name, dates, the version that ran.
const SIDE_NOTE_HEAD = /^(?:[\s,.:;()=\u2014-]+|[IVXLC]{2,}\s*:|(?:STATE OF THE BOARD|HANDOFF|SETTLED?)\b|\d{4}-\d\d-\d\d|\d\d?:\d\d(?:\s*UTC)?|agent:[\w-]+|[0-9a-f]{8}-[ivxlc]+\b|(?:night of|noon|evening|morning|night|generation \d+|as of)\b|(?:live|main|local main|agents-page(?: head)?|head)\s*(?:=|is\b)\s*|agents-page head\s+|[0-9a-f]{7,9}\b|\((?:smoke [a-z]+|m\d+[^)]*)\))/i;
// What a note should not show the operator: ids, commit hashes, generation tags, mail numbers, dates and dashes.
function sidePlain(text) {
  var t = String(text || '');
  t = t.replace(/\b(?=[0-9a-f]*\d)[0-9a-f]{7,40}\s*\(([^()]*)\)/gi, '$1')   // a hash with what it was in brackets is what it was
    .replace(/\bagent:[\w-]+/gi, '').replace(/\bseat:[\w-]+/gi, '').replace(/\b(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b/gi, '')
    .replace(/\bG\d{1,4}\b\s*[,:]?/g, '').replace(/\b\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d(?::\d\d)?Z?)?\b/g, '')
    .replace(/\b\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?(?:\s+\d{4})?\s*[,:]?/gi, '')
    .replace(/\(\s*(?:(?:mail|message|msg|thread|request|decision|session)s?\s+)?#?\d{3,6}\s*\)/gi, '').replace(/\b(?:mail|message|msg|DM|thread|request|decision|session)s?\s+#?\d{3,6}\b/gi, '')
    .replace(/\b(?:in|by|see|via|from)\s+#?\d{4,6}\b/gi, '').replace(/\bsession\b(?=\s*[,;)]|\s*$)/gi, '').replace(/\(\s*[,;:]?\s*\)/g, '').replace(/\(\s*[,;:]\s*/g, '(')
    .replace(/\s+([,;:.)])/g, '$1').replace(/([(,;:])\s*(?=[,;:])/g, '$1').replace(/\s+/g, ' ').trim();
  return t.replace(/^[\s,.:;]+/, '');
}
function sideNote(text, name) {
  if (/^MACHINE-MINTED/i.test(String(text || '').trim())) return '';   // written by the system, not by the agent
  var t = sidePlain(String(text || '').replace(/\s+/g, ' ').trim()), was;
  do { was = t; t = t.replace(SIDE_NOTE_HEAD, ''); if (name && t.slice(0, name.length).toLowerCase() === String(name).toLowerCase() && /^[\s,.:()]/.test(t.charAt(name.length))) t = t.slice(name.length); } while (t !== was);
  var m = /^.{20,150}?[.;](?=\s|$)/.exec(t); t = m ? m[0].replace(/[;.]$/, '') : t.length > 150 ? t.slice(0, 148).replace(/\s+\S*$/, '') + '…' : t.replace(/[\s,;:]+$/, '');
  if ((t.match(/\)/g) || []).length > (t.match(/\(/g) || []).length) t = t.replace(/\)/, '');
  return t.charAt(0).toUpperCase() + t.slice(1);
}

// ── Drawing ─────────────────────────────────────────────────────────────────
// The Status stands at the top of the right side, above every tab: the agent's own summary in italics with its age, or the one line of
// what it does. The path to this place is said once, in the head of the middle; here is only what is going on.
function sideStatusHtml(st) {
  var sc = st.scope || {}, rows = typeof talkSessions === 'function' ? talkSessions() : [];
  if (sc.kind === 'agent') { var one = rows.find(function(r) { return r.id === sc.id; }); return typeof harnessStatusHtml === 'function' ? harnessStatusHtml(sc.id, '', one) : ''; }
  // everything and a project: one sentence of how many work and how many ask something of you
  var here = rows.filter(function(r) { return (sc.kind !== 'project' || r.project === sc.id) && !(typeof listGone === 'function' && listGone(r)); });
  var asks = here.filter(function(r) { return typeof crewNeeds === 'function' && crewNeeds(r); }).length, working = here.filter(function(r) { return r.state === 'working' || r.state === 'condensing' || r.state === 'running'; }).length, awaits = here.filter(function(r) { return r.state === 'awaiting'; }).length;
  // what waits for you is what the Work tab counts (the questions and notices for the person), not only the agents that ask
  if (st.data && st.data.needs && typeof detCtx === 'function') asks = sideRows(st, detCtx(), 'needs').filter(function(r) { return !r.raw.automatic; }).length;
  var rest = here.filter(function(r) { return r.state === 'idle' || r.state === 'finished'; }).length, for_ = sc.kind === 'project' ? 'In ' + sc.id + ': ' : '';
  // Global: the number is the bottom bar's own, read from the same answer, so the two never differ
  var bar = sc.kind !== 'project' && typeof CHIN !== 'undefined' && CHIN.data && typeof CHIN.data.working === 'number' && typeof CHIN.data.idle === 'number' ? CHIN.data : null;
  if (bar) { working = Math.max(0, bar.working - awaits); rest = bar.idle; }   // the bar counts what is busy: an agent that waits for its own command is in it
  if (bar && (working || rest || awaits) && typeof document !== 'undefined' && document.getElementById && document.getElementById('ov-flow')) return '';   // on Global the numbers are the foot bar's own: they stand once, there
  if (sc.kind === 'project' && here.length) return '';   // a project's numbers stand in the list's marks and the Work tab's own count, not a third time here
  var line = (!here.length && !bar) || (bar && !working && !rest && !awaits) ? 'Nobody is running here.' : for_ + sideCount(working, 'agent') + ' ' + (working === 1 ? 'works' : 'work') + (awaits ? ', ' + awaits + ' wait' + (awaits === 1 ? 's' : '') + ' for ' + (awaits === 1 ? 'a command' : 'commands') : '') + ', ' + rest + ' rest' + (rest === 1 ? 's' : '') + (bar ? '' : asks ? '; ' + asks + ' ' + (asks === 1 ? 'thing waits' : 'things wait') + ' for you' : '; nobody waits for you') + '.';   // on Global what waits for you is the bar's and the part "For you", never a second number
  return '<div class="hd-status hd-said"><b>Status</b><em>' + homeText(line) + '</em></div>';
}
// what the number on a tab counts, in words, for the hover and for a screen reader
function sideNWords(tab, n) { return tab === 'work' ? n + ' for you' : tab === 'running' ? n + ' running' : n + ' unread'; }
function sideTabsHtml(st, ctx) {
  var on = sideTab(st), yours = st.data && st.data.needs && !sideYoursInMiddle(st) ? sideRows(st, ctx, 'needs').filter(function(r) { return !r.raw.automatic; }).length : 0, mail = sideUnread(st);
  return sideTabs(st).map(function(t) {
    var n = t[0] === 'work' ? yours : t[0] === 'mail' ? mail : t[0] === 'running' && ctx ? sideRunning(st, ctx).runN : 0, name = t[1];
    return '<button type="button" role="tab" class="sd-tab" data-side-tab="' + t[0] + '" aria-selected="' + (t[0] === on) + '" tabindex="' + (t[0] === on ? 0 : -1) + '">' + name + (n ? '<span class="sd-n" aria-label="' + sideNWords(t[0], n) + '" title="' + sideNWords(t[0], n) + '">' + n + '</span>' : '<span class="sd-n" aria-hidden="true"></span>')   // the place of a count stays, so the tabs never move + '</button>';
  }).join('');
}
// unread letters to the operator at this level; for everything it is the server's own number, the same as the bar's
function sideUnread(st) {
  // the one number of what waits to be read: the bar's, from the server; the questions that ask for an answer are the part of the list called "asking you"
  if (sideConvos() && (st.scope || { kind: 'global' }).kind === 'global' && typeof CHIN !== 'undefined' && CHIN.data && typeof CHIN.data.unread === 'number') return CHIN.data.unread;
  if (sideConvos()) return convosCount(st.scope || { kind: 'global' });
  var read = st.data && st.data.mail; if (!read) return 0;
  if ((st.scope || {}).kind === 'global' && typeof read.waiting === 'number') return read.waiting;
  var sc = st.scope || {}; return detRowsFor(Object.assign({}, st, { filter: 'mail', scope: sc }), {}).reduce(function(n, r) { return n + (Number(r.raw.waiting) || 0); }, 0);
}
function sidePartsHtml(tab, part, lists) {
  var parts = SIDE_PARTS[tab].filter(function(p) { return !lists || (lists[p[0]] && lists[p[0]].length); }); if (!parts.length) return '';
  if (tab === 'running' && parts.length === 1 && parts[0][0] === 'on') return '';   // one part needs no bar: the list says what it holds
  var bar = tab !== 'work' ? '' : '<div class="sd-bar" aria-hidden="true">' + parts.map(function(p) { return '<i class="' + p[0] + (p[0] === part ? ' on' : '') + '" style="flex-grow:' + lists[p[0]].length + '"></i>'; }).join('') + '</div>';
  var cap = tab === 'work' ? '<p class="sd-cap">What is open here.</p>' : '';
  return bar + cap + '<div class="sd-parts" role="group" aria-label="Which ones">' + parts.map(function(p) {
    return '<button type="button" class="sd-part" data-side-part="' + p[0] + '" aria-pressed="' + (p[0] === part) + '">' + (lists ? '<b' + (tab === 'work' ? ' class="' + p[0] + '"' : '') + '>' + (tab === 'running' && p[0] === 'on' ? lists.runN : lists[p[0]].length) + '</b> ' : '') + p[1] + '</button>'; }).join('') +
    '</div>';
}
function sideHue(name) { var h = 0; String(name).split('').forEach(function(c) { h = (h * 31 + c.charCodeAt(0)) % 6; }); return h; }
function sideEntryHtml(r, st, now) {
  var open = ' data-det-open="' + homeText(r.key) + '"', raw = r.raw || {};
  if (r.kind === 'convo') return convoEntryHtml(raw, now);
  if (r.kind === 'person') {
    var last = raw.last || {}, words = (last.last_from === 'You' ? 'You: ' : '') + (last.text || '');
    return '<li class="sd-it sd-person"><button type="button" class="sd-open" data-side-person="' + homeText(raw.key) + '"><span class="sd-face h' + sideHue(raw.name) + '" aria-hidden="true">' + homeText(raw.name.charAt(0).toUpperCase()) + '</span>' +
      '<span class="sd-mid"><b>' + homeText(raw.name) + '</b><small>' + homeText(words) + '</small></span><span class="sd-r">' + homeText(sideShort(raw.at, now)) + (raw.waiting ? '<span class="sd-new" aria-label="' + raw.waiting + ' new">' + raw.waiting + '</span>' : '') + '</span></button></li>';
  }
  if (r.kind === 'letter') return '<li class="sd-it"><button type="button" class="sd-open"' + open + '><span class="sd-mid"><span class="sd-t' + (raw.waiting ? ' new' : '') + '">' + homeText((raw.last_from === 'You' ? 'You: ' : '') + r.title) + '</span><small>' +
    homeText([homeAgo(r.at, now), raw.count > 1 ? raw.count + ' messages' : '', raw.asks ? 'asks you something' : raw.waiting ? 'new' : ''].filter(Boolean).join(' · ')) + '</small></span></button></li>';
  if (r.kind === 'did') {   // what a helper that finished did, under its agent: a press opens its conversation
    var ran = raw.started && raw.ended ? sideLong(new Date(raw.started * 1000).toISOString(), new Date(raw.ended * 1000).toISOString()) : '';
    return '<li class="sd-it sd-did"><button type="button" class="sd-open" data-crew="helper" data-of="' + homeText(raw.job) + '" data-id="' + homeText(raw.id) + '"><span class="sd-mid"><span class="sd-t">' + homeText(r.title) + '</span><small>' +
      homeText([sideWhen(new Date(raw.ended * 1000).toISOString(), now), ran ? 'ran ' + ran : '', raw.did || ''].filter(Boolean).join(' \u00B7 ')) + '</small></span></button></li>';
  }
  if (r.kind === 'prog') {   // programs, one quiet folded line for the day
    var when = sideDayWord(r.day, now);
    return '<li class="sd-it sd-prog"><details><summary>' + homeText(when + ': programs wrote ' + sideCount(r.items.length, 'thing')) + '</summary><ul>' + r.items.map(function(t) { return '<li>' + homeText(t) + '</li>'; }).join('') + '</ul></details></li>';
  }
  if (r.kind === 'group') return '<li class="sd-grp"><button type="button" data-side-open="' + homeText(r.key) + '" aria-expanded="' + r.open + '"><span class="sd-gn">' + homeText(r.title) + '</span><b>' + r.count + '</b></button></li>';
  if (r.kind === 'left') return leftHtml(r, now);
  if (r.kind === 'heading') return '<li class="sd-sub"><span>' + (r.cleared ? r.cleared + ' cleared' : homeText(r.title) + ' <b>' + r.count + '</b>') + '</span>' + (r.cleared ? '<button type="button" class="sd-act" data-side-undo>Undo</button>' : '') + (r.count ? '<button type="button" class="sd-act" data-side-clear-all>Clear finished</button>' : '') + '</li>';
  if (r.kind === 'command' && typeof inplaceCmdHtml === 'function') return inplaceCmdHtml(Object.assign({ command: r.command }, raw, { name: r.title }), raw.job, { tag: 'li', where: sideWhere(st, r.who, r.project).join(' \u00B7 '), go: (st.scope || {}).kind === 'agent' ? '' : r.who });   // opens in place, here and above the agent's message box
  if (r.kind === 'helper' || r.kind === 'command') {   // one row: state, name, how long, the model small; a press opens it in the middle, a finished one has a cross
    var from = raw.started, to = r.running ? now / 1000 : raw.ended, long = from && to && to >= from ? sideLong(new Date(from * 1000).toISOString(), new Date(to * 1000).toISOString()) : '';
    var dot = raw.waiting || raw.state === 'waiting' ? 'waiting' : r.running ? 'working' : 'finished', where = sideWhere(st, r.who, r.project).join(' \u00B7 ');
    return '<li class="sd-it sd-run1' + (raw.parent ? ' sd-nested' : '') + '"><button type="button" class="sd-open" data-crew="' + (r.kind === 'helper' ? 'helper' : 'shell') + '" data-of="' + homeText(raw.job) + '" data-id="' + homeText(raw.id) + '" title="' + homeText(r.title + (where ? ' (' + where + ')' : '') + (raw.parent ? ', started by another helper' : '')) + '">' +
      '<i class="home-dot ' + dot + '" aria-label="' + (r.running ? 'running' : 'finished') + '"></i><span class="sd-rn">' + homeText(r.title) + '</span>' + (where ? '<small class="sd-rw">' + homeText(where) + '</small>' : '') +
      '<span class="sd-rt">' + homeText(long ? (r.running ? long : 'ran ' + long) : '') + '</span>' + (raw.model ? '<small class="sd-rm">' + homeText(raw.model) + '</small>' : '') + '</button>' +
      (r.running ? '' : '<button type="button" class="sd-x" data-side-clear="' + homeText(raw.id) + '" data-side-of="' + homeText(raw.job) + '" aria-label="Clear this one from the list" title="Clear from this list (History keeps it)">\u00d7</button>') + '</li>';
  }
  if (r.kind === 'start') return '<li class="sd-it"><button type="button" class="sd-open"' + open + '><span class="sd-mid"><span class="sd-t">' + homeText(r.title) + '</span><small>' + homeText([(st.scope || {}).kind === 'global' ? r.project : '', r.at ? 'last worked ' + homeAgo(r.at, now) : 'has not worked yet'].filter(Boolean).join(' · ')) + '</small></span></button></li>';
  if (r.kind === 'lineage') {   // when it worked first, then what it worked on; the generation's number is small at the end
    var note = typeof raw.note === 'string' ? raw.note : sideNote(raw.handoff, (st.scope || {}).name), made = /^MACHINE-MINTED/i.test(String(raw.handoff || '').trim());
    var how = raw.holds_now ? 'Working now' : made ? 'Ended without a note of its own' : raw.wrote_anything === false ? 'Left nothing behind' : 'Left no note';
    return '<li class="sd-it sd-gen' + (raw.holds_now ? ' now' : '') + '"><button type="button" class="sd-open"' + open + '><span class="sd-mid"><span class="sd-runhead"><b>' + homeText(raw.holds_now ? 'Now' : sideWhen(raw.since, now)) + '</b><em>' + (raw.holds_now ? homeText(sideLong(raw.since, new Date(now).toISOString())) + ' so far' : homeText(sideLong(raw.since, raw.until))) + '</em></span><small class="sd-gentext"><span>' + homeText(note || how) + '</span><i>Generation ' + homeText(raw.number) + '</i></small></span></button></li>';
  }
  if (r.kind === 'happened') return '<li class="sd-it"><div class="sd-open"><span class="sd-mid"><span class="sd-t">' + homeText((st.scope || {}).kind === 'project' ? 'Since you last looked' : r.title) + '</span><small>' +
    homeText([raw.commits && sideCount(raw.commits, 'change saved', 'changes saved'), raw.decisions && sideCount(raw.decisions, 'decision'), raw.closed && sideCount(raw.closed, 'piece of work finished', 'pieces of work finished')].filter(Boolean).join(', ')) + '</small></span></div></li>';
  if (r.kind === 'off') return '<li class="sd-it"><div class="sd-open"><span class="sd-mid"><span class="sd-t">' + homeText(r.title) + '</span><small>' + homeText((raw.put_off && raw.put_off.words) || 'put off') + '</small></span><button type="button" class="sd-act" data-det-bring="' + homeText(raw.source + ':' + raw.id) + '">Bring back</button></div></li>';
  var ask = sideAsk(r), can = r.kind === 'needs' ? raw.acts || [] : raw.can || [];
  var when = r.kind === 'needs' ? 'since ' + homeAgo(r.at, now) : 'opened ' + homeAgo(r.opened || r.at, now);
  if (raw.folded) when = '';
  // a piece of work or a question of a thread opens its story, in the same place where the card in "For you" opens it: one home for it
  var go = r.kind === 'work' && r.pile !== 'yours' && raw.id ? ' data-story="' + homeText(String(raw.id)) + '"' : open;   // (what is asked of you is answered where it is asked)
  return '<li class="sd-it"><button type="button" class="sd-open"' + go + '><span class="sd-mid"><span class="sd-t">' + homeText(ask.title) + '</span><small>' +
    homeText((r.nobody ? ['nobody yet'].concat(sideWhere(st, '', r.project)) : sideWhere(st, detWho(ask.who), r.project)).concat(when.replace(/^since (.*) ago$/, 'for $1')).filter(Boolean).join(' · ')) + (raw.back_again ? ' · <span class="sd-amber">back again</span>' : '') + '</small></span></button>' +
    (r.nobody && can.indexOf('give') >= 0 ? '<button type="button" class="sd-act sd-quick" data-side-give="' + homeText(r.key) + '" aria-label="Give to somebody: ' + homeText(ask.title.slice(0, 60)) + '">Give</button>' : '') +
    (can.indexOf('close') >= 0 ? '<button type="button" class="sd-act sd-quick" data-side-done="' + homeText(r.key) + '" aria-label="Done: ' + homeText(ask.title.slice(0, 60)) + '">Done</button>' : '') + '</li>';
}
function sideShort(iso, now) { return homeAgo(iso, now).replace(/ ago$/, '').replace(/ minutes?$/, ' min').replace(/ hours?$/, ' h').replace(/ days?$/, ' d'); }

// The words of an open entry's actions: quiet, the few that matter in a row, the others behind More.
function sideActsHtml(r, st) {
  var raw = r.raw || {}, can = r.kind === 'needs' ? raw.acts || [] : raw.can || [], thread = r.kind === 'work' || raw.source === 'thread', first = [], more = [];
  var b = function(act, words, tip, extra) { return '<button type="button" class="sd-act" data-det-act="' + act + '"' + (tip ? ' title="' + homeText(tip) + '"' : '') + (extra || '') + (st.busy ? ' disabled' : '') + '>' + words + '</button>'; };
  if (thread && can.indexOf('close') >= 0) first.push(b('close', 'Done', 'It is finished, or needs nothing more'));
  if (thread && can.indexOf('reopen') >= 0 && can.indexOf('close') < 0) first.push(b('reopen', 'Open again'));
  if (r.kind === 'needs') first.push(b('later', 'Later', 'Put it off until a time, or until it changes', ' aria-expanded="' + (st.laterFor === r.key) + '"'));
  if (thread && can.indexOf('give') >= 0) first.push(b('give', r.nobody ? 'Give to somebody' : 'Give to someone else'));
  if (thread && raw.id) first.push('<button type="button" class="sd-act" data-story="' + homeText(raw.id) + '">Story</button>');
  if (raw.session) first.push(b('conversation', 'Open conversation'));
  if (raw.source === 'request' && raw.who === 'cron:at_home') first.push('<button type="button" class="sd-act" data-hi-backups>Open Backups</button>');
  if (r.kind === 'needs') { var d = raw.decide, no = d && d.ok === false; more.push(b('decide', 'You decide', no ? d.why : 'Hand the choice back to the one who asked', no ? ' aria-disabled="true" data-refused="1"' : '')); }
  if (thread && can.indexOf('keep') >= 0) more.push(b('keep', 'It still matters', 'Count it as looked at today'));
  if (thread) more.push(b('merge', 'Same as another one…', 'See what joining the two would do before anything happens'));
  if (raw.command && raw.source === 'failure') more.push('<button type="button" class="sd-act" data-det-copy="' + homeText(raw.command) + '">Copy command</button>');
  return '<div class="sd-acts">' + first.join('') + (more.length ? '<details class="sd-more"' + (st.moreOpen === r.key ? ' open' : '') + ' data-side-more="' + homeText(r.key) + '"><summary class="sd-act">More</summary><div>' + more.join('') + '</div></details>' : '') + '</div>';
}
var SIDE_LATER = [['evening', 'This evening'], ['tomorrow', 'Tomorrow morning'], ['week', 'Next week'], ['change', 'When it changes']];
function sideSaidHtml(st) {
  if (!st.said) return '';
  return '<div class="sd-said ' + (st.said.ok ? 'ok' : 'bad') + '" role="' + (st.said.ok ? 'status' : 'alert') + '">' + homeText(st.said.text) + (st.said.undo || st.said.later ? ' <button type="button" class="sd-act" data-det-undo>Undo</button>' : '') + '</div>';
}
// Who a word about this entry would reach: the one who asked, or the agent whose work it is, if it runs and can be written to.
function sideHolder(r, ctx) {
  if (r.kind !== 'work' || !r.who) return null;
  return ((ctx && ctx.sessions) || []).find(function(s) { return String(s.name).toLowerCase() === String(r.who).toLowerCase() && (s.can || []).indexOf('send') >= 0; }) || null;
}
// An opened entry, in place of the list: a heading, its text, a field to answer in, and quiet words.
function sideOpenHtml(r, st, ctx, now) {
  var t = st.text[r.key], raw = r.raw || {};
  if (r.kind === 'lineage') { var gl = st.data.lineage; return '<div class="sd-read">' + lineageLower(r, gl, now) + (gl && gl.seat && raw.agent ? '<p><button type="button" class="home-act" data-seat-open="' + homeText(gl.seat) + '" data-gen="' + homeText(raw.number) + '">Read what it said</button></p>' : '') + '</div>'; }
  if (r.kind === 'helper' || r.kind === 'command') return '<div class="sd-read"><p class="sd-kind">' + homeText([r.kind === 'helper' ? 'Helper' : 'Command', r.running ? 'running' : 'finished'].concat(sideWhere(st, r.who, r.project)).join(' · ')) + '</p><h2 class="sd-big">' + homeText(r.title) + '</h2>' +
    (r.command ? '<pre class="sd-cmd">' + homeText(r.command) + '</pre>' : '') + (t == null ? '<p class="home-quiet" role="status">Loading…</p>' : t.error ? '<p class="home-result bad" role="alert">' + homeText(t.error) + '</p>' : '<pre class="sd-out" tabindex="0">' + homeText(t.text || 'Nothing printed yet.') + '</pre>') + '</div>';
  if (r.kind === 'start') return '<div class="sd-read"><p class="sd-kind">Not running' + (r.project ? ' · ' + homeText(r.project) : '') + '</p><h2 class="sd-big">' + homeText(r.title) + '</h2>' + (typeof homeitemsStartFormHtml === 'function' ? homeitemsStartFormHtml(raw, now) : '') + '</div>';
  if (raw.folded && typeof sugLowerHtml === 'function') return '<div class="sd-read">' + sugLowerHtml(r) + '</div>';
  var ask = sideAsk(r), whole = t && !t.error && t.text ? t.text : raw.source === 'session' || raw.source === 'request' ? raw.text || r.title : r.title;
  if (raw.source === 'request') whole = whole.replace(/^[A-Za-z][\w-]{1,24}: /, '');
  var cut = raw.headline ? [raw.headline, whole === raw.headline ? '' : whole] : sideSplit(whole), stand = { yours: 'For you', working: 'Going on', waiting: 'Waiting', finished: 'Maybe done', old: 'Waiting' }, holder = sideHolder(r, ctx);
  var answers = r.kind === 'needs' && ((raw.acts || []).indexOf('answer') >= 0 || raw.source === 'session' || raw.source === 'request'), hint = answers ? 'Answer' + (ask.who ? ' ' + ask.who : '') : holder ? 'Tell ' + holder.name + ' something about this' : '';
  var card = r.kind === 'needs' && raw.source === 'session' && raw.session && typeof askForYouHtml === 'function' ? askForYouHtml(raw.session) : ''; if (card) { cut = []; hint = ''; }
  var kind = [r.kind === 'needs' ? 'For you' : stand[r.pile] || 'Open'].concat(r.nobody ? ['nobody yet'].concat(sideWhere(st, '', r.project)) : sideWhere(st, detWho(ask.who), r.project), r.at ? 'opened ' + homeAgo(r.opened || r.at, now) : '').filter(Boolean).join(' · ');
  return '<div class="sd-read"><p class="sd-kind">' + homeText(kind) + '</p>' + (raw.back_again ? '<p class="home-quiet">Back again: ' + homeText(raw.back_again.why) + (raw.back_again.was ? ' (it was put off ' + homeText(raw.back_again.was) + ')' : '') + '.</p>' : '') +
    (cut[0] ? '<h2 class="sd-big">' + homeText(cut[0]) + '</h2>' : '') + (t && t.error ? '<p class="home-result bad" role="alert">' + homeText(t.error) + '</p>' : '') + (cut[1] ? '<div class="sd-text">' + homeText(cut[1]) + '</div>' : '') + card + '</div>' +
    '<div class="sd-do">' + (hint ? '<form class="sd-form" data-det-form' + (answers ? '' : ' data-tell="' + homeText(holder.id) + '"') + '><textarea id="det-answer" rows="1" data-det-draft="' + homeText(r.key) + '" placeholder="' + homeText(hint) + '" aria-label="' + homeText(hint) + '"' + (st.busy ? ' readonly' : '') + '>' + homeText(st.drafts[r.key] || '') + '</textarea>' +
      '<button type="submit" class="sd-send" aria-label="Send"' + (st.busy ? ' disabled aria-busy="true"' : '') + '>↑</button></form>' : '') + sideActsHtml(r, st) +
    (st.laterFor === r.key ? '<div class="sd-acts sd-later" role="group" aria-label="Put it off until">' + SIDE_LATER.map(function(w) { return '<button type="button" class="sd-act" data-det-later="' + w[0] + '">' + w[1] + '</button>'; }).join('') + '<label>or a day <input type="date" data-det-day></label><button type="button" class="sd-act" data-det-later="date">Put off</button></div>' : '') +
    (st.giving === r.key ? '<div class="sd-acts sd-give"><label>To <input type="text" data-det-giveto value="' + homeText(st.giveTo || '') + '" autocomplete="off" placeholder="an agent\'s name"></label><button type="button" class="sd-act" data-det-act="give-go">Give</button></div>' : '') +
    sideSaidHtml(st) + '<div id="det-merge">' + (typeof mergeHtmlFor === 'function' ? mergeHtmlFor('det-merge') : '') + '</div></div>';
}
function sideCurrent(st, ctx) {
  if (!st.sel || sideTab(st) === 'mail') return null;
  var w, all = sideTab(st) === 'work' ? (w = sideWork(st, ctx), [].concat(w.yours, w.working, w.waiting, w.finished)) : sideTab(st) === 'running' ? (w = sideRunning(st, ctx), [].concat(w.on, w.start)) : sideList(st, ctx);
  var cur = all.find(function(r) { return r.key === st.sel; }) || (/^w:/.test(st.sel) && all.find(function(r) { return r.key === 'n:thread:' + st.sel.slice(2); })) || null;
  if (cur && cur.kind === 'command' && typeof inplaceCmdShow === 'function') { st.sel = null; inplaceCmdShow(cur.raw.job, cur.raw.id); return null; }   // an old address of a command opens it in its list
  return cur;
}
var SIDE_EMPTY = { work: 'Nothing is open here.', mail: 'No messages here.', running: 'Nothing is running here.', history: 'Nothing to tell yet.' };
// The middle of the pane and its foot: { body, foot, list: entries may be cut to what fits }
function sideHtml(st, ctx, now) {
  var tab = sideTab(st), note = st.error ? '<p class="home-quiet sd-note" role="status">' + homeText(st.error) + ' <button type="button" class="sd-act" data-det-retry>Try now</button></p>' : st.old ? '<p class="home-quiet sd-note">This is older than a minute: the console did not answer just now.</p>' : '';
  var arrows = function(back, on) { return '<button type="button" class="sd-arrow" data-side-turn="-1" aria-label="Before"' + (back ? '' : ' disabled') + '>Before</button><button type="button" class="sd-arrow" data-side-turn="1" aria-label="Next"' + (on ? '' : ' disabled') + '>Next</button>'; };
  var cur = sideCurrent(st, ctx), list = sideList(st, ctx) || [];
  if (cur) {
    var at = list.findIndex(function(r) { return r.key === cur.key; });
    return { body: sideOpenHtml(cur, st, ctx, now) + note, foot: '<button type="button" class="sd-act" data-side-back>‹ Back to the list</button><span class="sd-gap"></span>' + (at >= 0 && list.length > 1 ? '<span>' + (at + 1) + ' of ' + list.length + '</span>' + arrows(at > 0, at + 1 < list.length) : ''), open: true };
  }
  var lists = tab === 'work' ? sideWork(st, ctx) : tab === 'running' ? sideRunning(st, ctx) : null, part = sidePart(st, tab, lists), extra = '', head = '';
  if (tab === 'work' || tab === 'running') head = sidePartsHtml(tab, part, lists);
  else if (tab === 'mail' && sideConvos()) { var by = convosBy(st.scope); part = sideConvoPart(st); head = '<div class="sd-parts" role="group" aria-label="Which ones">' + CONVO_PARTS.filter(function(p) { return p[0] === 'open' || by[p[0]].length; }).map(function(p) { return '<button type="button" class="sd-part" data-side-part="' + p[0] + '" aria-pressed="' + (p[0] === part) + '"><b>' + by[p[0]].length + '</b> ' + p[1] + '</button>'; }).join('') + '</div>'; }
  else if (tab === 'mail') head = SIDE.person ? '<h2 class="sd-with"><button type="button" class="sd-act" data-side-person="">‹</button> ' + homeText(SIDE.person) + '</h2>' : sidePartsHtml(tab, part, null);
  if (tab === 'work' && typeof homeitemsGroupExtra === 'function') extra = homeitemsGroupExtra('needs', st, now);
  if (tab === 'running' && ctx.unlisted && st.scope && st.scope.kind !== 'agent') extra = '<p class="home-quiet warn">The agents that are not running could not be listed.</p>';
  if (tab === 'history' && st.scope && st.scope.kind !== 'agent' && st.data.since && st.data.since.since) head = '<p class="sd-kind">Since you last looked, ' + homeText(homeAgo(st.data.since.since, now)) + '</p>';
  var total = tab === 'history' && st.scope && st.scope.kind === 'agent' && st.data.lineage ? st.data.lineage.total || list.length : list.length;
  var rows = list.slice(0, SIDE.limit), more = rows.length < list.length || (tab === 'history' && st.scope && st.scope.kind === 'agent' && !!(st.data.lineage && st.data.lineage.more));
  // an agent whose name is not read yet has no list to speak of: nothing is said to be empty before it is known
  var unnamed = !!st.base && st.base.kind === 'agent' && st.base.name === st.base.id && (st.scope || {}).kind === 'agent';
  var loading = !st.loaded || unnamed || (tab === 'mail' ? (sideConvos() ? !CONVOS.read[convosKey(st.scope)] : typeof CONVOS !== 'undefined' && CONVOS.on === null) || !sideConvos() && !(part === 'mine' ? st.data.mail : (st.data.letters || {})[part]) : tab === 'work' ? !st.data.work && !st.data.needs : false);
  var body = head + extra + (rows.length ? '<ul class="sd-list' + (tab === 'history' && st.scope.kind === 'agent' ? ' sd-line' : '') + (tab === 'work' ? ' sd-glance' : '') + '">' + rows.map(function(r) { return sideEntryHtml(r, st, now); }).join('') + '</ul>' + (more ? '<div class="sd-end" role="status">Loading…</div>' : '') : '<p class="home-quiet sd-note" role="status">' + (loading ? 'Loading…' : SIDE_EMPTY[tab] || '') + '</p>') + note;
  return { body: body, total: total, held: list.length, foot: '', list: true, tab: tab, more: more };
}
// The line under a list: which of how many, and the two arrows. `shown` is what fitted.
function sideFootHtml(st, d) {
  if (d.open) return d.foot;
  var write = d.tab === 'mail' ? '<button type="button" class="sd-act" data-side-write>' + (sideConvos() ? 'New conversation' : 'New message') + '</button>' : '';
  return st.said || write ? (st.said ? sideSaidHtml(st) : '') + '<span class="sd-gap"></span>' + write : '';
}

// ── On the page ─────────────────────────────────────────────────────────────
function sideFrame(host) {
  if (host.querySelector('.sd')) return;
  host.innerHTML = '<div class="sd"><div class="sd-tabs" role="tablist" aria-label="What to show"></div><div class="sd-body" role="tabpanel"></div><div class="sd-files"></div><div class="sd-msgs"></div><div id="det-mail" class="det-mailhost"></div><div class="sd-foot"></div><div class="sd-status"></div></div>';
  SIDE.drawn = {}; SIDE.files = null; SIDE.filesJob = '';
}
// only what changed is written, so a quiet refresh moves nothing and takes no focus
function sidePut(host, sel, html) { if (SIDE.drawn[sel] === html) return false; host.querySelector(sel).innerHTML = html; SIDE.drawn[sel] = html; return true; }
function sidePaint(host, force) {
  sideFrame(host);
  var ctx = detCtx(), now = typeof netNow === 'function' ? netNow() : Date.now(), tab = sideTab(DET), body = host.querySelector('.sd-body'), was = document.activeElement;
  var place = [tab, (DET.scope || {}).kind, (DET.scope || {}).id, SIDE.part[tab] || '', SIDE.person || ''].join('|');
  if (place !== SIDE.at) { SIDE.at = place; SIDE.limit = SIDE_STEP; }
  if (tab === 'running' && typeof leftSoon === 'function') leftSoon();
  sidePut(host, '.sd-status', sideStatusHtml(DET)); sidePut(host, '.sd-tabs', sideTabsHtml(DET, ctx));
  var files = tab === 'files', letter = tab === 'mail' && typeof OsirisMail !== 'undefined' && (/^m:\d+$/.test(DET.sel || '') || OsirisMail.state.writing);
  var msgs = tab === 'mail' && typeof msgsInTab === 'function' && msgsInTab() && typeof msgsMountIn === 'function';   // an agent's page: its Messages are the browser
  if (!msgs && typeof msgsLeaveTab === 'function') msgsLeaveTab();
  host.querySelector('.sd').dataset.view = files ? 'files' : msgs ? 'messages' : letter ? 'letter' : 'list';
  if (msgs) { msgsMountIn(host.querySelector('.sd-msgs')); return; }
  if (files) { sideMountFiles(host); return; }
  if (letter) { detMountMail(); return; }
  // a half-written answer is never repainted away
  var typing = was && body.contains(was) && /^(TEXTAREA|INPUT|SELECT)$/.test(was.tagName); if (typing && !force && !DET.busy) return;
  if (!force && body.querySelector('details[open]') && !DET.sel) return;
  var d = sideHtml(DET, ctx, now), hold = was && body.contains(was) ? sideNameOf(was) : '', caret = typing ? was.selectionStart : null, top = (body.querySelector('.sd-read') || {}).scrollTop || 0;
  var same = SIDE.drawn['.sd-body'] === d.body, keep = body.scrollTop;
  if (!same) {
    SIDE.drawn['.sd-body'] = null; sidePut(host, '.sd-body', d.body);
    var read = body.querySelector('.sd-read'); if (read && SIDE.reading === DET.sel) read.scrollTop = top; SIDE.reading = DET.sel;
    if (d.list) body.scrollTop = keep;   // the place is kept while more is read in
  }
  sideWatch(body, d);
  if (typeof inplaceFill === 'function') inplaceFill(body);
  sidePut(host, '.sd-foot', sideFootHtml(DET, d)); SIDE.last = d;
  if (hold && !same) { var back = body.querySelector(hold); if (back) { back.focus({ preventScroll: true }); if (caret != null) try { back.setSelectionRange(caret, caret); } catch (e) { /* not text */ } } }
  sideGrow(body.querySelector('#det-answer'));
}
// More of a long list is drawn when its end comes into view: no pages, no "more" buttons.
const SIDE_STEP = 40;
function sideWatch(body, d) {
  if (SIDE.watch) { SIDE.watch.disconnect(); SIDE.watch = null; }
  var end = body.querySelector('.sd-end'); if (!end || typeof IntersectionObserver === 'undefined') return;
  SIDE.watch = new IntersectionObserver(function(hits) {
    if (!hits.some(function(h) { return h.isIntersecting; })) return;
    SIDE.watch.disconnect(); SIDE.watch = null;
    var held = d.held;
    if (SIDE.limit >= held && DET.data.lineage && DET.data.lineage.more && d.tab === 'history') { detLineageMore(DET.data.lineage.next_before).then(function() { SIDE.limit += SIDE_STEP; detPaint(true); }); return; }
    SIDE.limit += SIDE_STEP; detPaint(true);
  }, { root: body, rootMargin: '120px' });
  SIDE.watch.observe(end);
}
function sideNameOf(el) { var d = el.dataset || {}; return el.id ? '#' + el.id : d.detOpen ? '[data-det-open="' + CSS.escape(d.detOpen) + '"]' : d.sidePerson ? '[data-side-person="' + CSS.escape(d.sidePerson) + '"]' : d.sidePart ? '[data-side-part="' + d.sidePart + '"]' : d.detAct ? '[data-det-act="' + d.detAct + '"]' : el.hasAttribute('data-det-giveto') ? '[data-det-giveto]' : ''; }
function sideGrow(t) { if (t && t.scrollHeight) { t.style.height = 'auto'; t.style.height = Math.min(160, t.scrollHeight) + 'px'; } }
// Everything: each project, one line that opens onto its worktrees (read when it is opened)
function sideProjects(ctx) {
  var seen = {}; (ctx.sessions || []).concat(ctx.startable || []).forEach(function(a) { if (a && a.project) seen[a.project] = true; });
  return Object.keys(seen).sort(function(a, b) { return a.toLowerCase() < b.toLowerCase() ? -1 : 1; });
}
function sideMountAll(host) {
  var box = host.querySelector('.sd-files'), names = sideProjects(detCtx()), key = 'all:' + names.join('\u0000'); if (SIDE.files && SIDE.filesJob === key) return;
  if (SIDE.files && SIDE.files.destroy) SIDE.files.destroy();
  var mounted = {};
  box.innerHTML = names.length ? names.map(function(n) { return '<details class="rm-line" data-all-project="' + homeText(n) + '"><summary><span class="rm-t">' + homeText(n) + '</span></summary><div class="rm-body"></div></details>'; }).join('') : '<p class="home-quiet sd-note">No project has an agent yet.</p>';
  var open = function(e) { var d = e.target; if (!d.dataset || d.dataset.allProject == null || !d.open || mounted[d.dataset.allProject]) return; mounted[d.dataset.allProject] = filesTreesMount(d.querySelector('.rm-body'), d.dataset.allProject); };
  box.addEventListener('toggle', open, true);
  SIDE.files = { destroy: function() { box.removeEventListener('toggle', open, true); Object.keys(mounted).forEach(function(k) { if (mounted[k] && mounted[k].destroy) mounted[k].destroy(); }); } }; SIDE.filesJob = key;
}
function sideMountFiles(host) {
  if (DET.scope.kind === 'global') { sideMountAll(host); return; }
  var box = host.querySelector('.sd-files'), project = DET.scope.kind === 'project', job = (project ? 'project:' : '') + DET.scope.id; if (SIDE.files && SIDE.filesJob === job) return;
  if (SIDE.files && SIDE.files.destroy) SIDE.files.destroy();
  SIDE.files = project ? filesTreesMount(box, DET.scope.id) : filesMount(box, job); SIDE.filesJob = job;
}
// The level of the path: the same tab, for everything, the project or the agent. What stands beside the pane stays.
function sideGo(tab) {
  DET.want = null;   // what is clicked counts, also when the address asked for another tab and the first reading is still under way
  DET.filter = tab; DET.sel = null; DET.said = null; DET.laterFor = null; DET.giving = null; SIDE.person = null;
  if (tab !== 'running') SIDE.undo = null;   // the Undo of Clear finished lasts while this tab stays
  if (typeof OsirisMail !== 'undefined' && OsirisMail.state) OsirisMail.state.writing = false;
  detPaint(true); if (DET.whole) detLoad(true); if (tab === 'mail') sideLetters(); if (typeof talkAddressPush === 'function') talkAddressPush();
}
// the letters between agents and the automatic ones are read when they are asked for
async function sideLetters() {
  var part = SIDE.part.mail || 'mine', sc = DET.scope, turn = DET.turn; if (part === 'mine' || !sc) return;
  try { var got = await detGet('/messages?which=' + part + '&limit=100' + (sc.kind === 'project' ? '&project=' + encodeURIComponent(sc.id) : '')); if (DET.scope !== sc) return; (DET.data.letters = DET.data.letters || {})[part] = got; }
  catch (e) { if (DET.scope === sc) DET.said = { ok: false, text: (e && e.message) || 'It could not be read.' }; }
  detPaint();
}
async function sideTurn(by) {
  var d = SIDE.last || {};
  if (d.open) {
    var list = sideList(DET, detCtx()), at = list.findIndex(function(r) { return r.key === DET.sel; }), to = list[at + by]; if (to) detOpenRow(to.key); return;
  }
  detPaint(true);
}
function sideClick(e) {
  var t = e.target.closest && e.target.closest('#det-host .sd [data-side-tab], #det-host .sd [data-side-part], #det-host .sd [data-side-turn], #det-host .sd [data-side-back], #det-host .sd [data-side-clear], #det-host .sd [data-side-open], #det-host .sd [data-side-older], #det-host .sd [data-side-give], #det-host .sd [data-side-clear-all], #det-host .sd [data-side-undo], #det-host .sd [data-side-person], #det-host .sd [data-side-done], #det-host .sd [data-side-write]');
  if (!t) return; var d = t.dataset;
  if (d.sideTab) sideGo(d.sideTab);
  else if (d.sidePart) { SIDE.part[sideTab(DET)] = d.sidePart; DET.said = null; detPaint(true); if (sideTab(DET) === 'mail' && !sideConvos()) sideLetters(); }
  else if (d.sideTurn) { DET.said = null; sideTurn(Number(d.sideTurn)); }
  else if (t.hasAttribute('data-side-back')) { DET.sel = null; DET.said = null; DET.laterFor = null; DET.giving = null; detPaint(true); if (typeof talkAddressPush === 'function') talkAddressPush(); }
  else if (d.sidePerson != null) {
    var one = d.sidePerson && sidePeople(sideMailItems(DET)).find(function(p) { return p.key === d.sidePerson; });
    if (one && one.items.length === 1) { detMailOpened(one.items[0].id); detPaint(true); return; }
    SIDE.person = d.sidePerson || null; detPaint(true);
  }
  else if (d.sideOpen) { SIDE.open[d.sideOpen] = SIDE.open[d.sideOpen] === false; detPaint(true); }
  else if (d.sideClear) { sideClear([[d.sideOf, d.sideClear]]); detPaint(true); }   // two attributes: a NUL between them is turned into another letter by the page's own parser, and the cross cleared nothing
  else if (t.hasAttribute('data-side-undo')) { sideUndo(); detPaint(true); }
  else if (t.hasAttribute('data-side-clear-all')) { sideClear(sideRunning(DET, typeof detCtx === 'function' ? detCtx() : {}).done.map(function(r) { return [r.raw.job, r.raw.id]; })); detPaint(true); }
  else if (d.sideGive) { DET.sel = d.sideGive; DET.giving = d.sideGive; DET.said = null; detPaint(true); }
  else if (d.sideDone) { DET.sel = d.sideDone; detAct('close', { quick: true }); }
  else if (t.hasAttribute('data-side-write') && sideConvos()) convoOpen('new');
  else if (t.hasAttribute('data-side-write') && typeof OsirisMail !== 'undefined') { OsirisMail.state.writing = true; detPaint(true); OsirisMail.write(); }
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', sideClick);
  document.addEventListener('toggle', function(e) { var k = e.target.dataset && e.target.dataset.sideMore; if (k) DET.moreOpen = e.target.open ? k : null; }, true);
  document.addEventListener('input', function(e) { if (e.target.id === 'det-answer') sideGrow(e.target); });
  document.addEventListener('keydown', function(e) {
    var t = e.target; if (!t.closest || !t.closest('#det-host .sd')) return;
    if (t.id === 'det-answer' && e.key === 'Enter' && !e.shiftKey && !e.ctrlKey && !e.isComposing) { e.preventDefault(); if (t.form) t.form.requestSubmit(); return; }
    if (t.matches('[data-side-tab]') && (e.key === 'ArrowRight' || e.key === 'ArrowLeft')) {
      var all = Array.from(t.parentNode.querySelectorAll('[data-side-tab]')), to = all[(all.indexOf(t) + (e.key === 'ArrowRight' ? 1 : all.length - 1)) % all.length];
      e.preventDefault(); var name = to.dataset.sideTab; sideGo(name); var b = document.querySelector('#det-host [data-side-tab="' + name + '"]'); if (b) b.focus();
    }
  });
  window.addEventListener('resize', function() { if (DET.scope && detHost()) detPaint(); });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { SIDE, sideGroup, sideClear, sideUndo, sideNest, sideEntryHtml, sideGo, sideHue, sideShort, SIDE_TABS, SIDE_PARTS, sideTabOf, sideTab, sideWork, sideRunning, sidePeople, sideList, sideCurrent, sideSplit, sideAsk, sideNote, sidePartsHtml, sidePlain, sideWhen, sideLong, sideStatusHtml, sideTabsHtml, sideHtml, sideFootHtml, sideOpenHtml };
