/* Work: everything that is open, in five piles, with the means to close, give away or keep many at once.
 * Reads GET /work and acts through POST /work/act. A click on an item
 * opens it in the right-hand panel, the same one the map uses (Osiris.showObject, via inspect()). */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homeAgo, homePost } = require('./home.js');
}
// the names the server gives the piles, so the page says the same before the answer arrives and after
const WORK_PILES = { decide: 'To decide', yours: 'Needs you', working: 'Being worked on', waiting: 'Waiting for someone',
  finished: 'Check if done', old: 'Old, nobody owns it' };
const WORK_PILE_HELP = {
  decide: 'Things the system suggests and only you can say yes or no to.',
  yours: 'Waiting for you to decide or do something.',
  working: 'Someone is on it now.',
  waiting: 'Waiting on someone else or on something else.',
  finished: 'These may be done, but most still have work left. Read one before you close it.',
  old: 'Untouched for a long time.',
};
const WORK_KEY = 'osiris.work';
const WORK_LIMIT = 100;
// pile and project: what is shown. picked: ticked item ids. confirm: an action waiting for a yes on the page.
// said: what the last action did (with its Undo). turn: which load is current, so a slow answer is dropped.
const WORK = { pile: 'yours', project: '', data: null, items: [], older: null, picked: new Set(), confirm: null,
  said: null, busy: false, drafts: {}, turn: 0, error: '', open: null, loading: false, decideN: 0, host: null, embedFor: null };

