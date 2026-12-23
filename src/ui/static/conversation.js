/* Conversations: read a session and carry it on, without leaving the console. The list is the
 * same one Home shows; the text comes from GET /sessions/{job}/conversation and its stream
 * (src/orchestrator/conversation.py); words go out through POST /home/send, as on Home. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homeAgo, homeCan, homePost } = require('./home.js');
}
const TALK_KEY = 'osiris.conversation';
const TALK_STATE = { working: 'Working', waiting: 'Waiting on you', idle: 'Idle', finished: 'Finished', stopped: 'Stopped' };
// job: whose conversation is open. items: what is drawn, oldest first. turn: which opening of a
// conversation is current, so a slow answer to an earlier one is dropped.
const TALK = { job: null, about: null, items: [], older: null, source: null, turn: 0, drafts: {}, pending: null, busy: '', said: null, follow: true };

// ── Text ────────────────────────────────────────────────────────────────────
// What an agent wrote is Markdown, and may quote anything: HTML in it is shown, never run, a
// link must be a web address, and a picture is only its description (loading it would call out).
function talkMarkdown(text, lib) {
  lib = lib || (typeof marked !== 'undefined' ? marked : null);
  if (!lib) return '<p class="talk-plain">' + homeText(text) + '</p>';
  if (!talkMarkdown.reader) {
    var r = new lib.Renderer();
    r.html = function(html) { return homeText(html); };
    r.image = function(href, title, alt) { return homeText(alt || 'picture'); };
    r.link = function(href, title, words) {
      return /^https?:\/\//i.test(href || '') ? '<a href="' + homeText(href) + '" target="_blank" rel="noopener noreferrer">' + words + '</a>' : words;
    };
    talkMarkdown.reader = new lib.Marked({ renderer: r, gfm: true, breaks: true });
  }
  return talkMarkdown.reader.parse(String(text || ''));
}

// Steps an agent took one after another are one quiet line that opens; words are what you read.
function talkGroups(items) {
  var out = [];
  items.forEach(function(it) {
    var last = out[out.length - 1];
    if (it.who === 'tool' || it.who === 'note') {
      if (last && last.kind === it.who) last.items.push(it);
      else out.push({ kind: it.who, id: it.id, items: [it] });
    } else out.push({ kind: it.who, id: it.id, items: [it] });
  });
  return out;
}
function talkStepHtml(it) {
  var t = it.tool || {}, state = t.ok === false ? 'failed' : t.ok == null ? 'running' : '';
  var line = '<span class="talk-step-name">' + homeText(t.name) + '</span> ' + homeText(t.summary) +
    (state ? ' <span class="talk-step-state ' + state + '">' + (state === 'failed' ? 'failed' : 'running…') + '</span>' : '');
  return t.detail ? '<details data-key="s' + homeText(it.id) + '"><summary>' + line + '</summary><pre>' + homeText(t.detail) + '</pre></details>' : '<div class="talk-step">' + line + '</div>';
}
function talkGroupHtml(g, name, now) {
  var first = g.items[0], when = '<span class="talk-when">' + homeAgo(first.at, now) + '</span>';
  if (g.kind === 'tool') {
    var failed = g.items.filter(function(i) { return i.tool && i.tool.ok === false; }).length;
    var last = g.items[g.items.length - 1].tool || {};
    if (g.items.length === 1) return '<div class="talk-steps">' + talkStepHtml(first) + '</div>';
    return '<details class="talk-steps" data-key="g' + homeText(g.id) + '"><summary>' + g.items.length + ' steps' +
      (failed ? ', ' + failed + ' failed' : '') + ' · last: ' + homeText(last.name) + ' ' + homeText(last.summary) + '</summary>' +
      g.items.map(talkStepHtml).join('') + '</details>';
  }
  if (g.kind === 'note') {
    return '<details class="talk-note" data-key="n' + homeText(g.id) + '"><summary>' + (g.items.length === 1 ? 'Automatic message' : g.items.length + ' automatic messages') + '</summary>' +
      g.items.map(function(i) { return '<pre>' + homeText(i.text) + '</pre>'; }).join('') + '</details>';
  }
  return '<article class="talk-turn ' + (g.kind === 'you' ? 'you' : 'agent') + '"><header>' + (g.kind === 'you' ? 'You' : homeText(name)) + ' ' + when + '</header>' +
    (g.kind === 'you' ? '<div class="talk-plain">' + homeText(first.text) + '</div>' : talkMarkdown(first.text)) + '</article>';
}
// A new id goes at the end. A known id is the same item further along: a step's result brings
// only what changed, so it is laid over what is there.
function talkMerge(items, fresh) {
  var at = {}, out = items.slice();
  out.forEach(function(i, n) { at[i.id] = n; });
  fresh.forEach(function(i) {
    if (i.id in at) {
      var was = out[at[i.id]];
      var tool = i.tool && Object.assign({}, was.tool, i.tool), had = (was.tool || {}).detail;
      // a step begun before the page opened gets its result alone: keep the command above it
      if (tool && had && tool.detail && tool.detail.indexOf(had) !== 0) tool.detail = had + '\n\n' + tool.detail;
      out[at[i.id]] = Object.assign({}, was, i, tool ? { tool: tool } : {});
    } else if (i.who) { at[i.id] = out.length; out.push(i); }
  });
  return out;
}

// ── Page ────────────────────────────────────────────────────────────────────
function talkListHtml(sessions, job, now) {
  var by = {};
  sessions.forEach(function(s) { (by[s.project] = by[s.project] || []).push(s); });
  return Object.keys(by).sort().map(function(p) {
    return '<h3>' + homeText(p) + '</h3>' + by[p].map(function(s) {
      return '<button type="button" class="talk-pick" data-job="' + homeText(s.id) + '"' + (s.id === job ? ' aria-current="true"' : '') + ' title="' + homeText(s.line) + '">' +
        '<span class="home-dot ' + s.state + '"></span><span class="talk-pick-name">' + homeText(s.name) + '</span><span class="talk-when">' + (TALK_STATE[s.state] || '') + '</span></button>';
    }).join('');
  }).join('') || '<p class="home-quiet">No sessions in the last day.</p>';
}
function talkHeadHtml(a) {
  if (!a) return '';
  return '<h2>' + homeText(a.name) + '</h2><span class="home-dot ' + a.state + '"></span><span class="talk-when">' + (TALK_STATE[a.state] || '') + ' · ' + homeText(a.project) + '</span><span class="talk-space"></span>' +
    (a.object ? '<button type="button" class="home-act" data-talk="map">On the map</button>' : '') +
    (/^https:\/\/claude\.ai\//.test(a.url || '') ? '<a class="home-act" href="' + homeText(a.url) + '" target="_blank" rel="noopener">Open in claude.ai</a>' : '');
}
function talkBoxHtml(a, talk) {
  if (!a) return '';
  var send = homeCan(a, 'send'), resume = homeCan(a, 'resume');
  var said = talk.said ? '<div class="home-result ' + (talk.said.ok ? 'ok' : 'bad') + '" role="' + (talk.said.ok ? 'status' : 'alert') + '">' + homeText(talk.said.detail) + '</div>' : '';
  if (!send && !resume) return said + '<p class="home-quiet">This session is open in a window of its own, so it can only be read here.</p>';
  return said + '<form class="talk-form"><label for="talk-text">' + (send ? 'Message ' + homeText(a.name) : homeText(a.name) + ' is not running. Sending starts it again.') + '</label>' +
    '<textarea id="talk-text" class="home-text" rows="2"' + (talk.busy ? ' readonly' : '') + '>' + homeText(talk.drafts[a.id] || '') + '</textarea>' +
    '<div class="home-formrow"><button type="submit" class="home-act"' + (talk.busy ? ' disabled aria-busy="true"' : '') + '>' + (talk.busy || (send ? 'Send' : 'Start and send')) + '</button>' +
    '<span class="home-hint">Enter sends, Shift+Enter starts a new line</span></div></form>';
}
function talkBodyHtml(talk, now) {
  var a = talk.about, name = a ? a.name : '';
  return (talk.older ? '<button type="button" class="home-act talk-older" data-talk="older">Show earlier</button>' : talk.items.length ? '<p class="home-quiet talk-older">This is where it began.</p>' : '') +
    talkGroups(talk.items).map(function(g) { return talkGroupHtml(g, name, now); }).join('') +
    (talk.pending ? '<article class="talk-turn you waiting"><header>You <span class="talk-when">delivered, not read yet</span></header><div class="talk-plain">' + homeText(talk.pending) + '</div></article>' : '') +
    (!talk.items.length && !talk.pending ? '<p class="home-quiet">Nothing has been said here yet.</p>' : '');
}

function talkEl(id) { return document.getElementById(id); }
function talkOpenNow() { return typeof ACTIVE_SURFACE !== 'undefined' && ACTIVE_SURFACE === 'conversations'; }
function talkClose() { if (TALK.reads) TALK.reads.abort(); TALK.reads = new AbortController(); if (TALK.source) { TALK.source.close(); TALK.source = null; } TALK.turn++; }
function talkSessions() { return (typeof HOME_DATA !== 'undefined' && HOME_DATA && HOME_DATA.sessions) || []; }

// Redraw the words. Whoever is reading further up stays where they are.
function talkPaint(keepFromBottom) {
  var box = talkEl('talk-body'); if (!box) return;
  var sel = window.getSelection();
  if (String(sel) && box.contains(sel.anchorNode) && !keepFromBottom) { TALK.behind = true; return; } // a selection is not pulled away
  TALK.behind = false;
  var open = new Set(Array.from(box.querySelectorAll('details[open]')).map(function(e) { return e.dataset.key; }));
  var fromBottom = box.scrollHeight - box.scrollTop, top = box.scrollTop;
  box.innerHTML = talkBodyHtml(TALK, Date.now());
  box.querySelectorAll('details').forEach(function(e) { e.open = open.has(e.dataset.key); });
  box.scrollTop = keepFromBottom ? box.scrollHeight - fromBottom : TALK.follow ? box.scrollHeight : top;
  talkEl('talk-latest').hidden = TALK.follow;
}
function talkPaintFrame() {
  var now = Date.now(), list = talkEl('talk-list'); if (!list) return;
  var html = talkListHtml(talkSessions(), TALK.job, now);
  if (TALK.listed !== html) { list.innerHTML = html; TALK.listed = html; }
  if (list.dataset.job !== TALK.job) { // show which one is open, once, and never fight the reader's scrolling
    var here = list.querySelector('[aria-current]');
    if (here) { here.scrollIntoView({ block: 'nearest', inline: 'nearest' }); list.dataset.job = TALK.job; }
  }
  talkEl('talk-head').innerHTML = talkHeadHtml(TALK.about);
}
function talkPaintBox(focus) {
  var box = talkEl('talk-box'); if (!box) return;
  var had = document.activeElement && document.activeElement.id === 'talk-text' ? document.activeElement.selectionStart : null;
  box.innerHTML = talkBoxHtml(TALK.about, TALK);
  var t = talkEl('talk-text');
  if (t && (focus || had != null)) { t.focus({ preventScroll: true }); if (had != null) t.setSelectionRange(had, had); }
}
// Home is read every few seconds anyway; its rows say who is running and what can be done.
function talkFromHome() {
  if (!talkOpenNow()) return;
  var row = talkSessions().find(function(s) { return s.id === TALK.job; });
  if (row && TALK.about) {
    var could = JSON.stringify(TALK.about.can);
    TALK.about = Object.assign({}, TALK.about, row);
    if (JSON.stringify(row.can) !== could && !TALK.busy) talkPaintBox();
  }
  talkPaintFrame();
}

async function talkRead(job, before) {
  var res = await fetch('/sessions/' + encodeURIComponent(job) + '/conversation?limit=60' + (before ? '&before=' + encodeURIComponent(before) : ''), { signal: TALK.reads.signal });
  var out = null; try { out = await res.json(); } catch (e) { /* not JSON */ }
  if (!res.ok || !out || !Array.isArray(out.items)) throw new Error((out && typeof out.detail === 'string' && out.detail) || 'The console answered with error ' + res.status + '.');
  return out;
}
async function talkOpen(job, focus) {
  talkClose();
  var turn = TALK.turn;
  var row = talkSessions().find(function(s) { return s.id === job; });
  Object.assign(TALK, { job: job, about: row || null, items: [], older: null, pending: null, busy: '', said: null, follow: true });
  try { sessionStorage.setItem(TALK_KEY, job); } catch (e) { /* a reload then asks again */ }
  talkPaintFrame(); talkPaintBox();
  var body = talkEl('talk-body'); if (body) body.innerHTML = '<p class="home-quiet">Loading…</p>';
  try {
    var got = await talkRead(job);
    if (turn !== TALK.turn) return;
    TALK.about = Object.assign({}, got, { items: null }, row || {});
    TALK.items = got.items; TALK.older = got.older;
    talkPaintFrame(); talkPaintBox(focus); talkPaint();
    talkListen(job, got.latest, turn);
  } catch (e) {
    if (turn !== TALK.turn || !body) return;
    body.innerHTML = '<p class="home-result bad" role="alert">Could not read this conversation. ' + homeText(e.message) + '</p><button type="button" class="home-act" data-talk="retry">Try again</button>';
  }
}
function talkListen(job, after, turn) {
  var source = TALK.source = new EventSource('/sessions/' + encodeURIComponent(job) + '/conversation/stream' + (after ? '?after=' + encodeURIComponent(after) : ''));
  var take = function(ev) {
    if (turn !== TALK.turn) { source.close(); return; }
    var it; try { it = JSON.parse(ev.data); } catch (e) { return; }
    if (it.who === 'you') TALK.pending = null;
    TALK.items = talkMerge(TALK.items, [it]);
    cancelAnimationFrame(TALK.frame); TALK.frame = requestAnimationFrame(function() { talkPaint(); });
  };
  source.addEventListener('item', take);
  source.addEventListener('update', take);
  source.addEventListener('reset', function() { if (turn === TALK.turn) talkOpen(job); });
  // The browser reconnects by itself and says where it was; only a refusal ends it for good.
  source.onerror = function() {
    if (turn !== TALK.turn || source.readyState !== EventSource.CLOSED) return;
    TALK.said = { ok: false, detail: 'New words no longer arrive here. Open the conversation again to carry on.' }; talkPaintBox();
  };
}
async function talkOlder() {
  var turn = TALK.turn, before = TALK.older; if (!before || TALK.reading) return;
  TALK.reading = true;
  try {
    var got = await talkRead(TALK.job, before);
    if (turn !== TALK.turn) return;
    TALK.items = got.items.concat(TALK.items); TALK.older = got.older; talkPaint(true);
  } catch (e) { if (turn === TALK.turn) { TALK.said = { ok: false, detail: e.message }; talkPaintBox(); } }
  finally { TALK.reading = false; }
}
async function talkSend() {
  var a = TALK.about, text = a && (TALK.drafts[a.id] || '').trim(), turn = TALK.turn;
  if (!text || TALK.busy) return;
  TALK.said = null;
  var done = function(out) { if (turn !== TALK.turn) return false; TALK.busy = ''; TALK.said = out; talkPaintBox(true); return true; };
  if (!homeCan(a, 'send')) {
    TALK.busy = 'Starting…'; talkPaintBox();
    var woke = await homePost('/home/resume', { sessions: [a.id] }), first = (woke.results || [])[0] || woke;
    if (!first.ok) { done({ ok: false, detail: first.detail || 'It could not be started.' }); return; }
    if (turn === TALK.turn) TALK.about = Object.assign({}, TALK.about, { can: ['send'], state: 'idle' });
  }
  TALK.busy = 'Sending…'; if (turn === TALK.turn) talkPaintBox();
  var out = await homePost('/home/send', { session: a.id, text: text });
  if (out.ok) delete TALK.drafts[a.id];  // kept on failure, so nothing typed is ever lost
  if (done(out.ok ? null : { ok: false, detail: out.detail || 'It was not delivered.' }) && out.ok) { TALK.pending = text; TALK.follow = true; talkPaint(); }
}

