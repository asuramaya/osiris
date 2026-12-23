/* Messages: mail between you and the agents, and among the agents. The list and the words come
 * from GET /messages and /messages/{id} (src/orchestrator/messages.py). Reading settles nothing;
 * answering or "Mark as done" does. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homeAgo } = require('./home.js');
  var { talkMarkdown } = require('./conversation.js');
}
const MAIL_LISTS = [['mine', 'For you'], ['agents', 'Between agents'], ['auto', 'Automatic']];
const MAIL_KEY = 'osiris.messages';
// open: the exchange being read. writing: a new message is being written. turn: which opening is
// current, so a slow answer to an earlier one is dropped. drafts: kept until they are sent.
const MAIL = { which: 'mine', q: '', items: [], older: null, waiting: 0, open: null, about: null, writing: false, people: null, to: '', drafts: {}, busy: '', said: null, turn: 0, listTurn: 0 };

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
function mailListHtml(mail, now) {
  var empty = mail.q ? 'Nothing here has those words.' : mail.which === 'mine' ? 'Nobody has written to you.' : 'Nothing here.';
  return mail.items.map(function(m) { return mailRowHtml(m, mail.open, now); }).join('') +
    (mail.older ? '<button type="button" class="home-act mail-more" data-mail-do="more">Show older</button>' : '') +
    (mail.items.length ? '' : '<p class="home-quiet">' + empty + '</p>');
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
function mailBoxHtml(mail) {
  var said = mail.said ? '<div class="home-result ' + (mail.said.ok ? 'ok' : 'bad') + '" role="' + (mail.said.ok ? 'status' : 'alert') + '">' + homeText(mail.said.detail) + '</div>' : '';
  var key = mail.writing ? 'new' : mail.open, a = mail.about;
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

// ── Page ────────────────────────────────────────────────────────────────────
function mailEl(id) { return document.getElementById(id); }
function mailOpenNow() { return typeof ACTIVE_SURFACE !== 'undefined' && ACTIVE_SURFACE === 'messages' && !!mailEl('mail-list'); }
async function mailGet(path) {
  var res = await fetch(path), out = null;
  try { out = await res.json(); } catch (e) { /* not JSON */ }
  if (!res.ok || !out) throw new Error((out && typeof out.detail === 'string' && out.detail) || 'The console answered with error ' + res.status + '.');
  return out;
}
function mailPaintList() {
  var list = mailEl('mail-list'); if (!list) return;
  var had = document.activeElement && list.contains(document.activeElement) ? document.activeElement.dataset.mail : null;
  var html = mailListHtml(MAIL, Date.now());
  if (MAIL.listed !== html) { var top = list.scrollTop; list.innerHTML = html; list.scrollTop = top; MAIL.listed = html; }
  if (had) { var b = list.querySelector('[data-mail="' + had + '"]'); if (b) b.focus({ preventScroll: true }); }
  document.querySelectorAll('[data-mail-list]').forEach(function(b) { b.setAttribute('aria-pressed', b.dataset.mailList === MAIL.which); });
  var n = mailEl('mail-waiting'); if (n) { n.textContent = MAIL.waiting || ''; n.hidden = !MAIL.waiting; }
}
function mailPaint(keep) {
  var page = mailEl('mail-page'); if (!page) return;
  page.classList.toggle('writing', MAIL.writing);
  page.classList.toggle('reading', !!MAIL.open || MAIL.writing);  // a narrow screen shows one or the other
  mailEl('mail-head').innerHTML = mailHeadHtml(MAIL);
  var body = mailEl('mail-body'), from = body.scrollHeight - body.scrollTop;
  body.innerHTML = MAIL.writing ? '' : MAIL.failed ? '<p class="home-result bad" role="alert">Could not read this. ' + homeText(MAIL.failed) + '</p><button type="button" class="home-act" data-mail-do="retry">Try again</button>'
    : MAIL.about ? mailBodyHtml(MAIL.about, Date.now()) : '<p class="home-quiet">' + (MAIL.open ? 'Loading…' : 'Pick a message to read it, or write a new one.') + '</p>';
  body.scrollTop = keep ? body.scrollHeight - from : body.scrollHeight;
  mailPaintBox();
}
function mailPaintBox(focus) {
  var box = mailEl('mail-box'); if (!box) return;
  box.innerHTML = mailBoxHtml(MAIL); box.hidden = !box.innerHTML;
  if (focus) { var t = mailEl(focus); if (t) t.focus({ preventScroll: true }); }
}
async function mailLoad(more) {
  var turn = ++MAIL.listTurn;
  try {
    var got = await mailGet('/messages?which=' + MAIL.which + '&limit=40' + (MAIL.q ? '&q=' + encodeURIComponent(MAIL.q) : '') + (more ? '&before=' + MAIL.older : ''));
    if (turn !== MAIL.listTurn) return;
    // the quiet refresh must not throw away older pages already opened
    var ids = new Set(got.items.map(function(m) { return m.id; })), rest = MAIL.items.filter(function(m) { return !ids.has(m.id); });
    if (more) { MAIL.items = MAIL.items.filter(function(m) { return !ids.has(m.id); }).concat(got.items); MAIL.older = got.older; }
    else if (MAIL.quiet && MAIL.items.length > got.items.length) MAIL.items = got.items.concat(rest);
    else { MAIL.items = got.items; MAIL.older = got.older; }
    MAIL.waiting = got.waiting; mailPaintList();
  } catch (e) {
    if (turn !== MAIL.listTurn || MAIL.quiet) return;
    var list = mailEl('mail-list'); MAIL.listed = null;
    if (list) list.innerHTML = '<p class="home-result bad" role="alert">Could not read the messages. ' + homeText(e.message) + '</p>';
  }
}
async function mailRead(id, focus) {
  var turn = ++MAIL.turn;
  Object.assign(MAIL, { open: id, about: null, writing: false, busy: '', said: null, failed: null });
  try { sessionStorage.setItem(MAIL_KEY, id); } catch (e) { /* a reload then shows the list */ }
  mailPaint(); mailPaintList();
  try {
    var got = await mailGet('/messages/' + id);
    if (turn !== MAIL.turn) return;
    MAIL.open = got.id; MAIL.about = got;
  } catch (e) { if (turn !== MAIL.turn) return; MAIL.failed = e.message; }
  mailPaint(); mailPaintList();
  if (focus && MAIL.about) mailEl('mail-body').focus({ preventScroll: true });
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
  try { sessionStorage.removeItem(MAIL_KEY); } catch (e) { /* nothing kept */ }
  mailPaint(); mailPaintList();
  var b = was && document.querySelector('[data-mail="' + was + '"]'); if (b) b.focus();
}
async function mailWrite(to) {
  var turn = ++MAIL.turn;
  Object.assign(MAIL, { writing: true, open: null, about: null, said: null, busy: '', failed: null, to: to || MAIL.to });
  mailPaint(); mailPaintList(); mailPaintBox('mail-to');
  if (MAIL.people) return;
  try { MAIL.people = (await mailGet('/messages/people')).people; }
  catch (e) { MAIL.said = { ok: false, detail: 'Could not read who there is to write to. ' + e.message }; }
  if (turn === MAIL.turn) mailPaintBox('mail-to');
}
async function mailSend() {
  var key = MAIL.writing ? 'new' : MAIL.open, text = (MAIL.drafts[key] || '').trim(), turn = MAIL.turn;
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
  if (MAIL.writing) { mailBack(); MAIL.said = { ok: true, detail: 'Sent.' }; mailPaintBox(); }
  else { await mailRead(MAIL.open); MAIL.said = { ok: true, detail: 'Sent.' }; mailPaintBox('mail-text'); }
}
async function mailDone() {
  var id = MAIL.open, turn = MAIL.turn; if (!id || MAIL.busy) return;
  MAIL.busy = 'Marking…'; mailPaint(true);
  var out = await homePost('/messages/done', { exchanges: [id] });
  MAIL.quiet = false; mailLoad();
  if (turn !== MAIL.turn) return;
  MAIL.busy = '';
  if (out.ok) { MAIL.about.waiting = 0; MAIL.about.items.forEach(function(m) { m.waiting = false; }); MAIL.said = { ok: true, detail: 'Marked as done.' }; }
  else MAIL.said = { ok: false, detail: out.detail || 'It could not be marked.' };
  mailPaint(true);
}
function mailClick(e) {
  if (!e.target.closest || !e.target.closest('.mail')) return;
  var row = e.target.closest('[data-mail]'); if (row) { mailRead(Number(row.dataset.mail), true); return; }
  var tab = e.target.closest('[data-mail-list]');
  if (tab) { Object.assign(MAIL, { which: tab.dataset.mailList, items: [], older: null, quiet: false, listed: null }); mailEl('mail-list').innerHTML = '<p class="home-quiet">Loading…</p>'; mailLoad(); return; }
  var b = e.target.closest('[data-mail-do]'); if (!b) return;
  var act = { more: function() { mailLoad(true); }, earlier: mailEarlier, back: mailBack, done: mailDone, write: function() { mailWrite(); }, retry: function() { mailRead(MAIL.open); } }[b.dataset.mailDo];
  if (act) act();
}
// From anywhere in the console: open the exchange this message belongs to.
async function openMessage(id) {
  try { sessionStorage.setItem(MAIL_KEY, id); } catch (e) { /* private window */ }
  MAIL.open = id;
  await switchSurface('messages');
}
async function renderMessages() {
  showPanel();
  $('result').innerHTML = '<div class="talk mail" id="mail-page"><div class="mail-side"><div class="mail-tools"><button type="button" class="home-act" data-mail-do="write">New message</button>' +
    '<input id="mail-find" type="search" placeholder="Find in messages" aria-label="Find in messages" value="' + homeText(MAIL.q) + '">' +
    '<div class="mail-tabs" role="group" aria-label="Which messages">' + MAIL_LISTS.map(function(l) { return '<button type="button" data-mail-list="' + l[0] + '">' + l[1] + (l[0] === 'mine' ? ' <span id="mail-waiting" class="home-count" hidden></span>' : '') + '</button>'; }).join('') + '</div></div>' +
    '<div id="mail-list" class="mail-list" aria-label="Messages"><p class="home-quiet">Loading…</p></div></div>' +
    '<section class="talk-main"><div id="mail-head" class="talk-head"></div><div id="mail-body" class="talk-body" tabindex="0" aria-label="Message"></div><div id="mail-box" class="talk-box"></div></section></div>';
  delete $('result').dataset.home; MAIL.listed = null; MAIL.quiet = false;
  var open = MAIL.open; if (!open) try { open = Number(sessionStorage.getItem(MAIL_KEY)) || null; } catch (e) { /* none kept */ }
  mailLoad();
  if (MAIL.writing) mailWrite(); else if (open) mailRead(open); else mailPaint();
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', mailClick);
  document.addEventListener('submit', function(e) { if (e.target.matches('.mail-form')) { e.preventDefault(); mailSend(); } });
  document.addEventListener('change', function(e) { if (e.target.id === 'mail-to') MAIL.to = e.target.value; });
  document.addEventListener('input', function(e) {
    if (e.target.id === 'mail-text') MAIL.drafts[MAIL.writing ? 'new' : MAIL.open] = e.target.value;
    if (e.target.id === 'mail-find') { clearTimeout(MAIL.typing); MAIL.typing = setTimeout(function() { MAIL.q = e.target.value.trim(); MAIL.quiet = false; mailLoad(); }, 300); }
  });
  document.addEventListener('keydown', function(e) { if (e.target.id === 'mail-text' && e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing) { e.preventDefault(); mailSend(); } });
  setInterval(function() { if (mailOpenNow() && !document.hidden) { MAIL.quiet = true; mailLoad(); } }, 15000);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { mailNames, mailRowHtml, mailListHtml, mailBodyHtml, mailHeadHtml, mailBoxHtml };