// ── Words ───────────────────────────────────────────────────────────────────
function workIso(v) {
  if (v == null || v === '') return '';
  if (typeof v === 'number') return new Date(v < 1e12 ? v * 1000 : v).toISOString();
  return String(v);
}
function workWhen(v, now) {
  var iso = workIso(v);
  if (!iso || isNaN(Date.parse(iso))) return '';
  return '<span title="' + homeText(new Date(iso).toLocaleString()) + '">' + homeText(homeAgo(iso, now)) + '</span>';
}
// a name without its internal form: "agent:ab12" and git's "123+name" read as a plain name
function workWho(s) {
  var w = String(s == null ? '' : s).replace(/^\d+\+/, '');
  return /^[a-z_]+:/.test(w) ? w.replace(/^[a-z_]+:/, '') : w;
}
const WORK_KIND = { obligation: 'Something owed', task: 'Task', question: 'Question' };
// A title as a person reads it: an agent or seat id becomes the word, and a bare ruling or thread id is dropped.
function workPlainTitle(s) {
  return String(s == null ? '' : s)
    .replace(/\s*\((?:decision|ruling|thread|msg|mail|message)s?\s+#?[0-9a-f]{6,}\)/gi, '')
    .replace(/\bagent:[0-9a-z][0-9a-z-]*/gi, 'an agent').replace(/\bseat:[0-9a-f]{6,}/gi, 'a seat')
    .replace(/\b(decision|ruling|thread|msg|message)\s+#?[0-9a-f]{7,8}\b/gi, 'a $1')
    .replace(/\s{2,}/g, ' ').trim();
}
function workCount(n, one, many) { return n + ' ' + (n === 1 ? one : many || one + 's'); }

// ── What can be done to what is ticked ──────────────────────────────────────
// A button shows only when every ticked item allows it.
const WORK_ACTS = [
  ['close', 'Close', 'Mark these as done'],
  ['give', 'Give to…', 'Hand these to someone else'],
  ['keep', 'Keep open', 'Keep these open and stop calling them old'],
  ['reopen', 'Reopen', 'Open these again'],
  ['yes', 'Yes, file', 'File these notes where suggested'],
  ['no', 'No', 'Do not file these notes'],
  ['notsame', 'Not the same', 'Say these are different records'],
];
function workAllowed(items, picked) {
  var rows = items.filter(function(i) { return picked.has(i.id); });
  if (!rows.length) return [];
  return WORK_ACTS.filter(function(a) {
    return rows.every(function(i) { return Array.isArray(i.can) && i.can.indexOf(a[0]) >= 0; });
  });
}
function workPileName(d, key) {
  var p = (d && d.piles || []).find(function(x) { return x.key === key; });
  return (p && p.name) || WORK_PILES[key] || key;
}
// "Close 100 items from Old": said before anything happens
function workSentence(act, n, pileName, to) {
  var what = workCount(n, 'item');
  var from = pileName ? ' from ' + pileName : '';
  if (act === 'close') return 'Close ' + what + from + '?';
  if (act === 'give') return 'Give ' + what + from + ' to ' + (to || 'someone') + '?';
  if (act === 'keep') return 'Keep ' + what + from + ' open?';
  if (act === 'reopen') return 'Reopen ' + what + '?';
  if (act === 'yes') return 'File ' + workCount(n, 'note') + ' under the projects suggested?';
  if (act === 'no') return 'Say no to filing ' + workCount(n, 'note') + '?';
  if (act === 'notsame') return 'Say ' + workCount(n, 'pair') + ' of records are not the same?';
  return 'Do this to ' + what + '?';
}
function workDone(act, n) {
  if (act === 'yes') return 'Filed ' + workCount(n, 'note') + '.';
  if (act === 'no') return 'Said no to ' + workCount(n, 'note') + '.';
  if (act === 'notsame') return 'Marked ' + workCount(n, 'pair') + ' as different records.';
  if (act === 'unno') return 'Put back ' + workCount(n, 'note') + '.';
  var verb = { close: 'Closed', give: 'Gave', keep: 'Kept open', reopen: 'Reopened', answer: 'Answered' }[act] || 'Done';
  return verb + ' ' + workCount(n, 'item') + '.';
}

// ── Drawing ─────────────────────────────────────────────────────────────────
function workPileList(d, pile, decideN) {
  var base = (d && d.piles && d.piles.length) ? d.piles : Object.keys(WORK_PILES).filter(function(k) { return k !== 'decide'; }).map(function(k) { return { key: k, name: WORK_PILES[k], count: null }; });
  base = base.filter(function(p) { return p.key !== 'decide'; });
  return decideN > 0 || pile === 'decide' ? [{ key: 'decide', name: 'To decide', count: decideN }].concat(base) : base;
}
function workPilesHtml(d, pile, decideN) {
  var piles = workPileList(d, pile, decideN);
  return '<div class="work-piles" role="group" aria-label="Piles">' + piles.map(function(p) {
    return '<button type="button" class="work-pile' + (p.key === pile ? ' on' : '') + '" data-pile="' + homeText(p.key) + '" aria-pressed="' + (p.key === pile) +
      '" title="' + homeText(WORK_PILE_HELP[p.key] || '') + '">' + homeText(p.name || WORK_PILES[p.key]) + ' <span class="work-n">' + (p.count == null ? '' : p.count) + '</span></button>';
  }).join('') + '</div>';
}
function workProjectHtml(d, project) {
  var list = (d && d.projects) || [];
  return '<label class="work-project">Project <select data-project>' + '<option value="">All projects</option>' + list.map(function(p) {
    return '<option value="' + homeText(p.name) + '"' + (p.name === project ? ' selected' : '') + '>' + homeText(p.name) + ' (' + p.count + ')</option>';
  }).join('') + '</select></label>';
}
const WORK_SIGNAL = {
  dominance: 'Most of what it mentions belongs to this project.',
  author_tiebreak: 'Its author works in this project.',
};
function workLapse(days) { return days <= 0 ? 'Lapses today' : days === 1 ? '1 day left' : days + ' days left'; }
function workMergeLine(c) {
  return '/merge ' + c.a_id + ' ' + c.b_id + ' because: ' + c.a_label + ' / ' + c.b_label + ' look like the same ' + c.a_type;
}
// the two kinds of thing only you can decide: a filing suggestion, and two records that may be one
function workDecideRows(proposals, merges) {
  var rows = (proposals || []).map(function(it) {
    return { id: 'p:' + it.ref, title: it.title, kind: 'proposal', project: it.target, days: it.days_left,
      ask: 'File this note under ' + it.target + '?', why: WORK_SIGNAL[it.signal] || 'It looks like it belongs in this project.',
      can: ['yes', 'no'] };
  });
  return rows.concat((merges || []).map(function(c) {
    var type = String(c.a_type || 'record').replace(/([a-z])([A-Z])/g, '$1 $2').toLowerCase();
    // the server says it plainly; older answers fall back to the first signals
    var signals = c.plain || (c.reasons && c.reasons.signals && c.reasons.signals.length ? c.reasons.signals.slice(0, 2).join('. ') : '');
    return { id: 'm:' + c.id, kind: 'duplicate', title: workWho(c.a_label) + ' and ' + workWho(c.b_label), ask: 'Are these two the same ' + type + '?',
      why: signals, line: workMergeLine(c), can: ['notsame'], a: c.a_id, b: c.b_id, cid: c.id };
  }));
}
function workDecideRowHtml(it, st) {
  var on = st.picked.has(it.id), key = homeText(it.id);
  var buttons = it.kind === 'proposal'
    ? '<button type="button" class="home-act" data-row="yes" data-id="' + key + '">Yes</button> <button type="button" class="home-act" data-row="no" data-id="' + key + '">No</button>'
    : '<button type="button" class="home-act" data-row="notsame" data-id="' + key + '">Not the same</button> <button type="button" class="home-act" data-mergecand="' + key + '" title="See what merging them would do before anything happens">Merge them…</button>';
  return '<li class="work-item' + (on ? ' picked' : '') + '" data-id="' + key + '">' +
    '<input type="checkbox" class="work-tick" data-tick="' + key + '"' + (on ? ' checked' : '') + ' aria-label="Select: ' + homeText(it.ask) + '">' +
    '<div class="work-main"><div class="work-ask">' + homeText(it.ask) + '</div><div class="work-title-plain">' + homeText(it.title) + '</div>' +
    (it.why ? '<div class="work-why">' + homeText(it.why) + '</div>' : '') +
    (it.days != null ? '<div class="work-meta">' + homeText(workLapse(it.days)) + '</div>' : '') +
    '<div class="work-rowacts">' + buttons + '</div></div></li>';
}
function workRowHtml(it, st, now) {
  if (it.kind === 'proposal' || it.kind === 'duplicate') return workDecideRowHtml(it, st);
  var on = st.picked.has(it.id), key = homeText(it.id);
  var meta = [it.project && homeText(it.project), it.kind && homeText(WORK_KIND[it.kind] || it.kind), it.who && ('by ' + homeText(workWho(it.who))),
    it.opened && ('opened ' + workWhen(it.opened, now)), it.touched && ('last touched ' + workWhen(it.touched, now))].filter(Boolean).join(' · ');
  var canAnswer = Array.isArray(it.can) && it.can.indexOf('answer') >= 0;
  var draft = st.drafts[it.id] || '';
  return '<li class="work-item' + (on ? ' picked' : '') + (st.open === it.id ? ' current' : '') + '" data-id="' + key + '">' +
    '<input type="checkbox" class="work-tick" data-tick="' + key + '"' + (on ? ' checked' : '') + ' aria-label="Select: ' + homeText(workPlainTitle(it.title)) + '">' +
    '<div class="work-main"><button type="button" class="work-title" data-open="' + key + '" title="' + homeText(it.title) + '">' + homeText(workPlainTitle(it.title)) + '</button>' +
    (it.why ? '<div class="work-why">' + homeText(it.why) + '</div>' : '') +
    (meta ? '<div class="work-meta">' + meta + '</div>' : '') +
    (canAnswer ? '<details class="work-answer" data-key="a:' + key + '"' + (draft ? ' open' : '') + '><summary>Answer</summary>' +
      '<form class="work-form" data-answer="' + key + '"><label for="wa-' + key + '">Your answer</label>' +
      '<textarea id="wa-' + key + '" name="text" rows="3" required>' + homeText(draft) + '</textarea>' +
      '<div class="work-formrow"><button type="submit" class="home-act">Send answer</button></div></form></details>' : '') +
    '</div></li>';
}
function workBarHtml(st, now) {
  var d = st.data, shown = st.items.length, n = st.picked.size;
  if (!shown) return '';
  var all = n === shown;
  var acts = workAllowed(st.items, st.picked);
  return '<label class="work-all"><input type="checkbox" data-all' + (all ? ' checked' : '') + '> Select all ' + shown + ' shown</label>' +
    '<span class="work-sel" aria-live="polite">' + (n ? workCount(n, 'item') + ' selected' : 'Nothing selected') + '</span>' +
    (n ? '<span class="work-acts">' + acts.map(function(a) {
      return '<button type="button" class="home-act" data-act="' + a[0] + '" title="' + homeText(a[2]) + '">' + a[1] + '</button>';
    }).join('') + (st.pile !== 'decide' && n === 2 ? '<button type="button" class="home-act" data-mergepair title="See what merging these two would do before anything happens">Merge these two…</button>' : '') +
    (acts.length || n === 2 ? '' : '<span class="work-quiet">Nothing can be done to all of these at once.</span>') + '</span>' : '');
}
function workSaidHtml(st) {
  var c = st.confirm, s = st.said, out = '';
  if (c) {
    var name = workPileName(st.data, c.pile);
    out += '<div class="work-confirm" role="group" aria-label="Confirm" data-confirm>' +
      '<p>' + homeText(workSentence(c.act, c.ids.length, name, c.to)) + '</p>' +
      (c.act === 'give' ? '<label>Give to <input type="text" data-give value="' + homeText(c.to || '') + '" autocomplete="off" required></label> ' : '') +
      '<button type="button" class="home-act work-go" data-go' + (st.busy ? ' disabled aria-busy="true"' : '') + '>' +
      (st.busy ? 'Working…' : homeText(workGoWords(c))) + '</button> ' +
      '<button type="button" class="home-act" data-cancel' + (st.busy ? ' disabled' : '') + '>Cancel</button></div>';
  }
  if (s) {
    out += '<div class="work-said ' + (s.ok ? 'ok' : 'bad') + '" role="' + (s.ok ? 'status' : 'alert') + '"><span>' + homeText(s.text) + '</span>' +
      (s.go ? ' <button type="button" class="home-act" data-pile="' + homeText(s.go) + '">Go to ' + homeText(workPileName(st.data, s.go)) + '</button>' : '') +
      (s.undo ? ' <button type="button" class="home-act" data-undo' + (st.busy ? ' disabled' : '') + '>Undo</button>' : '') +
      (s.notes && s.notes.length ? '<ul>' + s.notes.map(function(n) { return '<li>' + homeText(n.title ? n.title + ': ' : '') + homeText(n.note) + '</li>'; }).join('') + '</ul>' : '') +
      (s.failed && s.failed.length ? '<ul>' + s.failed.map(function(f) { return '<li>' + homeText(f.title ? f.title + ': ' : '') + homeText(f.why) + '</li>'; }).join('') + '</ul>' : '') +
      ' <button type="button" class="work-x" data-dismiss aria-label="Dismiss">Dismiss</button></div>';
  }
  return out;
}
function workGoWords(c) {
  var n = c.ids.length;
  return ({ close: 'Close ', give: 'Give ', keep: 'Keep ', reopen: 'Reopen ', yes: 'File ', no: 'Say no to ', notsame: 'Mark ' }[c.act] || 'Do it to ') + n;
}
function workListHtml(st, now) {
  if (st.error) return '<p class="work-fail" role="alert">' + homeText(st.error) + ' <button type="button" class="home-act" data-retry>Try again</button></p>';
  if (!st.data || st.loading) return '<p class="home-quiet" role="status">Loading…</p>';
  if (!st.items.length) return '<p class="home-quiet">' + homeText('Nothing in ' + workPileName(st.data, st.pile) + (st.project ? ' for ' + st.project : '') + '.') + '</p>';
  return '<ul class="work-list">' + st.items.map(function(i) { return workRowHtml(i, st, now); }).join('') + '</ul>' +
    (st.older != null ? '<p><button type="button" class="home-act" data-older>Show older items</button></p>' : '');
}
function workHtml(st, now) {
  var here = st.host && document.body.contains(st.host); // inside Conversations: the project is already chosen
  return '<div class="work"' + (here ? ' data-embedded' : '') + '>' + (here ? '' : '<h2>Work</h2>') +
    (st.project && !here ? '<p class="work-filter" role="status">Showing only the project ' + homeText(st.project) + ', so the counts below are for it alone. <button type="button" class="home-act" data-allprojects>Show all projects</button></p>' : '') +
    '<div class="work-top">' + workPilesHtml(st.data, st.pile, st.decideN) + (st.pile === 'decide' || (here && st.embedFor !== '*') ? '' : workProjectHtml(st.data, st.project)) + '</div>' +
    '<p class="work-help home-quiet">' + homeText(WORK_PILE_HELP[st.pile] || '') + '</p>' +
    '<div id="work-bar" class="work-bar">' + workBarHtml(st, now) + '</div>' +
    '<div id="work-said">' + workSaidHtml(st) + '</div>' +
    '<div id="work-merge">' + (typeof mergeHtmlFor === 'function' ? mergeHtmlFor('work-merge') : '') + '</div>' +
    '<div id="work-body">' + workListHtml(st, now) + '</div></div>';
}

// ── The count beside Work in the menu: only the pile that is yours, hidden at zero ──
// Which pile each of these items is in now: one read of everything, newest first.
async function workWhere(ids) {
  try {
    var res = await fetch('/work?limit=500');
    if (!res.ok) return null;
    var body = await res.json(), want = new Set(ids), piles = {};
    (body.items || []).forEach(function(i) { if (want.has(i.id) && i.pile !== WORK.pile) piles[i.pile] = (piles[i.pile] || 0) + 1; });
    var keys = Object.keys(piles);
    if (!keys.length) return null;
    var first = keys[0];
    return { pile: first, text: ' ' + keys.map(function(k) { return workCount(piles[k], 'item') + ' now ' + (piles[k] === 1 ? 'is' : 'are') + ' under ' + workPileName(body, k); }).join(', ') + ', because opening it again counts as touching it.' };
  } catch (e) { return null; }
}
function workBadge(body) {
  var el = typeof document !== 'undefined' && document.getElementById('work-count');
  if (!el) return;
  var p = body && (body.piles || []).find(function(x) { return x.key === 'yours'; });
  var n = p ? Number(p.count) || 0 : 0;
  el.hidden = !n; el.textContent = n; el.title = workCount(n, 'item') + ' in Needs you, across all projects';
}
async function workBadgeTick() {
  if (document.hidden || (ACTIVE_SURFACE === 'work' && WORK.data && !WORK.project)) return;
  try {
    var res = await fetch('/work?pile=yours&limit=1');
    if (res.ok) workBadge(await res.json());
  } catch (e) { /* the count keeps what it last said */ }
}
// ── Loading ─────────────────────────────────────────────────────────────────
// What waits on you to decide: filing suggestions and possible duplicates, read from their own routes.
async function workDecideRead() {
  var only = WORK.host && WORK.project ? '?project=' + encodeURIComponent(WORK.project) : '';
  var got = await Promise.all([fetch('/proposals'), fetch('/merge-candidates' + only)]);
  if (!got[0].ok) throw new Error('The filing suggestions could not be read (error ' + got[0].status + ').');
  if (!got[1].ok) throw new Error('The possible duplicates could not be read (error ' + got[1].status + ').');
  var p = await got[0].json(), m = await got[1].json();
  var props = ((p && p.items) || []).filter(function(i) { return !only || String(i.target || '').toLowerCase() === WORK.project.toLowerCase(); });
  return workDecideRows(props, Array.isArray(m) ? m : []);
}
// the count beside "To decide"; a failure leaves it as it was
async function workDecideCount() {
  try { WORK.decideN = (await workDecideRead()).length; } catch (e) { /* keeps the last count */ }
}
async function workFetch(st, before) {
  var q = 'pile=' + encodeURIComponent(st.pile) + '&limit=' + WORK_LIMIT + (st.project ? '&project=' + encodeURIComponent(st.project) : '') +
    (before != null ? '&before=' + encodeURIComponent(before) : '');
  var res = await fetch('/work?' + q);
  if (!res.ok) throw new Error('The list could not be read (error ' + res.status + ').');
  return { body: await res.json() };
}
// Load the pile on show. A slow answer to an earlier pile or project never overwrites a later one.
async function workLoad(more) {
  var turn = ++WORK.turn;
  if (!more) { WORK.error = ''; WORK.loading = true; }
  try {
    if (WORK.pile === 'decide') {
      var rows = await workDecideRead();
      if (turn !== WORK.turn) return;
      WORK.items = rows; WORK.older = null; WORK.decideN = rows.length; WORK.loading = false;
      var live = new Set(rows.map(function(i) { return i.id; }));
      WORK.picked.forEach(function(id) { if (!live.has(id)) WORK.picked.delete(id); });
      if (!rows.length && !WORK.said) { WORK.pile = 'yours'; WORK.items = []; workSaveView(); WORK.loading = true; var again = await workFetch(WORK, null); if (turn !== WORK.turn) return; WORK.data = again.body; WORK.items = again.body.items || []; WORK.older = again.body.older == null ? null : again.body.older; }
      WORK.loading = false;
      if (workShowing()) workPaint(true);
      return;
    }
    var got = await workFetch(WORK, more ? WORK.older : null);
    if (turn !== WORK.turn) return;
    var b = got.body;
    WORK.data = b; if (!WORK.project) workBadge(b); // a filtered count is not the menu's count; workDecideCount().then(function() { if (typeof document !== 'undefined' && ACTIVE_SURFACE === 'work') workRefreshPiles(); });
    WORK.items = more ? WORK.items.concat(b.items || []) : (b.items || []);
    WORK.older = b.older == null ? null : b.older;
    var ids = new Set(WORK.items.map(function(i) { return i.id; }));
    WORK.picked.forEach(function(id) { if (!ids.has(id)) WORK.picked.delete(id); });
  } catch (e) {
    if (turn !== WORK.turn) return;
    WORK.error = (e && e.message) || 'The list could not be read.';
  }
  WORK.loading = false;
  if (workShowing()) workPaint(true);
}

// ── Acting ───
const WORK_DECIDE_ACTS = ['yes', 'no', 'unno', 'notsame'];
// A note the server returns for a done item (an object by id, or a list of {id, note}) is shown with it.
function workNotes(notes, titles, done) {
  var list = [];
  if (Array.isArray(notes)) list = notes.map(function(n) { return [n.id, n.note || n.text]; });
  else if (notes && typeof notes === 'object') list = Object.keys(notes).map(function(k) { return [k, notes[k]]; });
  return list.filter(function(n) { return n[1] && done.indexOf(n[0]) >= 0; }).map(function(n) { return { id: n[0], title: titles[n[0]] || '', note: String(n[1]) }; });
}
// The filing suggestions and duplicates go to their own routes. Only a rejection of a merge is ever sent:
// the console never carries a merge out.
async function workDecideSend(send, act, ids) {
  var strip = function(id) { return id.slice(2); };
  if (act === 'yes' || act === 'no') {
    var out = await send('/proposals/judge', { decision: act === 'yes' ? 'accept' : 'reject', refs: ids.map(strip) });
    if (!out || !Array.isArray(out.results)) return { ok: false, detail: (out && (out.error || out.detail)) || 'The server did not say what happened.' };
    return { done: out.results.filter(function(r) { return r.ok; }).map(function(r) { return 'p:' + r.ref; }),
      failed: out.results.filter(function(r) { return !r.ok; }).map(function(r) { return { id: 'p:' + r.ref, why: r.error || 'It was refused.' }; }) };
  }
  var done = [], failed = [];
  for (var i = 0; i < ids.length; i++) {
    var r = act === 'unno' ? await send('/proposals/reopen', { ref: strip(ids[i]) })
      : await send('/merge-candidates/' + encodeURIComponent(strip(ids[i])) + '/resolve', { decision: 'rejected' });
    var ok = act === 'unno' ? r && r.ok === true : r && r.resolved;
    if (ok) done.push(ids[i]); else failed.push({ id: ids[i], why: (r && (r.error || r.detail)) || 'It was refused.' });
  }
  return { done: done, failed: failed };
}
// One request at a time. Whatever the server says is shown; nothing is assumed done that it did not say.
async function workRun(act, ids, extra, post) {
  if (WORK.busy) return;
  WORK.busy = true;
  if (typeof document !== 'undefined') workRefreshBar();
  var titles = {}; WORK.items.forEach(function(i) { titles[i.id] = i.title; });
  var send = post || homePost;
  var out = WORK_DECIDE_ACTS.indexOf(act) >= 0 ? await workDecideSend(send, act, ids)
    : await send('/work/act', Object.assign({ ids: ids, act: act }, extra || {}));
  var done = out && Array.isArray(out.done) ? out.done : null;
  WORK.busy = false;
  if (!done) {
    WORK.said = { ok: false, text: (out && out.detail) || 'The server did not say what happened. Nothing was assumed.', failed: [] };
    return WORK.said;
  }
  var failed = (out.failed || []).map(function(f) { return { id: f.id, why: f.why, title: titles[f.id] }; });
  WORK.said = { ok: !failed.length, text: workDone(act, done.length) + (failed.length ? ' ' + workCount(failed.length, 'item') + ' could not be done:' : ''),
    undo: (act === 'close' || act === 'no') && done.length ? done : null, undoAct: act === 'no' ? 'unno' : 'reopen', failed: failed,
    notes: workNotes(out.notes, titles, done) };
  done.forEach(function(id) { WORK.picked.delete(id); });
  return WORK.said;
}
async function workAfter(act, ids, extra) {
  var said = await workRun(act, ids, extra);
  WORK.confirm = null;
  if (said && said.ok !== undefined && typeof document !== 'undefined') {
    workPaint(true);
    await workLoad(false);
    await workDecideCount(); workRefreshPiles();
  }
  return said;
}
// What the buttons ask: one item and a plain close or keep go straight through (with Undo);
// several, or a give, say how many and from which pile first.
function workAsk(act) {
  var ids = Array.from(WORK.picked);
  if (!ids.length) return;
  if (ids.length === 1 && ['close', 'keep', 'reopen', 'yes', 'no', 'notsame'].indexOf(act) >= 0) { workAfter(act, ids); return; }
  WORK.confirm = { act: act, ids: ids, pile: WORK.pile, to: '' };
  WORK.said = null;
  workPaint(true);
  var go = document.querySelector('#work-said [data-give], #work-said [data-go]'); if (go) go.focus();
}

// ── Page ────────────────────────────────────────────────────────────────────
// The Work list can be drawn on its own page or inside the Conversations page (WORK.host), for one
// project or for everything that needs you. These two say where, and whether it is on screen.
function workShowing() {
  return typeof document !== 'undefined' && (ACTIVE_SURFACE === 'work' || !!(WORK.host && document.body.contains(WORK.host)));
}
function workBox() { return WORK.host && document.body.contains(WORK.host) ? WORK.host : document.getElementById('result'); }
function workPaint(force) {
  var box = workBox(), root = box && box.querySelector('.work');
  var typing = document.activeElement && document.activeElement.matches && document.activeElement.matches('.work textarea, .work input[type=text]');
  if (typing && !force) return;
  var at = typing ? { id: document.activeElement.id, key: document.activeElement.dataset.give != null, from: document.activeElement.selectionStart } : null;
  var open = new Set(Array.from(box.querySelectorAll('.work details[open]')).map(function(e) { return e.dataset.key; }));
  box.innerHTML = workHtml(WORK, Date.now());
  box.querySelectorAll('.work details').forEach(function(e) { e.open = open.has(e.dataset.key) || e.hasAttribute('open'); });
  if (at) {
    var back = at.key ? box.querySelector('[data-give]') : document.getElementById(at.id);
    if (back) { back.focus(); try { back.setSelectionRange(at.from, at.from); } catch (e) { /* not text */ } }
  }
}
function workRefreshPiles() {
  var el = document.querySelector('.work-piles');
  if (el) el.outerHTML = workPilesHtml(WORK.data, WORK.pile, WORK.decideN);
}
// the bar and the said area change as ticks and acts do; the list is left alone so focus stays where it is
function workRefreshBar() {
  var bar = document.getElementById('work-bar'), said = document.getElementById('work-said');
  if (bar) bar.innerHTML = workBarHtml(WORK, Date.now());
  if (said) said.innerHTML = workSaidHtml(WORK);
  document.querySelectorAll('.work-item').forEach(function(li) { li.classList.toggle('picked', WORK.picked.has(li.dataset.id)); });
}
async function renderWork() {
  showPanel();
  WORK.host = null;
  WORK.project = ''; // a project filter never carries over from an earlier visit
  try { var k = JSON.parse(sessionStorage.getItem(WORK_KEY)); if (k && WORK_PILES[k.pile] && k.pile !== 'decide' && !WORK.data) { WORK.pile = k.pile; } } catch (e) { /* first visit */ }
  var right = document.getElementById('right');
  if (right && !right.querySelector('.dp')) right.innerHTML = '<div class="insp-empty">Click an item to read it here.</div>';
  workPaint(true);
  await Promise.all([workLoad(false), workDecideCount().then(function() { if (workShowing()) workRefreshPiles(); })]);
}
// Draw the list inside `host` (the Conversations page): one project, or '*' for everything that
// needs you. The same list, the same buttons and the same messages as the Work page.
async function workEmbed(host, project) {
  var key = host === WORK.host && project === WORK.embedFor;
  WORK.host = host; WORK.embedFor = project;
  if (key) return;
  WORK.project = project === '*' ? '' : project; WORK.pile = 'yours';
  WORK.picked.clear(); WORK.confirm = null; WORK.said = null; WORK.items = []; WORK.older = null; WORK.loading = true;
  workPaint(true);
  await Promise.all([workLoad(false), workDecideCount().then(function() { if (workShowing()) workRefreshPiles(); })]);
}
// jump to one pile (from the command menu)
function workPick(pile) {
  WORK.pile = pile; WORK.picked.clear(); WORK.confirm = null; WORK.said = null; WORK.items = []; WORK.older = null;
  WORK.loading = true; workSaveView(); workPaint(true); return workLoad(false);
}
function workSaveView() { try { sessionStorage.setItem(WORK_KEY, JSON.stringify({ pile: WORK.pile, project: WORK.project })); } catch (e) { /* private window */ } }
function workOpen(id) {
  if (WORK.host && document.body.contains(WORK.host)) return; // inside Conversations there is no detail panel
  WORK.open = id;
  document.querySelectorAll('.work-item').forEach(function(li) { li.classList.toggle('current', li.dataset.id === id); });
  var main = document.getElementById('main');
  if (main) main.classList.remove('righthidden'); // on a phone the panel is hidden until asked for
  if (typeof inspect === 'function') inspect(id);
}
function workClick(e) {
  var pair = e.target.closest && e.target.closest('.work [data-mergepair], .work [data-mergecand]');
  if (pair) {
    var after = function() { WORK.picked.clear(); workLoad(false); workDecideCount().then(function() { workRefreshPiles(); }); };
    if (pair.hasAttribute('data-mergepair')) { var two = Array.from(WORK.picked); if (two.length === 2) mergeOpen('work-merge', two[0], two[1], { after: after }); }
    else { var row = WORK.items.find(function(i) { return i.id === pair.dataset.mergecand; }); if (row) mergeOpen('work-merge', row.a, row.b, { candidate: row.cid, after: after }); }
    return;
  }
  var rowAct = e.target.closest && e.target.closest('.work [data-row]');
  if (rowAct) { WORK.picked = new Set([rowAct.dataset.id]); workAsk(rowAct.dataset.row); return; }
  var copy = e.target.closest && e.target.closest('.work [data-copy]');
  if (copy) { try { navigator.clipboard.writeText(copy.dataset.copy); copy.textContent = 'Copied'; } catch (x) { copy.textContent = 'Select and copy by hand'; } return; }
  var t = e.target.closest && e.target.closest('.work [data-pile], .work [data-act], .work [data-go], .work [data-cancel], .work [data-undo], .work [data-dismiss], .work [data-older], .work [data-retry], .work [data-open], .work [data-allprojects]');
  if (!t) return;
  var d = t.dataset;
  if (d.pile) { WORK.pile = d.pile; WORK.picked.clear(); WORK.confirm = null; WORK.said = null; WORK.items = []; WORK.older = null; WORK.loading = true; workSaveView(); workPaint(true); workLoad(false); }
  else if (d.act) workAsk(d.act);
  else if (t.hasAttribute('data-go')) {
    var c = WORK.confirm; if (!c || WORK.busy) return;
    var give = document.querySelector('[data-give]');
    if (c.act === 'give') { c.to = give ? give.value.trim() : c.to; if (!c.to) { give && give.focus(); return; } }
    var p = workAfter(c.act, c.ids, c.act === 'give' ? { to: c.to } : null);
    workPaint(true); return p;
  }
  else if (t.hasAttribute('data-cancel')) { WORK.confirm = null; workRefreshBar(); }
  else if (t.hasAttribute('data-dismiss')) { WORK.said = null; workRefreshBar(); }
  else if (t.hasAttribute('data-undo')) {
    var ids = WORK.said && WORK.said.undo; if (!ids || WORK.busy) return;
    var back = WORK.said.undoAct || 'reopen';
    workAfter(back, ids).then(async function() {
      if (WORK.said && WORK.said.ok) {
        WORK.said.text = 'Put back ' + workCount(ids.length, back === 'unno' ? 'note' : 'item') + '.'; WORK.said.undo = null;
        // A thread that is opened again counts as touched now, so it leaves the pile it was closed from.
        // Say where it went instead of leaving it to be hunted for.
        if (back === 'reopen') { var at = await workWhere(ids); if (at) { WORK.said.text += at.text; WORK.said.go = at.pile; } }
      }
      workPaint(true);
    });
  }
  else if (t.hasAttribute('data-allprojects')) { WORK.project = ''; WORK.picked.clear(); WORK.confirm = null; WORK.loading = true; workSaveView(); workPaint(true); workLoad(false); }
  else if (t.hasAttribute('data-older')) workLoad(true);
  else if (t.hasAttribute('data-retry')) { workPaint(true); workLoad(false); }
  else if (d.open) workOpen(d.open);
}
function workChange(e) {
  var t = e.target; if (!t.closest || !t.closest('.work')) return;
  if (t.dataset.tick != null) {
    if (t.checked) WORK.picked.add(t.dataset.tick); else WORK.picked.delete(t.dataset.tick);
    WORK.confirm = null; workRefreshBar();
  } else if (t.dataset.all != null) {
    WORK.items.forEach(function(i) { if (t.checked) WORK.picked.add(i.id); else WORK.picked.delete(i.id); });
    document.querySelectorAll('.work-tick').forEach(function(c) { c.checked = t.checked; });
    WORK.confirm = null; workRefreshBar();
  } else if (t.dataset.project != null) {
    WORK.project = t.value; WORK.picked.clear(); WORK.confirm = null; WORK.said = null; WORK.loading = true; workSaveView(); workPaint(true); workLoad(false);
  }
}
function workInput(e) {
  var t = e.target;
  if (t.closest && t.closest('.work-form') && t.name === 'text') WORK.drafts[t.closest('.work-form').dataset.answer] = t.value;
  if (t.dataset && t.dataset.give != null && WORK.confirm) WORK.confirm.to = t.value;
}
function workSubmit(e) {
  var f = e.target.closest && e.target.closest('.work-form');
  if (!f) return;
  e.preventDefault();
  var id = f.dataset.answer, text = f.elements.text.value.trim();
  if (!text || WORK.busy) return;
  WORK.drafts[id] = text;
  workAfter('answer', [id], { text: text }).then(function(said) { if (said && said.ok) delete WORK.drafts[id]; workPaint(true); });
}
function workKeys(e) {
  if (e.key === 'Escape' && WORK.confirm && e.target.closest && e.target.closest('.work')) { WORK.confirm = null; workRefreshBar(); }
  if (e.key === 'Enter' && e.target.matches && e.target.matches('.work [data-give]')) { e.preventDefault(); var go = document.querySelector('[data-go]'); if (go) go.click(); }
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', workClick);
  document.addEventListener('change', workChange);
  document.addEventListener('input', workInput);
  document.addEventListener('submit', workSubmit);
  document.addEventListener('keydown', workKeys);
  setInterval(workBadgeTick, 32000); setTimeout(workBadgeTick, 1500);
  document.addEventListener('visibilitychange', function() {
    if (!document.hidden && workShowing() && !WORK.picked.size && !WORK.confirm && !WORK.busy) workLoad(false);
  });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { workDecideRows, workPlainTitle, workWhere, WORK_PILES, workHtml, workBarHtml, workSentence, workAllowed, workRun, WORK, workWho };
