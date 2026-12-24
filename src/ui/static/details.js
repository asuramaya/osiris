/* Details: one view with three scopes (everything, one project, one agent) beside or instead of a
 * conversation. The same rows, filters, sort, pages, lower part and acts in every scope. A row is a
 * thing that needs the operator, an open thread, a mail exchange, a helper, a command, or what
 * happened since the last look. Selecting one shows its whole text below the list, and its acts
 * once. It reads GET /needs, /needs/item, /needs/since, /work, /messages and what Conversations
 * already holds for helpers and commands; it acts through the routes those pages already use. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homeAgo, homePost } = require('./home.js');
}
const DET_FILTERS = [['needs', 'Needs you'], ['work', 'Work'], ['mail', 'Mail'], ['helpers', 'Helpers'], ['commands', 'Commands'], ['happened', 'Happened']];
const DET_PILES = [['yours', 'Needs you', '●'], ['working', 'Being worked on', '▶'], ['waiting', 'Waiting for someone', '…'], ['finished', 'Check if done', '✓'], ['old', 'Old, nobody owns it', '○']];
const DET_SORTS = [['age', 'Oldest first'], ['new', 'Newest first'], ['title', 'By title']];
const DET_KEY = 'osiris.details';
// scope: {kind: global|project|agent, id, name}. sel: the open row's key. ticked: rows ticked for one act.
// data: what was read, by filter. said: what the last act answered. text: full text of a row, by key.
const DET = { scope: null, filter: 'needs', pile: '', q: '', sort: 'age', page: 0, size: 12, sel: null, ticked: new Set(), data: {}, said: null, busy: false,
  drafts: {}, text: {}, turn: 0, error: '', filed: false, last: null };

// ── Rows ────────────────────────────────────────────────────────────────────
function detIso(v) { return v ? String(v) : ''; }
// Who is blocked comes first, then questions, then failures, then the rest.
function detRank(n) {
  if (n.source === 'session' || n.label === 'Stopped') return 0;
  if (n.source === 'request' || n.label === 'Waiting on you') return 1;
  if (n.source === 'failure' || n.source === 'seat') return 2;
  return 3;
}
const DET_MARK = { 0: '■', 1: '?', 2: '!', 3: '●' };
function detNeedsRows(needs, scope, filed) {
  return (needs || []).filter(function(n) {
    if (!!n.default_owner !== !!filed) return false;
    if (scope.kind === 'project') return n.project === scope.id;
    if (scope.kind === 'agent') return n.session === scope.id || n.id === scope.id || String(n.who || '').toLowerCase() === String(scope.name || '').toLowerCase();
    return true;
  }).map(function(n) {
    return { key: 'n:' + n.source + ':' + n.id, kind: 'needs', title: n.title, who: n.who, project: n.project, at: n.since, mark: DET_MARK[detRank(n)], rank: detRank(n), raw: n };
  });
}
function detWorkRows(work) {
  var mark = {}; DET_PILES.forEach(function(p) { mark[p[0]] = p[2]; });
  return ((work && work.items) || []).map(function(i) {
    return { key: 'w:' + i.id, kind: 'work', title: i.title, who: i.who, project: i.project, at: i.opened, touched: i.touched, pile: i.pile, mark: mark[i.pile] || '●', raw: i };
  });
}
function detMailRows(mail, scope) {
  return ((mail && mail.items) || []).filter(function(m) {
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
      rows.push({ key: 'c:' + job + ':' + c.id, kind: kind === 'shell' ? 'command' : 'helper', title: c.name, who: s.name, project: s.project, at: c.at || null, mark: c.running ? '▶' : '✓', running: !!c.running, raw: Object.assign({ job: job }, c) });
    });
  });
  return rows.sort(function(a, b) { return (b.running ? 1 : 0) - (a.running ? 1 : 0); });
}
function detHappenedRows(since, scope) {
  var rows = [];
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
  var rows = f === 'needs' ? detNeedsRows(st.data.needs, sc, st.filed) : f === 'work' ? detWorkRows(st.data.work) : f === 'mail' ? detMailRows(st.data.mail, sc)
    : f === 'lineage' ? (typeof lineageRows === 'function' ? lineageRows(st.data.lineage) : [])
    : f === 'helpers' ? detChildRows(ctx.live, ctx.sessions, sc, 'helper') : f === 'commands' ? detChildRows(ctx.live, ctx.sessions, sc, 'shell') : detHappenedRows(st.data.since, sc);
  if (f === 'work' && st.pile) rows = rows.filter(function(r) { return r.pile === st.pile; });
  var q = st.q.trim().toLowerCase();
  if (q) rows = rows.filter(function(r) { return [r.title, r.who, r.project].join(' ').toLowerCase().indexOf(q) >= 0; });
  if (f === 'lineage') return rows;
  var by = function(a, b) { return String(a.at || '') < String(b.at || '') ? -1 : 1; };
  if (st.sort === 'new') rows.sort(function(a, b) { return -by(a, b); });
  else if (st.sort === 'title') rows.sort(function(a, b) { return a.title < b.title ? -1 : 1; });
  else rows.sort(function(a, b) { return (f === 'needs' ? a.rank - b.rank : 0) || by(a, b); });
  return rows;
}
// the filters of this scope: Lineage stands beside the others in the agent scope only
function detFiltersOf(scope) {
  var extra = typeof lineageFilterFor === 'function' ? lineageFilterFor(scope) : null;
  return extra ? DET_FILTERS.concat([extra]) : DET_FILTERS;
}
function detCounts(st, ctx) {
  var sc = st.scope || { kind: 'global' }, own = function(f) { return detRowsFor(Object.assign({}, st, { filter: f, pile: '', q: '', filed: false }), ctx).length; };
  var out = {}; detFiltersOf(sc).forEach(function(f) { out[f[0]] = own(f[0]); });
  return out;
}

// ── Drawing ─────────────────────────────────────────────────────────────────
function detAgo(iso, now) { return iso ? homeAgo(iso, now) : ''; }
function detRowHtml(r, st, now) {
  var on = st.sel === r.key, tick = st.ticked.has(r.key), canTick = r.kind === 'work' || (r.kind === 'needs' && r.raw.source === 'thread');
  var sk = st.scope && st.scope.kind, who = r.kind === 'needs' || r.kind === 'work' ? r.who : '';
  // global names the project and the agent, a project its agent, an agent neither
  var where = sk === 'global' ? [r.project, who] : sk === 'project' ? [who] : [];
  return '<li class="det-row' + (on ? ' on' : '') + '" role="option" aria-selected="' + on + '" data-key="' + homeText(r.key) + '">' +
    (canTick ? '<input type="checkbox" class="det-tick" data-det-tick="' + homeText(r.key) + '"' + (tick ? ' checked' : '') + ' aria-label="Select this one">' : '<span class="det-tick-gap"></span>') +
    '<button type="button" class="det-open" data-det-open="' + homeText(r.key) + '"><span class="det-mark" aria-hidden="true">' + r.mark + '</span>' +
    '<span class="det-title">' + homeText(r.title) + '</span>' +
    '<span class="det-who">' + homeText(where.filter(function(x, i, a) { return x && a.indexOf(x) === i; }).join(' · ')) + '</span>' +
    '<span class="det-ago">' + homeText(detAgo(r.at, now)) + '</span></button></li>';
}
function detFiltersHtml(st, counts) {
  return '<div class="det-filters" role="tablist" aria-label="What to list">' + detFiltersOf(st.scope).map(function(f) {
    var on = st.filter === f[0];
    return '<button type="button" role="tab" class="det-filter' + (on ? ' on' : '') + '" aria-selected="' + on + '" data-det-filter="' + f[0] + '">' + f[1] + ' <span class="det-n">' + (counts[f[0]] == null ? '' : counts[f[0]]) + '</span></button>';
  }).join('') + '</div>' +
    (st.filter === 'needs' ? '<label class="det-filed"><input type="checkbox" data-det-filed' + (st.filed ? ' checked' : '') + '> Filed under you</label>' : '') +
    (st.filter === 'work' ? '<div class="det-piles" role="group" aria-label="Piles"><button type="button" class="det-pile' + (st.pile ? '' : ' on') + '" data-det-pile="" aria-pressed="' + !st.pile + '">All</button>' + DET_PILES.map(function(p) {
      return '<button type="button" class="det-pile' + (st.pile === p[0] ? ' on' : '') + '" data-det-pile="' + p[0] + '" aria-pressed="' + (st.pile === p[0]) + '"><span aria-hidden="true">' + p[2] + '</span> ' + p[1] + '</button>';
    }).join('') + '</div>' : '');
}
function detBarHtml(st) {
  return '<div class="det-bar"><label class="det-find"><span class="det-sr">Find in this list</span><input type="search" data-det-find placeholder="Find" value="' + homeText(st.q) + '" autocomplete="off"></label>' +
    '<button type="button" class="home-act" data-det-sort title="Change the order">' + homeText((DET_SORTS.find(function(s) { return s[0] === st.sort; }) || DET_SORTS[0])[1]) + '</button></div>';
}
function detPageHtml(total, st) {
  var from = total ? st.page * st.size + 1 : 0, to = Math.min(total, (st.page + 1) * st.size);
  return '<div class="det-pages"><span aria-live="polite">' + from + ' to ' + to + ' of ' + total + '</span>' +
    '<button type="button" class="home-act" data-det-page="-1"' + (st.page <= 0 ? ' disabled' : '') + '>Previous</button><button type="button" class="home-act" data-det-page="1"' + (to >= total ? ' disabled' : '') + '>Next</button></div>';
}
// the open row: its whole text, and its acts once
function detActsHtml(r, st) {
  var can = r.kind === 'needs' ? (r.raw.acts || []) : r.kind === 'work' ? (r.raw.can || []) : [], off = st.busy ? ' disabled' : '', out = [];
  var b = function(act, words, tip) { return '<button type="button" class="home-act" data-det-act="' + act + '" title="' + homeText(tip) + '"' + off + '>' + words + '</button>'; };
  var thread = (r.kind === 'work') || (r.kind === 'needs' && r.raw.source === 'thread');
  if (can.indexOf('answer') >= 0 || (r.kind === 'needs' && (r.raw.source === 'session' || r.raw.source === 'request'))) out.push(b('answer', 'Answer', 'Write your answer below'));
  if (thread && can.indexOf('close') >= 0) out.push(b('close', 'Close', 'Mark this as done'));
  if (thread && can.indexOf('keep') >= 0) out.push(b('keep', 'Keep open', 'It still matters: count it as touched today'));
  if (thread && can.indexOf('give') >= 0) out.push(b('give', 'Give to…', 'Hand it to someone else'));
  if (thread) out.push(b('merge', 'Merge with yours…', 'See what merging it with another thread would do before anything happens'));
  if (thread && can.indexOf('reopen') >= 0 && can.indexOf('close') < 0) out.push(b('reopen', 'Reopen', 'Open it again'));
  if (r.kind === 'needs' && r.raw.session) out.push('<button type="button" class="home-act" data-det-act="conversation">Open conversation</button>');
  if (r.kind === 'mail') out.push('<button type="button" class="home-act" data-det-act="mail">Open in Messages</button>');
  if (r.kind === 'needs' && r.raw.source === 'request' && r.raw.who === 'cron:at_home') out.push('<button type="button" class="home-act" data-hi-backups>Open Backups</button>'); // the request from the at-home steps; homeitems.js opens Backups at them
  if (r.kind === 'needs' && r.raw.command && r.raw.source === 'failure') out.push('<button type="button" class="home-act" data-det-copy="' + homeText(r.raw.command) + '">Copy command</button>');
  return out.join(' ');
}
function detLowerHtml(r, st) {
  if (r && r.kind === 'lineage' && typeof lineageLower === 'function') return lineageLower(r, st.data.lineage, Date.now());
  if (!r) return '<p class="home-quiet">Pick one to read all of it.</p>';
  if (r.kind === 'helper' || r.kind === 'command') {
    var o = st.text[r.key]; return '<h3 class="det-h">' + homeText(r.title) + '</h3>' + (o == null ? '<p class="home-quiet" role="status">Loading…</p>' : o.error ? '<p class="home-result bad" role="alert">' + homeText(o.error) + '</p>' : '<pre class="det-out" tabindex="0">' + homeText(o.text || 'Nothing printed yet.') + '</pre>');
  }
  var t = st.text[r.key], body = t == null ? (r.raw.text || r.title) : t.error ? t.error : t.text;
  var give = st.giving === r.key ? '<label class="det-give">Give to <input type="text" data-det-giveto value="' + homeText(st.giveTo || '') + '" autocomplete="off"></label> <button type="button" class="home-act" data-det-act="give-go">Give</button> ' : '';
  var ans = st.answering === r.key ? '<form class="det-form" data-det-form><label for="det-answer">Your answer</label><textarea id="det-answer" class="home-text" rows="3" data-det-draft="' + homeText(r.key) + '"' + (st.busy ? ' readonly' : '') + '>' + homeText(st.drafts[r.key] || '') + '</textarea><div class="home-formrow"><button type="submit" class="home-act"' + (st.busy ? ' disabled aria-busy="true"' : '') + '>Send answer</button></div></form>' : '';
  return '<h3 class="det-h">' + homeText(r.title) + '</h3><div class="det-meta">' + homeText([r.project, r.who, r.at ? detAgo(r.at, Date.now()) : ''].filter(Boolean).join(' · ')) + '</div>' +
    '<div class="det-text">' + homeText(body) + '</div><div class="det-acts">' + detActsHtml(r, st) + '</div>' + give + ans +
    (st.said ? '<div class="home-result ' + (st.said.ok ? 'ok' : 'bad') + '" role="' + (st.said.ok ? 'status' : 'alert') + '">' + homeText(st.said.text) + (st.said.undo ? ' <button type="button" class="home-act" data-det-undo>Undo</button>' : '') + '</div>' : '') +
    '<div id="det-merge">' + (typeof mergeHtmlFor === 'function' ? mergeHtmlFor('det-merge') : '') + '</div>';
}
function detTickBarHtml(st) {
  var n = st.ticked.size; if (!n) return '';
  return '<div class="det-tickbar"><span aria-live="polite">' + n + (n === 1 ? ' ticked' : ' ticked') + '</span>' +
    ['close', 'keep'].map(function(a) { return '<button type="button" class="home-act" data-det-bulk="' + a + '">' + (a === 'close' ? 'Close' : 'Keep open') + ' ' + n + '</button>'; }).join('') +
    '<button type="button" class="home-act" data-det-bulk="none">Clear</button></div>';
}
function detHtml(st, ctx, now) {
  var counts = detCounts(st, ctx), rows = detRowsFor(st, ctx), total = rows.length;
  var page = Math.min(st.page, Math.max(0, Math.ceil(total / st.size) - 1)), shown = rows.slice(page * st.size, (page + 1) * st.size);
  var cur = rows.find(function(r) { return r.key === st.sel; });
  var empty = st.error ? '<p class="home-quiet" role="status">' + homeText(st.error) + ' <button type="button" class="home-act" data-det-retry>Try now</button></p>' :
    !st.loaded ? '<p class="home-quiet" role="status">Loading…</p>' : !shown.length ? '<p class="home-quiet">' + (st.q ? 'Nothing here has those words.' : st.filter === 'needs' ? 'Nothing needs you here.' : 'Nothing here.') + '</p>' : '';
  var hi = typeof homeitemsHtml === 'function' ? homeitemsHtml(st, undefined, now) : ''; // homeitems.js: the digest, resume all, the agents not running (global scope)
  // Mail is drawn by mail.js (OsirisMail.draw, in detPaint) where the list would be.
  if (st.filter === 'mail') return '<div class="det">' + hi + detFiltersHtml(st, counts) + '<div id="det-mail" class="det-mailhost"></div></div>';
  return '<div class="det">' + hi + detFiltersHtml(st, counts) + detBarHtml(st) + detTickBarHtml(st) +
    '<ul class="det-list" role="listbox" aria-label="List" tabindex="0">' + shown.map(function(r) { return detRowHtml(r, st, now); }).join('') + '</ul>' + empty +
    detPageHtml(total, Object.assign({}, st, { page: page })) + (st.filter === 'lineage' && typeof lineageFoot === 'function' ? lineageFoot(st.data.lineage) : '') + '<div class="det-lower" aria-live="off">' + detLowerHtml(cur, st) + '</div></div>';
}

// ── Reading ─────────────────────────────────────────────────────────────────
async function detGet(path) {
  var res = await fetch(path), out = null;
  try { out = await res.json(); } catch (e) { /* not JSON */ }
  if (!res.ok || !out) throw new Error((out && typeof out.detail === 'string' && out.detail) || 'The console answered with error ' + res.status + '.');
  return out;
}
function detProjectQuery(sc) { return sc.kind === 'project' ? 'project=' + encodeURIComponent(sc.id) : sc.kind === 'agent' ? 'who=' + encodeURIComponent(sc.name || sc.id) : ''; }
async function detLoad() {
  var turn = ++DET.turn, sc = DET.scope; if (!sc) return;
  try {
    var q = detProjectQuery(sc);
    var got = await Promise.all([detGet('/needs'), detGet('/work?limit=500' + (q ? '&' + q : '')), detGet('/messages?which=mine&limit=100' + (sc.kind === 'project' ? '&project=' + encodeURIComponent(sc.id) : '')),
      detGet('/needs/since' + (DET.since ? '?since=' + encodeURIComponent(DET.since) : ''))]);
    if (turn !== DET.turn) return;
    DET.data = { needs: got[0].items, work: got[1], mail: got[2], since: got[3] }; DET.error = ''; DET.loaded = true;
    DET.data.lineage = await detLineage(sc);
    if (DET.want) { var w = DET.want; DET.want = null; if (w.f) DET.filter = w.f; if (w.i) { DET.sel = w.i; detPaint(); detOpenRow(w.i); return; } }
    DET.tries = 0; clearTimeout(DET.retryTimer);
  } catch (e) {
    if (turn !== DET.turn) return;
    // it tries again by itself, with a growing pause, and says so in one quiet line
    var wait = Math.min(60, 2 * Math.pow(2, DET.tries || 0)); DET.tries = (DET.tries || 0) + 1;
    DET.error = ((e && e.message) || 'It could not be read.').replace(/Failed to fetch/i, 'The console did not answer') + ' Trying again in ' + wait + ' s.'; DET.loaded = true;
    clearTimeout(DET.retryTimer); DET.retryTimer = setTimeout(function() { if (DET.scope) detLoad(); }, wait * 1000);
  }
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
function detCurrent() { return detRowsFor(DET, detCtx()).find(function(r) { return r.key === DET.sel; }) || null; }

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
    var rows = detRowsFor(DET, detCtx()), at = rows.findIndex(function(x) { return x.key === r.key; });
    await detLoad();
    // after an answer the next item is the open one, so a queue can be walked with the keyboard
    if (act !== 'reopen') { var after = detRowsFor(DET, detCtx()); var next = after[Math.min(at, after.length - 1)]; DET.sel = next ? next.key : null; if (DET.sel) detOpenRow(DET.sel); }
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
  if (DET.filter === 'mail' && typeof OsirisMail !== 'undefined' && OsirisMail.keep(DET, force)) return; // mail.js keeps its own drawing
  var was = document.activeElement, typing = was && host.contains(was) && (was.tagName === 'TEXTAREA' || was.tagName === 'INPUT') && was.type !== 'checkbox';
  if (typing && !force && !DET.busy) return; // a half-written answer is never repainted away
  var at = typing ? { id: was.id || null, sel: was.dataset.detFind != null ? 'find' : was.dataset.detGiveto != null ? 'give' : 'answer', from: was.selectionStart } : null;
  var focusKey = was && host.contains(was) && was.dataset ? (was.dataset.detOpen || was.dataset.detTick || was.dataset.detFilter || was.dataset.detPage || was.dataset.detPile) : null;
  var listTop = host.querySelector('.det-list') ? host.querySelector('.det-list').scrollTop : 0;
  var size = detPageSize(host); if (size && size !== DET.size) { DET.size = size; }
  host.innerHTML = detHtml(DET, detCtx(), Date.now());
  if (DET.filter === 'mail' && typeof OsirisMail !== 'undefined') OsirisMail.draw(host, DET);
  var list = host.querySelector('.det-list'); if (list) list.scrollTop = listTop;
  if (at) {
    var back = at.sel === 'find' ? host.querySelector('[data-det-find]') : at.sel === 'give' ? host.querySelector('[data-det-giveto]') : host.querySelector('#det-answer');
    if (back) { back.focus({ preventScroll: true }); try { back.setSelectionRange(at.from, at.from); } catch (e) { /* not text */ } }
  } else if (focusKey) {
    var sel = host.querySelector('[data-det-open="' + CSS.escape(focusKey) + '"], [data-det-tick="' + CSS.escape(focusKey) + '"], [data-det-filter="' + CSS.escape(focusKey) + '"], [data-det-page="' + CSS.escape(focusKey) + '"]');
    if (sel) sel.focus({ preventScroll: true });
  }
}
// The list fits the height it has: the page size follows it.
function detPageSize(host) {
  var h = host.clientHeight; if (!h) return DET.size;
  var rest = 40 + 46 + 36 + 290; // filters, find bar, pager, and room for the lower part
  return Math.max(4, Math.min(30, Math.floor((h - rest) / 38)));
}
// Open a scope: global, a project or an agent. Global opens on what needs you, a project on its work,
// an agent on what needs you if there is any, else its work.
function detScope(kind, id, name) {
  DET.scope = { kind: kind, id: id, name: name || id };
  if (typeof OsirisMail !== 'undefined') OsirisMail.unmount(); // another scope is another mailbox
  Object.assign(DET, { pile: '', q: '', page: 0, sel: null, ticked: new Set(), said: null, answering: null, giving: null, error: '', loaded: false, filed: false });
  DET.filter = kind === 'project' ? 'work' : 'needs';
  detPaint(true); detLoad().then(function() {
    if (kind === 'agent' && !detRowsFor(Object.assign({}, DET, { filter: 'needs' }), detCtx()).length) { DET.filter = 'work'; detPaint(true); }
  });
}
function detClick(e) {
  var more = e.target.closest && e.target.closest('#det-host [data-lineage-more]'); if (more) { detLineageMore(more.dataset.lineageMore); return; }
  var t = e.target.closest && e.target.closest('#det-host [data-det-open], #det-host [data-det-filter], #det-host [data-det-pile], #det-host [data-det-sort], #det-host [data-det-page], #det-host [data-det-act], #det-host [data-det-bulk], #det-host [data-det-retry], #det-host [data-det-undo], #det-host [data-det-copy]');
  if (!t) return;
  var d = t.dataset;
  if (d.detOpen != null) detOpenRow(d.detOpen);
  else if (d.detFilter) { if (typeof OsirisMail !== 'undefined') OsirisMail.unmount(); DET.filter = d.detFilter; DET.page = 0; DET.sel = null; DET.pile = ''; detPaint(true); if (typeof talkAddressPush === 'function') talkAddressPush(); }
  else if (d.detPile != null && t.hasAttribute('data-det-pile')) { DET.pile = d.detPile; DET.page = 0; DET.sel = null; detPaint(true); }
  else if (t.hasAttribute('data-det-sort')) { var i = DET_SORTS.findIndex(function(s) { return s[0] === DET.sort; }); DET.sort = DET_SORTS[(i + 1) % DET_SORTS.length][0]; DET.page = 0; detPaint(true); }
  else if (d.detPage) { DET.page = Math.max(0, DET.page + Number(d.detPage)); detPaint(true); }
  else if (d.detBulk) detBulk(d.detBulk);
  else if (t.hasAttribute('data-det-retry')) { DET.loaded = false; detPaint(true); detLoad(); }
  else if (t.hasAttribute('data-det-undo')) { var id = DET.said && DET.said.undo; if (id) { DET.busy = true; homePost('/work/act', { ids: [id], act: 'reopen' }).then(function() { DET.busy = false; DET.said = { ok: true, text: 'Open again.' }; detLoad(); }); } }
  else if (d.detCopy) { try { navigator.clipboard.writeText(d.detCopy); t.textContent = 'Copied'; } catch (x) { t.textContent = d.detCopy; } }
  else if (d.detAct) {
    var a = d.detAct, r = detCurrent();
    if (a === 'answer') { DET.answering = DET.sel; detPaint(true); var ta = document.getElementById('det-answer'); if (ta) ta.focus(); }
    else if (a === 'give') { DET.giving = DET.sel; detPaint(true); var gi = document.querySelector('[data-det-giveto]'); if (gi) gi.focus(); }
    else if (a === 'give-go') { if ((DET.giveTo || '').trim()) detAct('give', { to: DET.giveTo.trim() }); }
    else if (a === 'merge' && r) detMergeWith(r);
    else if (a === 'conversation' && r && typeof openConversation === 'function') openConversation(r.raw.session);
    else if (a === 'mail' && r && typeof switchSurface === 'function') switchSurface('messages').then(function() { if (typeof openMessage === 'function') openMessage(r.raw.id); });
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
function detKeys(e) {
  var host = detHost(); if (!host || !host.contains(e.target)) return;
  var list = host.querySelector('.det-list'), rows = Array.from(host.querySelectorAll('.det-open'));
  if (e.target.matches('textarea, input[type=text], input[type=search]')) {
    if (e.key === 'Escape') { DET.answering = null; DET.giving = null; detPaint(true); host.querySelector('.det-list').focus(); }
    return;
  }
  var at = rows.indexOf(document.activeElement) >= 0 ? rows.indexOf(document.activeElement) : rows.findIndex(function(b) { return b.parentNode.classList.contains('on'); });
  if (e.key === 'ArrowDown' && rows.length) { e.preventDefault(); rows[Math.min(rows.length - 1, at + 1)].focus(); }
  else if (e.key === 'ArrowUp' && rows.length) { e.preventDefault(); rows[Math.max(0, at - 1)].focus(); }
  else if (e.key === 'Enter' && document.activeElement && document.activeElement.dataset.detOpen != null) { /* the button's own click opens it */ }
  else if (e.key === 'a' && DET.sel && !e.ctrlKey && !e.metaKey) { e.preventDefault(); DET.answering = DET.sel; detPaint(true); var ta = document.getElementById('det-answer'); if (ta) ta.focus(); }
  else if (e.key === 'Escape') { if (DET.sel) { DET.sel = null; detPaint(true); } }
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', detClick);
  document.addEventListener('keydown', detKeys);
  document.addEventListener('change', function(e) {
    var t = e.target; if (!t.closest || !t.closest('#det-host')) return;
    if (t.dataset.detTick != null) { if (t.checked) DET.ticked.add(t.dataset.detTick); else DET.ticked.delete(t.dataset.detTick); detPaint(true); }
    else if (t.hasAttribute('data-det-filed')) { DET.filed = t.checked; DET.page = 0; DET.sel = null; detPaint(true); }
  });
  document.addEventListener('input', function(e) {
    var t = e.target; if (!t.closest || !t.closest('#det-host')) return;
    if (t.hasAttribute('data-det-find')) { DET.q = t.value; DET.page = 0; detPaint(true); }
    else if (t.dataset.detDraft) DET.drafts[t.dataset.detDraft] = t.value;
    else if (t.hasAttribute('data-det-giveto')) DET.giveTo = t.value;
  });
  document.addEventListener('submit', function(e) {
    if (!e.target.matches || !e.target.matches('[data-det-form]')) return;
    e.preventDefault(); var r = detCurrent(), text = (DET.drafts[DET.sel] || '').trim();
    if (r && text) detAct('answer', { text: text });
  });
  setInterval(function() { if (!document.hidden && DET.scope && detHost()) detLoad(); }, 8000);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { openMail, openNeeds, detRowsFor, detCounts, detHtml, detRank, DET, DET_FILTERS };
