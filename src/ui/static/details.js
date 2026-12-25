/* Details: one view with three scopes (everything, one project, one agent) beside or instead of a
 * conversation. The same rows, filters, sort, pages, lower part and acts in every scope. A row is a
 * thing that needs the operator, an open thread, a mail exchange, a helper, a command, or what
 * happened since the last look. Selecting one shows its whole text below the list, and its acts
 * once. It reads GET /needs, /needs/item, /needs/since, /work, /messages and what Conversations
 * already holds for helpers and commands; it acts through the routes those pages already use. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homeAgo, homePost } = require('./home.js');
}
const DET_GROUPS = [['needs', 'Needs you'], ['work', 'Work'], ['mail', 'Mail'], ['running', 'Running'], ['happened', 'Happened'], ['lineage', 'Lineage']];
const DET_FILTERS = DET_GROUPS;
const DET_PILES = [['yours', 'Left for you', '●'], ['working', 'Being worked on', '▶'], ['waiting', 'Waiting for someone', '…'], ['finished', 'Check if done', '✓'], ['old', 'Old, nobody owns it', '○']];
const DET_SORTS = [['age', 'Oldest first'], ['new', 'Newest first'], ['title', 'By title']];
const DET_KEY = 'osiris.details';
// scope: {kind: global|project|agent, id, name}. sel: the open row's key. ticked: rows ticked for one act.
// data: what was read, by filter. said: what the last act answered. text: full text of a row, by key.
const DET = { scope: null, filter: '', pile: '', q: '', sort: 'age', page: 0, size: 12, sel: null, ticked: new Set(), data: {}, said: null, busy: false,
  drafts: {}, text: {}, turn: 0, error: '', filed: false, last: null };

// Who is blocked comes first, then questions, then failures, then the rest.
function detRank(n) {
  if (n.source === 'session' || n.label === 'Stopped') return 0;
  if (n.source === 'request' || n.label === 'Waiting on you') return 1;
  if (n.source === 'failure' || n.source === 'seat') return 2;
  return 3;
}
const DET_MARK = { 0: '■', 1: '?', 2: '!', 3: '●' };
function detNeedsRows(needs, scope, filed) {
  if (typeof sugScoped === 'function') needs = sugScoped(needs, scope);   // the folded rows, for this scope (suggestions.js)
  return (needs || []).filter(function(n) {
    if (!!n.default_owner !== !!filed) return false;
    if (scope.kind === 'project') return n.project === scope.id;
    if (scope.kind === 'agent') return n.session === scope.id || n.id === scope.id || String(n.who || '').toLowerCase() === String(scope.name || '').toLowerCase();
    return true;
  }).map(function(n) {
    return { key: 'n:' + n.source + ':' + n.id, kind: 'needs', title: n.title, who: n.who, project: n.project, at: n.since, mark: DET_MARK[detRank(n)], rank: n.folded ? 4 : detRank(n), raw: n };
  });
}
function detWorkRows(work) {
  var mark = {}; DET_PILES.forEach(function(p) { mark[p[0]] = p[2]; });
  return ((work && work.items) || []).map(function(i) {
    return { key: 'w:' + i.id, kind: 'work', title: i.title, who: i.who, project: i.project, at: i.touched || i.opened, opened: i.opened, touched: i.touched, pile: i.pile, mark: mark[i.pile] || '●', raw: i };
  });
}
// One row for one conversation: the same words between the same people stand once (the longest exchange, the
// newest of those). Used by every list of mail on the page, this one and the mail page's own.
// Only a single letter, asking nothing, sent beside the exchange it repeats (ten minutes) is folded in,
// and the row that stays knows it (`also`), adds its unread, and settles both. Anything else keeps its row.
function detOneRowEach(items) {
  var by = {}, gone = {}, key = function(m) { return String(m.text || '').replace(/\s+/g, ' ').trim() + '|' + (m.people || []).slice().sort().join(','); };
  (items || []).forEach(function(m) { var k = key(m), b = by[k]; if (!b || (m.count || 1) > (b.count || 1)) by[k] = m; });
  (items || []).forEach(function(m) {
    var b = by[key(m)]; if (b === m || (m.count || 1) > 1 || m.asks || (m.waiting && !b.waiting) || !(Math.abs(Date.parse(m.at) - Date.parse(b.at)) <= 600000)) return;
    (gone[b.id] = gone[b.id] || []).push(m); gone['-' + m.id] = true;
  });
  return (items || []).filter(function(m) { return !gone['-' + m.id]; }).map(function(m) {
    var more = gone[m.id]; if (!more) return m;
    return Object.assign({}, m, { also: more.map(function(x) { return x.id; }), alsoNew: more.filter(function(x) { return x.waiting; }).length, waiting: (m.waiting || 0) + more.reduce(function(n, x) { return n + (x.waiting || 0); }, 0) });
  });
}
function detMailRows(mail, scope) {
  return detOneRowEach((mail && mail.items) || []).filter(function(m) {
    if (scope.kind === 'project') return m.project === scope.id;
    if (scope.kind === 'agent') return (m.people || []).some(function(p) { return String(p).toLowerCase() === String(scope.name || '').toLowerCase(); });
    return true;
  }).map(function(m) { return { key: 'm:' + m.id, kind: 'mail', title: m.text, who: (m.people || []).join(', '), project: m.project, at: m.at, mark: m.asks ? '?' : m.waiting ? '●' : '○', raw: m }; });
}
function detChildRows(live, sessions, scope, kind) {
  var rows = [];
  Object.keys((live && live.sessions) || {}).forEach(function(job) {
    var s = sessions.find(function(x) { return x.id === job; }) || {};
    if (scope.kind === 'agent' && scope.id !== job) return;
    if (scope.kind === 'project' && s.project !== scope.id) return;
    ((live.sessions[job] || {}).children || []).forEach(function(c) {
      if ((kind === 'shell') !== (c.kind === 'shell')) return;
      rows.push({ key: 'c:' + job + ':' + c.id, kind: kind === 'shell' ? 'command' : 'helper', title: c.name, who: s.name, project: s.project, at: c.at || null, mark: c.running ? '▶' : '✓', running: !!c.running, generic: !!c.generic, command: c.command || '', raw: Object.assign({ job: job }, c) });
    });
  });
  return rows.sort(function(a, b) { return (b.running ? 1 : 0) - (a.running ? 1 : 0); });
}
function detHappenedRows(since, scope) {
  var rows = [];
  if (scope.kind === 'global') return rows;   // Global says it in one line and a fold (the digest); the rows are for a project
  if (scope.kind === 'agent') return rows;    // the counts are a whole project's: what one agent did is not known, so nothing is said
  ((since && since.projects) || []).forEach(function(p) {
    if (scope.kind === 'project' && p.project !== scope.id) return;
    [['commits', 'commit'], ['decisions', 'decision'], ['closed', 'thread closed']].forEach(function(k) {
      var n = p[k[0]]; if (n) rows.push({ key: 'h:' + p.project + ':' + k[0], kind: 'happened', title: n + ' ' + (n === 1 ? k[1] : k[1] === 'thread closed' ? 'threads closed' : k[1] + 's'), who: '', project: p.project, at: since.since, mark: '✓', raw: p });
    });
  });
  return rows;
}
function detRowsFor(st, ctx) {
  var f = st.filter, sc = st.scope || { kind: 'global' };
  var rows = f === 'running' ? detChildRows(ctx.live, ctx.sessions, sc, 'helper').concat(detChildRows(ctx.live, ctx.sessions, sc, 'shell')).sort(function(a, b) { return (b.running ? 1 : 0) - (a.running ? 1 : 0) || (a.generic ? 1 : 0) - (b.generic ? 1 : 0); })
    : f === 'needs' ? detNeedsRows(st.data.needs, sc, st.filed) : f === 'work' ? detWorkRows(st.data.work) : f === 'mail' ? detMailRows(st.data.mail, sc)
    : f === 'lineage' ? (typeof lineageRows === 'function' ? lineageRows(st.data.lineage) : [])
    : f === 'helpers' ? detChildRows(ctx.live, ctx.sessions, sc, 'helper') : f === 'commands' ? detChildRows(ctx.live, ctx.sessions, sc, 'shell') : detHappenedRows(st.data.since, sc);
  if (f === 'lineage' || f === 'running') return rows;
  var by = function(a, b) { return String(a.at || '') < String(b.at || '') ? -1 : 1; };
  var pile = function(r) { var i = DET_PILES.findIndex(function(p) { return p[0] === r.pile; }); return i < 0 ? 9 : i; };
  // the most important first: who is blocked, then the oldest
  // Work: your pile first, and inside a pile the newest activity first; the rest, the oldest first
  var active = function(r) { return String(r.touched || r.at || ''); };
  // the overview (flat) has no piles: the newest activity stands first; the group alone keeps its piles
  rows.sort(function(a, b) { return (f === 'needs' ? a.rank - b.rank : f === 'work' && !st.flat ? pile(a) - pile(b) : 0) || (f === 'work' ? (active(a) < active(b) ? 1 : active(a) > active(b) ? -1 : 0) : by(a, b)); });
  return rows;
}
// the filters of this scope: Lineage stands beside the others in the agent scope only
function detFiltersOf(scope) { return detGroupsOf(scope || { kind: 'global' }); }
function detCounts(st, ctx) {
  var sc = st.scope || { kind: 'global' }, own = function(f) { return detRowsFor(Object.assign({}, st, { filter: f, filed: false }), ctx).length; };
  var out = {}; detFiltersOf(sc).forEach(function(f) { out[f[0]] = own(f[0]); });
  return out;
}

// ── Drawing ─────────────────────────────────────────────────────────────────
// One calm column of groups. The overview shows each group's three most important rows; a heading
// gives that group the whole panel, with the rows that fit the height and "older" for the rest.
function detAgo(iso, now) { return iso ? detShortAgo(iso, now) : ''; }
// 38d, 4m: the shortest age that is still true
function detShortAgo(iso, now) {
  var t = Date.parse(iso); if (isNaN(t)) return '';
  var s = Math.max(0, Math.round(((now || Date.now()) - t) / 1000));
  if (s < 60) return 'now';
  if (s < 3600) return Math.floor(s / 60) + 'm';
  if (s < 86400) return Math.floor(s / 3600) + 'h';
  if (s < 86400 * 365) return Math.floor(s / 86400) + 'd';
  return Math.floor(s / 86400 / 365) + 'y';
}
// A name at the right of a row is never raw: the writers that are not agents (a scheduled check, a hook) are one plain name
function detWho(w) {
  var s = String(w == null ? '' : w);
  return /^(cron|hook|miner|daemon|system|schedule|timer):/i.test(s) ? 'Automatic check' : s;
}
function detRowHtml(r, st, now) {
  var on = st.sel === r.key, tick = st.ticked.has(r.key), canTick = r.kind === 'work' || (r.kind === 'needs' && r.raw.source === 'thread');
  var sk = st.scope && st.scope.kind, run = r.kind === 'helper' || r.kind === 'command', who = r.kind === 'needs' || r.kind === 'work' || run ? r.who : '';
  // global names the project, a project names its agent, an agent neither; what is running says whose it is, agent and project
  var where = run ? (sk === 'agent' ? [] : sk === 'project' ? [who] : [who, r.project]) : sk === 'global' ? [r.project] : sk === 'project' ? [who] : [];
  var back = r.kind === 'needs' && r.raw.back_again ? ' <span class="dr-back" title="' + homeText('Back again: ' + r.raw.back_again.why) + '">back again</span>' : '';
  return '<li class="dr' + (on ? ' on' : '') + (tick ? ' ticked' : '') + '" role="option" aria-selected="' + on + '" data-key="' + homeText(r.key) + '">' +
    '<button type="button" class="dr-open" data-det-open="' + homeText(r.key) + '" aria-expanded="' + on + '"><span class="dr-mark" aria-hidden="true">' + r.mark + '</span>' +
    '<span class="dr-title">' + homeText(r.title) + back + (r.generic && r.command ? '<small class="dr-cmd">' + homeText(r.command.replace(/\s+/g, ' ').slice(0, 140)) + '</small>' : '') + '</span>' +
    '<span class="dr-who">' + homeText(where.map(detWho).filter(function(x, i, a) { return x && a.indexOf(x) === i; }).join(' · ')) + '</span>' +
    '<span class="dr-ago">' + homeText(detAgo(r.at, now)) + '</span></button>' +
    (canTick ? '<input type="checkbox" class="dr-tick" data-det-tick="' + homeText(r.key) + '"' + (tick ? ' checked' : '') + ' aria-label="Select this one">' : '') +
    (on ? '<div class="dr-in">' + detLowerHtml(r, st) + '</div>' : '') + '</li>';
}
function detGroupsOf(scope) { return DET_GROUPS.filter(function(g) { return g[0] !== 'lineage' || scope.kind === 'agent'; }); }
// the group an old address names
function detGroupOf(f) { return f === 'helpers' || f === 'commands' ? 'running' : DET_GROUPS.some(function(g) { return g[0] === f; }) ? f : ''; }
function detTickBarHtml(st) {
  var n = st.ticked.size; if (!n) return '';
  return '<div class="det-tickbar"><span aria-live="polite">' + n + ' ticked</span>' +
    ['close', 'keep'].map(function(a) { return '<button type="button" class="home-act" data-det-bulk="' + a + '">' + (a === 'close' ? 'Close' : 'Keep open') + ' ' + n + '</button>'; }).join('') +
    '<button type="button" class="home-act" data-det-bulk="none">Clear</button></div>';
}
// the open row, in place under its row: its whole text and its acts
function detActsHtml(r, st) {
  var can = r.kind === 'needs' ? (r.raw.acts || []) : r.kind === 'work' ? (r.raw.can || []) : [], off = st.busy ? ' disabled' : '', out = [];
  var b = function(act, words, tip, extra) { return '<button type="button" class="home-act" data-det-act="' + act + '" title="' + homeText(tip) + '"' + (extra || '') + off + '>' + words + '</button>'; };
  var thread = (r.kind === 'work') || (r.kind === 'needs' && r.raw.source === 'thread');
  if (can.indexOf('answer') >= 0 || (r.kind === 'needs' && (r.raw.source === 'session' || r.raw.source === 'request'))) out.push(b('answer', 'Answer', 'Write your answer below'));
  if (r.kind === 'needs') {
    var d = r.raw.decide, no = d && d.ok === false;
    out.push(b('decide', 'You decide', no ? d.why : 'Hand the choice back to the one who asked', no ? ' aria-disabled="true" data-refused="1"' : ''));
    out.push(b('later', 'Later', 'Put it off until a time, or until it changes'));
  }
  if (thread && can.indexOf('close') >= 0) out.push(b('close', 'Close', 'Mark this as done'));
  if (thread && can.indexOf('keep') >= 0) out.push(b('keep', 'Keep open', 'It still matters: count it as touched today'));
  if (thread && can.indexOf('give') >= 0) out.push(b('give', 'Give to…', 'Hand it to someone else'));
  if (thread) out.push(b('merge', 'Merge with yours…', 'See what merging it with another thread would do before anything happens'));
  if (thread && can.indexOf('reopen') >= 0 && can.indexOf('close') < 0) out.push(b('reopen', 'Reopen', 'Open it again'));
  if (r.kind === 'needs' && r.raw.session) out.push('<button type="button" class="home-act" data-det-act="conversation">Open conversation</button>');
  if (r.kind === 'mail') out.push('<button type="button" class="home-act" data-det-act="mail">Open in Messages</button>');
  if (r.kind === 'needs' && r.raw.source === 'request' && r.raw.who === 'cron:at_home') out.push('<button type="button" class="home-act" data-hi-backups>Open Backups</button>'); // the request from the at-home steps; homeitems.js opens Backups at them
  if (r.kind === 'needs' && r.raw.command && r.raw.source === 'failure') out.push('<button type="button" class="home-act" data-det-copy="' + homeText(r.raw.command) + '">Copy command</button>');
  if (thread) out.push(b('select', st.ticked.has(r.key) ? 'Unselect' : 'Select', 'Tick it to close or keep several at once'));
  return out.join(' ');
}
var DET_LATER = [['evening', 'This evening'], ['tomorrow', 'Tomorrow morning'], ['week', 'Next week'], ['change', 'When it changes']];
function detLaterHtml(r, st) {
  if (st.laterFor !== r.key) return '';
  return '<div class="det-later" role="group" aria-label="Put it off until">' + DET_LATER.map(function(w) { return '<button type="button" class="home-act" data-det-later="' + w[0] + '">' + w[1] + '</button>'; }).join(' ') +
    ' <label class="det-day">or a day <input type="date" data-det-day></label> <button type="button" class="home-act" data-det-later="date">Put off</button></div>';
}
function detLowerHtml(r, st) {
  if (r && r.kind === 'lineage' && typeof lineageLower === 'function') return lineageLower(r, st.data.lineage, (typeof netNow === 'function' ? netNow() : Date.now()));
  if (!r) return '';
  if (r.kind === 'needs' && r.raw && r.raw.folded && typeof sugLowerHtml === 'function') return sugLowerHtml(r);   // notes to file, possible duplicates (suggestions.js)
  if (r.kind === 'helper' || r.kind === 'command') {
    var o = st.text[r.key]; return (o == null ? '<p class="home-quiet" role="status">Loading…</p>' : o.error ? '<p class="home-result bad" role="alert">' + homeText(o.error) + '</p>' : '<pre class="det-out" tabindex="0">' + homeText(o.text || 'Nothing printed yet.') + '</pre>');
  }
  if (r.kind === 'happened') return '<p class="home-quiet">' + homeText(r.title) + ' in ' + homeText(r.project) + ' since you last looked.</p>';
  var t = st.text[r.key], body = t == null ? (r.raw.text || r.title) : t.error ? t.error : t.text;
  var give = st.giving === r.key ? '<label class="det-give">Give to <input type="text" data-det-giveto value="' + homeText(st.giveTo || '') + '" autocomplete="off"></label> <button type="button" class="home-act" data-det-act="give-go">Give</button> ' : '';
  var ans = st.answering === r.key ? '<form class="det-form" data-det-form><label for="det-answer">Your answer</label><textarea id="det-answer" class="home-text" rows="3" data-det-draft="' + homeText(r.key) + '"' + (st.busy ? ' readonly' : '') + '>' + homeText(st.drafts[r.key] || '') + '</textarea><div class="home-formrow"><button type="submit" class="home-act"' + (st.busy ? ' disabled aria-busy="true"' : '') + '>Send answer</button></div></form>' : '';
  var back = r.kind === 'needs' && r.raw.back_again ? '<p class="home-quiet">Back again: ' + homeText(r.raw.back_again.why) + (r.raw.back_again.was ? ' (it was put off ' + homeText(r.raw.back_again.was) + ')' : '') + '.</p>' : '';
  return '<div class="det-meta">' + homeText([r.project, detWho(r.who), r.at ? detShortAgo(r.at, (typeof netNow === 'function' ? netNow() : Date.now())) : ''].filter(Boolean).join(' · ')) + '</div>' + back +
    '<div class="det-text">' + homeText(body) + '</div><div class="det-acts">' + detActsHtml(r, st) + '</div>' + detLaterHtml(r, st) + give + ans +
    (st.said ? '<div class="home-result ' + (st.said.ok ? 'ok' : 'bad') + '" role="' + (st.said.ok ? 'status' : 'alert') + '">' + homeText(st.said.text) + ((st.said.undo || st.said.later) ? ' <button type="button" class="home-act" data-det-undo>Undo</button>' : '') + '</div>' : '') +
    '<div id="det-merge">' + (typeof mergeHtmlFor === 'function' ? mergeHtmlFor('det-merge') : '') + '</div>';
}
// Mail has three rows of its own. The mail page (mail.js) says what they are; without it, a plain count.
function detMailGroups(rows) {
  if (typeof OsirisMail !== 'undefined' && OsirisMail && typeof OsirisMail.groupRows === 'function') { try { return OsirisMail.groupRows(rows) || []; } catch (e) { /* fall back */ } }
  var you = rows.filter(function(r) { return r.raw.asks || r.raw.waiting; }), rest = rows.filter(function(r) { return !(r.raw.asks || r.raw.waiting); });
  return [{ key: 'for-you', title: 'For you', n: you.length, at: (you[0] || {}).at }, { key: 'between', title: 'Between agents', n: rest.length, at: (rest[0] || {}).at }, { key: 'automatic', title: 'Automatic', n: 0, at: null }];
}
// What homeitems.js adds under a group (Resume all under Needs you, the digest under Happened, the start box under Running).
function detExtra(key, st, now) { return typeof homeitemsGroupExtra === 'function' ? homeitemsGroupExtra(key, st, now) : ''; }
// The Mail number is what has not been read and is addressed to the operator (the same count as the
// bar's and the For you tab's), or nothing when there is none. Mail between agents has no number.
function detMailTotal(rows) {
  // asked of the mail page, which the bar and the tab ask too: one number, from one place. Its count is
  // not read yet: the one that came with these rows.
  var w = DET.data && DET.data.mail && DET.data.mail.waiting, sk = DET.scope && DET.scope.kind;
  if (typeof w === 'number' && sk === 'global' && !(typeof OsirisMail !== 'undefined' && OsirisMail && OsirisMail.state && OsirisMail.state.unread != null)) return w ? String(w) : '';
  var n = typeof OsirisMail !== 'undefined' && OsirisMail && typeof OsirisMail.unreadOf === 'function' ? OsirisMail.unreadOf(rows) : null;
  return n ? String(n) : '';
}
function detGroupHtml(g, rows, st, now, whole, ctx) {
  var total = rows.length, name = g[1], left = '', body, runs = rows.filter(function(r) { return r.running; }).length;
  // the folded rows of Needs you (filing suggestions, possible duplicates) are always on show, on every page and in the overview
  var folded = g[0] === 'needs' ? rows.filter(function(r) { return r.raw && r.raw.folded; }) : [];
  if (folded.length) rows = rows.filter(function(r) { return !(r.raw && r.raw.folded); });
  // in the overview the number is what runs; alone, it is all that is listed
  var count = g[0] === 'running' && !whole ? runs : total;
  // Work says how many of its items have been quiet for over 30 days
  var stale = g[0] === 'work' ? rows.filter(function(r) { var t = Date.parse(r.touched || r.at || ''); return !isNaN(t) && now - t > 30 * 24 * 3600 * 1000; }).length : 0;
  var oldNote = stale ? '<span class="dg-old">' + stale + ' quiet for over 30 days</span>' : '';
  if (g[0] === 'mail' && !whole) {
    total = detMailTotal(rows);
    body = detMailGroups(rows).map(function(m) {
      return '<li class="dr"><button type="button" class="dr-open" data-det-group="mail" data-det-mail="' + homeText(m.key) + '"><span class="dr-mark" aria-hidden="true">○</span><span class="dr-title">' + homeText(m.title) + '</span><span class="dr-who">' + homeText(m.n == null ? '' : m.n + '') + '</span><span class="dr-ago">' + homeText(detAgo(m.at, now)) + '</span></button></li>';
    }).join('');
    return '<section class="dg" data-group="mail"><h3 class="dg-h"><button type="button" class="dg-name" data-det-group="mail">Mail</button><span class="dg-n">' + total + '</span></h3><ul class="dr-list" role="listbox" aria-label="Mail">' + body + '</ul></section>';
  }
  // the overview of Running lists what runs (the finished ones are in the group alone), so its number and its "more" agree
  // the overview of Running lists what runs and has a name (the finished and the unnamed are in the group alone); its number stays the real one
  var pool = !whole && g[0] === 'running' ? rows.filter(function(r) { return (runs ? r.running : true) && !r.generic; }) : rows;
  var shown = (whole ? rows.slice(st.page * st.size, (st.page + 1) * st.size) : pool.slice(0, 3)).concat(folded), prev = '';
  body = shown.map(function(r) {
    var sub = '';
    if (whole && g[0] === 'work' && r.pile !== prev) { sub = '<li class="dg-sub" role="presentation">' + homeText((DET_PILES.find(function(p) { return p[0] === r.pile; }) || ['', ''])[1]) + '</li>'; prev = r.pile; }
    else if (whole && g[0] === 'running' && prev !== (r.running ? 'on' : 'done')) { prev = r.running ? 'on' : 'done'; if (prev === 'done') sub = '<li class="dg-sub" role="presentation">Finished</li>'; }
    return sub + detRowHtml(r, st, now);
  }).join('');
  var rest = g[0] === 'running' && !whole ? Math.max(0, (runs || total) - Math.min(3, pool.length)) : Math.max(0, pool.length - 3);
  var more = whole ? '' : rest > 0 ? '<button type="button" class="dg-more" data-det-group="' + g[0] + '">' + rest + ' more</button>' : '';
  var left = Math.max(0, rows.length - (st.page + 1) * st.size);   // what is still to come after this page
  var pager = whole && (st.page > 0 || left) ? '<div class="dg-pager">' + (st.page > 0 ? '<button type="button" class="dg-more" data-det-page="-1">newer</button>' : '') + (left ? '<button type="button" class="dg-more" data-det-page="1">' + left + ' more</button>' : '') + '</div>' : '';
  var head = whole ? '<h3 class="dg-h"><button type="button" class="dg-back" data-det-back aria-label="Back to all groups">←</button><span class="dg-name">' + homeText(name) + '</span>' + oldNote + (count ? '<span class="dg-n">' + count + '</span>' : '') + '</h3>'
    : '<h3 class="dg-h"><button type="button" class="dg-name" data-det-group="' + g[0] + '">' + homeText(name) + '</button>' + oldNote + (count ? '<span class="dg-n">' + count + '</span>' : '') + '</h3>';
  return '<section class="dg" data-group="' + g[0] + '">' + head + (g[0] === 'running' ? '' : detExtra(g[0], st, now)) + '<ul class="dr-list" role="listbox" aria-label="' + homeText(name) + '">' + body + '</ul>' + more + pager + (g[0] === 'running' && whole ? detExtra('running', st, now) : '') + (g[0] === 'lineage' && whole && typeof lineageFoot === 'function' ? lineageFoot(st.data.lineage) : '') + '</section>';
}
// "N put off", with a way to bring them back
function detPutOffHtml(st) {
  var off = (st.data && st.data.putOff) || []; if (!off.length) return '';
  var open = st.showOff;
  return '<section class="dg dg-off"><button type="button" class="dg-more" data-det-off aria-expanded="' + !!open + '">' + off.length + ' put off</button>' +
    (open ? '<ul class="dr-list">' + off.map(function(i) {
      return '<li class="dr"><span class="dr-open"><span class="dr-mark" aria-hidden="true">·</span><span class="dr-title">' + homeText(i.title) + '</span><span class="dr-who">' + homeText((i.put_off && i.put_off.words) || '') + '</span></span><button type="button" class="dg-more" data-det-bring="' + homeText(i.source + ':' + i.id) + '">Bring back</button></li>';
    }).join('') + '</ul>' : '') + '</section>';
}
// ── A file, in place of the groups ──────────────────────────────────────────
// A path named in the chat opens here: text with line numbers (the named line in view), a picture, or the
// folder's list. It reads GET /files/view?job&path&line, and pictures from /files/raw.
function detSize(n) { n = Number(n); if (!isFinite(n) || n < 0) return ''; return n < 1024 ? n + ' B' : n < 1048576 ? Math.round(n / 1024) + ' KB' : (n / 1048576).toFixed(1) + ' MB'; }
function detFileHtml(f) {
  var d = f.data, name = (d && d.name) || String(f.path).replace(/\/+$/, '').split('/').pop() || f.path, body = '', where = (d && d.path) || f.path;
  var head = '<h3 class="dg-h"><button type="button" class="dg-back" data-det-fileback aria-label="Back to the details">←</button><span class="dg-name" title="' + homeText(f.path) + '">' + homeText(name) + '</span></h3>' +
    '<div class="df-path"><span class="df-where">' + homeText(where) + (d && d.size != null && d.kind !== 'folder' ? ' · ' + homeText(detSize(d.size)) : '') + '</span> <button type="button" class="dg-more" data-det-copy="' + homeText(where) + '">Copy path</button></div>';
  if (f.error) body = '<p class="home-result bad" role="alert">' + homeText(f.error) + ' <button type="button" class="home-act" data-det-fileretry>Try again</button></p>';
  else if (!d) body = '<p class="home-quiet" role="status">Loading…</p>';
  else if (d.kind === 'missing') body = '<p class="home-quiet">That is not there any more.</p>';
  else if (d.kind === 'not_shown') body = '<p class="home-quiet">' + homeText(d.why || 'It is not shown here.') + '</p>';
  else if (d.kind === 'image') body = '<button type="button" class="talk-img df-img" data-talk-img="' + homeText(d.image_url) + '" aria-label="Enlarge"><img src="' + homeText(d.image_url) + '" alt="' + homeText(name) + '"></button>';
  else if (d.kind === 'pdf') body = '<p class="home-quiet">This is a PDF. It is not opened here: it is saved to your computer, and you open it there. <a class="home-act" download href="/sessions/' + encodeURIComponent(f.job) + '/file?download=1&path=' + encodeURIComponent(f.path) + '">Save the PDF</a></p>';
  else if (d.kind === 'folder') {
    var base = String(d.path || f.path).replace(/\/+$/, ''), up = base.lastIndexOf('/') > 0 ? base.slice(0, base.lastIndexOf('/')) : '';
    var mark = { folder: '▸', file: '·', other: '?', broken: '!' };
    body = '<ul class="dr-list">' + (up ? '<li class="dr"><button type="button" class="dr-open" data-det-file="' + homeText(up) + '"><span class="dr-mark" aria-hidden="true">↑</span><span class="dr-title">Up one folder</span></button></li>' : '') + (d.entries || []).map(function(e) {
      var open = e.kind === 'folder' || e.kind === 'file';
      return '<li class="dr"><button type="button" class="dr-open"' + (open ? ' data-det-file="' + homeText(base + '/' + e.name) + '"' : ' disabled') + '><span class="dr-mark" aria-hidden="true">' + (mark[e.kind] || '·') + '</span><span class="dr-title">' + homeText(e.name + (e.kind === 'folder' ? '/' : '')) + '</span><span class="dr-ago">' + homeText(e.kind === 'file' ? detSize(e.size) : '') + '</span></button></li>';
    }).join('') + '</ul>' + ((d.entries || []).length ? '' : '<p class="home-quiet">The folder is empty.</p>') +
      (d.hidden ? '<p class="home-quiet">' + homeText(d.hidden) + ' left out on purpose (keys and passwords).</p>' : '') + (d.more ? '<p class="home-quiet">' + homeText(d.more) + ' more are not shown.</p>' : '');
  } else if (d.kind === 'text') {
    // the pages are byte pages, counted from 0: line numbers are drawn where the page says where it starts (null: a file too big to count)
    var pg = Number(d.page) || 0, pages = Number(d.pages) || 1;
    var from = d.first_line != null ? d.first_line : d.first_line === null ? 0 : (pg === 0 ? 1 : 0), lines = String(d.text || '').replace(/\n$/, '').split('\n');
    var pager = pages > 1 ? '<div class="dg-pager">' + (pg > 0 ? '<button type="button" class="dg-more" data-det-filepage="' + (pg - 1) + '">Earlier part</button>' : '') + '<span class="home-quiet">Part ' + (pg + 1) + ' of ' + pages + '</span>' + (pg + 1 < pages ? '<button type="button" class="dg-more" data-det-filepage="' + (pg + 1) + '">Later part</button>' : '') + '</div>' : '';
    body = pager + '<div class="df-code' + (from ? '' : ' plain') + '" tabindex="0" role="group" aria-label="File text">' + lines.map(function(t, i) {
      var n = from ? from + i : 0; return '<div class="df-line' + (n && n === Number(d.line) ? ' hit' : '') + '"' + (n ? ' data-n="' + n + '"' : '') + '>' + homeText(t) + '</div>';
    }).join('') + '</div>' + pager;
  }
  return '<div class="det df">' + head + body + '</div>';
}
function detOpenFile(path, line) {
  DET.file = { path: String(path), line: Number(line) || 0, job: (typeof TALK !== 'undefined' && TALK.job) || '', data: null, error: '' };
  if (typeof document !== 'undefined' && !document.getElementById('det-host')) return;
  // the panel is shown if it was shut, or if a phone was on the chat
  if (typeof DET !== 'undefined' && !DET.shown) { DET.userOpen = true; if (typeof detLayout === 'function') detLayout(); }
  detPaint(true); detReadFile();
}
// A text file that is only in the message box (not sent yet) shown in the same viewer, from the file in the browser
function detShowText(name, text, size) {
  DET.file = { path: String(name), line: 0, job: (typeof TALK !== 'undefined' && TALK.job) || '', error: '',
    data: { kind: 'text', name: String(name), path: String(name), size: Number(size) || text.length, text: String(text), page: 0, pages: 1, page_bytes: text.length, first_line: 1 } };
  if (typeof DET !== 'undefined' && !DET.shown) { DET.userOpen = true; if (typeof detLayout === 'function') detLayout(); }
  detPaint(true);
}
async function detReadFile(page, paged) {
  var f = DET.file; if (!f) return;
  try {
    var d = await detGet('/sessions/' + encodeURIComponent(f.job) + '/file?path=' + encodeURIComponent(f.path + (f.line && !/:\d+$/.test(f.path) ? ':' + f.line : '')) + (paged ? '&page=' + page : ''));
    if (DET.file !== f) return; f.data = d; f.error = '';
  } catch (e) { if (DET.file !== f) return; f.error = ((e && e.message) || 'It could not be read.').replace(/Failed to fetch/i, 'The console did not answer'); }
  detPaint(true);
  var hit = typeof document !== 'undefined' && document.querySelector('#det-host .df-line.hit'); if (hit && hit.scrollIntoView) hit.scrollIntoView({ block: 'center' });
}
function detHtml(st, ctx, now) {
  if (st.file) return detFileHtml(st.file);
  var sc = st.scope || { kind: 'global' }, groups = detGroupsOf(sc);
  var note = st.error ? '<p class="home-quiet" role="status">' + homeText(st.error) + ' <button type="button" class="home-act" data-det-retry>Try now</button></p>' : !st.loaded ? '<p class="home-quiet" role="status">Loading…</p>' : st.pending > 0 ? '<p class="home-quiet" role="status">Loading more…</p>' : st.old ? '<p class="home-quiet">This is older than a minute: the console did not answer just now.</p>' : '';
  var whole = st.filter && groups.find(function(g) { return g[0] === st.filter; });
  var mailWhole = whole && whole[0] === 'mail';
  if (whole) {
    var rows = detRowsFor(st, ctx);
    if (mailWhole) return '<div class="det"><h3 class="dg-h"><button type="button" class="dg-back" data-det-back aria-label="Back to all groups">←</button><span class="dg-name">Mail</span><span class="dg-n">' + detMailTotal(rows) + '</span></h3><div id="det-mail" class="det-mailhost"></div>' + note + '</div>';
    var pages = Math.max(1, Math.ceil(rows.length / st.size)), pg = Math.min(st.page, pages - 1);
    return '<div class="det">' + detTickBarHtml(st) + detGroupHtml(whole, rows, Object.assign({}, st, { page: pg }), now, true, ctx) + (rows.length || !st.loaded ? '' : '<p class="home-quiet">Nothing here.</p>') + note + '</div>';
  }
  var parts = [], any = false;
  groups.forEach(function(g) {
    var rows = detRowsFor(Object.assign({}, st, { filter: g[0], flat: true }), ctx);
    if (!rows.length && !detExtra(g[0], st, now)) return; any = true; parts.push(detGroupHtml(g, rows, st, now, false, ctx));
  });
  return '<div class="det">' + detTickBarHtml(st) + parts.join('') + (any || !st.loaded ? '' : '<p class="home-quiet">Nothing needs you here, and nothing else is going on.</p>') + detPutOffHtml(st) + note + '</div>';
}