function talkClick(e) {
  if (!e.target.closest || !e.target.closest('.talk')) return;
  var pick = e.target.closest('[data-job]'); if (pick) { talkOpen(pick.dataset.job, true); return; }
  var b = e.target.closest('[data-talk]'); if (!b) return;
  var what = b.dataset.talk;
  if (what === 'older') talkOlder();
  else if (what === 'retry') talkOpen(TALK.job);
  else if (what === 'latest') { TALK.follow = true; talkPaint(); }
  else if (what === 'map' && TALK.about) homeOnMap(TALK.about.object);
}
// From anywhere in the console: open this session's conversation.
async function openConversation(job) {
  try { sessionStorage.setItem(TALK_KEY, job); } catch (e) { /* private window */ }
  TALK.job = job;
  await switchSurface('conversations');
}
// The session that was active most recently, running ones before ended ones.
function talkLatest(sessions) {
  var live = (sessions || []).filter(function(s) { return s.state !== 'finished' && s.state !== 'stopped'; });
  var pool = live.length ? live : (sessions || []);
  var best = null;
  pool.forEach(function(s) { if (!best || String(s.at || '') > String(best.at || '')) best = s; });
  return best ? best.id : null;
}
async function renderConversations() {
  showPanel();
  var turn = PANEL_TURN;
  $('result').innerHTML = '<div class="talk"><nav id="talk-list" class="talk-list" aria-label="Sessions"></nav><section class="talk-main"><div id="talk-head" class="talk-head"></div>' +
    '<div id="talk-body" class="talk-body" tabindex="0" aria-label="Conversation"></div><button type="button" id="talk-latest" class="home-act talk-latest" data-talk="latest" hidden>Newest ↓</button><div id="talk-box" class="talk-box"></div></section></div>';
  delete $('result').dataset.home; TALK.listed = null;
  var body = talkEl('talk-body');
  body.addEventListener('scroll', function() {
    TALK.follow = body.scrollHeight - body.scrollTop - body.clientHeight < 60;
    talkEl('talk-latest').hidden = TALK.follow;
  });
  if (typeof HOME_DATA !== 'undefined' && !HOME_DATA) { try { await homeLoad(); } catch (e) { /* the list stays empty until the next read */ } }
  if (turn !== PANEL_TURN) return;
  var job = TALK.job; if (!job) try { job = sessionStorage.getItem(TALK_KEY); } catch (e) { /* none kept */ }
  // nothing picked yet: open the most recently active session, so the page never opens empty
  if (!job) job = talkLatest(typeof HOME_DATA !== 'undefined' && HOME_DATA ? HOME_DATA.sessions : []);
  if (job) talkOpen(job, true);
  else { talkPaintFrame(); body.innerHTML = '<p class="home-quiet">Pick a session to read it and talk to it.</p>'; }
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', talkClick);
  document.addEventListener('submit', function(e) { if (e.target.matches('.talk-form')) { e.preventDefault(); talkSend(); } });
  document.addEventListener('input', function(e) { if (e.target.id === 'talk-text' && TALK.about) TALK.drafts[TALK.about.id] = e.target.value; });
  document.addEventListener('keydown', function(e) { if (e.target.id === 'talk-text' && e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); talkSend(); } });
  document.addEventListener('selectionchange', function() { if (TALK.behind && !String(window.getSelection())) talkPaint(); });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { talkLatest, talkMarkdown, talkGroups, talkGroupHtml, talkMerge, talkBoxHtml, talkBodyHtml, talkListHtml, talkHeadHtml };
