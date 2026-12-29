/* What the right side of the console reads and does (side.js draws it): what needs the operator, open
 * work, mail, helpers and commands, what happened, and an agent's generations, at three levels
 * (everything, one project, one agent). It reads GET /needs, /needs/item, /needs/since, /work and
 * /messages, and what Conversations already holds for helpers and commands; it acts through the routes
 * those pages already use. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homeAgo, homePost } = require('./home.js');
}
const DET_GROUPS = [['needs', 'Needs you'], ['work', 'Work'], ['mail', 'Mail'], ['running', 'Running'], ['happened', 'Happened'], ['lineage', 'Lineage']];
const DET_PILES = [['yours', 'For you', '●'], ['working', 'Going on', '▶'], ['waiting', 'Waiting', '…'], ['finished', 'Maybe done', '✓'], ['old', 'Waiting', '…']];
// Where a piece of open work stands, in the four states the operator sees: for you, going on, waiting, maybe done. Work nobody has taken (no
// owner, or only the operator by default and nobody asked) is ordinary work waiting for somebody: it stands under waiting with `nobody`
// set, and the row says "nobody yet" where a name would stand. What a program wrote is `hidden`: it is no work of the operator's, it is a notice.
function detWorkState(item) {
  if (item && item.automatic) return { state: '', nobody: false, hidden: true };
  var pile = item && item.pile;
  if (pile === 'old' || (pile === 'yours' && item.default_owner)) return { state: 'waiting', nobody: true, hidden: false };
  return { state: pile === 'yours' || pile === 'working' || pile === 'waiting' || pile === 'finished' ? pile : 'working', nobody: false, hidden: false };
}
// scope: {kind: global|project|agent, id, name}. base: the scope of what is open
// beside the pane (scope may be a level above it). sel: the open row's key.
// data: what was read, by filter. said: what the last act answered. text: full text of a row, by key.
const DET = { scope: null, filter: '', pile: '', q: '', sort: 'age', size: 12, sel: null, base: null, data: {}, said: null, busy: false,
  drafts: {}, text: {}, turn: 0, error: '', filed: false, last: null };

// ── One list of what waits for the operator ─────────────────────────────────
// The card in the middle, the Work tab here and the marks beside the agents all come from GET /needs. Whoever reads it
// hands the answer to all of them, so no two places count from two different moments. An answer that was asked for before
// the one on show is dropped.
const NEEDS = { asked: 0, shown: 0 };
async function needsRead() {
  var turn = ++NEEDS.asked, got = await detGet('/needs');
  if (turn < NEEDS.shown) return got;
  NEEDS.shown = turn;
  DET.data = DET.data || {}; DET.data.needs = got.items || []; DET.data.putOff = got.put_off || [];
  if (typeof CREW !== 'undefined') CREW.needs = { count: got.needs_you, flags: got.flags || {} };
  if (typeof crewNeedsShare === 'function') crewNeedsShare(got.needs_you);   // the number at the foot too
  if (typeof ovTook === 'function') { ovTook(got.items || []); overviewPaint(); }
  if (typeof document !== 'undefined') detPaint();
  return got;
}
// answered or put off on this page a moment ago: gone everywhere at once (overview.js keeps which)
function needsGone(n) { return typeof OV !== 'undefined' && !!OV.gone[n.source + ':' + n.id]; }

// Who is blocked comes first, then questions, then failures, then the rest.
function detRank(n) {
  if (n.source === 'session' || n.label === 'Stopped') return 0;
  if (n.source === 'request' || n.label === 'Needs you') return 1;
  if (n.source === 'failure' || n.source === 'seat') return 2;
  return 3;
}
const DET_MARK = { 0: '■', 1: '?', 2: '!', 3: '●' };
function detNeedsRows(needs, scope, filed) {
  if (typeof sugScoped === 'function') needs = sugScoped(needs, scope);   // the folded rows, for this scope (suggestions.js)
  return (needs || []).filter(function(n) {
    if (!!n.default_owner !== !!filed || needsGone(n)) return false;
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
  rows.sort(function(a, b) { return (f === 'needs' ? a.rank - b.rank : f === 'work' ? pile(a) - pile(b) : 0) || (f === 'work' ? (active(a) < active(b) ? 1 : active(a) > active(b) ? -1 : 0) : by(a, b)); });
  return rows;
}
// ── Words ───────────────────────────────────────────────────────────────────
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
function detGroupsOf(scope) { return DET_GROUPS.filter(function(g) { return g[0] !== 'lineage' || scope.kind === 'agent'; }); }
// the tab an address names (old names land on the tab that holds them now)
function detGroupOf(f) { return typeof sideTabOf === 'function' ? sideTabOf(f) : f || ''; }
// A path named in the chat opens in the middle, over the chat (files.js): text with line numbers (the named line in
// view), a picture, or a folder's list. A text file that is not sent yet is shown there too, from the browser's own copy.
function detOpenFile(path, line) { if (typeof fileOpen === 'function' && typeof TALK !== 'undefined' && TALK.job) fileOpen(TALK.job, path, { line: line, from: 'chat' }); }
function detShowText(name, text, size) { if (typeof fileOpen === 'function' && typeof TALK !== 'undefined' && TALK.job) fileOpen(TALK.job, name, { text: String(text), size: size, from: 'chat' }); }
// ── Reading ─────────────────────────────────────────────────────────────────
// Each thing is asked once per change of page: a read of the same address that is under way, or that ended a moment ago, is the answer to a
// second asker too (the pane, the list of agents and the page in the middle all ask for /needs). Anything done on the page empties it.
const DETMEMO = { at: {}, got: {}, ttl: 2500 };
function detForget() { DETMEMO.at = {}; DETMEMO.got = {}; }
function detGet(path) {
  var now = Date.now(), hit = DETMEMO.got[path];
  if (hit && now - DETMEMO.at[path] < DETMEMO.ttl) return hit;
  var p = detRead(path); DETMEMO.at[path] = now; DETMEMO.got[path] = p;
  p.then(null, function() { if (DETMEMO.got[path] === p) { delete DETMEMO.got[path]; delete DETMEMO.at[path]; } });
  return p;
}
async function detRead(path) {
  // one helper reads for the whole console: a dropped network is tried again quietly, and the last good answer stands in
  if (typeof netJson === 'function') return netJson(path);
  var res = await fetch(path), out = null;
  try { out = await res.json(); } catch (e) { /* not JSON */ }
  if (!res.ok || !out) throw Object.assign(new Error((out && typeof out.detail === 'string' && out.detail) || (typeof homeFailWords === 'function' ? homeFailWords(res.status) : 'The console did not accept that. Try again.')), { status: res.status });
  return out;
}
function detProjectQuery(sc) { return sc.kind === 'project' ? 'project=' + encodeURIComponent(sc.id) : sc.kind === 'agent' ? 'who=' + encodeURIComponent(sc.name || sc.id) : ''; }
// Each answer is drawn when it arrives, so a slow one never holds the others back.
// What the console says when it cannot read, in plain words where it is a case that is nothing to fix
function detPlainError(message) {
  var m = /no agent named '([^']+)'/.exec(String(message || ''));
  return m ? m[1] + ' has no seat yet, so there is no work, mail or history of its to show here.' : '';
}
// quiet: the refresh every few seconds. It reads what the open tab shows; the other tabs' lists (their numbers) every fourth
// time, and what needs you is read with the list of agents anyway. A tab that is opened is read at once (sideGo).
async function detLoad(quiet) {
  var sc = DET.scope; if (!sc) return;
  // an agent whose name is not known yet: its lists are asked for by name, so they wait for the first reading of Home (detBaseWait)
  if (sc.kind === 'agent' && sc.name === sc.id && typeof HOME_DATA !== 'undefined' && !HOME_DATA && typeof homeLoad === 'function') return;
  if (quiet !== true && DET.whole) detForget();   // asked for again after something was done: nothing held back stands in
  var turn = ++DET.turn, tab = typeof sideTab === 'function' ? sideTab(DET) : 'work';
  // a whole reading that is overtaken by a quiet one is owed: the quiet one is then a whole one
  // only the open tab reads its list; the number on the Messages tab comes from one read of its own, the number on Work from /needs
  var whole = quiet !== true || !DET.whole || !!DET.due, beat = !whole && (DET.beat = (DET.beat || 0) + 1) % 4 === 0, all = whole || beat, on = function(t) { return tab === t || (t === 'work' && tab === 'history'); }, talks = typeof sideConvos === 'function' && sideConvos();
  var count = all && (!DET.data || !DET.data.counted || beat);   // the Messages number, read again every fourth time
  if (all) DET.due = true;
  var q = detProjectQuery(sc), failed = null, paths = [];
  // counted from nought each time (a reading that was overtaken never reports back), and only until
  // everything was read once: a quiet refresh says nothing
  var first = !DET.whole; DET.pending = 0;
  var one = function(path, put, read) {
    paths.push(path); if (first) DET.pending++;
    return (read || detGet)(path).then(function(got) { if (turn === DET.turn) { put(got); DET.loaded = true; } },
      function(e) { if (turn === DET.turn) failed = failed || e; }).then(function() { if (turn === DET.turn) { if (first) DET.pending--; detPaint(); } });
  };
  DET.data = DET.data || {};
  // A list is read through the page-keeper (held.js): what was read for this address before stands at once (without what only
  // the moment could say, such as what waits for you), then the fresh answer is drawn, and only when it is another one. Never an
  // older answer over a newer one: a held copy is drawn only where nothing stands yet, and nothing of a reading that was overtaken.
  var held = function(path, key, put) {
    return one(path, put, function(p) {
      if (typeof heldRead !== 'function') return detGet(p);
      return heldRead(p, function(got, old) {
        if (turn !== DET.turn || (old && DET.data[key])) return;
        put(got); DET.loaded = true; detPaint();
      }).then(function(got) { return got === undefined ? DET.data[key] : got; });
    });
  };
  await Promise.all([
    all ? one('/needs', function() { /* needsRead has handed it out */ }, needsRead) : null,
    !on('work') ? null : held('/work?limit=500' + (q ? '&' + q : ''), 'work', function(g) { DET.data.work = g; }),
    talks || !(tab === 'mail' || count) ? null : held('/messages?which=mine&limit=100' + (sc.kind === 'project' ? '&project=' + encodeURIComponent(sc.id) : ''), 'mail', function(g) { DET.data.mail = g; }),
    (on('mail') || count) && typeof convosLoad === 'function' ? convosLoad(sc).then(function() { if (turn === DET.turn) detPaint(); }, function(e) { if (turn === DET.turn) failed = failed || e; }) : null,
    !on('history') ? null : one('/needs/since' + (DET.since ? '?since=' + encodeURIComponent(DET.since) : ''), function(g) { DET.data.since = g; }),
  ]);
  if (turn !== DET.turn) return;
  DET.old = typeof netOld === 'function' && paths.some(function(u) { return netOld(u); });
  if (failed) {
    // it tries again by itself, with a growing pause, and says so in one quiet line
    var wait = Math.min(10, 2 * Math.pow(2, DET.tries || 0)); DET.tries = (DET.tries || 0) + 1;
    DET.error = detPlainError((failed && failed.message) || 'It could not be read.') || ((failed && failed.message) || 'It could not be read.').replace(/Failed to fetch/i, 'The console did not answer').replace(/\.?$/, '.') + ' Trying again in ' + wait + ' s.'; DET.loaded = true;
    clearTimeout(DET.retryTimer); DET.retryTimer = setTimeout(function() { if (DET.scope) detLoad(); }, wait * 1000);
    detPaint(); return;
  }
  DET.error = ''; DET.tries = 0; DET.whole = true; DET.due = false; DET.data.counted = true; clearTimeout(DET.retryTimer);
  if (on('history') || !DET.data.lineage) DET.data.lineage = await detLineage(sc);
  if (turn !== DET.turn) return;
  if (DET.want) { var w = DET.want; DET.want = null; detWant(w); if (w.i) return; }
  detPaint();
}
// Go to the tab and the entry an address names. A letter is read by the mail page.
function detWant(w) {
  DET.filter = detGroupOf(w.f || detGroupOfKey(w.i)); DET.sel = null;
  if (/^m:\d+$/.test(w.i || '')) { DET.filter = 'mail'; DET.sel = w.i; detPaint(true); }
  else if (w.i) detOpenRow(w.i); else detPaint(true);
}
// The generations of the agent's seat (agent scope only), newest first, twenty to a page.
function detSeatOf(sc) {
  if (typeof talkIsSeat === 'function' && talkIsSeat(sc.id)) return sc.id;   // an agent that does not run: its seat is its own id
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
  DET.sel = key; DET.said = null; DET.giving = null; DET.laterFor = null; detPaint(true);
  if (typeof talkAddressPush === 'function') talkAddressPush();
  var r = detCurrent(); if (!r) return;
  if (r.kind === 'lineage' || r.kind === 'start') return;
  try {
    if (r.kind === 'needs') DET.text[key] = { text: (await detGet('/needs/item?source=' + encodeURIComponent(r.raw.source) + '&id=' + encodeURIComponent(r.raw.id))).text || r.raw.text || r.title };
    else if (r.kind === 'work') DET.text[key] = { text: (await detGet('/needs/item?source=thread&id=' + encodeURIComponent(r.raw.id))).text || r.title };
    else if (r.kind === 'command') { var c = await detGet('/sessions/' + encodeURIComponent(r.raw.job) + '/shells/' + encodeURIComponent(r.raw.id)); DET.text[key] = { text: c.text }; }
    else if (r.kind === 'helper') { var h = await detGet('/sessions/' + encodeURIComponent(r.raw.job) + '/conversation?limit=20&helper=' + encodeURIComponent(r.raw.id)); DET.text[key] = { text: (h.items || []).filter(function(i) { return i.who !== 'tool'; }).map(function(i) { return i.text; }).join('\n\n') }; }
  } catch (e) { DET.text[key] = { error: (e && e.message) || 'It could not be read.', text: '' }; }
  if (DET.sel === key) detPaint();
}
function detCtx() { return { live: typeof CREW !== 'undefined' ? CREW.live : null, sessions: typeof HOME_DATA !== 'undefined' && HOME_DATA ? HOME_DATA.sessions || [] : [], startable: typeof HOME_DATA !== 'undefined' && HOME_DATA ? HOME_DATA.startable || [] : [], unlisted: typeof HOME_DATA !== 'undefined' && !!HOME_DATA && HOME_DATA.startable === null }; }
// the group a row belongs to, from its key; the overview has no filter of its own
function detGroupOfKey(key) { return { n: 'needs', w: 'work', m: 'mail', c: 'running', h: 'happened', l: 'lineage' }[String(key || '').charAt(0)] || ''; }
function detRowsHere() { return typeof sideList === 'function' ? sideList(DET, detCtx()) : detRowsFor(Object.assign({}, DET, { filter: detGroupOfKey(DET.sel) }), detCtx()); }
function detCurrent() { return typeof sideCurrent === 'function' ? sideCurrent(DET, detCtx()) : detRowsHere().find(function(r) { return r.key === DET.sel; }) || null; }

