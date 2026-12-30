/* Conversations: the tree of projects, their agents, and each agent's helpers and running commands;
 * the numbers the terminal's status line shows; a project's open work; and what a command printed.
 * Sessions come from Home's own poll, the rest from GET /agents/status, /work and
 * /sessions/{job}/shells/{id}. Reading a conversation itself is in conversation.js. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homeAgo, homePost, pctHtml } = require('./home.js');
  var { detWorkState } = require('./details.js');
  var { markKey, markShort, markSvg, markWords } = require('./agentmark.js');
  var { listFilter, listAgentOrder, listProjectOrder, listBarParts, listStable, listInitials, listGone, listOff, LIST } = require('./agentlist.js');
}
// What a system is called: the lead's name and the word
function crewSystemName(lead) { var n = String(lead || ''); return n.charAt(0).toUpperCase() + n.slice(1) + '\u2019s system'; }
// CREW_WORK_MS: the list no longer shows open counts; /work is read only for the project names
// (the New agent form), so every ten minutes is plenty (it was a heavy read every minute).
const CREW_TICK_MS = 8000, CREW_WORK_MS = 600000, CREW_SHELL_MS = 3000;
// live: what /agents/status said. counts: open work by project. work: the threads shown,
// a project's, or with `who` one agent's own.
// said: what an act answered, by key. acting: the stop, restart or remove being
// asked about, or what it answered. undo: the last act, and the thread it can be taken back for.
const CREW = { ini: {}, mw: {}, needs: { count: null, flags: {} }, roles: {}, live: null, counts: {}, countedAt: 0, work: null, who: false, shell: null, said: {}, busy: {}, drafts: {}, undo: null, acting: null };

// ── Words ───────────────────────────────────────────────────────────────────
function crewModel(id) {
  var m = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-|\[|$)/.exec(String(id || ''));
  return m ? m[1].charAt(0).toUpperCase() + m[1].slice(1) + ' ' + m[2] + (m[3] ? '.' + m[3] : '') : String(id || '');
}
function crewCount(n, one, many) { return n + ' ' + (n === 1 ? one : many || one + 's'); }
// Under an agent's name in the tree: only what may need a look.
function crewLine(line) {
  if (!line) return '';
  return [line.context != null && 'context ' + pctHtml(line.context),
    line.owes ? 'owes ' + line.owes : '', line.mail ? line.mail + ' unread' : ''].filter(Boolean).join(' · ');
}
function crewStatusHtml(line, name, now) {
  if (!line) return '';
  var parts = [];
  if (line.context != null) parts.push('<span title="How much of its memory this conversation fills. A full one is summed up and carries on."><meter class="crew-meter" min="0" max="100" value="' + line.context + '" aria-hidden="true"></meter> context ' + pctHtml(line.context) + '</span>');
  if (line.owes != null) parts.push('<button type="button" class="crew-link" data-crew="owes" data-id="' + homeText(name) + '" title="Open the work ' + homeText(name) + ' owns, in every project">Owes ' + line.owes + '</button>');
  if (line.mail != null) parts.push('<button type="button" class="crew-link" data-crew="mail" title="Open your mail">' + line.mail + ' unread</button>');
  if (line.team) parts.push('<span title="Agents of its team that are running">Team ' + line.team[0] + ' of ' + line.team[1] + '</span>');
  if (line.model) parts.push('<span>' + homeText(crewModel(line.model)) + '</span>');
  var old = line.at && now / 1000 - line.at > 900 ? '<span class="talk-when">as of ' + homeAgo(new Date(line.at * 1000).toISOString(), now) + '</span>' : '';
  return '<div class="crew-status">' + parts.join('') + old + '</div>';
}
// Stop, restart and remove: a press asks first, in the page, and says what will be lost.
const CREW_ASK = {
  stop: { words: 'Stop', ask: function(n) { return 'Stop ' + n + '? What it is doing now is cut off. Its conversation is kept, and you can start it again.'; } },
  restart: { words: 'Restart', ask: function(n) { return 'Restart ' + n + '? It carries on with the newest Claude Code installed here.'; } },
  interrupt: { words: 'Restart anyway', ask: function(n) { return n + ' is in the middle of something. Restarting now cuts that off.'; } },
  remove: { words: 'Remove', ask: function(n) { return 'Remove ' + n + ' from the list? Its own working folder is deleted with it and cannot be brought back. It is refused if work in there was never pushed.'; } },
};
function crewActsHtml(a, ui) {
  if (!a || !a.can) return '';
  var of = ui.acting && ui.acting.job === a.id ? ui.acting : null, id = homeText(a.id);
  if (of && of.ask) {
    return '<div class="crew-ask" role="group" aria-label="Confirm"><p>' + homeText((a.state === 'condensing' && of.ask !== 'remove' ? 'Its memory is being condensed right now, and that would be cut off. ' : '') + CREW_ASK[of.ask].ask(a.name)) + '</p><button type="button" class="home-act" data-crew="sure" data-id="' + id + '"' + (of.busy ? ' disabled aria-busy="true"' : '') + '>' + (of.busy ? 'Working…' : CREW_ASK[of.ask].words) + '</button> ' +
      (of.busy ? '' : '<button type="button" class="home-act" data-crew="unsure">Cancel</button>') + '</div>';
  }
  var runs = a.can.indexOf('send') >= 0, ended = a.can.indexOf('resume') >= 0;
  return (runs ? ['stop', 'restart'] : ended ? ['remove'] : []).map(function(k) {
    return '<button type="button" class="home-act" data-crew="ask" data-act="' + k + '" data-id="' + id + '">' + CREW_ASK[k].words + '</button>';
  }).join('') + (of && of.said ? '<div class="crew-ask home-result ' + (of.ok ? 'ok' : 'bad') + '" role="' + (of.ok ? 'status' : 'alert') + '">' + homeText(of.said) + '</div>' : '');
}
async function crewSure(job) {
  var of = CREW.acting; if (!of || of.job !== job || of.busy) return;
  var act = of.ask; of.busy = true; talkPaintFrame();
  var out = await homePost('/agents/' + (act === 'interrupt' ? 'restart' : act), { session: job, interrupt: act === 'interrupt' });
  CREW.acting = act === 'restart' && !out.ok && out.running ? { job: job, ask: 'interrupt' } : { job: job, ok: !!out.ok, said: out.detail || 'It did not work. Try again in a moment.' };
  talkPaintFrame();
  if (out.ok) { try { await homeLoad(); } catch (e) { /* the next poll shows it */ } talkFromHome(); }
}
// ── Tree ────────────────────────────────────────────────────────────────────
// One line per agent: a dot and the name (operator, 2026-12-24: no glyph may need explaining). Green and full
// is at work, amber and full needs you (and says so in words at the right), an open ring is idle, no dot is not
// running. Who leads is the indent. After the name, how full its memory is, in the one colour scale (pctLevel). Helpers, unread mail and the turn's length are in the row's title
// and on the agent's own page.
const CREW_ROLE = { leader: 'leader', worker: 'worker' };
// The row's menu: Message, Stop, Restart, Pin, Move, On the map. Stop and Restart ask first, as before.
function crewMenuHtml(s) {
  var k = s.name.toLowerCase(), pinned = LIST.view.pins.agents.indexOf(k) >= 0, id = homeText(s.id);
  var item = function(attrs, words) { return '<button type="button" role="menuitem" class="crew-opt" ' + attrs + '>' + words + '</button>'; };
  return '<div class="crew-menu" role="menu" aria-label="Actions for ' + homeText(s.name) + '">' +
    item('data-job="' + id + '"', 'Message') + item('data-crew="ask" data-act="stop" data-id="' + id + '"', 'Stop') +
    item('data-crew="ask" data-act="restart" data-id="' + id + '"', 'Restart') +
    item('data-list="pin" data-kind="agents" data-key="' + homeText(k) + '"', pinned ? 'Unpin' : 'Pin') +
    (pinned ? item('data-list="move" data-kind="agents" data-dir="-1" data-key="' + homeText(k) + '"', 'Move up') +
      item('data-list="move" data-kind="agents" data-dir="1" data-key="' + homeText(k) + '"', 'Move down') : '') +
    item('data-list="map" data-key="' + id + '"', 'On the map') + '</div>';
}
// A session stopped on a permission question. Where the console can answer, the whole request
// and two buttons; where it cannot (a session Osiris did not start), the command to answer it
// in a terminal. Never answered for you, never remembered.
function crewPermHtml(ui, session) {
  var p = (ui && ui.perm) || {}, out = '';
  (p.asking || []).filter(function(a) { return a.session === session; }).forEach(function(a) {
    var id = homeText(a.id), busy = ui.busy && ui.busy['perm:' + a.id], said = ui.said && ui.said['perm:' + a.id], off = busy ? ' disabled' : '';
    out += '<div class="crew-perm" role="group" aria-label="' + homeText(a.agent) + ' is asking permission"><p class="crew-perm-q"><span class="rm-word ask">Permission</span> ' + homeText(a.sentence) + '</p>' +
      '<p class="crew-perm-label">Exactly what:</p><pre>' + homeText(a.detail) + '</pre>' +
      '<button type="button" class="home-act" data-crew="allow" data-id="' + id + '"' + off + '>Allow this once</button> ' +
      '<button type="button" class="home-act" data-crew="deny" data-id="' + id + '"' + off + '>Do not allow</button>' +
      (said ? '<div class="home-result ' + (said.ok ? 'ok' : 'bad') + '" role="' + (said.ok ? 'status' : 'alert') + '">' + homeText(said.detail) + '</div>' : '') + '</div>';
  });
  // the answer just given, said for a little while after the question itself has gone
  var done = ui && ui.permDone;
  if (!out && done && done.session === session && Date.now() - done.at < 12000) {
    out += '<div class="home-result ' + (done.ok ? 'ok' : 'bad') + '" role="' + (done.ok ? 'status' : 'alert') + '">' + homeText(done.detail) + '</div>';
  }
  (p.elsewhere || []).filter(function(e) { return e.session === session && !(typeof askWaits === 'function' && askWaits(session)); }).forEach(function(e) {
    out += '<div class="crew-perm crew-perm-term" role="group" aria-label="' + homeText(e.agent) + ' is waiting for permission"><p class="crew-perm-q">' + homeText(e.agent) +
      ' is waiting for permission, and this console cannot answer for it. Answer it in a terminal.</p>' +
      (e.needs ? '<p class="home-quiet">' + homeText(e.needs) + '</p>' : '') +
      '<button type="button" class="home-act" data-copy="' + homeText(e.command) + '" onclick="homeCopy(this)">Copy the command</button></div>';
  });
  return out;
}
async function crewPerm(id, answer) {
  var key = 'perm:' + id; if (CREW.busy[key]) return;
  CREW.busy[key] = true; delete CREW.said[key]; talkPaintFrame(); talkPaint();
  var out = await homePost('/permissions/answer', { id: id, answer: answer });
  delete CREW.busy[key]; CREW.said[key] = { ok: !!out.ok, detail: out.detail || 'It could not be answered. Try again, or answer it in a terminal.' };
  if (out.ok) CREW.permDone = { session: id.slice(0, 8), ok: true, detail: CREW.said[key].detail, at: Date.now() };
  talkPaintFrame(); talkPaint();
  setTimeout(talkPaint, 12500); crewTick();
}
// Does this agent need the operator: it waits for an answer, or Global counts something of its.
// Once what is asked of the operator is read, an agent needs you when something is asked of you in its name (the same questions as the
// "for you" of the Work tab); until then, when it waits. The number beside it is how many.
function crewNeeds(s) { var f = CREW.needs && CREW.needs.count != null ? CREW.needs.flags : null; return markKey(s) !== 'off' && (f ? !!f[s.id] : s.state === 'waiting'); }   // whoever does not run is said to be not running; its question stands in Needs you
// The number beside Global, the one at the foot and the one on the Work tab are one number: whichever read is newer is given to the others.
function crewNeedsShare(n) { if (typeof n === 'number' && typeof CHIN !== 'undefined' && CHIN.data && !CHIN.standIn && CHIN.data.needs_you !== n) { CHIN.data.needs_you = n; if (typeof chinPaint === 'function') chinPaint(); } }
function crewAsked(s) { var f = CREW.needs && CREW.needs.count != null ? CREW.needs.flags : null; return f && f[s.id] ? Number(f[s.id]) || 0 : 0; }
const CREW_NEEDS = '<span class="crew-flag">needs you</span>';
function crewAgentHtml(s, live, at, roles) {
  var mine = (live && live.sessions && live.sessions[s.id]) || {}, kids = mine.children || [];
  var running = kids.filter(function(c) { return c.running; }).length, st = mine.status || {}, role = roles && roles[s.id];
  var state = s.state === 'finished' ? (s.open ? 'finished' : 'stopped') : s.state, mark = role && CREW_ROLE[role.role];
  var needs = crewNeeds(s), at0 = Date.parse(s.at || ''), mins = s.state === 'working' && at0 ? Math.floor(((typeof netNow === 'function' ? netNow() : Date.now()) - at0) / 60000) : 0;
  var tip = s.name + (s.generation && s.generation.number ? ', generation ' + s.generation.number : '') + ' (' + (needs ? 'needs you' + (crewAsked(s) ? ': ' + crewAsked(s) + ' for you' : ': it waits for your answer') : markWords(s).toLowerCase().replace(/^./, function(c) { return c; })) + (mark ? ', ' + mark : '') + ')' + (s.line ? ': ' + s.line : '') +
    (mins >= 1 ? '. This turn has been running ' + (mins >= 60 ? crewCount(Math.floor(mins / 60), 'hour') : crewCount(mins, 'minute')) : '') +
    (st.context != null ? '. Its memory is ' + Math.max(0, Math.min(100, st.context)) + '% full' : '') + (st.mail ? '. ' + crewCount(st.mail, 'unread message') : '') +
    (running ? '. ' + crewCount(running, 'helper or command') + ' running' : '');
  var key = needs ? 'waiting' : markKey(s), symbol = '<span class="crew-symw">' + markSvg(key) + '</span>';
  var word = needs ? CREW_NEEDS : key === 'working' ? '' : '<span class="crew-state">' + homeText(typeof markShort === 'function' ? markShort(s) : markWords(s)) + '</span>';
  return '<div class="crew-agent' + (role && role.role === 'worker' && role.leader ? ' crew-worker' : '') + '" draggable="true" data-key="' + homeText(s.name.toLowerCase()) + '" data-state="' + state + '"><button type="button" class="talk-pick crew-row" data-job="' + homeText(s.id) + '"' + (at.job === s.id ? ' aria-current="true"' : '') +   // the agent stays marked while one of its helpers is open
    ' aria-label="' + homeText(tip) + '" title="' + homeText(tip) + '">' + symbol +
    '<span class="crew-init" aria-hidden="true">' + homeText((CREW.ini && CREW.ini[s.name]) || s.name.charAt(0).toUpperCase()) + '</span><span class="crew-nm">' + homeText(s.name) + '</span>' + (typeof wakeWordHtml === 'function' ? wakeWordHtml(s, true) : '') + (st.context != null ? pctHtml(Math.max(0, Math.min(100, st.context)), 'crew-ctx') : '') +
    (STARTING.at[s.id] ? '<span class="crew-right" data-starting="' + homeText(s.id) + '" data-short="1">' + homeText(startingWords(s.id, true)) + '</span>' : word ? '<span class="crew-right" aria-hidden="true">' + word + '</span>' : '') + '</button>' +
    '<button type="button" class="crew-more-btn" data-list="menu" data-key="' + homeText(s.id) + '" aria-label="More for ' + homeText(s.name) + '" aria-expanded="' + (LIST.menu === s.id) + '" title="More">\u22EF</button>' +
    (LIST.menu === s.id ? crewMenuHtml(s) : '') + '</div>' + crewHelperRowsHtml(s, kids, at);
}
// A helper that runs stands under its agent while it runs, and opens as a conversation of its own.
function crewHelperRowsHtml(s, kids, at) {
  return kids.filter(function(c) { return c.kind === 'helper' && c.running; }).map(function(c) {
    return '<div class="crew-helperrow"><button type="button" class="talk-pick crew-row crew-sub" data-crew="helper" data-of="' + homeText(s.id) + '" data-id="' + homeText(c.id) + '"' + (at.job === s.id && at.sub === c.id ? ' aria-current="true"' : '') +
      ' title="' + homeText(c.name + ' (a helper of ' + s.name + ', running)') + '"><i class="home-dot working" aria-hidden="true"></i><span class="crew-nm">' + homeText(c.name) + '</span></button></div>';
  }).join('');
}
// Workers stand under their leader; the rest keep their order.
function crewOrder(live, roles) {
  var ids = {}; live.forEach(function(s) { ids[s.id] = s; });
  var out = [], under = {};
  live.forEach(function(s) { var r = roles && roles[s.id]; if (r && r.role === 'worker' && r.leader && ids[r.leader]) (under[r.leader] = under[r.leader] || []).push(s); });
  live.forEach(function(s) {
    var r = roles && roles[s.id];
    if (r && r.role === 'worker' && r.leader && ids[r.leader]) return;
    out.push(s); (under[s.id] || []).forEach(function(w) { out.push(w); });
  });
  return out;
}
// The folder is not trusted yet: what that means, for this one folder, and your yes.
function crewTrustHtml(a, t, busy) {
  var id = homeText(a.id), off = busy ? ' disabled' : '';
  return '<div class="crew-trust" role="group" aria-label="Trust this folder?"><p>Claude Code does not trust this folder yet:</p><p class="crew-folder">' + homeText(t.folder) + '</p>' +
    '<p>Trusting it lets agents there use the folder\'s own settings and tools, now and later.' + (t.brings && t.brings.length ? ' It has ' + homeText(t.brings.join('; ')) + '.' : ' It has none of its own now.') + '</p>' +
    '<button type="button" class="home-act" data-crew="trust" data-id="' + id + '"' + off + '>Trust it and start</button> <button type="button" class="home-act" data-crew="distrust" data-id="' + id + '"' + off + '>Not now</button></div>';
}
async function crewTrust(seat) {
  var key = 'start:' + seat, said = CREW.said[key]; if (!said || !said.trust || CREW.busy[key]) return;
  CREW.busy[key] = true; talkPaintFrame();
  var out = await homePost('/agents/trust', { seat: seat, folder: said.trust.folder });
  delete CREW.busy[key];
  if (out.ok) return crewStart(seat);
  CREW.said[key] = { ok: false, detail: out.detail || 'The folder could not be trusted from here. Open a terminal there, run claude once and accept its question.' }; talkPaintFrame();
}
function crewOffHtml(seats, project, ui) {
  return seats.map(function(a) {
    var asked = (ui.asked || {})[String(a.name).toLowerCase()], words = asked ? markWords(asked) : 'Not running';
    var said = ui.said['start:' + a.id], busy = ui.busy['start:' + a.id];
    return '<div class="crew-off" title="' + homeText(asked ? a.name + ': ' + words.toLowerCase() + (asked.line ? ': ' + asked.line : '') : a.name + (a.says ? '. ' + (a.says.before ? a.says.before + ' ' : '') + a.says.words : ' is not running')) + '"><span class="crew-symw">' + markSvg('off') + '</span><span class="crew-init" aria-hidden="true">' + homeText(a.name.charAt(0).toUpperCase()) + '</span>' + (asked ? '<button type="button" class="talk-pick crew-nm crew-askedof" data-job="' + homeText(asked.id) + '" aria-label="' + homeText(a.name + ', ' + words) + '">' + homeText(a.name) + '</button>' : '<button type="button" class="talk-pick crew-nm" data-seat-open="' + homeText(a.id) + '" data-name="' + homeText(a.name) + '" data-project="' + homeText(a.project || '') + '" aria-label="Read the conversation of ' + homeText(a.name) + ', not running">' + homeText(a.name) + '</button>') + '<span class="crew-state">' + homeText(asked ? markShort(asked) : words) + '</span><button type="button" class="home-act" data-crew="start" data-id="' + homeText(a.id) + '" title="Continues its last session, or starts a new one. Uses your usage."' + (busy ? ' disabled aria-busy="true"' : '') + '>' + (busy ? '<span data-starting="' + homeText(a.id) + '" data-short="1">' + homeText(startingWords(a.id, true) || 'Starting\u2026') + '</span>' : 'Start') + '</button></div>' +
      (said && said.trust ? crewTrustHtml(a, said.trust, busy) : said ? '<div class="home-result ' + (said.ok ? 'ok' : 'bad') + '" role="' + (said.ok ? 'status' : 'alert') + '">' + homeText(said.detail) + (said.again ? ' <button type="button" class="home-act" data-crew="start" data-id="' + homeText(a.id) + '">Try again</button>' : '') + '</div>' : '');
  }).join('');
}
function crewTreeHtml(sessions, seats, ui, at) {
  // the saved view is read before the first drawing, so the list never flashes unfiltered
  if (!LIST.loaded) return '';
  // before the first answer about the agents the list says nothing: quiet placeholder rows, never "No agent is running."
  if (sessions === null) return '<div class="crew-skel" role="status" aria-label="Reading the agents"><span></span><span></span><span></span><span></span><span></span></div>';
  CREW.ini = listInitials(sessions.filter(function(s) { return !listGone(s); }).map(function(s) { return s.name; }));
  ui.asked = {}; sessions.forEach(function(s) { if (s.asked && listGone(s)) ui.asked[s.name.toLowerCase()] = s; });   // stopped with a question: it stands at its line
  sessions = listFilter(sessions, LIST.view, LIST.q, ui.roles);
  var activity = {}; sessions.forEach(function(s) { if (String(s.at || '') > String(activity[s.project] || '')) activity[s.project] = s.at; });
  var by = {}, get = function(p) { return by[p] || (by[p] = { live: [], off: [] }); }, here = {};
  sessions.forEach(function(s) { here[s.name.toLowerCase()] = true; if (listGone(s)) return; get(s.project).live.push(s); });
  (seats || []).forEach(function(a) { if (!here[a.name.toLowerCase()] && listOff(a, LIST.view, LIST.q)) get(a.project || 'No project').off.push(a); });
  var names = Object.keys(by), pinnedP = LIST.view.pins.projects;
  // every project stands open in one list (operator, 2026-12-24): what is seen is the filter's business. By activity
  // the ones with nobody running come last.
  var up = function(p) { return by[p].live.length || pinnedP.indexOf(p) >= 0 || LIST.view.sort === 'name'; };
  var ordered = listProjectOrder(names, activity, LIST.view);
  var shown = listStable(ordered.filter(up).concat(ordered.filter(function(p) { return !up(p); })), 'projects', function(p) { return p; });
  var one = function(p, only) {
    var mine = only || by[p] || { live: [], off: [] }, folded = LIST.view.folded.indexOf(p) >= 0, agents = crewOrder(listStable(listAgentOrder(mine.live, LIST.view, ui.live), 'agents:' + p, function(s) { return s.id; }), ui.roles);
    return '<section class="crew-project' + (folded ? ' folded' : '') + '"><div class="crew-phead"><button type="button" class="crew-caret" data-list="fold" data-key="' + homeText(p) + '" aria-expanded="' + !folded + '" aria-label="' + (folded ? 'Show' : 'Hide') + ' the agents of ' + homeText(p) + '" title="' + (folded ? 'Show' : 'Hide') + ' the agents">' + (folded ? crewCount(mine.live.length, 'agent') + ' hidden' : 'Hide') + '</button>' +
      '<button type="button" class="crew-name" data-crew="project" data-id="' + homeText(p) + '"' + (at.project === p ? ' aria-current="true"' : '') + '><span>' + homeText(p) + '</span>' + (folded ? '<span class="crew-right">' + (mine.live.some(crewNeeds) ? CREW_NEEDS : '') + '</span>' : '') + '</button></div>' +
      (folded ? '' : agents.map(function(s) { return crewAgentHtml(s, ui.live, at, ui.roles); }).join('') + crewOffHtml(mine.off, p, ui)) + '</section>';
  };
  // Projects led from one place are a system: one heading with the lead's name, the lead first, then its projects. A system at rest
  // (nobody works in it, none of it pinned or open) is ONE line, "Ada's system, 9 at rest", opened by a press; the page of the system
  // keeps all its projects, so they never stand twice on one screen. A project of two systems stands under the larger (the server's order).
  var drop = function(c) { return String(c).replace(/^repo:/, ''); }, systems = (CREW.sys && CREW.sys.systems) || [], rest = CREW.rest || (CREW.rest = {}), sysOf = {}, led = {};
  systems.forEach(function(f) { led[f.name.toLowerCase()] = f; f.projects.map(drop).concat(f.head ? [drop(f.head)] : []).forEach(function(p) { if (!sysOf[p]) sysOf[p] = f; }); });
  var heads = [], sysBy = {};
  shown.forEach(function(p) {
    var f = sysOf[p]; if (!f) { heads.push({ solo: p }); return; }
    if (!sysBy[f.name]) { sysBy[f.name] = { f: f }; heads.push(sysBy[f.name]); }
  });
  systems.forEach(function(f) { if (!sysBy[f.name] && f.projects.length > 1) { sysBy[f.name] = { f: f }; heads.push(sysBy[f.name]); } });   // all at rest and not in the lists: still its one line
  var pageOf = function(f) { return typeof TALK !== 'undefined' && TALK.system && at.project === f.name; };
  var isLead = function(f, s) { return String(s.name).toLowerCase() === f.name.toLowerCase(); };
  var system = function(f) {
    var ps = f.projects.map(drop), home = f.head ? drop(f.head) : '', key = 'system:' + f.name, folded = LIST.view.folded.indexOf(key) >= 0;
    var works = ps.concat(home ? [home] : []).some(function(p) { return (by[p] && by[p].live.length) || pinnedP.indexOf(p) >= 0 || (at.project === p && !pageOf(f)); });
    var name = '<button type="button" class="crew-sname" data-crew="system" data-id="' + homeText(f.name) + '"' + (pageOf(f) ? ' aria-current="true"' : '') + ' title="Open the page of ' + homeText(crewSystemName(f.name)) + ', with the work of all its projects">' + homeText(crewSystemName(f.name)) + '</button>';
    if (!works && !rest[key]) return '<section class="crew-system rest"><div class="crew-shead">' + name + '<button type="button" class="crew-scount" data-crew-rest="' + homeText(key) + '" aria-label="Open the ' + ps.length + ' projects of ' + homeText(crewSystemName(f.name)) + '">' + ps.length + ' at rest</button></div></section>';
    var lead = sessions.find(function(s) { return isLead(f, s) && !listGone(s); }), leadSeat = lead ? null : (seats || []).find(function(a) { return String(a.name).toLowerCase() === f.name.toLowerCase(); });
    var leadHtml = lead ? crewAgentHtml(lead, ui.live, at, ui.roles) : leadSeat ? crewOffHtml([leadSeat], leadSeat.project, ui) : '';
    // the lead stands first, once: not again in the project it works in
    var without = function(c) { return { live: c.live.filter(function(s) { return !isLead(f, s); }), off: c.off.filter(function(a) { return String(a.name).toLowerCase() !== f.name.toLowerCase(); }) }; };
    var body = ps.concat(home && ps.indexOf(home) < 0 ? [home] : []).map(function(p) {
      var c = by[p] ? without(by[p]) : null, container = p === home && ps.indexOf(p) < 0;
      if (c && (c.live.length || c.off.length || (!container && pinnedP.indexOf(p) >= 0))) return one(p, c);
      return container ? '' : '<button type="button" class="crew-rest" data-crew-rest="' + homeText(p) + '" aria-label="Open ' + homeText(p) + ', at rest">' + homeText(p) + '<small>at rest</small></button>';
    }).join('');
    return '<section class="crew-system' + (folded ? ' folded' : '') + '"><div class="crew-shead"><button type="button" class="crew-caret" data-list="fold" data-key="' + homeText(key) + '" aria-expanded="' + !folded + '" aria-label="' + (folded ? 'Show ' : 'Hide ') + homeText(crewSystemName(f.name)) + '">' + (folded ? 'Open' : 'Hide') + '</button>' + name +
      '<span class="crew-scount">' + crewCount(ps.length, 'project') + '</span></div>' + (folded ? '' : leadHtml + body) + '</section>';
  };
  var bar = listBarParts(LIST.view);
  return '<button type="button" class="crew-expand" data-list="wide" aria-expanded="' + !!LIST.wide + '" aria-label="' + (LIST.wide ? 'Close the full list' : 'Open the full list') + '" title="' + (LIST.wide ? 'Close the full list' : 'Open the full list') + '"><span aria-hidden="true">' + (LIST.wide ? '\u2715' : '\u2630') + '</span></button>' +
    // Global's own line: its name, then the three quiet buttons, then its number
    '<div class="crew-ghead"><button type="button" class="crew-name crew-everywhere" data-crew="project" data-id="*"' + (at.project === '*' ? ' aria-current="true"' : '') + '><span>Global</span></button>' +
    '<span class="crew-tools">' + bar.tools + '</span>' +
    (ui.needs && ui.needs.count ? '<button type="button" class="crew-unread crew-gcount" data-crew="project" data-id="*" title="What is for you, in every project" aria-label="' + ui.needs.count + ' for you, in every project">' + ui.needs.count + '</button>' : '') + '</div>' +
    bar.chips + '<p class="crew-say" role="status" aria-live="polite">' + homeText(LIST.say) + '</p>' +
    (heads.map(function(h) { return h.solo ? one(h.solo) : system(h.f); }).join('') || (typeof firstdayOn === 'function' && firstdayOn() ? firstdayListHtml() : '') || '<p class="home-quiet">' + (LIST.view.states.length || LIST.view.roles.length ? 'No agent fits the filter.' : (typeof firstdayOn === 'function' && firstdayOn() ? '' : 'No agent is running.')) + '</p>');
}