// ── Reading ─────────────────────────────────────────────────────────────────
async function detGet(path) {
  // one helper reads for the whole console: a dropped network is tried again quietly, and the last good answer stands in
  if (typeof netJson === 'function') return netJson(path);
  var res = await fetch(path), out = null;
  try { out = await res.json(); } catch (e) { /* not JSON */ }
  if (!res.ok || !out) throw new Error((out && typeof out.detail === 'string' && out.detail) || 'The console answered with error ' + res.status + '.');
  return out;
}
function detProjectQuery(sc) { return sc.kind === 'project' ? 'project=' + encodeURIComponent(sc.id) : sc.kind === 'agent' ? 'who=' + encodeURIComponent(sc.name || sc.id) : ''; }
// Each answer is drawn when it arrives, so a slow one never holds the others back.
async function detLoad() {
  var turn = ++DET.turn, sc = DET.scope; if (!sc) return;
  var q = detProjectQuery(sc), failed = null, paths = [];
  // counted from nought each time (a reading that was overtaken never reports back), and only until
  // everything was read once: a quiet refresh says nothing
  var first = !DET.whole; DET.pending = 0;
  var one = function(path, put) {
    paths.push(path); if (first) DET.pending++;
    return detGet(path).then(function(got) { if (turn === DET.turn) { put(got); DET.loaded = true; } },
      function(e) { if (turn === DET.turn) failed = failed || e; }).then(function() { if (turn === DET.turn) { if (first) DET.pending--; detPaint(); } });
  };
  DET.data = DET.data || {};
  await Promise.all([
    one('/needs', function(g) { DET.data.needs = g.items; DET.data.putOff = g.put_off || []; }),
    one('/work?limit=500' + (q ? '&' + q : ''), function(g) { DET.data.work = g; }),
    one('/messages?which=mine&limit=100' + (sc.kind === 'project' ? '&project=' + encodeURIComponent(sc.id) : ''), function(g) { DET.data.mail = g; }),
    one('/needs/since' + (DET.since ? '?since=' + encodeURIComponent(DET.since) : ''), function(g) { DET.data.since = g; }),
  ]);
  if (turn !== DET.turn) return;
  DET.old = typeof netOld === 'function' && paths.some(function(u) { return netOld(u); });
  if (failed) {
    // it tries again by itself, with a growing pause, and says so in one quiet line
    var wait = Math.min(10, 2 * Math.pow(2, DET.tries || 0)); DET.tries = (DET.tries || 0) + 1;
    DET.error = ((failed && failed.message) || 'It could not be read.').replace(/Failed to fetch/i, 'The console did not answer').replace(/\.?$/, '.') + ' Trying again in ' + wait + ' s.'; DET.loaded = true;
    clearTimeout(DET.retryTimer); DET.retryTimer = setTimeout(function() { if (DET.scope) detLoad(); }, wait * 1000);
    detPaint(); return;
  }
  DET.error = ''; DET.tries = 0; DET.whole = true; clearTimeout(DET.retryTimer);
  DET.data.lineage = await detLineage(sc);
  if (turn !== DET.turn) return;
  if (DET.want) { var w = DET.want; DET.want = null; if (w.f) DET.filter = detGroupOf(w.f); else if (w.i) DET.filter = detGroupOfKey(w.i); if (w.i) { DET.sel = w.i; detPaint(); detOpenRow(w.i); return; } }
  detPaint();
}
// The generations of the agent's seat (agent scope only), newest first, twenty to a page.
function detSeatOf(sc) {
  var mine = typeof CREW !== 'undefined' && CREW.live && CREW.live.sessions && CREW.live.sessions[sc.id];
  return mine && mine.generation && mine.generation.seat || null;
}
async function detLineage(sc) {
  if (sc.kind !== 'agent' || typeof lineagePath !== 'function') return null;
  var ref = detSeatOf(sc); if (!ref) return null;
  try { var got = await detGet(lineagePath(ref)); got.ref = ref; return got; } catch (e) { return null; }
}
async function detLineageMore(before) {
  var read = DET.data.lineage; if (!read || DET.busy) return;
  try {
    var more = await detGet(lineagePath(read.ref, before));
    read.rows = read.rows.concat(more.rows || []); read.more = more.more; read.next_before = more.next_before; read.earlier = more.earlier || read.earlier;
  } catch (e) { DET.said = { ok: false, text: ((e && e.message) || 'It could not be read.') }; }
  detPaint(true);
}
// The open row's whole text; a helper's or command's output.
async function detOpenRow(key) {
  DET.sel = key; DET.said = null; DET.giving = null; DET.answering = null; detPaint();
  if (typeof talkAddressPush === 'function') talkAddressPush();
  var r = detCurrent(); if (!r) return;
  var turn = DET.turn;
  if (r.kind === 'lineage') return;
  try {
    if (r.kind === 'needs') DET.text[key] = { text: (await detGet('/needs/item?source=' + encodeURIComponent(r.raw.source) + '&id=' + encodeURIComponent(r.raw.id))).text || r.raw.text || r.title };
    else if (r.kind === 'work') DET.text[key] = { text: (await detGet('/needs/item?source=thread&id=' + encodeURIComponent(r.raw.id))).text || r.title };
    else if (r.kind === 'mail') { var m = await detGet('/messages/' + encodeURIComponent(r.raw.id) + '?limit=20'); DET.text[key] = { text: (m.items || []).map(function(i) { return i.from + ': ' + i.text; }).join('\n\n') || r.title }; }
    else if (r.kind === 'command') { var c = await detGet('/sessions/' + encodeURIComponent(r.raw.job) + '/shells/' + encodeURIComponent(r.raw.id)); DET.text[key] = { text: c.text }; }
    else if (r.kind === 'helper') { var h = await detGet('/sessions/' + encodeURIComponent(r.raw.job) + '/conversation?limit=20&helper=' + encodeURIComponent(r.raw.id)); DET.text[key] = { text: (h.items || []).filter(function(i) { return i.who !== 'tool'; }).map(function(i) { return i.text; }).join('\n\n') }; }
  } catch (e) { DET.text[key] = { error: (e && e.message) || 'It could not be read.', text: '' }; }
  if (turn === DET.turn && DET.sel === key) detPaint();
}
function detCtx() { return { live: typeof CREW !== 'undefined' ? CREW.live : null, sessions: typeof HOME_DATA !== 'undefined' && HOME_DATA ? HOME_DATA.sessions : [] }; }
// the group a row belongs to, from its key; the overview has no filter of its own
function detGroupOfKey(key) { return { n: 'needs', w: 'work', m: 'mail', c: 'running', h: 'happened', l: 'lineage' }[String(key || '').charAt(0)] || ''; }
function detRowsHere() { return detRowsFor(Object.assign({}, DET, { filter: DET.filter || detGroupOfKey(DET.sel) }), detCtx()); }
function detCurrent() { return detRowsHere().find(function(r) { return r.key === DET.sel; }) || null; }

