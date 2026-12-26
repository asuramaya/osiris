/* The Global page and a project's page, in the middle of Agents where a conversation stands.
 *
 * Global: one question at a time ("1 of 12"), answered in place, and under it one tile for each project. A project:
 * what waits for you here, one line for each agent, and one quiet line that opens the Work list at the right.
 * Only real data: /needs (the questions), the agents the page already reads (talkSessions, CREW.live), and the project's
 * open work (CREW.work). Nothing is said twice: the list of agents not running and "Resume all" stay at the right.
 *
 * A question is anything that needs the operator and that an agent asked: a running agent waiting on an answer, a mailed
 * request, a failure, and an open piece of work that says it waits for you. What is the operator's only by default (no agent
 * asked) and the notes the machine files are not questions; they stay in the project's open work.
 *
 * The answer field is made once for a question and is never drawn again while it is the question on show: what is half
 * typed stays, and an answer that is refused keeps its words and says why.
 *
 *   overviewPaint()   draws or patches the page into #talk-body; called from talkPaint and talkPaintFrame
 *   overviewOpen()    a page was opened: read the questions
 */
const OV = { flash: null, seen: {}, work: {}, needs: null, at: 0, reading: false, cur: null, idx: 0, drafts: {}, said: {}, busy: false, text: {}, gone: {}, later: false, sig: {}, shell: '', timer: 0, loadErr: '' };
const OV_STATE_WORDS = { working: 'working', waiting: 'waiting for you', idle: 'idle', finished: 'finished', stopped: 'stopped' };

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
  return n.source !== 'notes' && n.source !== 'duplicates';
}
function ovRank(n) { return n.source === 'session' ? 0 : n.source === 'failure' || n.source === 'seat' ? 2 : 1; }
// the questions for the page's own scope, the ones that block an agent first, the newest first among equals
function ovQuestions(needs, scope, gone) {
  gone = gone || {};
  return (needs || []).filter(function(n) { return ovIsQuestion(n) && !gone[ovKey(n)] && (!scope || scope.kind !== 'project' || n.project === scope.id); })
    .sort(function(a, b) { return ovRank(a) - ovRank(b) || String(b.since || '').localeCompare(String(a.since || '')); });
}
function ovCan(n) { return (n.acts || []).indexOf('answer') >= 0 || (n.acts || []).indexOf('send') >= 0; }

// ── The agents ──────────────────────────────────────────────────────────────
function ovLive(sessions) { return (sessions || []).filter(function(s) { return !(typeof listGone === 'function' && listGone(s)); }); }
function ovWaits(s) { return typeof crewNeeds === 'function' ? crewNeeds(s) : s.state === 'waiting'; }
function ovStateOf(s) { return ovWaits(s) ? 'waiting' : s.state === 'finished' ? (s.open ? 'idle' : 'stopped') : s.state; }
// One plain sentence from what is counted, nothing else: how many run, and in what state.
function ovSentence(agents) {
  var up = agents.filter(function(s) { return ovStateOf(s) !== 'stopped'; });
  if (!up.length) return 'Nobody is running here.';
  var n = { working: 0, waiting: 0, idle: 0 };
  up.forEach(function(s) { var k = ovStateOf(s); n[k === 'working' ? 'working' : k === 'waiting' ? 'waiting' : 'idle']++; });
  var kinds = Object.keys(n).filter(function(k) { return n[k]; }), words = { working: 'working', waiting: 'waiting for you', idle: 'idle' };
  if (kinds.length === 1) return ovAgentWord(up.length) + ', ' + (up.length > 1 ? 'all ' : '') + words[kinds[0]] + '.';
  return ovAgentWord(up.length) + ': ' + kinds.map(function(k) { return n[k] + ' ' + words[k]; }).join(', ') + '.';
}
function ovAgentWord(count) { return count + (count === 1 ? ' agent runs' : ' agents run'); }