// ── A project's open work ───────────────────────────────────────────────────
const CREW_PILES = ['yours', 'working', 'waiting', 'finished'];   // work nobody has taken stands under waiting (detWorkState)
function crewItemHtml(it, ui, now, all) {
  var id = homeText(it.id), busy = ui.busy[it.id], can = it.can || [], off = busy ? ' disabled' : '', said = ui.said[it.id];
  var act = function(what, words, tip) { return can.indexOf(what) < 0 ? '' : '<button type="button" class="home-act" data-crew="act" data-act="' + what + '" data-id="' + id + '" title="' + tip + '"' + off + '>' + words + '</button>'; };
  return '<li class="crew-item"><div class="crew-title">' + homeText(it.title) + '</div><div class="talk-when">' + (ui.who ? homeText(it.project) + ' · ' : '') + (detWorkState(it).nobody ? 'Nobody yet. ' : '') + homeText(it.why || '') + (it.touched ? ' Last touched ' + homeAgo(it.touched, now) + '.' : '') + '</div>' +
    (can.indexOf('answer') >= 0 ? '<details class="crew-answer" data-key="w:' + id + '"><summary>Answer</summary><form class="crew-form" data-id="' + id + '"><label for="crew-a-' + id + '">Your answer</label><textarea id="crew-a-' + id + '" class="home-text" rows="2" data-crew-draft="' + id + '"' + (busy ? ' readonly' : '') + '>' + homeText(ui.drafts[it.id] || '') + '</textarea><div class="home-formrow"><button type="submit" class="home-act"' + off + '>Send answer</button></div></form></details>' : '') +
    '<div class="home-formrow">' + act('close', 'Close', 'Mark this as done') + act('keep', 'Keep open', 'It still matters: count it as touched today') + '</div>' +
    crewMergeHtml(it, ui, all) +
    (said ? '<div class="home-result bad" role="alert">' + homeText(said) + '</div>' : '') + '</li>';
}
// Two copies of one thing: pick the other one and read the plan before anything happens.
function crewMergeHtml(it, ui, all) {
  // the twelve most alike by their words: duplicates are the ones that read alike, and a list of
  // every item would make a project with hundreds of them heavy to draw
  var words = function(t) { return String(t).toLowerCase().match(/[a-z0-9]{4,}/g) || []; }, mine = new Set(words(it.title));
  var others = (all || []).filter(function(o) { return o.id !== it.id && o.pile !== 'decide'; })
    .map(function(o) { return { o: o, n: words(o.title).filter(function(w) { return mine.has(w); }).length }; })
    .sort(function(a, b) { return b.n - a.n; }).slice(0, 12).map(function(x) { return x.o; });
  if (!others.length || (it.can || []).indexOf('close') < 0) return '';
  var id = homeText(it.id), chosen = (CREW.mw || {})[it.id];
  return '<details class="crew-merge" data-key="m:' + id + '"><summary>Merge with another</summary><div class="home-formrow"><label for="crew-mw-' + id + '">With</label>' +
    '<select id="crew-mw-' + id + '" data-crew-mw="' + id + '">' + others.map(function(o) {
      var t = homeText(String(o.title).length > 80 ? String(o.title).slice(0, 79) + '…' : o.title);
      return '<option value="' + homeText(o.id) + '"' + (o.id === chosen ? ' selected' : '') + '>' + t + '</option>';
    }).join('') + '</select><button type="button" class="home-act" data-crew="mergeplan" data-id="' + id + '">See the plan…</button></div></details>';
}
// How many pieces of work stand in one of the four states, from the server's own counts of its piles (the list holds only some of them):
// what programs wrote is left out, work nobody has taken is waiting, the operator's own by default is not a question.
function crewPileCount(work, state) {
  var by = {}; (work.piles || []).forEach(function(p) { by[p.key] = p; });
  var n = function(key) { var p = by[key]; return p ? (p.count || 0) - (p.automatic || 0) : 0; };
  if (state === 'yours') return n('yours') - ((by.yours && by.yours.by_default) || 0);
  if (state === 'waiting') return n('waiting') + n('old') + ((by.yours && by.yours.by_default) || 0);
  return n(state);
}
function crewWorkHtml(work, ui, now) {
  if (!work) return '<p class="home-quiet">Loading…</p>';
  if (work.error) return '<p class="home-result bad" role="alert">' + homeText(work.error) + '</p><button type="button" class="home-act" data-crew="again">Try again</button>';
  var undo = ui.undo ? '<div class="home-result ok" role="status">' + homeText(ui.undo.text) + (ui.undo.id ? ' <button type="button" class="home-act" data-crew="undo">Undo</button>' : '') + '</div>' : '';
  var piles = CREW_PILES.map(function(k) {
    var p = work.piles.find(function(x) { return x.key === k; }), rows = work.items.filter(function(i) { var w = detWorkState(i); return !w.hidden && w.state === k; }), n = crewPileCount(work, k);
    if (!p || !n || !rows.length) return '';   // the pile says how many stand in it; what waits for you is asked and answered where it stands, not pointed at
    p = Object.assign({}, p, { count: rows.length });
    return '<details class="crew-pile" data-key="pile:' + k + '"' + (k === 'yours' ? ' data-open' : '') + '><summary>' + homeText(p.name) + ' <span class="talk-when">' + p.count + '</span></summary><ul class="crew-items">' +
      rows.map(function(i) { return crewItemHtml(i, ui, now, work.items); }).join('') + '</ul>' + '</details>';
  }).join('');
  return '<div id="crew-merge">' + (typeof mergeHtmlFor === 'function' ? mergeHtmlFor('crew-merge') : '') + '</div>' + undo + (piles || '<p class="home-quiet">Nothing is open here.</p>');
}
function crewShellHtml(sh) {
  if (!sh) return '<p class="home-quiet">Loading…</p>';
  if (sh.error) return '<p class="home-result bad" role="alert">' + homeText(sh.error) + '</p>';
  return (sh.command ? '<details class="talk-steps" data-key="cmd"><summary>The command</summary><pre>' + homeText(sh.command) + '</pre></details>' : '') +
    (sh.cut ? '<p class="home-quiet">Only the end is shown.</p>' : '') +
    (sh.text.trim() ? '<pre class="crew-out">' + homeText(sh.text) + '</pre>' : '<p class="home-quiet">' + (sh.running ? 'It has not printed anything yet.' : 'It printed nothing.') + '</p>');
}