// ── Acting ──────────────────────────────────────────────────────────────────
// One request at a time. Whatever the server says is shown; the typed answer stays on a failure.
async function detAct(act, extra) {
  var r = detCurrent(); if (!r || DET.busy) return;
  var src = r.kind === 'needs' ? r.raw.source : 'thread', id = r.kind === 'needs' ? r.raw.id : r.raw.id;
  DET.busy = true; DET.said = null; detPaint();
  var out;
  if (act === 'answer' && src === 'session') out = await homePost('/home/send', { session: r.raw.session || id, text: extra.text });
  else if (act === 'answer' && src === 'request') out = await homePost('/home/answer', { request: Number(id), text: extra.text });
  else out = await homePost('/work/act', Object.assign({ ids: [id], act: act }, extra || {}));
  DET.busy = false;
  var ok = out && (out.ok === true || (Array.isArray(out.done) && out.done.indexOf(id) >= 0));
  var why = ((out && out.failed || [])[0] || {}).why || (out && out.detail) || 'It was refused.';
  DET.said = ok ? { ok: true, text: { close: 'Closed.', keep: 'Kept open.', give: 'Given.', answer: 'Answered.', reopen: 'Open again.' }[act] || 'Done.', undo: act === 'close' ? id : null } : { ok: false, text: why };
  if (ok) {
    delete DET.drafts[r.key]; DET.answering = null; DET.giving = null;
    var rows = detRowsHere(), at = rows.findIndex(function(x) { return x.key === r.key; });
    await detLoad();
    // after an answer the next item is the open one, so a queue can be walked with the keyboard
    if (act !== 'reopen') { var after = detRowsHere(); var next = after[Math.min(at, after.length - 1)]; DET.sel = next ? next.key : null; if (DET.sel) detOpenRow(DET.sel); }
    if (typeof crewTick === 'function') { CREW.countedAt = 0; crewTick(); }
  }
  detPaint();
}
async function detBulk(act) {
  if (act === 'none') { DET.ticked.clear(); detPaint(); return; }
  var ids = Array.from(DET.ticked).map(function(k) { return k.replace(/^(w:|n:thread:)/, ''); });
  if (!ids.length || DET.busy) return;
  DET.busy = true; detPaint();
  var out = await homePost('/work/act', { ids: ids, act: act }); DET.busy = false;
  var done = Array.isArray(out.done) ? out.done : [], failed = out.failed || [];
  DET.said = { ok: !failed.length && done.length > 0, text: (done.length ? (act === 'close' ? 'Closed ' : 'Kept open ') + done.length + '.' : '') + (failed.length ? ' ' + failed.length + ' could not be done: ' + failed[0].why : '') || out.detail || 'Nothing was done.', undo: null };
  DET.ticked.clear(); await detLoad(); detPaint();
}