// ── Acting ──────────────────────────────────────────────────────────────────
// One request at a time. Whatever the server says is shown; the typed answer stays on a failure.
async function detAct(act, extra) {
  var r = detCurrent(); if (!r || DET.busy) return;
  extra = extra || {};
  var src = r.kind === 'needs' ? r.raw.source : 'thread', id = r.raw.id, quick = extra.quick; delete extra.quick;
  var before = detRowsHere(), at = before.findIndex(function(x) { return x.key === r.key; });
  DET.busy = true; DET.said = null; if (quick) DET.sel = null; detPaint(true);
  var out;
  if (act === 'tell') out = await homePost('/home/send', { session: extra.session, text: 'About "' + String(r.title).slice(0, 140) + '": ' + extra.text });
  else if (act === 'answer' && src === 'session') out = await homePost('/home/send', { session: r.raw.session || id, text: extra.text });
  else if (act === 'answer' && src === 'request') out = await homePost('/home/answer', { request: Number(id), text: extra.text });
  else out = await homePost('/work/act', Object.assign({ ids: [id], act: act }, extra));
  DET.busy = false;
  var ok = out && (out.ok === true || (Array.isArray(out.done) && out.done.indexOf(id) >= 0));
  var why = ((out && out.failed || [])[0] || {}).why || (out && out.detail) || 'It was refused.';
  var said = ok ? { ok: true, text: { close: 'Done.', keep: 'Kept.', give: 'Given.', answer: 'Answered.', tell: 'Sent.', reopen: 'Open again.' }[act] || 'Done.', undo: act === 'close' ? id : null } : { ok: false, text: why };
  if (ok) {
    delete DET.drafts[r.key]; DET.giving = null;
    if (act !== 'tell') await detLoad();
    // after an answer the next one is open, so what waits can be gone through one by one
    if (!quick && act !== 'reopen' && act !== 'keep' && act !== 'tell') { var after = detRowsHere(), next = after[Math.min(Math.max(0, at), after.length - 1)]; if (next && next.kind === r.kind && next.pile === r.pile) await detOpenRow(next.key); else DET.sel = null; }
    if (typeof crewTick === 'function') { CREW.countedAt = 0; crewTick(); }
  }
  DET.said = said; detPaint(true);
}