// ── Reading and acting ──────────────────────────────────────────────────────
// Every read goes through netget.js: a dropped read is tried again quietly and the last good answer stays.
async function crewGet(path) { return netJson(path); }
// Runs while the page is open. A failed read keeps the last answer on screen.
async function crewTick() {
  if (CREW.reading) return;
  CREW.reading = true; CREW.at = Date.now();
  try {
    CREW.live = await crewGet('/agents/status');
    // the roles change when a seat is made or renamed, not by the minute: every fourth time is enough
    CREW.tick = (CREW.tick || 0) + 1;
    if (CREW.tick % 4 === 1 || !CREW.roles) {
      try { CREW.roles = (await crewGet('/agents/roles')).roles || {}; } catch (e) { /* roles are a nicety: the list still shows */ }
    }
    // which projects belong together (a lead's system, worked out by the server from the graph), now and then
    if (CREW.tick % 8 === 1 || !CREW.sys) { try { CREW.sys = await crewGet('/objects/systems'); } catch (e) { /* the list stands without systems */ } }
    try { await needsRead(); } catch (e) { /* the count stays as it was */ }
    var before = JSON.stringify(CREW.perm || null);
    try { CREW.perm = await crewGet('/permissions'); } catch (e) { /* keep the last answer */ }
    if (JSON.stringify(CREW.perm || null) !== before && TALK.job && !TALK.project) talkPaint();
    if (Date.now() - CREW.countedAt > CREW_WORK_MS) {
      CREW.countedAt = Date.now();
      var counts = {}; (await crewGet('/work?limit=1')).projects.forEach(function(p) { counts[p.name] = p.count; });
      CREW.counts = counts;
    }
  } catch (e) { /* next time */ }
  CREW.reading = false;
  // the list is drawn again whenever it is on the page, also when the page was opened straight on
  // Global (?open=global) and the surface name is not set yet: the roles arrive after the first draw
  if (talkOpenNow() || document.getElementById('talk-list')) talkPaintFrame();
}
async function crewWork(project) {
  if (!CREW.who) { talkPaint(); return; } // a project's work is the Work list itself (work.js), drawn in the page
  try { var got = await crewGet('/work?limit=200&' + (CREW.who ? 'who=' : 'project=') + encodeURIComponent(project)); if (TALK.project === project) CREW.work = got; }
  catch (e) { if (TALK.project === project) CREW.work = { error: e.message }; }
  if (TALK.project === project) talkPaint();
}
async function crewShell(job, id, turn) {
  try { CREW.shell = await crewGet('/sessions/' + encodeURIComponent(job) + '/shells/' + encodeURIComponent(id)); }
  catch (e) { CREW.shell = { error: e.message }; }
  if (turn !== TALK.turn) return;
  TALK.about = Object.assign({}, TALK.about, { state: CREW.shell.running ? 'working' : 'finished' });
  talkPaintFrame(); talkPaint();
  if (CREW.shell.running) setTimeout(function() { if (turn === TALK.turn && talkOpenNow()) crewShell(job, id, turn); }, CREW_SHELL_MS);
}
async function crewAct(id, act, text) {
  if (CREW.busy[id]) return;
  var project = TALK.project, item = (CREW.work && CREW.work.items || []).find(function(i) { return i.id === id; });
  CREW.busy[id] = true; delete CREW.said[id]; CREW.undo = null; talkPaint();
  var out = await homePost('/work/act', { ids: [id], act: act, text: text || null });
  delete CREW.busy[id];
  if ((out.done || []).indexOf(id) < 0) {
    CREW.said[id] = ((out.failed || [])[0] || {}).why || out.detail || 'It did not work. Try again in a moment.';
    talkPaint(); return;
  }
  delete CREW.drafts[id];
  var title = item ? item.title : '';
  CREW.undo = act === 'close' ? { id: id, text: 'Closed: ' + title } : { text: { keep: 'Kept open: ', answer: 'Answered: ', reopen: 'Open again: ' }[act] + title };
  CREW.countedAt = 0; crewTick();
  if (project === TALK.project) crewWork(project);
}
// An agent being started stands in words where the person looks (over the writing box and in the list) in the same
// moment the press is made, with the seconds counting; past this many it says it is taking long.
const STARTING = { at: {}, name: {}, timer: 0 };
const STARTING_LONG = 20;
// `short` is the form for the narrow list at the left.
function startingWords(id, short) {
  var at = STARTING.at[id]; if (!at) return '';
  var s = Math.max(0, Math.floor((Date.now() - at) / 1000)), name = STARTING.name[id] || 'the agent', long = s >= STARTING_LONG;
  if (short) return long ? 'Taking long, ' + s + ' s' : 'Starting ' + s + ' s';
  return long ? 'Starting ' + name + ' is taking long: ' + s + ' s. It may still come up.' : 'Starting ' + name + '\u2026 ' + s + ' s';
}
function startingBegin(id, name) { STARTING.at[id] = Date.now(); STARTING.name[id] = name; startingTick(); }
function startingEnd(id) { delete STARTING.at[id]; delete STARTING.name[id]; }
// The words change where they stand; nothing is redrawn, so nothing moves.
function startingTick() {
  clearTimeout(STARTING.timer);
  if (typeof document !== 'undefined' && document.querySelectorAll) Array.prototype.forEach.call(document.querySelectorAll('[data-starting]'), function(el) {
    var w = startingWords(el.dataset.starting, el.dataset.short === '1'); if (w && el.textContent !== w) el.textContent = w;
  });
  if (Object.keys(STARTING.at).length) STARTING.timer = setTimeout(startingTick, 1000);
}
async function crewStart(seat) {
  var key = 'start:' + seat; if (CREW.busy[key]) return;
  var seats = (typeof HOME_DATA !== 'undefined' && HOME_DATA && HOME_DATA.startable) || [], seen = seats.find(function(x) { return x.id === seat; }), name = seen ? seen.name : '';
  CREW.busy[key] = true; delete CREW.said[key]; startingBegin(seat, name); talkPaintFrame();
  var out = await homePost('/home/start', { seat: seat });
  startingEnd(seat); delete CREW.busy[key];
  var already = out.status === 'already-live' && !/could not be delivered/.test(out.detail || '');   // somebody opened it meanwhile: it runs, so show it
  CREW.said[key] = already ? { ok: true, detail: 'It is running already.' } : { ok: !!out.ok, detail: out.detail || 'It could not be started. Try again in a moment.', trust: out.trust, again: !out.ok && !out.trust };
  talkPaintFrame();
  if (!out.ok && !already) return;
  for (var i = 0; i < 8; i++) {   // its session stands in the list a moment after it is up
    try { await homeLoad(); } catch (e) { /* the next look shows it */ }
    var up = talkSessions().find(function(s) { return name && s.name.toLowerCase() === name.toLowerCase() && s.state !== 'finished'; });
    if (up) { crewTick(); if (typeof talkOpen === 'function') talkOpen(up.id, false); return; }
    await new Promise(function(done) { setTimeout(done, 1500); });
  }
  crewTick();
}
function crewClick(e) {
  var open = e.target.closest && e.target.closest('[data-crew-rest]'); if (open) { (CREW.rest = CREW.rest || {})[open.dataset.crewRest] = true; talkPaintFrame(); return; }
  var b = e.target.closest && e.target.closest('.crew [data-crew]'); if (!b) return;
  var what = b.dataset.crew, id = b.dataset.id;
  if (what === 'project' || what === 'owes') talkOpenProject(id, what === 'owes');
  else if (what === 'system') talkOpenProject(id, false, true);
  else if (what === 'helper' || what === 'shell') talkOpen(b.dataset.of, false, { kind: what, id: id });
  else if (what === 'ask') { CREW.acting = { job: id, ask: b.dataset.act }; talkPaintFrame(); }
  else if (what === 'unsure') { CREW.acting = null; talkPaintFrame(); }
  else if (what === 'sure') crewSure(id);
  // Global's Details on the Mail filter (details.js provides openMail); until then the conversations page
  else if (what === 'mail') { if (typeof openMail === 'function') openMail(); else switchSurface('conversations'); }
  else if (what === 'needs') { if (typeof openNeeds === 'function') openNeeds(); else switchSurface('conversations'); }
  else if (what === 'start') crewStart(id);
  else if (what === 'trust') crewTrust(id);
  else if (what === 'distrust') { delete CREW.said['start:' + id]; talkPaintFrame(); }
  else if (what === 'allow' || what === 'deny') crewPerm(id, what);
  else if (what === 'act') crewAct(id, b.dataset.act);
  else if (what === 'undo' && CREW.undo) crewAct(CREW.undo.id, 'reopen');
  else if (what === 'mergeplan') {
    var pick = (CREW.mw || {})[id] || (document.getElementById('crew-mw-' + id) || {}).value;
    if (pick) mergeOpen('crew-merge', id, pick, { after: function() { CREW.countedAt = 0; crewTick(); crewWork(TALK.project); } });
  }
  else if (what === 'again') { CREW.work = null; talkPaint(); crewWork(TALK.project); }
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', crewClick);
  // a menu (View, +, More) closes at a click anywhere else, when another opens, and at Escape
  var shut = function(but) { var n = 0; document.querySelectorAll('.crew-pop[open], .det-more[open]').forEach(function(d) { if (!but || !d.contains(but)) { d.open = false; n++; if (!but) d.querySelector('summary').focus({ preventScroll: true }); } }); return n; };
  document.addEventListener('pointerdown', function(e) { shut(e.target); }, true);
  document.addEventListener('keydown', function(e) { if (e.key === 'Escape' && shut(null)) e.stopPropagation(); }, true);
  document.addEventListener('change', function(e) { var id = e.target.dataset && e.target.dataset.crewMw; if (id) (CREW.mw = CREW.mw || {})[id] = e.target.value; });
  setInterval(function() { if (!document.hidden && talkOpenNow() && Date.now() - (CREW.at || 0) > CREW_TICK_MS + 1000) crewTick(); }, CREW_TICK_MS);   // each reading of Home asks for it; this is for when none came
  netWake(function() { if (talkOpenNow()) crewTick(); }); // focus or back online: read at once
  document.addEventListener('submit', function(e) {
    if (!e.target.matches('.crew-form')) return;
    e.preventDefault(); var id = e.target.dataset.id, text = (CREW.drafts[id] || '').trim();
    if (text) crewAct(id, 'answer', text);
  });
  document.addEventListener('input', function(e) { var id = e.target.dataset && e.target.dataset.crewDraft; if (id) CREW.drafts[id] = e.target.value; });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { crewSystemName, STARTING, startingWords, startingBegin, startingEnd, crewStart, crewOffHtml, CREW, crewAgentHtml, crewNeeds, crewAsked, crewNeedsShare, crewPileCount, crewPermHtml, crewModel, crewActsHtml, crewLine, crewStatusHtml, crewTreeHtml, crewWorkHtml, crewShellHtml, LIST };
