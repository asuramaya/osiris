/* Mail: the messages between you and the agents, and among the agents, drawn inside the Details
 * view (its Mail filter). OsirisMail.mount(host, {scope, open, onOpen}) draws it into `host`,
 * OsirisMail.unmount() lets go of it; OsirisMail.open(id, scope) is for the rest of the console (openMail, in details.js, opens everyone's). The words come
 * from GET /messages and /messages/{id} (src/orchestrator/messages.py). Reading settles nothing;
 * answering or "Mark as done" does. scope is {kind: global|project|agent, id, name}: everyone's mail
 * under global, a project's mail under a project, one agent's mail under that agent. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homeAgo, homePost } = require('./home.js');
  var { talkMarkdown } = require('./conversation.js');
}
const MAIL_LISTS = [['mine', 'For you'], ['agents', 'Between agents'], ['auto', 'Automatic']];
// open: the exchange being read. writing: a new message is being written. turn: which opening is
// current, so a slow answer to an earlier one is dropped. drafts: kept until they are sent, and kept
// when Details is closed or the filter changes, so a half-written message is still there.
const MAIL = { host: null, scope: { kind: 'global' }, which: 'mine', items: [], older: null, waiting: 0, open: null, about: null, writing: false,
  people: null, to: '', drafts: {}, busy: '', said: null, turn: 0, listTurn: 0, listed: null, flash: '', loaded: false, unread: null, scroll: {}, focus: null, lastAsked: null, counts: {}, countedAt: 0, quiet: false, onOpen: null, timer: 0, typing: 0 };

// ── Text ────────────────────────────────────────────────────────────────────
function mailNames(names, most) {
  most = most || 3;
  return names.slice(0, most).join(', ') + (names.length > most ? ' and ' + (names.length - most) + ' more' : '');
}
function mailRowHtml(m, open, now) {
  return '<button type="button" class="mail-row" data-mail="' + m.id + '"' + (m.id === open ? ' aria-current="true"' : '') + '>' +
    '<span class="mail-top"><span class="mail-who' + (m.waiting ? ' new' : '') + '">' + homeText(mailNames(m.people)) + '</span><span class="talk-when">' + homeAgo(m.at, now) + '</span></span>' +
    '<span class="mail-text">' + homeText((m.last_from === 'You' ? 'You: ' : '') + m.text) + '</span>' +
    '<span class="talk-when">' + [m.asks ? '<strong class="mail-asks">Needs you</strong>' : m.waiting ? 'New' : '', m.project ? homeText(m.project) : '', m.count > 1 ? m.count + ' messages' : ''].filter(Boolean).join(' · ') + '</span></button>';
}
// What of one agent's mail is shown: the exchanges that name that agent.
function mailInScope(items, scope) {
  if (!scope || scope.kind !== 'agent') return items;
  var name = String(scope.name || '').toLowerCase();
  return items.filter(function(m) { return (m.people || []).some(function(p) { return String(p).toLowerCase() === name; }); });
}
function mailListHtml(mail, now) {
  var empty = mail.which === 'mine' ? 'Nobody has written to you.' : 'Nothing here.';
  var items = mailInScope(typeof detOneRowEach === 'function' ? detOneRowEach(mail.items) : mail.items, mail.scope);   // one row for one conversation
  if (mail.loaded === false && !items.length) return '<p class="home-quiet">Loading…</p>';
  return items.map(function(m) { return mailRowHtml(m, mail.open, now); }).join('') +
    (mail.older ? '<button type="button" class="home-act mail-more" data-auto-more data-mail-do="more">Reading older messages…</button>' : '') +
    (items.length ? '' : '<p class="home-quiet">' + empty + '</p>');
}
function mailBodyHtml(a, now) {
  return (a.older ? '<button type="button" class="home-act talk-older" data-mail-do="earlier">Show earlier</button>' : '') +
    a.items.map(function(m) {
      return '<article class="talk-turn ' + (m.you ? 'you' : 'agent') + '"><header>' + homeText(m.from) + ' <span class="talk-when">to ' + homeText(m.to === 'You' ? 'you' : m.to) + ' · ' + homeAgo(m.at, now) + (m.waiting ? ' · new' : '') + '</span></header>' +
        (m.you ? '<div class="talk-plain">' + homeText(m.text) + '</div>' : talkMarkdown(m.text)) + '</article>';
    }).join('');
}
function mailHeadHtml(mail) {
  if (mail.writing) return '<button type="button" class="home-act mail-back" data-mail-do="back">Back</button><h2>New message</h2>';
  var a = mail.about; if (!a) return '';
  return '<button type="button" class="home-act mail-back" data-mail-do="back">Back</button><h2>' + homeText(mailNames(a.people)) + '</h2><span class="talk-space"></span>' +
    (a.waiting ? '<button type="button" class="home-act" data-mail-do="done"' + (mail.busy ? ' disabled' : '') + '>Mark as done</button>' : '');
}
function mailDraftKey(mail) { return mail.writing ? 'new' : mail.open; }
function mailBoxHtml(mail) {
  var said = mail.said ? '<div class="home-result ' + (mail.said.ok ? 'ok' : 'bad') + '" role="' + (mail.said.ok ? 'status' : 'alert') + '">' + homeText(mail.said.detail) + '</div>' : '';
  var key = mailDraftKey(mail), a = mail.about;
  if (!mail.writing && !a) return said;
  if (!mail.writing && a.can.indexOf('reply') < 0) return said + '<p class="home-quiet">A scheduled job wrote this, so there is nobody to answer.</p>';
  var to = '';
  if (mail.writing) {
    var by = {};
    (mail.people || []).forEach(function(p) { var k = p.project || 'No project'; (by[k] = by[k] || []).push(p); });
    to = '<label for="mail-to">To</label><select id="mail-to" class="mail-to"' + (mail.busy ? ' disabled' : '') + '><option value="">' + (mail.people ? 'Pick an agent' : 'Loading…') + '</option>' +
      Object.keys(by).map(function(k) { return '<optgroup label="' + homeText(k) + '">' + by[k].map(function(p) { return '<option value="' + homeText(p.id) + '"' + (p.id === mail.to ? ' selected' : '') + '>' + homeText(p.name) + '</option>'; }).join('') + '</optgroup>'; }).join('') + '</select>';
  }
  var last = !mail.writing && a.items.slice().reverse().find(function(m) { return !m.you; });
  return said + '<form class="talk-form mail-form">' + to + '<label for="mail-text">' + (mail.writing ? 'Message' : 'Answer ' + homeText(last ? last.from : mailNames(a.people))) + '</label>' +
    '<textarea id="mail-text" class="home-text" rows="' + (mail.writing ? 8 : 3) + '"' + (mail.busy ? ' readonly' : '') + '>' + homeText(mail.drafts[key] || '') + '</textarea>' +
    '<div class="home-formrow"><button type="submit" class="home-act"' + (mail.busy ? ' disabled aria-busy="true"' : '') + '>' + (mail.busy || 'Send') + '</button><span class="home-hint">Ctrl+Enter sends. It arrives even if the agent is not running now.</span></div></form>';
}
function mailFrameHtml(mail) {
  return '<div class="mailpane" id="mail-page"><div class="mail-side"><div class="mail-tools"><div class="mail-toolrow"><button type="button" class="home-act" data-mail-do="write">New message</button></div>' +
    '<div class="mail-tabs" role="group" aria-label="Which messages">' + MAIL_LISTS.map(function(l) { return '<button type="button" data-mail-list="' + l[0] + '">' + l[1] + (l[0] === 'mine' ? ' <span id="mail-waiting" class="home-count" hidden></span>' : '') + '</button>'; }).join('') + '</div></div>' +
    '<div id="mail-flash" class="home-result ok" role="status" hidden></div><div id="mail-list" class="mail-list" aria-label="Messages"><p class="home-quiet">Loading…</p></div></div>' +
    '<section class="mail-main"><div id="mail-head" class="talk-head"></div><div id="mail-body" class="talk-body" tabindex="0" aria-label="Message"></div><div id="mail-box" class="talk-box"></div></section></div>';
}

// ── In the page ─────────────────────────────────────────────────────────────
function mailEl(id) { return MAIL.host ? MAIL.host.querySelector('#' + id) : null; }
// The one place mail reads (GET): netget.js. Where that is not loaded, a read that gets no answer at
// all (the network changed under it) gives the last good answer for that path, if there is one.
const MAIL_GOOD = {};
async function mailGet(path) {
  if (typeof netJson === 'function') return netJson(path);   // netget.js: retries quietly, keeps the last good answer
  var res;
  try { res = await fetch(path); } catch (e) { if (path in MAIL_GOOD) return MAIL_GOOD[path]; throw e; }
  var out = null;
  try { out = await res.json(); } catch (e) { /* not JSON */ }
  if (!res.ok || !out) throw Object.assign(new Error((out && typeof out.detail === 'string' && out.detail) || (typeof homeFailWords === 'function' ? homeFailWords(res.status) : 'The console did not accept that. Try again.')), { status: res.status });
  MAIL_GOOD[path] = out;
  return out;
}
function mailPaintList() {
  var list = mailEl('mail-list'); if (!list) return;
  var had = document.activeElement && list.contains(document.activeElement) ? document.activeElement.dataset.mail : null;
  var html = mailListHtml(MAIL, (typeof netNow === 'function' ? netNow() : Date.now()));
  if (MAIL.listed !== html) { var top = list.scrollTop; list.innerHTML = html; list.scrollTop = top; MAIL.listed = html; }
  if (had) { var b = list.querySelector('[data-mail="' + had + '"]'); if (b) b.focus({ preventScroll: true }); }
  MAIL.host.querySelectorAll('[data-mail-list]').forEach(function(b) { b.setAttribute('aria-pressed', b.dataset.mailList === MAIL.which); });
  var n = mailEl('mail-waiting'), unread = mailUnreadOf(mailInScope(MAIL.items, MAIL.scope));
  if (n) { n.textContent = unread || ''; n.hidden = !unread; n.title = unread ? unread + ' not read yet' : ''; }
  var f = mailEl('mail-flash'); if (f) { f.textContent = MAIL.flash || ''; f.hidden = !MAIL.flash; }
}
function mailPaint(keep) {
  var page = mailEl('mail-page'); if (!page) return;
  page.classList.toggle('writing', MAIL.writing);
  page.classList.toggle('reading', !!MAIL.open || MAIL.writing);  // one pane at a time: the list, or what is read
  mailEl('mail-head').innerHTML = mailHeadHtml(MAIL);
  var body = mailEl('mail-body'), from = body.scrollHeight - body.scrollTop;
  body.innerHTML = MAIL.writing ? '' : MAIL.failed ? '<p class="home-result bad" role="alert">Could not read this. ' + homeText(MAIL.failed) + '</p><button type="button" class="home-act" data-mail-do="retry">Try again</button>'
    : MAIL.about ? mailBodyHtml(MAIL.about, (typeof netNow === 'function' ? netNow() : Date.now())) : '<p class="home-quiet">' + (MAIL.open ? 'Loading…' : 'Pick a message to read it, or write a new one.') + '</p>';
  body.scrollTop = keep ? body.scrollHeight - from : body.scrollHeight;
  mailPaintBox();
}
function mailPaintBox(focus) {
  var box = mailEl('mail-box'); if (!box) return;
  box.innerHTML = mailBoxHtml(MAIL); box.hidden = !box.innerHTML;
  if (focus) { var t = mailEl(focus); if (t) t.focus({ preventScroll: true }); }
}
function mailListPath(more) {
  var sc = MAIL.scope || {};
  return '/messages?which=' + MAIL.which + '&limit=40' + (sc.kind === 'project' && sc.id ? '&project=' + encodeURIComponent(sc.id) : '') + (more ? '&before=' + MAIL.older : '');
}
async function mailLoad(more) {
  var turn = ++MAIL.listTurn;
  try {
    var got = await mailGet(mailListPath(more));
    if (turn !== MAIL.listTurn || !MAIL.host) return;
    // the quiet refresh must not throw away older pages already opened
    var ids = new Set(got.items.map(function(m) { return m.id; })), rest = MAIL.items.filter(function(m) { return !ids.has(m.id); });
    if (more) { MAIL.items = MAIL.items.filter(function(m) { return !ids.has(m.id); }).concat(got.items); MAIL.older = got.older; }
    else if (MAIL.quiet && MAIL.items.length > got.items.length) MAIL.items = got.items.concat(rest);
    else { MAIL.items = got.items; MAIL.older = got.older; }
    MAIL.waiting = got.waiting; if (MAIL.which === 'mine') MAIL.unread = got.waiting; MAIL.loaded = true; mailPaintList();
    // one agent's mail is read through a list of everyone's: older pages are read until something shows
    if (MAIL.scope.kind === 'agent' && MAIL.older && !mailInScope(MAIL.items, MAIL.scope).length && !more) mailLoad(true);
  } catch (e) {
    if (turn !== MAIL.listTurn || MAIL.quiet || !MAIL.host) return;
    var list = mailEl('mail-list'); MAIL.listed = null;
    if (list) list.innerHTML = '<p class="home-result bad" role="alert">Could not read the messages. ' + homeText(e.message) + '</p>';
  }
}
function mailTell(id) { if (typeof MAIL.onOpen === 'function') MAIL.onOpen(id); }
async function mailRead(id, focus) {
  var turn = ++MAIL.turn; MAIL.flash = '';
  Object.assign(MAIL, { open: id, about: null, writing: false, busy: '', said: null, failed: null });
  mailTell(id);
  mailPaint(); mailPaintList();
  try {
    var got = await mailGet('/messages/' + id);
    if (turn !== MAIL.turn) return;
    MAIL.open = got.id; MAIL.about = got;
  } catch (e) { if (turn !== MAIL.turn) return; MAIL.failed = e.message; }
  mailPaint(); mailPaintList();
  if (focus && MAIL.about && mailEl('mail-body')) mailEl('mail-body').focus({ preventScroll: true });
}
async function mailEarlier() {
  var turn = MAIL.turn, a = MAIL.about; if (!a || !a.older || MAIL.reading) return;
  MAIL.reading = true;
  try {
    var got = await mailGet('/messages/' + MAIL.open + '?before=' + a.older);
    if (turn === MAIL.turn) { a.items = got.items.concat(a.items); a.older = got.older; mailPaint(true); }
  } catch (e) { if (turn === MAIL.turn) { MAIL.said = { ok: false, detail: e.message }; mailPaintBox(); } }
  finally { MAIL.reading = false; }
}
function mailBack() {
  MAIL.turn++; var was = MAIL.open;
  Object.assign(MAIL, { open: null, about: null, writing: false, said: null, busy: '', failed: null });
  mailTell(null);
  mailPaint(); mailPaintList();
  var b = was && MAIL.host && MAIL.host.querySelector('[data-mail="' + was + '"]'); if (b) b.focus();
}
// Under one agent the "To" box is already filled in with that agent.
function mailDefaultTo() {
  var sc = MAIL.scope || {};
  if (MAIL.to || sc.kind !== 'agent' || !MAIL.people) return;
  var name = String(sc.name || '').toLowerCase(), found = MAIL.people.find(function(p) { return String(p.name).toLowerCase() === name || p.id === sc.id; });
  if (found) MAIL.to = found.id;
}
async function mailWrite(to) {
  var turn = ++MAIL.turn; MAIL.flash = '';
  Object.assign(MAIL, { writing: true, open: null, about: null, said: null, busy: '', failed: null, to: to || MAIL.to });
  mailDefaultTo();
  mailPaint(); mailPaintList(); mailPaintBox('mail-to');
  if (MAIL.people) return;
  try { MAIL.people = (await mailGet('/messages/people')).people; mailDefaultTo(); }
  catch (e) { MAIL.said = { ok: false, detail: 'Could not read who there is to write to. ' + e.message }; }
  if (turn === MAIL.turn) mailPaintBox('mail-to');
}
async function mailSend() {
  var key = mailDraftKey(MAIL), text = (MAIL.drafts[key] || '').trim(), turn = MAIL.turn;
  if (MAIL.busy) return;
  if (MAIL.writing && !MAIL.to) { MAIL.said = { ok: false, detail: 'Pick who it is for.' }; mailPaintBox('mail-to'); return; }
  if (!text) { MAIL.said = { ok: false, detail: 'Nothing was typed.' }; mailPaintBox('mail-text'); return; }
  MAIL.busy = 'Sending…'; MAIL.said = null; mailPaintBox();
  var out = await homePost('/messages/send', MAIL.writing ? { to: MAIL.to, text: text } : { exchange: MAIL.open, text: text });
  if (out.ok) delete MAIL.drafts[key];  // kept on failure, so nothing typed is ever lost
  if (out.ok) { MAIL.quiet = false; mailLoad(); }
  if (turn !== MAIL.turn) return;
  MAIL.busy = '';
  if (!out.ok) { MAIL.said = { ok: false, detail: out.detail || 'It was not sent.' }; mailPaintBox('mail-text'); return; }
  // back on the list the line is said above it, since the writing pane is gone
  if (MAIL.writing) { mailBack(); MAIL.flash = 'Sent.'; mailPaintList(); }
  else { await mailRead(MAIL.open); MAIL.said = { ok: true, detail: 'Sent.' }; mailPaintBox('mail-text'); }
}
async function mailDone() {
  var id = MAIL.open, turn = MAIL.turn; if (!id || MAIL.busy) return;
  MAIL.busy = 'Marking…'; mailPaint(true);
  // a letter folded into this row is settled with it, or its unread would stay for ever
  var row = (typeof detOneRowEach === 'function' ? detOneRowEach(MAIL.items) : MAIL.items).find(function(m) { return m.id === id; });
  var out = await homePost('/messages/done', { exchanges: [id].concat((row && row.also) || []) });
  MAIL.quiet = false; mailLoad();
  if (turn !== MAIL.turn) return;
  MAIL.busy = '';
  if (out.ok) { MAIL.about.waiting = 0; MAIL.about.items.forEach(function(m) { m.waiting = false; }); MAIL.said = { ok: true, detail: 'Marked as done.' }; }
  else MAIL.said = { ok: false, detail: out.detail || 'It could not be marked.' };
  mailPaint(true);
}
function mailSwitchList(which) {
  Object.assign(MAIL, { which: which, items: [], older: null, quiet: false, listed: null, loaded: false });
  var list = mailEl('mail-list'); if (list) list.innerHTML = '<p class="home-quiet">Loading…</p>';
  mailLoad();
}
function mailInside(e) { return !!(MAIL.host && e.target && e.target.closest && MAIL.host.contains(e.target) && e.target.closest('.mailpane')); }
function mailClick(e) {
  if (!mailInside(e)) return;
  var row = e.target.closest('[data-mail]'); if (row) { mailRead(Number(row.dataset.mail), true); return; }
  var tab = e.target.closest('[data-mail-list]');
  if (tab) { mailSwitchList(tab.dataset.mailList); return; }
  var b = e.target.closest('[data-mail-do]'); if (!b) return;
  var act = { more: function() { mailLoad(true); }, earlier: mailEarlier, back: mailBack, done: mailDone, write: function() { mailWrite(); }, retry: function() { mailRead(MAIL.open); } }[b.dataset.mailDo];
  if (act) act();
}