// ── Reading ─────────────────────────────────────────────────────────────────
async function ovLoad(force) {
  if (OV.reading || (!force && OV.needs && Date.now() - OV.at < 8000)) return;
  OV.reading = true;
  try { var got = await netJson('/needs'); OV.needs = got.items || []; OV.at = Date.now(); OV.loadErr = ''; Object.keys(OV.gone).forEach(function(k) { if (!OV.needs.some(function(n) { return ovKey(n) === k; }) || Date.now() - OV.gone[k] > 120000) delete OV.gone[k]; }); }
  catch (e) { OV.loadErr = 'The questions could not be read just now.'; }
  // the project's open work: only the counts of its piles are wanted here, one piece is read with them
  if (typeof TALK !== 'undefined' && TALK.project && TALK.project !== '*' && !CREW.who) {
    var project = TALK.project;
    try { OV.work[project] = await netJson('/work?limit=1&project=' + encodeURIComponent(project)); } catch (e) { /* the line is left out until it is read */ }
  }
  OV.reading = false; overviewPaint();
}
function overviewOpen() {
  OV.cur = null; OV.idx = 0; OV.later = false; OV.shell = ''; OV.sig = {};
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
  var w = String(n.who || ''); return /^agent:/.test(w) ? 'An agent' : w;
}
// the big words and what stands under them: a running agent's title is only "needs your input", its own words are the question
function ovWords(n, full) {
  var body = ovPlain(String(full || n.text || '')), title = ovPlain(n.title), said = ovPlain(n.headline);
  if (said) { if (ovSame(body, said)) body = ''; return { title: ovUp(said), body: ovCut(body, 520), more: body.length > 520 }; }   // the writer's own plain sentence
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
function ovMetaHtml(n, sessions, now) {
  var bits = [ovWho(n, sessions), n.project && n.project !== 'No project' ? n.project : '', n.since && typeof homeAgo === 'function' ? homeAgo(n.since, now).replace(/ ago$/, '') + ' ago' : ''].filter(Boolean);
  return bits.map(function(b, i) { return i === 0 ? '<strong>' + ovEsc(b) + '</strong>' : '<span>' + ovEsc(b) + '</span>'; }).join('');
}
function ovFootHtml(n, at, total) {
  var can = (n.acts || []), words = [];
  words.push('<button type="button" class="ov-word" data-ov="later" aria-expanded="' + !!OV.later + '">Later</button>');
  if (n.session) words.push('<button type="button" class="ov-word" data-ov="conversation" data-id="' + ovEsc(n.session) + '">Open conversation</button>');
  if (n.away) return '<div class="ov-count"><span>Not open any more</span></div><div class="ov-words"><button type="button" class="ov-word" data-ov="leave">Leave it</button></div>';
  if (can.indexOf('close') >= 0) words.push('<button type="button" class="ov-word" data-ov="done">It is done</button>');
  return '<div class="ov-count">' + (total > 1 ? '<button type="button" class="ov-arrow" data-ov="prev" aria-label="Earlier question">‹</button>' : '') + '<span>' + (at + 1) + ' of ' + total + '</span>' +
    (total > 1 ? '<button type="button" class="ov-arrow" data-ov="next" aria-label="Next question">›</button>' : '') + '</div><div class="ov-words">' + words.join('') + '</div>';
}
function ovLaterHtml() {
  if (!OV.later) return '';
  return '<div class="ov-later" role="group" aria-label="Put it off until">' + [['evening', 'this evening'], ['tomorrow', 'tomorrow'], ['week', 'next week'], ['change', 'when it changes']].map(function(w) {
    return '<button type="button" class="ov-word" data-ov="when" data-when="' + w[0] + '">' + w[1] + '</button>';
  }).join('') + '</div>';
}
function ovSet(id, html) { var el = document.getElementById(id); if (el && OV.sig[id] !== html) { el.innerHTML = html; OV.sig[id] = html; } }
const OV_SEND = '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="M8 13V3M3.5 7.5 8 3l4.5 4.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';
function ovCardPaint(qs, scope, sessions, now) {
  var host = document.getElementById('ov-q'); if (!host) return;
  if (!qs.length) {
    OV.cur = null;
    var none = scope.kind === 'project' ? 'Nothing waits for you here.' : 'Nothing waits for you.';
    var html = '<p class="ov-none" role="status">' + (OV.needs === null ? (OV.loadErr || 'Reading the questions…') : none) + '</p>';
    if (OV.sig['ov-q'] !== html) { host.innerHTML = html; OV.sig['ov-q'] = html; host.dataset.key = ''; OV.sig = { 'ov-q': html }; }
    return;
  }
  var at = qs.findIndex(function(n) { return ovKey(n) === OV.cur; });
  if (at < 0) { at = Math.min(OV.idx, qs.length - 1); OV.cur = ovKey(qs[at]); }
  OV.idx = at;
  var n = qs[at], key = ovKey(n), can = ovCan(n), words = ovWords(n, OV.text[key]);
  if (host.dataset.key !== key) {
    OV.sig = {}; OV.later = false;
    var who = ovWho(n, sessions);
    host.dataset.key = key;
    host.innerHTML = '<div class="ov-card"><div class="ov-meta" id="ov-qmeta"></div><div class="ov-read" tabindex="0" aria-label="The question"><h2 class="ov-qtitle" id="ov-qtitle"></h2><div class="ov-qbody" id="ov-qbody"></div></div>' +
      (can ? '<div class="ov-field"><textarea id="ov-answer" rows="1" data-key="' + ovEsc(key) + '" aria-label="Answer ' + ovEsc(who) + '" placeholder="Answer ' + ovEsc(who) + '"></textarea><button type="button" class="ov-send" data-ov="send" aria-label="Send the answer" title="Send (Enter)">' + OV_SEND + '</button></div>' : '') +
      '<p class="ov-said" id="ov-qsaid" role="status"></p><div id="ov-qlater"></div><div class="ov-foot" id="ov-qfoot"></div></div>';
    var ta = document.getElementById('ov-answer'); if (ta) ta.value = OV.drafts[key] || '';
  }
  ovSet('ov-qmeta', ovMetaHtml(n, sessions, now));
  ovSet('ov-qtitle', ovEsc(words.title));
  ovSet('ov-qbody', ovEsc(words.body) + (words.more ? ' <button type="button" class="ov-word" data-ov="read">Read all</button>' : ''));
  var said = OV.said[key] || (n.away ? { ok: false, text: 'This was answered or put off somewhere else. What you wrote is kept; Leave it to go on.' } : null);
  ovSet('ov-qsaid', said ? '<span class="' + (said.ok ? 'ok' : 'bad') + '">' + ovEsc(said.text) + '</span>' : (OV.busy ? 'Sending…' : ''));
  ovSet('ov-qfoot', ovFootHtml(n, at, qs.length));
  ovSet('ov-qlater', ovLaterHtml());
  ovText(n);
}

// ── Global: a tile for each project ─────────────────────────────────────────
function ovProjects(sessions, qs) {
  var by = {};
  ovLive(sessions).forEach(function(s) { var p = s.project || 'No project'; (by[p] = by[p] || { name: p, agents: [], q: 0, at: '' }).agents.push(s); if (String(s.at || '') > by[p].at) by[p].at = String(s.at || ''); });
  qs.forEach(function(n) { var p = n.project && n.project !== 'No project' ? n.project : null; if (!p) return; (by[p] = by[p] || { name: p, agents: [], q: 0, at: '' }).q++; });
  return Object.keys(by).map(function(k) { return by[k]; }).sort(function(a, b) {
    var ua = a.agents.filter(function(s) { return ovStateOf(s) !== 'stopped'; }).length, ub = b.agents.filter(function(s) { return ovStateOf(s) !== 'stopped'; }).length;
    return (b.q > 0) - (a.q > 0) || (ub > 0) - (ua > 0) || b.at.localeCompare(a.at) || a.name.localeCompare(b.name);
  });
}
function ovTilesHtml(projects) {
  if (!projects.length) return '<p class="ov-none">No project has an agent yet.</p>';
  return '<ul class="ov-tiles">' + projects.map(function(p) {
    var up = p.agents.filter(function(s) { return ovStateOf(s) !== 'stopped'; });
    return '<li><button type="button" class="ov-tile" data-crew="project" data-id="' + ovEsc(p.name) + '"><span class="ov-tname">' + ovEsc(p.name) + '</span>' +
      (p.q ? '<span class="ov-tneed">' + p.q + ' for you</span>' : '') + '<span class="ov-tsay">' + ovEsc(ovSentence(p.agents)) + '</span>' +
      '<span class="ov-tagents">' + up.slice(0, 6).map(function(s) {
        return '<span class="ov-tag"><span class="home-dot ' + ovEsc(ovStateOf(s)) + '" aria-hidden="true"></span>' + ovEsc(s.name) + '</span>'; }).join('') + (up.length > 6 ? '<span class="ov-tag">+' + (up.length - 6) + '</span>' : '') + '</span></button></li>';
  }).join('') + '</ul>';
}

// ── A project: one line for each agent, and the work ────────────────────────
function ovAgentsHtml(agents, live, now) {
  var order = { working: 0, waiting: 1, idle: 2, stopped: 3 };
  var rows = agents.slice().sort(function(a, b) { return (order[ovStateOf(a)] || 0) - (order[ovStateOf(b)] || 0) || a.name.localeCompare(b.name); });
  if (!rows.length) return '<p class="ov-none">Nobody is running here.</p>';
  return '<ul class="ov-agents">' + rows.map(function(s) {
    var st = ((live && live.sessions && live.sessions[s.id]) || {}).status || {}, k = ovStateOf(s);
    return '<li><button type="button" class="ov-agent" data-job="' + ovEsc(s.id) + '"><span class="home-dot ' + ovEsc(k) + '" aria-hidden="true"></span><span class="ov-an">' + ovEsc(s.name) + '</span>' +
      '<span class="ov-as">' + ovEsc(OV_STATE_WORDS[k] || k) + '</span>' + (st.context != null && typeof pctHtml === 'function' ? pctHtml(Math.max(0, Math.min(100, st.context)), 'ov-ctx') : '<span class="ov-ctx"></span>') +
      '<span class="ov-al">' + ovEsc(ovCut(s.line || '', 80)) + '</span><span class="ov-aw">' + ovEsc(s.at && typeof homeAgo === 'function' ? homeAgo(s.at, now).replace(' ago', '') : '') + '</span></button></li>';
  }).join('') + '</ul>';
}
// what programs wrote is not counted, as in the side's bar
function ovWorkCount(work) { return work && Array.isArray(work.piles) ? work.piles.reduce(function(t, p) { return t + Math.max(0, (p.count || 0) - (p.automatic || 0)); }, 0) : null; }
function ovWorkHtml(project, work) {
  var n = ovWorkCount(work); if (n == null || !n) return '';
  return '<button type="button" class="ov-work" data-ov="work" data-id="' + ovEsc(project) + '">' + n + (n === 1 ? ' open piece of work' : ' open pieces of work') + '<span class="ov-more" aria-hidden="true">›</span></button>';
}

// ── Drawing ─────────────────────────────────────────────────────────────────
function overviewPaint() {
  if (typeof document === 'undefined' || typeof TALK === 'undefined' || !TALK.project || (typeof CREW !== 'undefined' && CREW.who)) return;
  var box = document.getElementById('talk-body'); if (!box) return;
  var scope = TALK.project === '*' ? { kind: 'global' } : { kind: 'project', id: TALK.project }, sessions = typeof talkSessions === 'function' ? talkSessions() : [], now = typeof netNow === 'function' ? netNow() : Date.now();
  var shell = scope.kind + ':' + (scope.id || '');
  if (OV.shell !== shell || !document.getElementById('ov')) {
    OV.shell = shell; OV.sig = {}; box.innerHTML = '<div class="ov ov-' + scope.kind + '" id="ov"><p class="ov-flash" id="ov-flash" role="status"></p><section class="ov-q" id="ov-q" aria-label="Questions for you"></section><div id="ov-rest"></div></div>'; box.scrollTop = 0;
  }
  var qs = ovQuestions(OV.needs, scope, OV.gone);
  qs.forEach(function(n) { OV.seen[ovKey(n)] = n; });
  // a question that went away while its answer was being written (answered or put off somewhere else) stays on show with the words
  if (OV.cur && !qs.some(function(n) { return ovKey(n) === OV.cur; }) && (OV.drafts[OV.cur] || '').trim() && OV.seen[OV.cur] && !OV.left) qs = [Object.assign({}, OV.seen[OV.cur], { away: true })].concat(qs);
  OV.left = false;
  ovSet('ov-flash', OV.flash ? ovEsc(OV.flash.text) + (OV.flash.undo ? ' <button type="button" class="ov-word" data-ov="undo">Undo</button>' : '') : '');
  ovCardPaint(qs, scope, sessions, now);
  if (scope.kind === 'global') ovSet('ov-rest', ovTilesHtml(ovProjects(sessions, ovQuestions(OV.needs, { kind: 'global' }, OV.gone))));
  else ovSet('ov-rest', ovAgentsHtml(ovLive(sessions).filter(function(s) { return (s.project || 'No project') === scope.id; }), typeof CREW !== 'undefined' ? CREW.live : null, now) + ovWorkHtml(scope.id, OV.work[scope.id]));
}

// ── Acting ──────────────────────────────────────────────────────────────────
function ovCurrent() { var scope = TALK.project === '*' ? { kind: 'global' } : { kind: 'project', id: TALK.project }, qs = ovQuestions(OV.needs, scope, OV.gone); return { qs: qs, n: qs.find(function(x) { return ovKey(x) === OV.cur; }) || null }; }
function ovStep(by) {
  var c = ovCurrent(); if (!c.qs.length) return;
  var at = c.qs.findIndex(function(x) { return ovKey(x) === OV.cur; }); OV.cur = ovKey(c.qs[(at + by + c.qs.length) % c.qs.length]); OV.later = false; overviewPaint();
  var ta = document.getElementById('ov-answer'); if (ta && !matchMedia('(pointer: coarse)').matches) ta.focus({ preventScroll: true });
}
// what leaves the list when it was answered or put off: gone at once, back only if the next reading still has it
function ovLeave(n) { OV.gone[ovKey(n)] = Date.now(); }
// a refusal in the server's own plain words; a console that did not answer at all is said as that
function ovWhy(out, fallback) {
  var d = ((out && out.failed || [])[0] || {}).why || (out && out.left && (out.left[0] || {}).why) || (out && out.detail) || fallback;
  return /^Could not reach the console/.test(d) ? 'The console did not answer, so nothing was sent. What you wrote is kept.' : d;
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
    if (typeof crewTick === 'function') { CREW.countedAt = 0; crewTick(); }
    await ovLoad(true); overviewPaint(); return;
  }
  OV.said[key] = { ok: false, text: ovWhy(out, 'It was refused.') };   // the words stay in the field
  overviewPaint();
}
async function ovLater(when) {
  var c = ovCurrent(), n = c.n; if (!n || OV.busy) return;
  var tz = 'UTC'; try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'; } catch (x) { /* keep UTC */ }
  OV.busy = true; overviewPaint();
  var out = await homePost('/needs/later', { items: [{ source: n.source, id: String(n.id) }], when: when, tz: tz, date: null });
  OV.busy = false; OV.later = false;
  var ok = out && Array.isArray(out.done) && out.done.length > 0;
  if (ok) { ovLeave(n); ovFlash('Put off ' + (out.words || 'until it changes') + '.', { kind: 'later', keys: out.done, key: ovKey(n) }); await ovLoad(true); } else OV.said[ovKey(n)] = { ok: false, text: ovWhy(out, 'It could not be put off.') };
  overviewPaint();
}
async function ovDone() {
  var c = ovCurrent(), n = c.n; if (!n || OV.busy || (n.acts || []).indexOf('close') < 0) return;
  OV.busy = true; overviewPaint();
  var out = await homePost('/work/act', { ids: [n.id], act: 'close' });
  OV.busy = false;
  var ok = out && (out.ok === true || (Array.isArray(out.done) && out.done.indexOf(n.id) >= 0));
  if (ok) { ovLeave(n); ovFlash('Closed.', n.source === 'thread' ? { kind: 'close', id: n.id, key: ovKey(n) } : null); await ovLoad(true); } else OV.said[ovKey(n)] = { ok: false, text: ovWhy(out, 'It could not be closed.') };
  overviewPaint();
}
// the way back for the last thing done: a piece of work reopened, or a put-off brought back
async function ovUndo() {
  var u = OV.flash && OV.flash.undo; if (!u || OV.busy) return;
  OV.busy = true;
  var out = u.kind === 'close' ? await homePost('/work/act', { ids: [u.id], act: 'reopen' }) : await homePost('/needs/later/undo', { keys: u.keys });
  OV.busy = false;
  var ok = out && (out.ok === true || (Array.isArray(out.done) && out.done.length > 0));
  if (ok) { delete OV.gone[u.key]; OV.flash = null; OV.cur = u.key; await ovLoad(true); } else OV.flash = { text: ovWhy(out, 'It could not be taken back.'), undo: null };
  overviewPaint();
}
function ovClick(e) {
  var b = e.target.closest && e.target.closest('#ov [data-ov]'); if (!b) return;
  var what = b.dataset.ov;
  if (what === 'prev') ovStep(-1); else if (what === 'next') ovStep(1);
  else if (what === 'send') ovAnswer();
  else if (what === 'later') { OV.later = !OV.later; overviewPaint(); }
  else if (what === 'when') ovLater(b.dataset.when);
  else if (what === 'done') ovDone();
  else if (what === 'undo') ovUndo();
  else if (what === 'leave') { if (OV.cur) { delete OV.drafts[OV.cur]; delete OV.said[OV.cur]; } OV.left = true; OV.cur = null; overviewPaint(); }
  else if (what === 'conversation' && typeof openConversation === 'function') openConversation(b.dataset.id);
  else if (what === 'work' && typeof openDetails === 'function') openDetails('project:' + b.dataset.id, 'work');
  else if (what === 'read') { var n = ovCurrent().n; if (n && typeof openDetails === 'function') openDetails(n.project && n.project !== 'No project' ? 'project:' + n.project : 'global', 'needs', 'n:' + ovKey(n)); }
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', ovClick);
  document.addEventListener('input', function(e) { var t = e.target; if (t && t.id === 'ov-answer') { OV.drafts[t.dataset.key] = t.value; delete OV.said[t.dataset.key]; var s = document.getElementById('ov-qsaid'); if (s && OV.sig['ov-qsaid']) { s.innerHTML = ''; OV.sig['ov-qsaid'] = ''; } } });
  // Enter sends; a new line is Shift+Enter, and on a phone's keyboard Enter is a new line and the round button sends
  document.addEventListener('keydown', function(e) {
    var t = e.target; if (!t || t.id !== 'ov-answer' || e.key !== 'Enter' || e.isComposing || e.shiftKey) return;
    if (typeof talkPhone === 'function' && talkPhone()) return;
    e.preventDefault(); ovAnswer();
  });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { OV, ovWorkCount, ovPlain, ovWords2, ovWhy, ovUndo, ovDone, ovAnswer, ovLater, ovDone, ovIsQuestion, ovQuestions, ovSentence, ovWords, ovProjects, ovTilesHtml, ovAgentsHtml, ovWorkCount, ovWorkHtml, ovFootHtml, ovMetaHtml, ovWho, ovCan };
