/* The Global page and a project's page, in the middle of Agents where a conversation stands, and made like one: the same
 * frame, a flow that fills from the foot, the same box at the bottom.
 *
 * What needs you stands in the flow as a message from the agent that asked (name, time, words), the newest at the foot.
 * Pressing a message picks it: the box then says "Answering Ada" (with an x) and what is typed answers that message;
 * with none picked the box writes to the project, or to the one named with @. Later and It is done are small acts under
 * the message. When nothing needs you the flow shows the newest messages of the project's own conversation (on Global,
 * the newest conversations), never an empty screen. The agents and the open work are not here: the list at the left
 * has their state, and Details at the right has the work.
 *
 * Only real data: /needs (the questions), the agents the page already reads (talkSessions) and /conversations.
 *
 * A question is anything that needs the operator and that an agent asked: a running agent waiting on an answer, a mailed
 * request, a failure, and an open piece of work that says it waits for you. What is the operator's only by default (no agent
 * asked) and the notes the machine files are not questions; they stay in the project's open work.
 *
 * The box is made once and is not drawn again while it is on show: what is half typed stays, and an answer that is
 * refused keeps its words and says why.
 *
 *   overviewPaint()   draws or patches the page into #talk-body and #talk-box; called from talkPaint and talkPaintFrame
 *   overviewOpen()    a page was opened: read the questions
 */
const OV = { open: {}, tabled: false, flash: null, seen: {}, needs: null, at: 0, reading: false, cur: null, drafts: {}, said: {}, busy: false, text: {}, gone: {}, whole: {}, later: null, sig: {}, shell: '', timer: 0, loadErr: '', line: null, wrote: false };