// ── The way in ──────────────────────────────────────────────────────────────
const MAIL_KEYS = { 'for-you': 'mine', between: 'agents', automatic: 'auto' };
// What Details asks for: one of the three lists by name, or an exchange (a number, or m:<number>).
function mailAsk(open) {
  if (typeof open === 'string' && MAIL_KEYS[open]) return { list: MAIL_KEYS[open] };
  var m = /^(?:m:)?(\d+)$/.exec(String(open == null ? '' : open));
  return m ? { exchange: Number(m[1]) } : {};
}
function mailSameScope(a, b) { return !!a && !!b && a.kind === b.kind && (a.id || null) === (b.id || null); }
// Draw the mail into `host`; Details calls this again after each of its own repaints, so it is safe
// to call at any time: what is typed, the exchange being read, the lists and their scroll stay as
// they are, and only a new host (Details drew its box again) is filled in again, from what is held.
// opts.scope: whose mail. opts.open: 'for-you' | 'between' | 'automatic' (the list to show, once per
// ask) or an exchange to read. opts.onOpen(id): told when the exchange being read changes (null when
// none), so the caller can keep its address current.
function mailMount(host, opts) {
  opts = opts || {};
  var scope = opts.scope || { kind: 'global' }, ask = mailAsk(opts.open);
  if (opts.onOpen) MAIL.onOpen = opts.onOpen;
  var drawn = MAIL.host === host && mailSameScope(MAIL.scope, scope) && !!host.querySelector('.mailpane');
  if (!drawn) {
    if (MAIL.host && MAIL.host !== host && MAIL.host.isConnected) MAIL.host.innerHTML = '';
    // another agent's or project's mail is another list; a message half written is kept as typed
    if (!mailSameScope(MAIL.scope, scope)) Object.assign(MAIL, { items: [], older: null, to: '', open: null, about: null, failed: null, said: null, busy: '', flash: '', which: 'mine', loaded: false, scroll: {}, focus: null, lastAsked: null });
    MAIL.host = host; MAIL.scope = scope; MAIL.listed = null; MAIL.quiet = true;
    host.innerHTML = mailFrameHtml(MAIL);
    clearInterval(MAIL.timer);
    if (!MAIL.woken && typeof netWake === 'function') { MAIL.woken = true; netWake(function() { if (MAIL.host && mailMounted()) { MAIL.quiet = true; mailLoad(); } }); }
    MAIL.timer = setInterval(function() {
      if (MAIL.host && !mailMounted()) { mailUnmount(); return; } // its page was drawn again: nothing to refresh
      if (MAIL.host && !document.hidden) { MAIL.quiet = true; mailLoad(); }
    }, 15000);
    mailLoad(); mailPaintList();
    if (MAIL.writing) { mailPaint(); if (!MAIL.people) mailWrite(); }
    else if (MAIL.open && !MAIL.about) { var again = MAIL.open; MAIL.open = null; mailRead(again); }
    else mailPaint();
    mailRestore();
  }
  // what was asked for, once: a list by name, or an exchange not already being read
  if (ask.exchange && ask.exchange !== MAIL.open) mailRead(ask.exchange);
  else if (ask.list && opts.open !== MAIL.lastAsked && ask.list !== MAIL.which) mailSwitchList(ask.list);
  MAIL.lastAsked = opts.open == null ? null : opts.open;
}
// Back to where the reader was in a box that was drawn again: scroll, and a field being typed in.
function mailRestore() {
  var list = mailEl('mail-list'), body = mailEl('mail-body');
  if (list && MAIL.scroll.list != null) list.scrollTop = MAIL.scroll.list;
  if (body && MAIL.scroll.body != null) body.scrollTop = MAIL.scroll.body;
  var f = MAIL.focus, t = f && mailEl(f.id);
  if (t) { t.focus({ preventScroll: true }); try { t.setSelectionRange(f.at, f.at); } catch (e) { /* not a text field */ } }
}
// One meaning of "unread" everywhere: not read by the operator, and addressed to the operator (mail
// between agents and automatic reports never count). `items` are exchange rows. Under everyone's mail
// it is the server's own count (the same one the status bar gives); under one agent or project, the
// rows of that scope that wait.
function mailUnreadOf(items, scope) {
  var sc = scope || (typeof DET !== 'undefined' && DET.scope) || MAIL.scope || { kind: 'global' };
  if (sc.kind === 'global' && MAIL.unread != null) return MAIL.unread;
  return (items || []).reduce(function(n, r) { var m = r.raw || r; return n + (m.waiting ? 1 : 0) + (m.alsoNew || 0); }, 0);  // a letter folded into a row still counts
}
// What Details' overview shows for Mail: three rows. "For you" says how many are new, in words;
// mail between agents and automatic reports carry no number at all.
function mailGroupRows(rows) {
  mailCountsRead();
  var newest = function(list) { return list.reduce(function(m, r) { return String(r.at || '') > String(m || '') ? r.at : m; }, null); };
  var known = function(k) { return MAIL.counts[k] || { at: null }; };
  var fresh = mailUnreadOf(rows);
  return [{ key: 'for-you', title: fresh ? 'For you, ' + fresh + ' new' : 'For you', n: null, at: newest(rows || []) },
    { key: 'between', title: 'Between agents', n: null, at: known('agents').at },
    { key: 'automatic', title: 'Automatic', n: null, at: known('auto').at }];
}
async function mailCountsRead() {
  if (typeof fetch !== 'function' || typeof document === 'undefined' || Date.now() - MAIL.countedAt < 60000) return;
  MAIL.countedAt = Date.now();
  var sc = MAIL.scope || {}, project = sc.kind === 'project' && sc.id ? '&project=' + encodeURIComponent(sc.id) : '';
  try {
    // the newest time of each list, and what is unread (the one count, which the server gives with any list)
    await Promise.all(['agents', 'auto', 'mine'].map(async function(k) {
      var got = await mailGet('/messages?which=' + k + '&limit=40' + project), items = mailInScope(got.items, sc);
      if (k === 'mine') { MAIL.unread = got.waiting; return; }
      MAIL.counts[k] = { at: items.length ? items[0].at : null };
    }));
    if (typeof detPaint === 'function') detPaint(); // not forced: whatever is being typed stays
  } catch (e) { /* the counts stay unknown */ }
}
function mailUnmount() {
  clearInterval(MAIL.timer); MAIL.timer = 0; MAIL.turn++; MAIL.listTurn++;
  if (MAIL.host) MAIL.host.innerHTML = '';
  MAIL.host = null; MAIL.onOpen = null; MAIL.lastAsked = null; MAIL.focus = null;
}
function mailMounted() { return !!(MAIL.host && document.body.contains(MAIL.host)); }
const OsirisMail = { mount: mailMount, unmount: mailUnmount, mounted: mailMounted, open: mailOpen, write: mailWrite, groupRows: mailGroupRows, unreadOf: mailUnreadOf, state: MAIL };
// From anywhere in the console: open the mail of everyone (or of one scope), with one exchange read.
// openMail(id) in details.js does it for everyone's mail; this is the same for one scope.
function mailOpen(id, scope) {
  var s = scope || { kind: 'global' };
  return typeof openDetails === 'function' ? openDetails(s.kind === 'agent' ? 'agent:' + s.id : s.kind === 'project' ? 'project:' + s.id : 'global', 'mail', id != null ? 'm:' + id : null) : undefined;
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', mailClick);
  // where the reader is in the box, kept so a box drawn again can put them back
  document.addEventListener('scroll', function(e) {
    var t = e.target; if (!MAIL.host || !t || !t.id || !MAIL.host.contains(t)) return;
    if (t.id === 'mail-list') MAIL.scroll.list = t.scrollTop; else if (t.id === 'mail-body') MAIL.scroll.body = t.scrollTop;
  }, true);
  var mailFocus = function(e) {
    var t = e.target; if (!MAIL.host || !t || !t.id || !MAIL.host.contains(t) || !/^(mail-text|mail-to)$/.test(t.id)) return;
    MAIL.focus = { id: t.id, at: t.selectionStart == null ? 0 : t.selectionStart };
  };
  document.addEventListener('focusin', mailFocus); document.addEventListener('input', mailFocus); document.addEventListener('keyup', mailFocus);
  document.addEventListener('focusout', function(e) { if (e.target && e.target.isConnected && MAIL.focus && e.target.id === MAIL.focus.id) MAIL.focus = null; });
  document.addEventListener('submit', function(e) { if (mailInside(e) && e.target.matches('.mail-form')) { e.preventDefault(); mailSend(); } });
  document.addEventListener('change', function(e) { if (mailInside(e) && e.target.id === 'mail-to') MAIL.to = e.target.value; });
  document.addEventListener('input', function(e) {
    if (!mailInside(e)) return;
    if (e.target.id === 'mail-text') MAIL.drafts[mailDraftKey(MAIL)] = e.target.value;
  });
  document.addEventListener('keydown', function(e) { if (mailInside(e) && e.target.id === 'mail-text' && e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing) { e.preventDefault(); mailSend(); } });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { mailUnreadOf, mailGroupRows, mailAsk, mailNames, mailRowHtml, mailListHtml, mailBodyHtml, mailHeadHtml, mailBoxHtml, mailInScope, mailFrameHtml, mailListPath, OsirisMail, MAIL, mailMount, mailUnmount };