// ── Ways in from the rest of the console ────────────────────────────────────
// Global's Details on the Mail filter (with one exchange read, if given), and on its Work, which starts with what waits for the operator.
function openMail(id) { return typeof openDetails === 'function' ? openDetails('global', 'mail', id != null ? 'm:' + id : null) : undefined; }
// On a phone that is the page itself, which asks one question at a time.
function openNeeds() {
  if (typeof matchMedia === 'function' && matchMedia('(max-width: 720px)').matches && typeof overviewPaint === 'function') return openAddress({ open: 'global', v: 'chat' });
  return typeof openDetails === 'function' ? openDetails('global', 'work', null) : undefined;
}

// ── Page ────────────────────────────────────────────────────────────────────
function detHost() { return typeof document !== 'undefined' ? document.getElementById('det-host') : null; }
function detPaint(force) { if (detBaseKnown()) { detLoad(); return; } var host = detHost(); if (host && DET.scope && typeof sidePaint === 'function') sidePaint(host, force); }
// Another level or another place: nothing of the one before is shown for it.
// What was read for a place a moment ago is shown at once when one comes back to it, and read again quietly.
// What was read for a place before is held by the page-keeper (held.js), by address: nothing is copied here.
function detPlace(scope) { return scope ? scope.kind + ':' + (scope.id || '') : ''; }
function detReset(scope) {
  DET.scope = scope;
  Object.assign(DET, { data: {}, pending: 0, whole: false, old: false, sel: null, said: null, giving: null, laterFor: null, moreOpen: null, error: '', loaded: false, filed: false, filter: '' });
}
// An agent opened before the list of agents was read has no name or project yet: they are filled in when the list is there.
function detBaseKnown() {
  var b = DET.base; if (!b || b.kind !== 'agent' || b.project || typeof HOME_DATA === 'undefined' || !HOME_DATA) return false;
  var row = (HOME_DATA.sessions || []).find(function(s) { return s.id === b.id; }); if (!row) return false;
  var renamed = b.name !== row.name; b.name = row.name; b.project = row.project || null; return renamed;
}
// the name is waited for a quarter of a second at a time, not until the next quiet refresh
function detBaseWait() {
  clearTimeout(DET.baseTimer); var b = DET.base; if (!b || b.kind !== 'agent' || b.project) return;
  DET.baseTimer = setTimeout(function() { if (DET.base !== b) return; if (detBaseKnown() || (!DET.whole && typeof HOME_DATA !== 'undefined' && HOME_DATA)) detLoad(); else if (typeof HOME_DATA === 'undefined' || !HOME_DATA) detBaseWait(); }, 250);
}
// What is open beside the pane: global, a project or an agent. The pane starts at that level.
function detScope(kind, id, name) {
  DET.base = { kind: kind, id: id, name: name || id, project: null }; detBaseKnown(); detBaseWait();
  if (typeof SIDE !== 'undefined') { SIDE.part = {}; SIDE.person = null; }
  detReset(DET.base); detPaint(true); detLoad();
}
function detClick(e) {
  var t = e.target.closest && e.target.closest('#det-host [data-det-open], #det-host [data-det-bring], #det-host [data-det-later], #det-host [data-det-act], #det-host [data-det-retry], #det-host [data-det-undo], #det-host [data-det-copy]');
  if (!t) return;
  var d = t.dataset;
  if (d.detOpen != null) detOpenRow(d.detOpen);
  else if (d.detBring) { homePost('/needs/later/undo', { keys: [d.detBring] }).then(function(o) { DET.said = { ok: !!(o && o.done && o.done.length), text: o && o.done && o.done.length ? 'It is back on the list.' : ((o && o.failed || [])[0] || {}).why || (o && o.detail) || 'It could not be brought back.' }; detLoad(); }); }
  else if (d.detLater) { detLater(d.detLater); }
  else if (t.hasAttribute('data-det-retry')) { DET.loaded = false; detPaint(true); detLoad(); }
  else if (t.hasAttribute('data-det-undo')) { var later = DET.said && DET.said.later; if (later) { homePost('/needs/later/undo', { keys: [later] }).then(function() { DET.said = { ok: true, text: 'It is back on the list.' }; detLoad(); }); return; } var id = DET.said && DET.said.undo; if (id) { DET.busy = true; homePost('/work/act', { ids: [id], act: 'reopen' }).then(function() { DET.busy = false; DET.said = { ok: true, text: 'Open again.' }; detLoad(); }); } }
  else if (d.detCopy) { try { navigator.clipboard.writeText(d.detCopy); t.textContent = 'Copied'; } catch (x) { t.textContent = d.detCopy; } }
  else if (d.detAct) {
    var a = d.detAct, r = detCurrent();
    if (a === 'later') { DET.laterFor = DET.laterFor === DET.sel ? null : DET.sel; detPaint(true); }
    else if (a === 'decide') { if (t.dataset.refused) return; detDecide(); }
    else if (a === 'give') { DET.giving = DET.sel; detPaint(true); var gi = document.querySelector('[data-det-giveto]'); if (gi) gi.focus(); }
    else if (a === 'give-go') { if ((DET.giveTo || '').trim()) detAct('give', { to: DET.giveTo.trim() }); }
    else if (a === 'merge' && r) detMergeWith(r);
    else if (a === 'conversation' && r && typeof openConversation === 'function') openConversation(r.raw.session);
    else detAct(a, {});
  }
}
// "Merge with yours": the most alike of the other open threads here, to read the plan with.
function detMergeWith(r) {
  var words = function(t) { return String(t).toLowerCase().match(/[a-z0-9]{4,}/g) || []; }, mine = new Set(words(r.title));
  var pool = detRowsFor(Object.assign({}, DET, { filter: 'work' }), detCtx()).filter(function(x) { return x.key !== r.key && x.kind === 'work'; });
  if (!pool.length || typeof mergeOpen !== 'function') { DET.said = { ok: false, text: 'There is no other open piece of work here to join it with.' }; detPaint(true); return; }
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
// Mail tells Details which exchange is being read, so the address (i=m:<id>) follows it.
function detMailOpened(id) { DET.sel = id ? 'm:' + id : null; if (!id) setTimeout(function() { detPaint(true); }, 0); if (typeof talkAddressPush === 'function') talkAddressPush(); }
function detMountMail() {
  var host = document.getElementById('det-mail'); if (!host || typeof OsirisMail === 'undefined') return;
  OsirisMail.mount(host, { scope: DET.scope, open: /^m:\d+$/.test(DET.sel || '') ? DET.sel : null, onOpen: detMailOpened });
}
function detKeys(e) {
  var host = detHost(); if (!host || !host.contains(e.target)) return;
  var rows = Array.from(host.querySelectorAll('.sd-list .sd-open[data-det-open], .sd-list .sd-open[data-side-person]'));
  if (e.target.matches('textarea, input[type=text], input[type=search]')) {
    if (e.key === 'Escape') { e.target.blur(); if (DET.giving) { DET.giving = null; detPaint(true); } }
    return;
  }
  var at = rows.indexOf(document.activeElement) >= 0 ? rows.indexOf(document.activeElement) : -1;
  if (e.key === 'ArrowDown' && rows.length) { e.preventDefault(); rows[Math.min(rows.length - 1, at + 1)].focus(); }
  else if (e.key === 'ArrowUp' && rows.length) { e.preventDefault(); rows[Math.max(0, at - 1)].focus(); }
  else if (e.key === 'Enter' && document.activeElement && document.activeElement.dataset.detOpen != null) { /* the button's own click opens it */ }
  else if (e.key === 'a' && DET.sel && !e.ctrlKey && !e.metaKey) { e.preventDefault(); var ta = document.getElementById('det-answer'); if (ta) ta.focus(); }
  else if (e.key === 'Escape') { if (DET.sel) { DET.sel = null; detPaint(true); } }
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', detClick);
  if (typeof netWake === 'function') netWake(function() { if (DET.scope && detHost()) detLoad(); });
  document.addEventListener('keydown', detKeys);
  document.addEventListener('input', function(e) {
    var t = e.target; if (!t.closest || !t.closest('#det-host')) return;
    if (t.dataset.detDraft) DET.drafts[t.dataset.detDraft] = t.value;
    else if (t.hasAttribute('data-det-giveto')) DET.giveTo = t.value;
  });
  document.addEventListener('submit', function(e) {
    if (!e.target.matches || !e.target.matches('[data-det-form]')) return;
    e.preventDefault(); var r = detCurrent(), text = (DET.drafts[DET.sel] || '').trim();
    if (r && text) detAct(e.target.dataset.tell ? 'tell' : 'answer', e.target.dataset.tell ? { text: text, session: e.target.dataset.tell } : { text: text });
  });
  setInterval(function() { if (!document.hidden && DET.scope && detHost()) detLoad(true); }, 8000);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { detReset, detForget, DETMEMO, detWorkState, NEEDS, needsRead, detPlainError, openMail, openNeeds, detLoad, detRowsFor, detRank, DET, DET_GROUPS, DET_PILES, detGroupOf, detGroupOfKey, detGroupsOf, detCurrent, detOneRowEach, detShortAgo, detWho, detReset, detScope };