function ovEsc(s) { return typeof homeText === 'function' ? homeText(s) : String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'); }
function ovCut(text, n) { var t = String(text || '').replace(/\s+/g, ' ').trim(); return t.length <= n ? t : t.slice(0, n - 1).replace(/\s+\S*$/, '') + '…'; }
// The words as a person says them: no list mark before the first word, and no "Operator:" (who it is for is plain from the page).
function ovPlain(t) {
  var x = String(t || '').replace(/^\s+/, '');
  for (var i = 0; i < 3; i++) x = x.replace(/^(?:operator(?: (?:decision|answers?|question|approval))?\s*:\s*)/i, '').replace(/^[-*\u2022\u2013\u2014]\s+/, '');
  return x.trim();
}
function ovUp(t) { return t ? t.charAt(0).toUpperCase() + t.slice(1) : t; }
function ovSame(a, b) { var f = function(z) { return ovPlain(z).toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim(); }; return f(a) === f(b); }
function ovKey(n) { return n.source + ':' + n.id; }

// ── What counts as a question ───────────────────────────────────────────────
function ovIsQuestion(n) {
  if (!n || n.default_owner || n.folded || n.automatic) return false;
  return n.source !== 'notes' && n.source !== 'duplicates' && n.source !== 'failure';   // a failure is a line of its own (globalpage.js)
}
function ovRank(n) { return n.source === 'session' ? 0 : n.source === 'failure' || n.source === 'seat' ? 2 : 1; }
// the questions for the page's own scope, the ones that block an agent first, the newest first among equals
function ovQuestions(needs, scope, gone) {
  gone = gone || {};
  return (needs || []).filter(function(n) { return ovIsQuestion(n) && !gone[ovKey(n)] && (!scope || (scope.kind === 'project' ? n.project === scope.id : scope.kind !== 'system' || scope.homes.indexOf(n.project) >= 0)); })
    .sort(function(a, b) { return ovRank(a) - ovRank(b) || String(b.since || '').localeCompare(String(a.since || '')); });
}
function ovCan(n) { return (n.acts || []).indexOf('answer') >= 0 || (n.acts || []).indexOf('send') >= 0; }

// ── The agents ──────────────────────────────────────────────────────────────
function ovLive(sessions) { return (sessions || []).filter(function(s) { return !(typeof listGone === 'function' && listGone(s)); }); }
function ovWaits(s) { return typeof crewNeeds === 'function' ? crewNeeds(s) : s.state === 'waiting'; }
function ovStateOf(s) { return ovWaits(s) ? 'waiting' : s.state === 'finished' ? (s.open ? 'idle' : 'stopped') : s.state; }
// ── Reading ─────────────────────────────────────────────────────────────────
// The list was read, here or by the Work tab at the right (details.js): the card and the tiles count from it.
function ovTook(items) {
  OV.needs = items; OV.at = Date.now(); OV.loadErr = ''; OV.fresh = true;
  Object.keys(OV.gone).forEach(function(k) { if (!items.some(function(n) { return ovKey(n) === k; }) || Date.now() - OV.gone[k] > 120000) delete OV.gone[k]; });
}
async function ovLoad(force) {
  if (OV.reading || (!force && OV.needs && Date.now() - OV.at < 8000)) return;
  OV.reading = true;
  try { var got = typeof needsRead === 'function' ? await needsRead() : await netJson('/needs'); if (typeof needsRead !== 'function') ovTook(got.items || []); OV.fresh = true; }   // the read just came in, whoever took it first
  catch (e) { OV.loadErr = 'The questions could not be read just now.'; }
  OV.reading = false; overviewPaint();
}
function overviewOpen() {
  OV.looked = typeof glLooked === 'function' ? glLooked() : 0; OV.marked = false; OV.fresh = false; OV.cur = null; OV.later = null; OV.shell = ''; OV.sig = {}; OV.line = null;
  clearInterval(OV.timer); OV.timer = setInterval(function() { if (typeof TALK !== 'undefined' && TALK.project && !CREW.who && !document.hidden) ovLoad(); }, 15000);
  ovLoad(true);
}
async function ovText(n) {
  var k = ovKey(n); if (OV.text[k] !== undefined || n.source !== 'thread') return;
  OV.text[k] = '';
  try { var got = await netJson('/needs/item?source=' + encodeURIComponent(n.source) + '&id=' + encodeURIComponent(n.id)); OV.text[k] = String(got.text || ''); } catch (e) { OV.text[k] = ''; delete OV.text[k]; return; }
  overviewPaint();
}

// ── The question ────────────────────────────────────────────────────────────
function ovWho(n, sessions) {
  var s = (sessions || []).find(function(x) { return x.id === n.session; });
  if (s) return s.name;
  var w = String(n.who || ''); return /^agent:/.test(w) ? 'An agent' : /^nobody$/i.test(w) ? '' : w;   // where the graph says nobody, no name is written
}
// the big words and what stands under them: a running agent's title is only "needs your input", its own words are the question
function ovWords(n, full) {
  var w = ovWords0(n, full), f = function(z) { return ovPlain(z).toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim(); }, t = f(String(w.title || '').replace(/[\s.…]+$/, ''));
  // a headline that only repeats the first words of the text is never shown beside it
  if (t && w.body && /(…|\.\.\.)$/.test(String(w.title).trim()) && f(w.body).indexOf(t) === 0) w.title = '';
  return w;
}
function ovWords0(n, full) {
  var body = ovPlain(String(full || n.text || '')), title = ovPlain(n.title), said = ovPlain(n.headline);
  if (said) {   // the writer's own plain sentence; shown beside the text only when it says something the text does not begin with
    var flatB = body.replace(/\s+/g, ' '), cutS = said.replace(/[\s.…]+$/, '');
    if (ovSame(body, said)) body = '';
    else if (cutS && ovSame(flatB.slice(0, cutS.length), cutS)) return { title: '', body: ovCut(flatB, 520), more: flatB.length > 520 };
    return { title: ovUp(said), body: ovCut(body, 520), more: body.length > 520 };
  }
  if (/ needs your input$/i.test(String(n.title || '')) && body) {
    var first = /^(.{12,160}?[.?!])(\s|$)/.exec(body.replace(/\s+/g, ' ')); body = body.replace(/\s+/g, ' ');
    title = first ? first[1] : body.length <= 240 ? body : ovCut(body, 160).replace(/…$/, '');   // never broken off when it is short enough to be read whole
    body = body.slice(title.length).trim();
  } else if (ovSame(body, title)) body = '';
  else {
    // the text often begins with the title itself: what stands under it is only what is more
    var flat = body.replace(/\s+/g, ' '), t = title.replace(/\s+/g, ' ');
    if (t && flat.toLowerCase().indexOf(t.toLowerCase()) === 0) body = flat.slice(t.length).replace(/^[\s.:;,-]+/, '');
    else if (t.length > 20 && ovSame(flat.slice(0, t.length + 8), t)) body = flat.slice(t.length).replace(/^[\s.:;,-]+/, '');
  }
  return { title: ovUp(title), body: ovCut(body, 520), more: body.length > 520 };
}
function ovAgo(at, now) { return at && typeof homeAgo === 'function' ? homeAgo(at, now) : ''; }
function ovSet(id, html) { var el = document.getElementById(id); if (el && OV.sig[id] !== html) { el.innerHTML = html; OV.sig[id] = html; } }
const OV_SEND = '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="M8 13V3M3.5 7.5 8 3l4.5 4.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';

// ── The flow ────────────────────────────────────────────────────────────────
// A system (projects led from one place) has a page of its own: Global's flow and table, narrowed to its projects
// (its projects, and with `home` the lead's own house too, where the agents of the lead stand)
function ovSystemProjects(name, home) {
  var all = (typeof CREW !== 'undefined' && CREW.sys && CREW.sys.systems) || [], f = all.find(function(x) { return x.name === name; }), drop = function(c) { return String(c).replace(/^repo:/, ''); };
  return f ? f.projects.map(drop).concat(home && f.head ? [drop(f.head)] : []).filter(function(p, i, a) { return a.indexOf(p) === i; }) : [];
}
function ovScope() {
  if (typeof TALK === 'undefined' || !TALK.project || TALK.project === '*') return { kind: 'global' };
  return TALK.system ? { kind: 'system', id: TALK.project, projects: ovSystemProjects(TALK.project), homes: ovSystemProjects(TALK.project, true) } : { kind: 'project', id: TALK.project };
}
// What needs you, as messages: the oldest first and the newest at the foot, like any conversation.
function ovAsc(qs) { return qs.slice().sort(function(a, b) { return String(a.since || '').localeCompare(String(b.since || '')) || ovRank(b) - ovRank(a); }); }
// Under the table, "For you" reads as a list: the newest first
function ovNewest(qs) { return ovAsc(qs).reverse(); }
function ovMsgHtml(n, scope, sessions, now) {
  var key = ovKey(n), words = ovWords(n, OV.text[key]), who = ovWho(n, sessions), picked = OV.cur === key, can = (n.acts || []), said = OV.said[key];
  // Under the table each thing that waits is one closed line (who, its title, project and age); a press opens its whole words and the acts
  if (OV.tabled && !OV.open[key] && !picked && !said && !n.away) {
    var head = words.title || ovCut(words.body, 140), place = scope.kind === 'global' && n.project && n.project !== 'No project' ? n.project + ' · ' : '';
    return '<button type="button" class="ov-one" data-ov="open" data-key="' + ovEsc(key) + '" aria-expanded="false">' + (who ? '<b class="ov-who">' + ovEsc(who) + '</b>' : '') + '<span class="ov-tt">' + ovEsc(head) + '</span><span class="ov-meta">' + ovEsc(place + ovAgo(n.since, now)) + '</span></button>';
  }
  // words that end in "…" are cut: a press on them opens the whole, in place
  // cut: more text than is shown, or a thread whose words are not read yet (a question of an agent and a mailed request come whole)
  var ends = /…$/.test(String(words.title || '').trim()) || /…$/.test(String(words.body || '').trim());
  var cut = !!(words.more || (ends && n.source === 'thread' && !OV.text[key]));
  if (OV.whole[key]) { words = { title: '', body: ovPlain(String(OV.text[key] || n.text || n.title || '')), more: false }; cut = false; }
  var readAll = ' <button type="button" class="ov-word" data-ov="whole" data-key="' + ovEsc(key) + '">Read all</button>';
  var press = cut ? ' data-ov="whole" data-key="' + ovEsc(key) + '" title="Press to read it all"' : '';
  var where = scope.kind === 'global' && n.project && n.project !== 'No project' ? n.project + ' · ' : '';
  var acts = n.away ? '<button type="button" class="ov-word" data-ov="leave">Leave it</button>' :
    (ovCan(n) ? '<button type="button" class="ov-word" data-ov="answer" data-key="' + ovEsc(key) + '" aria-pressed="' + picked + '">Answer</button><button type="button" class="ov-word" data-ov="decide" data-key="' + ovEsc(key) + '">You decide</button>' : '') +
    '<button type="button" class="ov-word" data-ov="later" data-key="' + ovEsc(key) + '" aria-expanded="' + (OV.later === key) + '">Later</button>' +
    (n.source === 'thread' && !n.away ? '<button type="button" class="ov-word" data-story="' + ovEsc(n.id) + '">Story</button>' : '') +   // the table does not list it while it waits: its story opens from here
    (OV.tabled ? '<button type="button" class="ov-word" data-ov="shut" data-key="' + ovEsc(key) + '">Hide</button>' : '') +
    (can.indexOf('close') >= 0 ? '<button type="button" class="ov-word" data-ov="done" data-key="' + ovEsc(key) + '">It is done</button>' : '') +
    (n.session ? '<button type="button" class="ov-word" data-ov="conversation" data-id="' + ovEsc(n.session) + '">Open conversation</button>' : '');
  var later = OV.later === key ? '<div class="ov-later" role="group" aria-label="Put it off until">' + [['evening', 'this evening'], ['tomorrow', 'tomorrow'], ['week', 'next week'], ['change', 'when it changes']].map(function(w) {
    return '<button type="button" class="ov-word" data-ov="when" data-key="' + ovEsc(key) + '" data-when="' + w[0] + '">' + w[1] + '</button>'; }).join('') + '</div>' : '';
  var line = n.away ? 'This was answered or put off somewhere else. What you wrote is kept; Leave it to go on.' : said ? said.text : '';
  return '<article class="talk-turn agent question ov-msg' + (picked ? ' picked' : '') + '" data-ov="pick" data-key="' + ovEsc(key) + '" tabindex="0" aria-label="' + ovEsc(who) + ': press to answer"' + (picked ? ' aria-current="true"' : '') + '>' +
    '<header>' + ovEsc(who) + ' <span class="talk-when">' + ovEsc(where + ovAgo(n.since, now)) + '</span></header>' +
    (words.title ? '<p class="ov-t"' + press + '>' + ovEsc(words.title) + '</p>' : '') + (words.body ? '<p' + press + '>' + ovEsc(words.body) + (cut ? readAll : '') + '</p>' : (cut ? '<p>' + readAll + '</p>' : '')) +
    (line ? '<p class="ov-said ' + (n.away || (said && !said.ok) ? 'bad' : '') + '" role="status">' + ovEsc(line) + '</p>' : '') +
    '<div class="ov-acts">' + acts + '</div>' + later + '</article>';
}

// ── The box ─────────────────────────────────────────────────────────────────
// The same box as an agent's conversation. It is drawn when its shape changes (who it answers), never while it is typed in.
function ovBoxKey(scope, n) { return n ? ovKey(n) : 'write:' + scope.kind + ':' + (scope.id || ''); }
function ovPlaceholder(scope, n, sessions) { return n ? 'Answer ' + ovWho(n, sessions) : scope.kind === 'project' ? 'Message ' + scope.id : 'Answer a message, or start with @name'; }
function ovBoxPaint(scope, n, sessions) {
  var host = document.getElementById('talk-box'); if (!host) return;
  var key = ovBoxKey(scope, n), ta = document.getElementById('ov-answer'), shape = key + '|' + (n ? ovWho(n, sessions) : '');
  if (ta && host.dataset.ov === shape) return;
  var had = ta && document.activeElement === ta;
  host.dataset.ov = shape;
  host.innerHTML = (n ? '<p class="ov-pickline" id="ov-pickline">Answering <b>' + ovEsc(ovWho(n, sessions)) + '</b><button type="button" class="ov-x" data-ov="unpick" aria-label="Stop answering ' + ovEsc(ovWho(n, sessions)) + '" title="Stop answering">×</button></p>' : '') +
    '<form class="talk-form" data-ov-form><div class="talk-field"><textarea id="ov-answer" class="talk-input" rows="1" enterkeyhint="send" data-key="' + ovEsc(key) + '" aria-label="' + ovEsc(ovPlaceholder(scope, n, sessions)) + '" placeholder="' + ovEsc(ovPlaceholder(scope, n, sessions)) + '"></textarea></div>' +
    '<button type="submit" class="talk-send" aria-label="Send" hidden>' + OV_SEND + '</button></form><p class="ov-line" id="ov-line" role="status"></p>';
  ta = document.getElementById('ov-answer'); ta.value = OV.drafts[key] || '';
  var send = host.querySelector('.talk-send'); if (send) send.hidden = !ta.value.trim();
  OV.sig['ov-line'] = null;
  if (had || (n && !matchMedia('(pointer: coarse)').matches && OV.focus)) { ta.focus({ preventScroll: true }); ta.setSelectionRange(ta.value.length, ta.value.length); }
  OV.focus = false;
}
function ovLinePaint() {
  var el = document.getElementById('ov-line'); if (!el) return;
  var html = OV.line ? '<span class="' + (OV.line.ok ? 'ok' : 'bad') + '">' + ovEsc(OV.line.text) + '</span>' : OV.busy ? 'Sending…' : '';
  if (OV.sig['ov-line'] !== html) { el.innerHTML = html; OV.sig['ov-line'] = html; }
}

// The projects of a system, one line each: how many agents run in it and how many need you
function ovSystemHtml(scope, sessions) {
  var live = ovLive(sessions), rows = scope.projects.slice().sort(function(a, b) { return a.localeCompare(b); }).map(function(p) {
    var here = live.filter(function(s) { return s.project === p; }), run = here.filter(function(s) { return s.state === 'working'; }).length, ask = here.filter(ovWaits).length;
    var words = [run ? run + ' working' : '', ask ? ask + ' need you' : '', !here.length ? 'at rest' : ''].filter(Boolean).join(', ');
    return '<button type="button" class="ov-sysrow" data-ov="project" data-id="' + ovEsc(p) + '"><span class="ov-sysname">' + ovEsc(p) + '</span><small>' + ovEsc(words) + '</small></button>';
  });
  return '<h2 class="tb-h">' + ovEsc(crewSystemName(scope.id)) + ', ' + rows.length + (rows.length === 1 ? ' project' : ' projects') + '</h2><div class="ov-syslist">' + rows.join('') + '</div>';
}

// ── Drawing ─────────────────────────────────────────────────────────────────
function overviewPaint() {
  if (typeof msgsGuard === 'function') msgsGuard();
  if (typeof document === 'undefined' || typeof TALK === 'undefined' || !TALK.project || (typeof CREW !== 'undefined' && CREW.who)) return;
  var box = document.getElementById('talk-body'); if (!box) return;
  var scope = ovScope(), sessions = typeof talkSessions === 'function' ? talkSessions() : [], now = typeof netNow === 'function' ? netNow() : Date.now();
  if (scope.kind === 'project' && typeof gmOwn === 'function' && gmOwn()) return;   // its map stands there (globalmap.js)
  if ((scope.kind === 'global' || scope.kind === 'project') && typeof msgsOn === 'function' && msgsOn()) { msgsPaint(box); return; }   // Messages stand in the middle (messages.js)
  var inPlace = scope.kind === 'global' && typeof gmPlace === 'function' && gmPlace();   // the Table is the second look of the Map place: it stands alone there
  var tableOn = scope.kind === 'global' ? inPlace && typeof tableShell === 'function' : scope.kind === 'system' ? typeof tableShell === 'function' : scope.kind === 'project' && typeof tableShell === 'function' && tbProjectTable();
  OV.tabled = tableOn || scope.kind === 'global';   // on Global a question is one closed line, a press opens it
  if (scope.kind === 'project' && !tableOn && typeof projectPaint === 'function') { OV.shell = ''; projectPaint(); return; }   // a project is its conversation (projectpage.js), or its table   // a project is its conversation (projectpage.js)
  var shell = scope.kind + ':' + (scope.id || '') + (tableOn && scope.kind === 'global' ? ':table' : '');
  if (OV.shell !== shell || !document.getElementById('ov')) {
    OV.shell = shell; OV.sig = {}; OV.cur = null; OV.later = null; OV.line = null; box.innerHTML = '<div class="ov ov-' + scope.kind + '" id="ov">' + (scope.kind === 'system' ? '<div id="ov-sys"></div>' : '') + '<div id="ov-flow"></div>' + (scope.kind === 'global' ? '<div id="ov-hi"></div><div id="ov-now"></div><div id="ov-since"></div>' : '') + (tableOn ? tableShell() : '') + '<p class="ov-flash" id="ov-flash" role="status"></p></div>'; box.scrollTop = box.scrollHeight;
  }
  // Coming back to Global, what was read before stands at once for what finished; what waits for you is never shown from before: it may be answered since.
  var held = scope.kind === 'global' && OV.needs !== null && !OV.fresh, qs = held ? [] : ovQuestions(OV.needs, scope, OV.gone);
  qs.forEach(function(n) { OV.seen[ovKey(n)] = n; });
  // a question that went away while its answer was being written (answered or put off somewhere else) stays on show with the words
  if (OV.cur && !qs.some(function(n) { return ovKey(n) === OV.cur; }) && (OV.drafts[OV.cur] || '').trim() && OV.seen[OV.cur] && !OV.left) qs = [Object.assign({}, OV.seen[OV.cur], { away: true })].concat(qs);
  else if (OV.cur && !qs.some(function(n) { return ovKey(n) === OV.cur; })) { OV.cur = null; OV.later = null; }
  OV.left = false;
  var low = box.scrollHeight - box.scrollTop - box.clientHeight < 80, html;
  if (qs.length) html = (tableOn || scope.kind === 'global' ? ovNewest(qs) : ovAsc(qs)).map(function(n) { return ovMsgHtml(n, scope, sessions, now); }).join('');
  else if (OV.needs === null && !tableOn) html = '<p class="home-quiet" role="status">' + ovEsc(OV.loadErr || 'Reading the questions…') + '</p>';
  else html = '';
  if (scope.kind === 'global' && OV.needs !== null && typeof glHtml === 'function') {
    html += (qs.length || tableOn ? '' : held ? '<p class="home-quiet" role="status">Looking for what waits for you…</p>' : '<p class="home-quiet ov-none" role="status">Nothing waits for you.</p>');
    // under the questions, each in a part of its own: what every agent does now, and what happened since the person last looked
    // what waits for the person apart from questions: a program that is stopped, agents to resume, a first message that did not go
    ovSet('ov-hi', tableOn || typeof homeitemsGroupExtra !== 'function' ? '' : homeitemsGroupExtra('needs', { scope: { kind: 'global' } }, now));
    ovSet('ov-now', tableOn ? '' : typeof gnHtml === 'function' ? gnHtml(sessions, typeof HOME_DATA !== 'undefined' && HOME_DATA ? HOME_DATA.startable : null, qs, now, OV.gnOpen) : '');
    ovSet('ov-since', tableOn ? '' : glHtml(held ? [] : OV.needs, sessions, OV.looked, now));
    if (!OV.marked) { OV.marked = true; glLook(Date.now()); }
  }
  // On Global what waits for you is one part of its own on top, "For you, 9", and the table of all things stands under it
  var tabled = tableOn;
  if (scope.kind === 'global' && typeof rsHtml === 'function') { html = rsHtml() + html; if (typeof rsEnsure === 'function') rsEnsure(); }   // after a restart of the computer (restart.js)
  if (tableOn && scope.kind === 'global') html = '';   // in the Map place the Table stands alone: what is for you is Global's, in Agents
  // with nothing for the operator the part is not drawn at all
  html = tabled ? ((qs.length && scope.kind !== 'global') || String(html || '').trim() ? '<h2 class="tb-h" id="tb-you">For you</h2>' + html : '') : scope.kind === 'global' && qs.length ? '<h2 class="tb-h" id="tb-you">For you</h2>' + html : html;
  var picked = qs.find(function(n) { return ovKey(n) === OV.cur; }) || null;
  var focus = document.activeElement && document.activeElement.closest && document.activeElement.closest('#ov-flow') ? document.activeElement.dataset.key : null;
  if (OV.sig['ov-flow'] !== html) { ovSet('ov-flow', html); if (scope.kind === 'global') { if (!OV.drawn) box.scrollTop = 0; } else if (!tabled && (low || !OV.drawn)) box.scrollTop = box.scrollHeight; OV.drawn = true; if (focus) { var again = box.querySelector('[data-key="' + CSS.escape(focus) + '"][data-ov="pick"]'); if (again) again.focus({ preventScroll: true }); } }
  ovSet('ov-flash', OV.flash ? ovEsc(OV.flash.text) + (OV.flash.undo ? ' <button type="button" class="ov-word" data-ov="undo">Undo</button>' : '') : '');
  if (scope.kind === 'system') ovSet('ov-sys', ovSystemHtml(scope, sessions));
  ovBoxPaint(scope, picked, sessions); ovLinePaint();
  if (tabled) tablePaint();
  qs.forEach(ovText);
}

// ── Acting ──────────────────────────────────────────────────────────────────
function ovCurrent() { var qs = ovQuestions(OV.needs, ovScope(), OV.gone); return { qs: qs, n: qs.find(function(x) { return ovKey(x) === OV.cur; }) || null }; }
// pressing a message picks it, and pressing it again lets it go; the box then answers it
function ovPick(key) {
  if (OV.cur === key) OV.cur = null; else { OV.cur = key; OV.focus = true; } OV.later = null; OV.line = null;
  overviewPaint();
}
// what leaves the list when it was answered or put off: gone at once, back only if the next reading still has it
function ovLeave(n) { OV.gone[ovKey(n)] = Date.now(); }
// what was answered, closed or put off changes the Work tab, the bar and the marks too: all of them read again (convos.js)
async function ovAfter() {
  if (typeof detPaint === 'function') detPaint();
  var read = ovLoad(true); if (typeof convoReread === 'function') convoReread();
  await read;
}
// a refusal in the server's own plain words; a console that did not answer at all is said as that
function ovWhy(out, fallback) {
  var d = ((out && out.failed || [])[0] || {}).why || (out && out.left && (out.left[0] || {}).why) || (out && out.detail) || fallback;
  return /^The console did not answer/.test(d) ? 'The console did not answer, so nothing was sent. What you wrote is kept.' : d;
}
// a flash above the card says what was done, and offers the way back for what can be taken back
function ovFlash(text, undo) { OV.flash = { text: text, undo: undo || null }; clearTimeout(OV.flashTimer); OV.flashTimer = setTimeout(function() { OV.flash = null; overviewPaint(); }, 15000); }
// the words of an answer as they are sent: an agent that waits reads them as typed, so a word that would be a command
// there (/, ! and #) is led by "Answer:"; only the chat box, where the operator types commands on purpose, sends them bare
function ovWords2(n, text) { return n.source === 'session' && /^[\/!#]/.test(text) ? 'Answer: ' + text : text; }
async function ovAnswer() {
  var c = ovCurrent(), n = c.n;
  if (!n) {
    var gone = OV.cur && OV.seen[OV.cur];
    // a mailed request that left the list is still sent: the server alone knows whether it was answered, and says what the answer was
    if (gone && gone.source === 'request') n = gone;
    else { if (gone) { OV.said[OV.cur] = { ok: false, text: 'This is not open any more, so nothing was sent. What you wrote is kept.' }; overviewPaint(); } return; }
  }
  if (OV.busy) return;
  var key = ovKey(n), ta = document.getElementById('ov-answer'), text = ta ? ta.value.trim() : '';
  if (!text) { OV.said[key] = { ok: false, text: 'Write an answer first.' }; overviewPaint(); return; }
  OV.line = null;
  OV.busy = true; delete OV.said[key]; overviewPaint();
  // read the list once more first: what was answered or put off in another window is not answered twice
  // (a mailed request is not checked here: the server refuses a second answer and gives the first back)
  if (n.source !== 'request') { OV.at = 0; await ovLoad(true); }
  if (n.source !== 'request' && !ovQuestions(OV.needs, { kind: 'global' }, OV.gone).some(function(x) { return ovKey(x) === key; })) {
    OV.busy = false; overviewPaint(); return;   // it is not a question any more: the card stays with the words (overviewPaint says so)
  }
  var out, words = ovWords2(n, text);
  if (n.source === 'session') out = await homePost('/home/send', { session: n.session || n.id, text: words });
  else if (n.source === 'request') out = await homePost('/home/answer', { request: Number(n.id), text: words });
  else out = await homePost('/work/act', { ids: [n.id], act: 'answer', text: words });
  OV.busy = false;
  var ok = out && (out.ok === true || (Array.isArray(out.done) && out.done.indexOf(n.id) >= 0));
  if (ok) {
    delete OV.drafts[key]; delete OV.said[key]; ovLeave(n);
    var note = out.notes && out.notes[n.id];
    ovFlash('Answered.' + (note ? ' ' + note : ''));
    await ovAfter(); overviewPaint(); return;
  }
  OV.said[key] = { ok: false, text: ovWhy(out, 'It was refused.') };   // the words stay in the field
  overviewPaint();
}
// "You decide": the answer is those words, sent as an answer in one press.
async function ovDecide(key) {
  if (OV.busy) return;
  OV.cur = key; OV.later = null; OV.line = null; OV.drafts[key] = 'You decide.'; overviewPaint();
  var ta = document.getElementById('ov-answer'); if (ta) ta.value = 'You decide.';
  await ovAnswer();
}
async function ovLater(when, key) {
  var c = ovCurrent(), n = key ? c.qs.find(function(x) { return ovKey(x) === key; }) : c.n; if (!n || OV.busy) return;
  var tz = 'UTC'; try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'; } catch (x) { /* keep UTC */ }
  OV.busy = true; overviewPaint();
  var out = await homePost('/needs/later', { items: [{ source: n.source, id: String(n.id) }], when: when, tz: tz, date: null });
  OV.busy = false; OV.later = null;
  var ok = out && Array.isArray(out.done) && out.done.length > 0;
  if (ok) { ovLeave(n); ovFlash('Put off ' + (out.words || 'until it changes') + '.', { kind: 'later', keys: out.done, key: ovKey(n) }); await ovAfter(); } else OV.said[ovKey(n)] = { ok: false, text: ovWhy(out, 'It could not be put off.') };
  overviewPaint();
}
async function ovDone(key) {
  var c = ovCurrent(), n = key ? c.qs.find(function(x) { return ovKey(x) === key; }) : c.n; if (!n || OV.busy || (n.acts || []).indexOf('close') < 0) return;
  OV.busy = true; overviewPaint();
  var out = await homePost('/work/act', { ids: [n.id], act: 'close' });
  OV.busy = false;
  var ok = out && (out.ok === true || (Array.isArray(out.done) && out.done.indexOf(n.id) >= 0));
  if (ok) { ovLeave(n); ovFlash('Closed.', n.source === 'thread' ? { kind: 'close', id: n.id, key: ovKey(n) } : null); await ovAfter(); } else OV.said[ovKey(n)] = { ok: false, text: ovWhy(out, 'It could not be closed.') };
  overviewPaint();
}
// the way back for the last thing done: a piece of work reopened, or a put-off brought back
async function ovUndo() {
  var u = OV.flash && OV.flash.undo; if (!u || OV.busy) return;
  OV.busy = true;
  var out = u.kind === 'close' ? await homePost('/work/act', { ids: [u.id], act: 'reopen' }) : await homePost('/needs/later/undo', { keys: u.keys });
  OV.busy = false;
  var ok = out && (out.ok === true || (Array.isArray(out.done) && out.done.length > 0));
  if (ok) { delete OV.gone[u.key]; OV.flash = null; OV.cur = u.key; await ovAfter(); } else OV.flash = { text: ovWhy(out, 'It could not be taken back.'), undo: null };
  overviewPaint();
}
// Words with nobody picked go to the project: to everyone in it, or to the ones named with @ (the same rule as in a conversation).
async function ovWrite() {
  var scope = ovScope(), ta = document.getElementById('ov-answer'), text = ta ? ta.value.trim() : '', key = ta ? ta.dataset.key : ''; if (OV.busy) return;
  var say = function(ok, t) { OV.line = { ok: ok, text: t }; ovLinePaint(); };
  if (!text) return say(false, 'Write something first.');
  if (typeof convoWho !== 'function') return say(false, 'This cannot be sent from here.');
  if (!CONVOS.all && typeof convosAll === 'function') await convosAll();
  var all = CONVOS.all || [], sessions = typeof talkSessions === 'function' ? talkSessions() : [], project = scope.kind === 'project' ? scope.id : '';
  var names = sessions.filter(function(s) { return !project && scope.kind !== 'system' || s.project === project || (scope.homes || []).indexOf(s.project) >= 0; }).map(function(s) { return s.name; });
  var who = convoWho(text, { kind: 'project', project: project, people: names.concat('You') }, all, true);
  if (!who.ok) return say(false, who.line);
  if (!project) {   // on Global the project is the one the first named agent is in
    var first = who.to[0], at = all.filter(function(p) { return p.name === first; })[0];
    if (!first || !at) return say(false, 'Press a message to answer it, or start with @name.');
    project = at.project;
  }
  OV.busy = true; OV.line = null; ovLinePaint();
  var out = await homePost('/conversations', { title: '', people: who.to, text: text, project: project, everyone: true });
  OV.busy = false;
  if (out.ok) { delete OV.drafts[key]; if (ta) { ta.value = ''; var b = document.querySelector('#talk-box .talk-send'); if (b) b.hidden = true; } OV.sig['ov-flow'] = null; ovFlash('Sent.'); overviewPaint(); return; }
  say(false, 'Not sent. ' + (out.detail || 'The console did not say why.'));   // the words stay in the box
}
function ovSendNow() { var c = ovCurrent(); if (c.n || (OV.cur && OV.seen[OV.cur])) ovAnswer(); else ovWrite(); }
function ovClick(e) {
  var t = e.target.closest && e.target.closest('#ov [data-ov], #talk-box [data-ov]'); if (!t) return;
  var what = t.dataset.ov, onButton = e.target.closest('button');
  if (what === 'pick') { if (onButton || (getSelection && String(getSelection()))) return; ovPick(t.dataset.key); return; }
  if (what === 'unpick') { OV.cur = null; OV.later = null; OV.line = null; overviewPaint(); }
  else if (what === 'project') talkOpenProject(t.dataset.id, false);
  else if (what === 'open') { OV.open[t.dataset.key] = true; OV.sig['ov-flow'] = null; overviewPaint(); }
  else if (what === 'shut') { delete OV.open[t.dataset.key]; if (OV.cur === t.dataset.key) OV.cur = null; OV.later = null; OV.sig['ov-flow'] = null; overviewPaint(); }
  else if (what === 'later') { OV.later = OV.later === t.dataset.key ? null : t.dataset.key; overviewPaint(); }
  else if (what === 'whole') { OV.whole[t.dataset.key] = true; OV.sig['ov-flow'] = null; overviewPaint(); }
  else if (what === 'answer') ovPick(t.dataset.key);
  else if (what === 'decide') ovDecide(t.dataset.key);
  else if (what === 'when') ovLater(t.dataset.when, t.dataset.key);
  else if (what === 'done') ovDone(t.dataset.key);
  else if (what === 'undo') ovUndo();
  else if (what === 'leave') { if (OV.cur) { delete OV.drafts[OV.cur]; delete OV.said[OV.cur]; } OV.left = true; OV.cur = null; overviewPaint(); }
  else if (what === 'conversation' && typeof openConversation === 'function') openConversation(t.dataset.id);
  else if (what === 'seat' && typeof talkOpenSeat === 'function') talkOpenSeat(t.dataset.id, t.dataset.name, t.dataset.project);
  else if (what === 'gnfold') { OV.gnOpen = !OV.gnOpen; OV.sig['ov-flow'] = null; overviewPaint(); }
  else if (what === 'read') { var n = ovCurrent().qs.find(function(x) { return ovKey(x) === (t.closest('[data-key]') || {dataset: {}}).dataset.key; }) || ovCurrent().n; if (n && typeof openDetails === 'function') openDetails(n.project && n.project !== 'No project' ? 'project:' + n.project : 'global', 'needs', 'n:' + ovKey(n)); }
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', ovClick);
  document.addEventListener('submit', function(e) { if (e.target.matches && e.target.matches('[data-ov-form]')) { e.preventDefault(); ovSendNow(); } });
  document.addEventListener('input', function(e) {
    var t = e.target; if (!t || t.id !== 'ov-answer') return;
    OV.drafts[t.dataset.key] = t.value; delete OV.said[t.dataset.key]; OV.line = null; ovLinePaint();
    var b = document.querySelector('#talk-box .talk-send'); if (b) b.hidden = !t.value.trim();
  });
  // Enter sends; a new line is Shift+Enter, and on a phone's keyboard Enter is a new line and the round button sends; a message is picked with Enter too
  document.addEventListener('keydown', function(e) {
    var t = e.target; if (!t) return;
    if (t.dataset && t.dataset.ov === 'pick' && (e.key === 'Enter' || e.key === ' ') && e.target === t) { e.preventDefault(); ovPick(t.dataset.key); return; }
    if (t.id !== 'ov-answer') return;
    if (e.key === 'Escape' && OV.cur) { e.preventDefault(); OV.cur = null; overviewPaint(); return; }
    if (e.key !== 'Enter' || e.isComposing || e.shiftKey) return;
    if (typeof talkPhone === 'function' && talkPhone()) return;
    e.preventDefault(); ovSendNow();
  });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { OV, overviewPaint, ovPlain, ovWords2, ovWhy, ovUndo, ovDone, ovAnswer, ovLater, ovIsQuestion, ovQuestions, ovWords, ovWho, ovCan, ovMsgHtml, ovPlaceholder, ovAsc, ovNewest, ovPick, ovDecide, ovWrite, ovBoxPaint, ovCurrent, ovScope, ovSystemHtml, ovSystemProjects };
