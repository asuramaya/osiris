/* Conversations between agents, and with you: each is about one thing, has a title, and says who is in it
 * and who is waited for. Their list is the Messages tab of the right side (side.js draws it through
 * convosList and convoEntryHtml); one that is opened stands in the middle, over the chat or the page that is
 * open there, which stays as it was and is back when it is closed. A message is one sentence, the rest of it
 * unfolds. What a program reports is a quiet line, never a message. Reading settles nothing.
 * From GET /conversations and /conversations/{id}; words go to POST /conversations/{id}/write. A server
 * without them answers 404: then `on` is false and the letters are read as before (mail.js). */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  Object.assign(globalThis, require('./home.js'), require('./side.js'));
}
const CONVO_PARTS = [['open', 'open'], ['you', 'for you'], ['finished', 'finished']];
// on: does the server have conversations (null: not asked yet). read: the list by level. open: the one in the middle.
const CONVOS = { on: null, read: {}, open: null, data: null, error: '', drafts: {}, to: {}, busy: false, said: null, turn: 0, timer: 0, sig: {}, unfolded: {}, back: null };

// ── The list ────────────────────────────────────────────────────────────────
function convosKey(sc) { return sc ? sc.kind + ':' + (sc.kind === 'agent' ? sc.name : sc.id || '') : ''; }
function convosPath(sc, before) {
  return '/conversations?level=' + (sc.kind === 'global' ? 'all' : sc.kind) + (sc.kind === 'project' ? '&project=' + encodeURIComponent(sc.id) : sc.kind === 'agent' ? '&agent=' + encodeURIComponent(sc.name) : '') + '&limit=100' + (before ? '&before=' + encodeURIComponent(before) : '');
}
async function convosLoad(sc) {
  if (!sc || CONVOS.on === false || (sc.kind === 'agent' && sc.name === sc.id)) return;   // an agent whose name is not read yet is asked for later
  try { CONVOS.read[convosKey(sc)] = await netJson(convosPath(sc)); CONVOS.on = true; }
  catch (e) { if (CONVOS.on === null && /404|not found/i.test((e && e.message) || '')) CONVOS.on = false; else throw e; }
}
function convoWaitsForYou(c) { return !!c.unread_for_you || (c.waiting || []).some(function(w) { return w.person === 'You' && !w.seen; }); }
function convosBy(sc) {
  var got = CONVOS.read[convosKey(sc)], out = { open: [], you: [], finished: [] };
  ((got && got.items) || []).forEach(function(c) { out[c.state === 'finished' ? 'finished' : 'open'].push(c); if (c.state !== 'finished' && convoWaitsForYou(c)) out.you.push(c); });
  // the convo of everyone in a project stands first, then the one that spoke last
  out.open.sort(function(a, b) { return (b.kind === 'project') - (a.kind === 'project') || String((b.last || {}).at || '').localeCompare(String((a.last || {}).at || '')); });
  return out;
}
function convosCount(sc) { return convosBy(sc).you.length; }
function convoTitle(c) { return c.kind === 'project' ? c.project + ', everyone' : c.title || convoNames(c.people); }
function convoNames(names, most) { names = names || []; most = most || 4; return names.slice(0, most).join(', ') + (names.length > most ? ' and ' + (names.length - most) + ' more' : ''); }
// "Waits for Ada", in amber when it is you
function convoWaits(c) {
  var w = (c.waiting || []).map(function(x) { return x.person; }).filter(function(n, i, all) { return all.indexOf(n) === i; });
  return w.length ? 'Waits for ' + convoNames(w.map(function(n) { return n === 'You' ? 'you' : n; }), 3) : '';
}
function convoOneLine(text) { return sideSplit(String(text || '').replace(/^[-*#>\s]+/, ''))[0]; }
// The name stands beside the words: "From Ada:" or "Ada to Bo:" before them says it again.
function convoSay(text, from) {
  var t = String(text || '').replace(/^[-*#>\s]+/, ''), n = String(from || '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); if (!n) return t;
  t = t.replace(new RegExp('^(?:from\\s+)?' + n + '(?:\\s+to\\s+[\\w-]+)?\\s*:\\s*', 'i'), ''); return t.charAt(0).toUpperCase() + t.slice(1);
}
// A program's notice in a person's words, where it is one that is known; else its own first line.
function convoNotice(text) {
  var t = String(text || ''), m;
  if ((m = /^(\S+) just (?:compaction|clear|resume)\b/.exec(t))) return m[1].charAt(0).toUpperCase() + m[1].slice(1) + ' started again with a fresh memory';
  if (/^deploy [0-9a-f]{7,}: .*back up/.test(t)) return 'A new version was put live';
  if ((m = /^stopping; assignment \S+ \((.*?)\)?: in progress/.exec(t))) return 'Stopped for now, not finished: ' + m[1];
  return convoOneLine(t);
}
function convoEntryHtml(c, now) {
  var last = c.last || {}, waits = convoWaits(c), yours = convoWaitsForYou(c), who = last.event || !last.from ? '' : last.from + ': ';
  return '<li class="sd-it rm-it"><button type="button" class="sd-open" data-convo="' + homeText(String(c.id)) + '"' + (String(c.id) === CONVOS.open ? ' aria-current="true"' : '') + '><span class="sd-mid"><span class="rm-top"><b>' + homeText(convoTitle(c)) + '</b><small>' + homeText(last.at ? sideShort(last.at, now) : '') + '</small></span>' +
    '<span class="rm-last">' + homeText(last.event ? convoNotice(last.text) : who + convoOneLine(convoSay(last.text, last.from))) + '</span><small' + (yours ? ' class="sd-amber"' : '') + '>' + homeText([waits || (c.kind === 'project' ? convoNames(c.people, 5) : c.title ? convoNames(c.people) : ''), c.unread_for_you ? c.unread_for_you + ' new for you' : ''].filter(Boolean).join(' · ')) + '</small></span></button></li>';
}

// ── One conversation ────────────────────────────────────────────────────────
// Reports of programs that follow each other are one line.
function convoRuns(items) {
  var out = [];
  (items || []).forEach(function(m) { var was = out[out.length - 1]; if (m.event && was && was.events) was.events.push(m); else out.push(m.event ? { events: [m] } : { m: m }); });
  return out;
}
// The words with the people named in them marked; only those who are in the conversation count.
function convoWords(text, people) {
  var names = (people || []).slice().sort(function(a, b) { return b.length - a.length; }).map(function(n) { return n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); });
  var html = homeText(text); if (!names.length) return html;
  return html.replace(new RegExp('(^|[\\s(])@(' + names.join('|') + ')(?![\\w-])', 'gi'), '$1<span class="rm-at">@$2</span>');
}
function convoNamed(text, people) { return (people || []).filter(function(n) { return n !== 'You' && new RegExp('(^|[\\s(])@' + n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![\\w-])', 'i').test(text); }); }
function convoStateHtml(m, c, now) {
  if (!m.ask) return '';
  var waits = (c.waiting || []).filter(function(w) { return String(w.message) === String(m.id); });
  if (!waits.length) return '<p class="rm-state ok">Answered</p>';
  return '<p class="rm-state">' + homeText(waits.map(function(w) { return (w.person === 'You' ? 'You were' : w.person + ' was') + ' asked' + (w.seen ? ', seen but not answered' : ''); }).join('. ') + ', ' + homeAgo(m.at, now)) + '</p>';
}
function convoMsgHtml(m, c, now) {
  var said = convoSay(m.text, m.from), cut = sideSplit(said), head = m.headline || cut[0], rest = m.headline ? (said === m.headline ? '' : said) : cut[1], key = String(m.id);
  var to = c.kind === 'project' && (m.to || []).length ? 'to ' + convoNames(m.to.map(function(n) { return n === 'You' ? 'you' : n; }), 3) : '';
  return '<article class="rm-m" id="rm-' + homeText(key) + '"><span class="sd-face h' + sideHue(m.from) + '" aria-hidden="true">' + homeText(String(m.from).charAt(0).toUpperCase()) + '</span><div class="rm-b"><p class="rm-by"><b>' + homeText(m.from) + '</b> <span>' + homeText([to, homeAgo(m.at, now)].filter(Boolean).join(' · ')) + '</span></p>' +
    '<p class="rm-say">' + convoWords(head, c.people) + '</p>' +
    (rest ? '<details class="rm-more" data-convo-more="' + homeText(key) + '"' + (CONVOS.unfolded[key] ? ' open' : '') + '><summary>Details</summary><div class="rm-text">' + (typeof talkMarkdown === 'function' ? talkMarkdown(rest) : homeText(rest)) + '</div></details>' : '') + convoStateHtml(m, c, now) + '</div></article>';
}
function convoFlowHtml(c, now) {
  return (c.older ? '<button type="button" class="sd-act rm-older" data-convo-do="older">Earlier messages</button>' : '') + (convoRuns(c.items).map(function(r) {
    if (r.m) return convoMsgHtml(r.m, c, now);
    var one = r.events[r.events.length - 1], n = r.events.length;
    return n === 1 ? '<p class="rm-ev">' + homeText(convoNotice(one.text) + ' · ' + homeAgo(one.at, now)) + '</p>' :
      '<details class="rm-ev" data-convo-more="e' + homeText(String(r.events[0].id)) + '"' + (CONVOS.unfolded['e' + r.events[0].id] ? ' open' : '') + '><summary>' + n + ' automatic notices, the last ' + homeText(homeAgo(one.at, now)) + '</summary>' + r.events.map(function(e) { return '<p>' + homeText(convoNotice(e.text)) + '</p>'; }).join('') + '</details>';
  }).join('') || '<p class="home-quiet">Nobody has written here yet.</p>');
}
function convoHeadHtml(c) {
  var waits = convoWaits(c), others = convoNames(c.people, 6), t = convoTitle(c);
  return '<button type="button" class="hd-icon" data-convo-do="close" aria-label="Close this conversation" title="Close (Esc)">‹</button><div class="rm-h"><h2 id="rm-title">' + homeText(t) + '</h2><p>' + homeText([c.project && c.kind !== 'project' ? c.project : '', others === t ? '' : others, c.kind === 'private' && c.people && c.people.indexOf('You') < 0 ? 'private' : ''].filter(Boolean).join(' · ')) +
    (waits ? ' · <span' + (/\byou\b/.test(waits) ? ' class="sd-amber"' : '') + '>' + homeText(waits.replace(/^W/, 'w')) + '</span>' : '') + (c.state === 'finished' ? ' · finished' : '') + '</p></div>';
}
// Who will be called by what is written: said before it is sent, so nobody is woken by surprise.
function convoCallHtml(text, c) {
  var named = convoNamed(text, c.people), others = (c.people || []).filter(function(n) { return n !== 'You'; });
  if (c.kind === 'private' && others.length === 1) return homeText(others[0] + ' gets this.');
  return homeText(named.length ? convoNames(named) + (named.length === 1 ? ' is' : ' are') + ' called; the others can read it.' : 'Everyone here can read it, nobody is called. Name one with @ to call them.');
}
function convoNamesHtml(text, caret, c) {
  var m = /(?:^|[\s(])@([\w-]*)$/.exec(String(text).slice(0, caret)); if (!m) return '';
  var hits = (c.people || []).filter(function(n) { return n !== 'You' && n.toLowerCase().indexOf(m[1].toLowerCase()) === 0 && n.toLowerCase() !== m[1].toLowerCase(); }).slice(0, 8);
  return hits.map(function(n) { return '<button type="button" class="sd-act" data-convo-name="' + homeText(n) + '">@' + homeText(n) + '</button>'; }).join('');
}

// ── On the page ─────────────────────────────────────────────────────────────
function convoEl(cls) { return document.querySelector('#convo ' + cls); }
function convoPut(cls, html) { var el = convoEl(cls); if (!el || CONVOS.sig[cls] === html) return false; el.innerHTML = html; CONVOS.sig[cls] = html; return true; }
function convoFrame() {
  var chat = document.querySelector('.talk-chat'); if (!chat) return null;
  var el = document.getElementById('convo'); if (el) return el;
  el = document.createElement('section'); el.id = 'convo'; el.className = 'rm'; el.setAttribute('aria-labelledby', 'rm-title'); el.tabIndex = -1;
  el.innerHTML = '<header class="rm-head"></header><div class="rm-flow" tabindex="0" aria-label="Messages"></div><form class="rm-box" data-convo-form><div class="rm-names"></div><div class="rm-field"><textarea id="rm-write" rows="1" aria-label="Write here" placeholder="Write here"></textarea><button type="submit" class="ov-send" aria-label="Send" title="Send (Enter)">↑</button></div><p class="rm-call" role="status"></p></form>';
  chat.appendChild(el); CONVOS.sig = {}; return el;
}
function convoPaint(end) {
  if (!CONVOS.open || !convoFrame()) return;
  var c = CONVOS.data, now = typeof netNow === 'function' ? netNow() : Date.now(), flow = convoEl('.rm-flow'), box = convoEl('#rm-write');
  if (!c) { convoPut('.rm-head', '<button type="button" class="hd-icon" data-convo-do="close" aria-label="Close this conversation">‹</button><div class="rm-h"><h2 id="rm-title">' + (CONVOS.error ? 'This conversation could not be read' : 'Opening…') + '</h2></div>'); convoPut('.rm-flow', CONVOS.error ? '<p class="home-quiet" role="alert">' + homeText(CONVOS.error) + ' <button type="button" class="sd-act" data-convo-do="again">Try again</button></p>' : ''); convoEl('.rm-box').hidden = true; return; }
  convoEl('.rm-box').hidden = false;
  var low = flow.scrollHeight - flow.scrollTop - flow.clientHeight < 60, picked = String(getSelection() || '') && flow.contains(getSelection().anchorNode);
  convoPut('.rm-head', convoHeadHtml(c));
  if (!picked && convoPut('.rm-flow', convoFlowHtml(c, now)) && (end || low)) flow.scrollTop = flow.scrollHeight;
  if (document.activeElement !== box && box.value !== (CONVOS.drafts[CONVOS.open] || '')) box.value = CONVOS.drafts[CONVOS.open] || '';
  box.readOnly = CONVOS.busy; convoType();
}
function convoType() {
  var box = convoEl('#rm-write'), c = CONVOS.data; if (!box || !c) return;
  if (typeof sideGrow === 'function') sideGrow(box);
  convoPut('.rm-names', document.activeElement === box ? convoNamesHtml(box.value, box.selectionStart, c) : '');
  convoPut('.rm-call', CONVOS.said ? '<span class="' + (CONVOS.said.ok ? '' : 'rm-bad') + '">' + homeText(CONVOS.said.text) + '</span>' : CONVOS.busy ? 'Sending…' : box.value.trim() ? convoCallHtml(box.value, c) : '');
}
async function convoRead(end) {
  var id = CONVOS.open, turn = ++CONVOS.turn; if (!id) return;
  try {
    var got = await netJson('/conversations/' + encodeURIComponent(id)); if (turn !== CONVOS.turn || CONVOS.open !== id) return;
    // earlier messages that were asked for stay when the newest are read again
    if (CONVOS.data && CONVOS.data.items.length && got.items.length) { var first = String(got.items[0].id), at = CONVOS.data.items.findIndex(function(m) { return String(m.id) === first; }); if (at > 0) { got.items = CONVOS.data.items.slice(0, at).concat(got.items); got.older = CONVOS.data.older; } }
    CONVOS.data = got; CONVOS.error = '';
  } catch (e) { if (turn !== CONVOS.turn || CONVOS.open !== id) return; CONVOS.error = (e && e.message) || 'The console did not answer.'; }
  convoPaint(end);
}
function convoOpen(id) {
  id = String(id); CONVOS.back = document.activeElement && document.activeElement.closest('[data-convo]') ? id : null;
  CONVOS.open = id; CONVOS.data = null; CONVOS.error = ''; CONVOS.said = null; CONVOS.busy = false; CONVOS.unfolded = {};
  if (typeof matchMedia === 'function' && matchMedia('(max-width: 720px)').matches) { DET.userOpen = false; if (typeof detLayout === 'function') detLayout(); }   // a phone shows one thing at a time
  convoPaint(); var el = document.getElementById('convo'); if (el) el.focus({ preventScroll: true });
  if (typeof detPaint === 'function') detPaint(true); if (typeof talkAddressPush === 'function') talkAddressPush();
  clearInterval(CONVOS.timer); CONVOS.timer = setInterval(function() { if (CONVOS.open && !document.hidden) { if (document.getElementById('convo')) convoRead(); else convoClose(true); } }, 8000);
  return convoRead(true);
}
// quiet: something else is being opened, which draws and says its own address
function convoClose(quiet) {
  if (!CONVOS.open) return; clearInterval(CONVOS.timer); CONVOS.open = null; CONVOS.data = null; CONVOS.turn++;
  var el = document.getElementById('convo'); if (el) el.remove(); if (quiet) return;
  if (typeof matchMedia === 'function' && matchMedia('(max-width: 720px)').matches) { DET.userOpen = true; if (typeof detLayout === 'function') detLayout(); }
  if (typeof detPaint === 'function') detPaint(true); if (typeof talkAddressPush === 'function') talkAddressPush();
  var back = CONVOS.back && document.querySelector('[data-convo="' + CSS.escape(CONVOS.back) + '"]'); if (back) back.focus({ preventScroll: true });
}
async function convoOlder() {
  var id = CONVOS.open, c = CONVOS.data; if (!c || !c.older) return;
  try {
    var got = await netJson('/conversations/' + encodeURIComponent(id) + '?before=' + encodeURIComponent(c.older)); if (CONVOS.open !== id) return;
    var flow = convoEl('.rm-flow'), from = flow.scrollHeight - flow.scrollTop; CONVOS.data.items = got.items.concat(CONVOS.data.items); CONVOS.data.older = got.older; convoPaint(); flow.scrollTop = flow.scrollHeight - from;
  } catch (e) { CONVOS.said = { ok: false, text: (e && e.message) || 'The earlier messages could not be read.' }; convoType(); }
}
async function convoSend() {
  var id = CONVOS.open, box = convoEl('#rm-write'), c = CONVOS.data, text = box ? box.value.trim() : ''; if (!c || CONVOS.busy) return;
  if (!text) { CONVOS.said = { ok: false, text: 'Write something first.' }; convoType(); return; }
  CONVOS.busy = true; CONVOS.said = null; convoPaint();
  var others = c.people.filter(function(n) { return n !== 'You'; }), to = convoNamed(text, c.people); if (!to.length && c.kind === 'private' && others.length === 1) to = others;
  var out = await homePost('/conversations/' + encodeURIComponent(id) + '/write', { text: text, to: to });
  CONVOS.busy = false;
  if (out.ok) { delete CONVOS.drafts[id]; if (CONVOS.open === id) { box.value = ''; CONVOS.said = null; await convoRead(true); box.focus(); } if (DET.scope) { try { await convosLoad(DET.scope); } catch (e) { /* the next quiet read shows it */ } detPaint(); } return; }
  if (CONVOS.open === id) { CONVOS.said = { ok: false, text: 'Not sent. ' + (out.detail || 'The console did not say why.') }; convoPaint(); }   // the words stay in the box
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', function(e) {
    var t = e.target.closest && e.target.closest('[data-convo], [data-convo-do], [data-convo-name]'); if (!t) return; var d = t.dataset;
    if (d.convo) convoOpen(d.convo); else if (d.convoDo === 'close') convoClose(); else if (d.convoDo === 'older') convoOlder(); else if (d.convoDo === 'again') convoRead(true);
    else if (d.convoName) { var box = convoEl('#rm-write'), at = box.selectionStart, start = box.value.slice(0, at).replace(/@[\w-]*$/, '@' + d.convoName + ' '); box.value = start + box.value.slice(at); CONVOS.drafts[CONVOS.open] = box.value; box.focus(); box.setSelectionRange(start.length, start.length); convoType(); }
  });
  document.addEventListener('submit', function(e) { if (e.target.matches('[data-convo-form]')) { e.preventDefault(); convoSend(); } });
  document.addEventListener('input', function(e) { if (e.target.id === 'rm-write') { CONVOS.drafts[CONVOS.open] = e.target.value; CONVOS.said = null; convoType(); } });
  document.addEventListener('toggle', function(e) { var k = e.target.dataset && e.target.dataset.convoMore; if (k) CONVOS.unfolded[k] = e.target.open; }, true);
  document.addEventListener('keydown', function(e) {
    if (!CONVOS.open || !e.target.closest || !e.target.closest('#convo')) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); convoClose(); return; }
    var phone = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;   // there Enter is a new line, the round button sends
    if (e.target.id === 'rm-write' && e.key === 'Enter' && !e.shiftKey && !e.isComposing && !phone) { e.preventDefault(); convoSend(); }
  }, true);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { CONVOS, CONVO_PARTS, convosPath, convosBy, convoTitle, convoWaits, convoEntryHtml, convoRuns, convoSay, convoNotice, convoWords, convoNamed, convoMsgHtml, convoFlowHtml, convoHeadHtml, convoCallHtml, convoNamesHtml, convosLoad };