// ── Ways in from the rest of the console ────────────────────────────────────
// Global's Details on the Mail filter (with one exchange read, if given), and on the Needs you filter.
function openMail(id) { return typeof openDetails === 'function' ? openDetails('global', 'mail', id != null ? 'm:' + id : null) : undefined; }
function openNeeds() { return typeof openDetails === 'function' ? openDetails('global', 'needs', null) : undefined; }

// ── Page ────────────────────────────────────────────────────────────────────
function detHost() { return typeof document !== 'undefined' ? document.getElementById('det-host') : null; }
function detPaint(force) {
  var host = detHost(); if (!host || !DET.scope) return;
  var was = document.activeElement, typing = was && host.contains(was) && (was.tagName === 'TEXTAREA' || was.tagName === 'INPUT') && was.type !== 'checkbox';
  if (typing && !force && !DET.busy) return; // a half-written answer is never repainted away
  if (DET.file && !force) return; // a file being read is not redrawn by the refresh
  var mail = DET.filter === 'mail' && host.querySelector('#det-mail');
  if (mail && mail.firstChild && !force) return; // mail draws and refreshes itself; a repaint would take what is being typed
  var at = typing ? { id: was.id || null, sel: was.dataset.detGiveto != null ? 'give' : 'answer', from: was.selectionStart } : null;
  var focusKey = was && host.contains(was) && was.dataset ? (was.dataset.detOpen || was.dataset.detTick || was.dataset.detGroup || was.dataset.detPage) : null;
  var listTop = host.scrollTop;
  var size = detPageSize(host); if (size && size !== DET.size) { DET.size = size; }
  host.innerHTML = detHtml(DET, detCtx(), (typeof netNow === 'function' ? netNow() : Date.now()));
  host.scrollTop = listTop;
  if (DET.filter === 'mail') detMountMail();
  if (at) {
    var back = at.sel === 'give' ? host.querySelector('[data-det-giveto]') : host.querySelector('#det-answer');
    if (back) { back.focus({ preventScroll: true }); try { back.setSelectionRange(at.from, at.from); } catch (e) { /* not text */ } }
  } else if (focusKey) {
    var sel = host.querySelector('[data-det-open="' + CSS.escape(focusKey) + '"], [data-det-tick="' + CSS.escape(focusKey) + '"], [data-det-group="' + CSS.escape(focusKey) + '"], [data-det-page="' + CSS.escape(focusKey) + '"]');
    if (sel) sel.focus({ preventScroll: true });
  }
}
// The list fits the height it has: the page size follows it.
function detPageSize(host) {
  var h = host.clientHeight; if (!h) return DET.size;
  // a group alone has a heading, a pager and room for one open row
  // fill the height there is: the heading, a pager line and the rows of about 31 px
  return Math.max(5, Math.min(60, Math.floor((h - 96) / 31)));
}
// Open a scope: global, a project or an agent. Global opens on what needs you, a project on its work,
// an agent on what needs you if there is any, else its work.
function detScope(kind, id, name) {
  DET.scope = { kind: kind, id: id, name: name || id };
  Object.assign(DET, { data: {}, pending: 0, whole: false, old: false, file: null, page: 0, sel: null, ticked: new Set(), said: null, answering: null, giving: null, laterFor: null, showOff: false, error: '', loaded: false, filed: false, filter: '' });
  detPaint(true); detLoad();
}
function detClick(e) {
  if (DET.pressedAt && Date.now() - DET.pressedAt < 700) { DET.pressedAt = 0; return; } // the press that ticked it is not a click
  var more = e.target.closest && e.target.closest('#det-host [data-lineage-more]'); if (more) { detLineageMore(more.dataset.lineageMore); return; }
  var t = e.target.closest && e.target.closest('#det-host [data-det-open], #det-host [data-det-file], #det-host [data-det-filepage], #det-host [data-det-fileback], #det-host [data-det-fileretry], #det-host [data-det-group], #det-host [data-det-back], #det-host [data-det-off], #det-host [data-det-bring], #det-host [data-det-later], #det-host [data-det-page], #det-host [data-det-act], #det-host [data-det-bulk], #det-host [data-det-retry], #det-host [data-det-undo], #det-host [data-det-copy]');
  if (!t) return;
  var d = t.dataset;
  if (d.detOpen != null) detOpenRow(d.detOpen);
  else if (d.detFile) { detOpenFile(d.detFile, 0); }
  else if (d.detFilepage != null) { DET.file.data = null; detPaint(true); detReadFile(Number(d.detFilepage), true); }
  else if (t.hasAttribute('data-det-fileback')) { DET.file = null; detPaint(true); }
  else if (t.hasAttribute('data-det-fileretry')) { DET.file.error = ''; detPaint(true); detReadFile(); }
  else if (d.detGroup) { DET.filter = d.detGroup; DET.page = 0; DET.sel = null; DET.laterFor = null; detPaint(true); detMountMail(d.detMail); if (typeof talkAddressPush === 'function') talkAddressPush(); }
  else if (t.hasAttribute('data-det-back')) { DET.filter = ''; DET.page = 0; DET.sel = null; DET.laterFor = null; detPaint(true); if (typeof talkAddressPush === 'function') talkAddressPush(); }
  else if (t.hasAttribute('data-det-off')) { DET.showOff = !DET.showOff; detPaint(true); }
  else if (d.detBring) { homePost('/needs/later/undo', { keys: [d.detBring] }).then(function(o) { DET.said = { ok: !!(o && o.done && o.done.length), text: o && o.done && o.done.length ? 'It is back on the list.' : ((o && o.failed || [])[0] || {}).why || (o && o.detail) || 'It could not be brought back.' }; detLoad(); }); }
  else if (d.detLater) { detLater(d.detLater); }
  else if (d.detPage) { DET.page = Math.max(0, DET.page + Number(d.detPage)); detPaint(true); }
  else if (d.detBulk) detBulk(d.detBulk);
  else if (t.hasAttribute('data-det-retry')) { DET.loaded = false; detPaint(true); detLoad(); }
  else if (t.hasAttribute('data-det-undo')) { var later = DET.said && DET.said.later; if (later) { homePost('/needs/later/undo', { keys: [later] }).then(function() { DET.said = { ok: true, text: 'It is back on the list.' }; detLoad(); }); return; } var id = DET.said && DET.said.undo; if (id) { DET.busy = true; homePost('/work/act', { ids: [id], act: 'reopen' }).then(function() { DET.busy = false; DET.said = { ok: true, text: 'Open again.' }; detLoad(); }); } }
  else if (d.detCopy) { try { navigator.clipboard.writeText(d.detCopy); t.textContent = 'Copied'; } catch (x) { t.textContent = d.detCopy; } }
  else if (d.detAct) {
    var a = d.detAct, r = detCurrent();
    if (a === 'answer') { DET.answering = DET.sel; detPaint(true); var ta = document.getElementById('det-answer'); if (ta) ta.focus(); }
    else if (a === 'later') { DET.laterFor = DET.laterFor === DET.sel ? null : DET.sel; detPaint(true); }
    else if (a === 'decide') { if (t.dataset.refused) return; detDecide(); }
    else if (a === 'select') { if (DET.ticked.has(DET.sel)) DET.ticked.delete(DET.sel); else DET.ticked.add(DET.sel); detPaint(true); }
    else if (a === 'give') { DET.giving = DET.sel; detPaint(true); var gi = document.querySelector('[data-det-giveto]'); if (gi) gi.focus(); }
    else if (a === 'give-go') { if ((DET.giveTo || '').trim()) detAct('give', { to: DET.giveTo.trim() }); }
    else if (a === 'merge' && r) detMergeWith(r);
    else if (a === 'conversation' && r && typeof openConversation === 'function') openConversation(r.raw.session);
    else if (a === 'mail' && r) openMail(r.raw.id);
    else detAct(a, {});
  }
}
// "Merge with yours": the most alike of the other open threads here, to read the plan with.
function detMergeWith(r) {
  var words = function(t) { return String(t).toLowerCase().match(/[a-z0-9]{4,}/g) || []; }, mine = new Set(words(r.title));
  var pool = detRowsFor(Object.assign({}, DET, { filter: 'work', pile: '', q: '' }), detCtx()).filter(function(x) { return x.key !== r.key && x.kind === 'work'; });
  if (!pool.length || typeof mergeOpen !== 'function') { DET.said = { ok: false, text: 'There is no other thread here to merge it with.' }; detPaint(true); return; }
  pool.sort(function(a, b) { return words(b.title).filter(function(w) { return mine.has(w); }).length - words(a.title).filter(function(w) { return mine.has(w); }).length; });
  mergeOpen('det-merge', r.raw.id, pool[0].raw.id, { after: function() { detLoad(); } });
}
// Later: put the open item off. The time words are the reader's own; the zone is the browser's.
async function detLater(when) {
  var r = detCurrent(); if (!r || r.kind !== 'needs' || DET.busy) return;
  var day = when === 'date' ? ((document.querySelector('#det-host [data-det-day]') || {}).value || '') : '';
  if (when === 'date' && !day) { DET.said = { ok: false, text: 'Choose a day first.' }; detPaint(true); return; }
  var tz = 'UTC'; try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'; } catch (x) { /* keep UTC */ }
  DET.busy = true; detPaint(true);
  var out = await homePost('/needs/later', { items: [{ source: r.raw.source, id: String(r.raw.id) }], when: when, tz: tz, date: day || null });
  DET.busy = false;
  var ok = out && Array.isArray(out.done) && out.done.length > 0, key = ok ? out.done[0] : null;
  DET.said = ok ? { ok: true, text: 'Put off ' + (out.words || 'until it changes') + '. It leaves the list and comes back by itself.', later: key } : { ok: false, text: ((out && out.failed || [])[0] || {}).why || (out && out.detail) || 'It could not be put off.' };
  DET.laterFor = null; if (ok) DET.sel = null;
  await detLoad(); detPaint(true);
}
// You decide: the choice goes back to the one who asked. The server refuses where only the reader may decide.
async function detDecide() {
  var r = detCurrent(); if (!r || r.kind !== 'needs' || DET.busy) return;
  DET.busy = true; detPaint(true);
  var out = await homePost('/needs/decide', { keys: [r.raw.source + ':' + r.raw.id] });
  DET.busy = false;
  var ok = out && Array.isArray(out.done) && out.done.length > 0;
  DET.said = ok ? { ok: true, text: 'Handed back. It leaves the list until the agent reports.', later: out.done[0] } : { ok: false, text: ((out && out.left || [])[0] || {}).why || (out && out.detail) || 'It could not be handed back.' };
  if (ok) DET.sel = null;
  await detLoad(); detPaint(true);
}
// Mail takes the whole panel; its own page draws the three lists.
// Mail tells Details which exchange is being read, so the address (i=m:<id>) follows it.
function detMailOpened(id) { DET.sel = id ? 'm:' + id : null; if (typeof talkAddressPush === 'function') talkAddressPush(); }
function detMountMail(open) {
  var host = document.getElementById('det-mail'); if (!host) return;
  if (typeof OsirisMail !== 'undefined' && OsirisMail && typeof OsirisMail.mount === 'function') { OsirisMail.mount(host, { scope: DET.scope, open: open || (/^m:\d+$/.test(DET.sel || '') ? DET.sel : null) || DET.mailOpen || null, onOpen: detMailOpened }); return; }
  var rows = detRowsFor(Object.assign({}, DET, { filter: 'mail' }), detCtx());
  host.innerHTML = '<ul class="dr-list">' + rows.slice(0, 30).map(function(r) { return detRowHtml(r, DET, (typeof netNow === 'function' ? netNow() : Date.now())); }).join('') + '</ul>';
}
function detKeys(e) {
  if (e.key === 'Escape' && DET.file && !(e.target.matches && e.target.matches('textarea, input'))) { DET.file = null; detPaint(true); return; } // a file read from the chat closes from anywhere
  var host = detHost(); if (!host || !host.contains(e.target)) return;
  var rows = Array.from(host.querySelectorAll('.dr-open[data-det-open]'));
  if (e.target.matches('textarea, input[type=text], input[type=search]')) {
    if (e.key === 'Escape') { DET.answering = null; DET.giving = null; detPaint(true); var op = host.querySelector('.dr.on .dr-open'); if (op) op.focus(); }
    return;
  }
  var at = rows.indexOf(document.activeElement) >= 0 ? rows.indexOf(document.activeElement) : rows.findIndex(function(b) { return b.parentNode.classList.contains('on'); });
  if (e.key === 'ArrowDown' && rows.length) { e.preventDefault(); rows[Math.min(rows.length - 1, at + 1)].focus(); }
  else if (e.key === 'ArrowUp' && rows.length) { e.preventDefault(); rows[Math.max(0, at - 1)].focus(); }
  else if (e.key === 'Enter' && document.activeElement && document.activeElement.dataset.detOpen != null) { /* the button's own click opens it */ }
  else if (e.key === 'a' && DET.sel && !e.ctrlKey && !e.metaKey) { e.preventDefault(); DET.answering = DET.sel; detPaint(true); var ta = document.getElementById('det-answer'); if (ta) ta.focus(); }
  else if (e.key === 'Escape') { if (DET.file) { DET.file = null; detPaint(true); } else if (DET.sel) { DET.sel = null; detPaint(true); } else if (DET.filter) { DET.filter = ''; DET.page = 0; detPaint(true); } }
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', detClick);
  if (typeof netWake === 'function') netWake(function() { if (DET.scope && detHost()) detLoad(); });
  // on touch, a long press ticks a row (the tick box is not drawn until then)
  var pressed = null;
  document.addEventListener('pointerdown', function(e) {
    var b = e.pointerType === 'touch' && e.target.closest && e.target.closest('#det-host .dr-open[data-det-open]'); if (!b) return;
    clearTimeout(pressed); pressed = setTimeout(function() { var k = b.dataset.detOpen, r = detRowsFor(Object.assign({}, DET, { filter: DET.filter || detGroupOfKey(k) }), detCtx()).find(function(x) { return x.key === k; });
      if (r && (r.kind === 'work' || (r.kind === 'needs' && r.raw.source === 'thread'))) { if (DET.ticked.has(k)) DET.ticked.delete(k); else DET.ticked.add(k); DET.pressedAt = Date.now(); detPaint(true); } }, 550);
  });
  ['pointerup', 'pointercancel', 'pointermove'].forEach(function(t) { document.addEventListener(t, function() { clearTimeout(pressed); }); });
  document.addEventListener('keydown', detKeys);
  document.addEventListener('change', function(e) {
    var t = e.target; if (!t.closest || !t.closest('#det-host')) return;
    if (t.dataset.detTick != null) { if (t.checked) DET.ticked.add(t.dataset.detTick); else DET.ticked.delete(t.dataset.detTick); detPaint(true); }
  });
  document.addEventListener('input', function(e) {
    var t = e.target; if (!t.closest || !t.closest('#det-host')) return;
    if (t.dataset.detDraft) DET.drafts[t.dataset.detDraft] = t.value;
    else if (t.hasAttribute('data-det-giveto')) DET.giveTo = t.value;
  });
  document.addEventListener('submit', function(e) {
    if (!e.target.matches || !e.target.matches('[data-det-form]')) return;
    e.preventDefault(); var r = detCurrent(), text = (DET.drafts[DET.sel] || '').trim();
    if (r && text) detAct('answer', { text: text });
  });
  setInterval(function() { if (!document.hidden && DET.scope && detHost()) detLoad(); }, 8000);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { openMail, openNeeds, detLoad, detRowsFor, detCounts, detHtml, detRank, DET, DET_FILTERS, DET_GROUPS, detGroupOf, detGroupOfKey, detCurrent, detFileHtml, detOneRowEach, detShortAgo };
