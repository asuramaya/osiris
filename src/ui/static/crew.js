/* Conversations: the tree of projects, their agents, and each agent's helpers and running commands;
 * the numbers the terminal's status line shows; a project's open work; and what a command printed.
 * Sessions come from Home's own poll, the rest from GET /agents/status, /work and
 * /sessions/{job}/shells/{id}. Reading a conversation itself is in conversation.js. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homeAgo, homePost } = require('./home.js');
  var { listFilter, listAgentOrder, listProjectOrder, listBarParts, listStable, listInitials, listGone, LIST } = require('./agentlist.js');
}
const CREW_STATE = { working: 'Working', waiting: 'Waiting on you', idle: 'Idle', finished: 'Finished', stopped: 'Stopped' };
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
function crewLevel(pct) { return pct >= 85 ? 'full' : pct >= 65 ? 'high' : ''; }
// Under an agent's name in the tree: only what may need a look.
function crewLine(line) {
  if (!line) return '';
  return [line.context != null && '<span class="crew-pct ' + crewLevel(line.context) + '">' + 'context ' + line.context + '%</span>',
    line.owes ? 'owes ' + line.owes : '', line.mail ? line.mail + ' unread' : ''].filter(Boolean).join(' · ');
}
function crewStatusHtml(line, name, now) {
  if (!line) return '';
  var parts = [];
  if (line.context != null) parts.push('<span title="How much of its memory this conversation fills. A full one is summed up and carries on."><meter class="crew-meter" min="0" max="100" value="' + line.context + '" aria-hidden="true"></meter> <span class="crew-pct ' + crewLevel(line.context) + '">' + 'context ' + line.context + '%</span></span>');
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
    return '<div class="crew-ask" role="group" aria-label="Confirm"><p>' + homeText(CREW_ASK[of.ask].ask(a.name)) + '</p><button type="button" class="home-act" data-crew="sure" data-id="' + id + '"' + (of.busy ? ' disabled aria-busy="true"' : '') + '>' + (of.busy ? 'Working…' : CREW_ASK[of.ask].words) + '</button> ' +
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
  CREW.acting = act === 'restart' && !out.ok && out.running ? { job: job, ask: 'interrupt' } : { job: job, ok: !!out.ok, said: out.detail || 'It was refused.' };
  talkPaintFrame();
  if (out.ok) { try { await homeLoad(); } catch (e) { /* the next poll shows it */ } talkFromHome(); }
}
// ── Tree ────────────────────────────────────────────────────────────────────
// at: what is open now, {job, sub, project}.
function crewChildHtml(job, c, at) {
  var on = at.job === job && at.sub === c.id;
  return '<button type="button" class="talk-pick crew-child" data-crew="' + c.kind + '" data-of="' + homeText(job) + '" data-id="' + homeText(c.id) + '"' + (on ? ' aria-current="true"' : '') + ' title="' + homeText(c.command || c.name) + '">' +
    '<span class="home-dot ' + (c.running ? 'working' : 'finished') + '"></span><span class="talk-pick-name">' + homeText(c.name) + '</span><span class="talk-when">' + (c.kind === 'shell' ? 'Command' : 'Helper') + '</span></button>';
}
// One line per agent. The symbol's SHAPE says the state (not only its colour): working is a solid
// disc, waiting for you a diamond, idle a ring, stopped a square. A mark says leader (other agents
// answer to it) or worker (it answers to one); none means it is on its own. On the right only what
// is unusual: unread mail, and context from 70%. Helpers and commands are not rows: a small count
// of the running ones opens the agent's details.
const CREW_SYMBOL = {
  working: '<svg class="crew-sym working" viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="4.5"/></svg>',
  waiting: '<svg class="crew-sym waiting" viewBox="0 0 12 12" aria-hidden="true"><path d="M6 1 11 6 6 11 1 6z"/></svg>',
  idle: '<svg class="crew-sym idle" viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="4" fill="none" stroke-width="1.6"/></svg>',
  stopped: '<svg class="crew-sym stopped" viewBox="0 0 12 12" aria-hidden="true"><rect x="2.5" y="2.5" width="7" height="7" fill="none" stroke-width="1.6"/></svg>',
};
const CREW_STATE_WORDS = { working: 'working', waiting: 'waiting for you', idle: 'idle', finished: 'finished, still open', stopped: 'stopped' };
const CREW_ROLE = { leader: ['\u25C6', 'Leader: other agents answer to it'], worker: ['\u25C7', 'Worker: it answers to a leader'] };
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
function crewShort(text, n) {
  var t = String(text || '').replace(/\s+/g, ' ').trim();
  return t.length <= n ? t : t.slice(0, n - 1).replace(/\s+\S*$/, '') + '\u2026';
}
// What a row (and a folded project) can show at its right: the most important thing only. A flag
// (it needs the operator), else unread mail as a plain number, else how long the present turn has
// run, else nothing. `rank` lets a folded project pick the strongest of its agents.
function crewSlot(s, live) {
  var mine = (live && live.sessions && live.sessions[s.id]) || {}, st = mine.status || {};
  if (CREW.needs && CREW.needs.flags && CREW.needs.flags[s.id]) return { rank: 3, html: '<span class="crew-flag" role="img" aria-label="Needs you" title="Needs you: answer it here or in Global">\u2691</span>', n: 0 };
  if (st.mail) return { rank: 2, html: '<span class="crew-num" title="' + crewCount(st.mail, 'unread message') + '">' + st.mail + '</span>', n: st.mail };
  var at = Date.parse(s.at || ''), mins = s.state === 'working' && at ? Math.floor((Date.now() - at) / 60000) : 0;
  if (mins >= 1) return { rank: 1, html: '<span class="crew-num crew-dur" title="This turn has been running ' + crewCount(mins, 'minute') + '">' + (mins >= 60 ? Math.floor(mins / 60) + 'h' : mins + 'm') + '</span>', n: mins };
  return { rank: 0, html: '', n: 0 };
}
function crewSlotOf(list, live) {
  var best = { rank: 0, html: '', n: 0 };
  list.forEach(function(s) { var x = crewSlot(s, live); if (x.rank > best.rank || (x.rank === best.rank && x.n > best.n)) best = x; });
  return best.html;
}
function crewAgentHtml(s, live, at, roles) {
  var mine = (live && live.sessions && live.sessions[s.id]) || {}, kids = mine.children || [];
  var running = kids.filter(function(c) { return c.running; }).length, st = mine.status || {}, role = roles && roles[s.id];
  var state = s.state === 'finished' ? (s.open ? 'finished' : 'stopped') : s.state, mark = role && CREW_ROLE[role.role];
  var ctx = st.context != null ? Math.max(0, Math.min(100, st.context)) : null;
  var lvl = ctx == null ? '' : ctx >= 70 ? 'red' : ctx >= 50 ? 'amber' : 'green';
  var tip = s.name + (s.generation && s.generation.number ? ', generation ' + s.generation.number : '') + ' (' + CREW_STATE_WORDS[state] + ')' + (s.line ? ': ' + s.line : '') +
    (ctx != null ? '. Its memory is ' + ctx + '% full' : '') + (running ? '. ' + crewCount(running, 'helper or command') + ' running' : '');
  var symbol = '<span class="crew-symw' + (ctx != null ? ' ring ' + lvl : '') + '"' + (ctx != null ? ' style="--p:' + ctx + '"' : '') + '>' + (CREW_SYMBOL[state] || CREW_SYMBOL.idle) +
    (running ? '<span class="crew-run" aria-hidden="true"></span>' : '') + '</span>';
  return '<div class="crew-agent' + (role && role.role === 'worker' && role.leader ? ' crew-worker' : '') + '" draggable="true" data-key="' + homeText(s.name.toLowerCase()) + '" data-state="' + state + '"><button type="button" class="talk-pick crew-row" data-job="' + homeText(s.id) + '"' + (at.job === s.id && !at.sub ? ' aria-current="true"' : '') +
    ' aria-label="' + homeText(tip + (mark ? ', ' + mark[1].split(':')[0].toLowerCase() : '')) + '" title="' + homeText(tip) + '">' + symbol +
    '<span class="crew-init" aria-hidden="true">' + homeText((CREW.ini && CREW.ini[s.name]) || s.name.charAt(0).toUpperCase()) + '</span><span class="crew-nm">' + homeText(s.name) + '</span>' +
    (mark ? '<span class="crew-role" title="' + mark[1] + '" aria-hidden="true">' + mark[0] + '</span>' : '') +
    '<span class="crew-right">' + crewSlot(s, live).html + '</span></button>' +
    '<button type="button" class="crew-more-btn" data-list="menu" data-key="' + homeText(s.id) + '" aria-label="More for ' + homeText(s.name) + '" aria-expanded="' + (LIST.menu === s.id) + '" title="More">\u22EF</button>' +
    (LIST.menu === s.id ? crewMenuHtml(s) : '') + '</div>';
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
  CREW.said[key] = { ok: false, detail: out.detail || 'It could not be saved.' }; talkPaintFrame();
}
function crewOffHtml(seats, project, ui) {
  return seats.map(function(a) {
    var said = ui.said['start:' + a.id], busy = ui.busy['start:' + a.id];
    return '<div class="crew-off" title="' + homeText(a.name) + ' is not running"><span class="crew-symw">' + CREW_SYMBOL.stopped + '</span><span class="crew-init" aria-hidden="true">' + homeText(a.name.charAt(0).toUpperCase()) + '</span><span class="talk-pick-name crew-nm">' + homeText(a.name) + '</span><button type="button" class="home-act" data-crew="start" data-id="' + homeText(a.id) + '" title="Continues its last session, or starts a new one. Uses your usage."' + (busy ? ' disabled aria-busy="true"' : '') + '>' + (busy ? 'Starting\u2026' : 'Start') + '</button></div>' +
      (said && said.trust ? crewTrustHtml(a, said.trust, busy) : said ? '<div class="home-result ' + (said.ok ? 'ok' : 'bad') + '" role="' + (said.ok ? 'status' : 'alert') + '">' + homeText(said.detail) + '</div>' : '');
  }).join('');
}
function crewTreeHtml(sessions, seats, ui, at) {
  // the saved view is read before the first drawing, so the list never flashes unfiltered
  if (!LIST.loaded) return '';
  // before the first answer about the agents the list says nothing: quiet placeholder rows, never "No agent is running."
  if (sessions === null) return '<div class="crew-skel" role="status" aria-label="Reading the agents"><span></span><span></span><span></span><span></span><span></span></div>';
  CREW.ini = listInitials(sessions.filter(function(s) { return !listGone(s); }).map(function(s) { return s.name; }));
  var searching = !!(LIST.q || LIST.view.states.length || LIST.view.roles.length);
  sessions = listFilter(sessions, LIST.view, LIST.q, ui.roles);
  var activity = {}; sessions.forEach(function(s) { if (String(s.at || '') > String(activity[s.project] || '')) activity[s.project] = s.at; });
  var by = {}, get = function(p) { return by[p] || (by[p] = { live: [], off: [] }); }, here = {};
  sessions.forEach(function(s) { here[s.name.toLowerCase()] = true; if (listGone(s)) return; get(s.project).live.push(s); });
  (seats || []).forEach(function(a) { if (!here[a.name.toLowerCase()]) get(a.project || 'No project').off.push(a); });
  var names = Object.keys(by), pinnedP = LIST.view.pins.projects;
  var busy = listStable(listProjectOrder(names.filter(function(p) { return by[p].live.length || pinnedP.indexOf(p) >= 0; }), activity, LIST.view), 'projects', function(p) { return p; });
  var quiet = listProjectOrder(names.filter(function(p) { return !by[p].live.length && pinnedP.indexOf(p) < 0; }), activity, LIST.view);
  var one = function(p) {
    var folded = LIST.view.folded.indexOf(p) >= 0, agents = crewOrder(listStable(listAgentOrder(by[p].live, LIST.view, ui.live), 'agents:' + p, function(s) { return s.id; }), ui.roles);
    return '<section class="crew-project' + (folded ? ' folded' : '') + '"><div class="crew-phead"><button type="button" class="crew-caret" data-list="fold" data-key="' + homeText(p) + '" aria-expanded="' + !folded + '" aria-label="' + (folded ? 'Show' : 'Hide') + ' the agents of ' + homeText(p) + '" title="' + (folded ? 'Show' : 'Hide') + ' the agents"><span aria-hidden="true">' + (folded ? '\u25B8' : '\u25BE') + '</span></button>' +
      '<button type="button" class="crew-name" data-crew="project" data-id="' + homeText(p) + '"' + (at.project === p ? ' aria-current="true"' : '') + '><span>' + homeText(p) + '</span>' + (folded ? '<span class="crew-right">' + crewSlotOf(by[p].live, ui.live) + '</span>' : '') + '</button></div>' +
      (folded ? '' : agents.map(function(s) { return crewAgentHtml(s, ui.live, at, ui.roles); }).join('') + crewOffHtml(by[p].off, p, ui)) + '</section>';
  };
  var bar = listBarParts(LIST.view);
  return '<button type="button" class="crew-expand" data-list="wide" aria-expanded="' + !!LIST.wide + '" aria-label="' + (LIST.wide ? 'Close the full list' : 'Open the full list') + '" title="' + (LIST.wide ? 'Close the full list' : 'Open the full list') + '"><span aria-hidden="true">' + (LIST.wide ? '\u2715' : '\u2630') + '</span></button>' +
    // Global's own line: its name, then the three quiet buttons, then its number
    '<div class="crew-ghead"><button type="button" class="crew-name crew-everywhere" data-crew="project" data-id="*"' + (at.project === '*' ? ' aria-current="true"' : '') + '><span>Global</span></button>' +
    '<span class="crew-tools">' + bar.tools + '</span>' +
    (ui.needs && ui.needs.count ? '<button type="button" class="crew-unread crew-gcount" data-crew="project" data-id="*" title="What needs you, in every project" aria-label="' + ui.needs.count + ' need you, in every project">' + ui.needs.count + '</button>' : '') + '</div>' +
    bar.chips + '<p class="crew-say" role="status" aria-live="polite">' + homeText(LIST.say) + '</p>' +
    (busy.map(one).join('') || '<p class="home-quiet">No agent is running.</p>') +
    (quiet.length ? '<details class="crew-more crew-quiet" data-key="quiet"' + (searching ? ' open' : '') + '><summary>' + crewCount(quiet.length, 'quiet project') + ', ' + crewCount(quiet.reduce(function(n, p) { return n + by[p].off.length; }, 0), 'agent') + '</summary>' + quiet.map(one).join('') + '</details>' : '');
}

// ── A project's open work ───────────────────────────────────────────────────
const CREW_PILES = ['yours', 'working', 'waiting', 'finished', 'old'];
function crewItemHtml(it, ui, now, all) {
  var id = homeText(it.id), busy = ui.busy[it.id], can = it.can || [], off = busy ? ' disabled' : '', said = ui.said[it.id];
  var act = function(what, words, tip) { return can.indexOf(what) < 0 ? '' : '<button type="button" class="home-act" data-crew="act" data-act="' + what + '" data-id="' + id + '" title="' + tip + '"' + off + '>' + words + '</button>'; };
  return '<li class="crew-item"><div class="crew-title">' + homeText(it.title) + '</div><div class="talk-when">' + (ui.who ? homeText(it.project) + ' · ' : '') + homeText(it.why || '') + (it.touched ? ' Last touched ' + homeAgo(it.touched, now) + '.' : '') + '</div>' +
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
function crewWorkHtml(work, ui, now) {
  if (!work) return '<p class="home-quiet">Loading…</p>';
  if (work.error) return '<p class="home-result bad" role="alert">' + homeText(work.error) + '</p><button type="button" class="home-act" data-crew="again">Try again</button>';
  var undo = ui.undo ? '<div class="home-result ok" role="status">' + homeText(ui.undo.text) + (ui.undo.id ? ' <button type="button" class="home-act" data-crew="undo">Undo</button>' : '') + '</div>' : '';
  var piles = CREW_PILES.map(function(k) {
    var p = work.piles.find(function(x) { return x.key === k; }), rows = work.items.filter(function(i) { return i.pile === k; });
    if (!p || !p.count) return '';
    return '<details class="crew-pile" data-key="pile:' + k + '"' + (k === 'yours' ? ' data-open' : '') + '><summary>' + homeText(p.name) + ' <span class="talk-when">' + p.count + '</span></summary><ul class="crew-items">' +
      rows.map(function(i) { return crewItemHtml(i, ui, now, work.items); }).join('') + '</ul>' + (rows.length < p.count ? '<p class="home-quiet">' + (p.count - rows.length) + ' more are <button type="button" class="crew-link" data-crew="needs">under Needs you in Details</button>.</p>' : '') + '</details>';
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
  CREW.reading = true;
  try {
    CREW.live = await crewGet('/agents/status');
    try { CREW.roles = (await crewGet('/agents/roles')).roles || {}; } catch (e) { /* roles are a nicety: the list still shows */ }
    try { var need = await crewGet('/needs'); CREW.needs = { count: need.needs_you, flags: need.flags || {} }; } catch (e) { /* the count stays as it was */ }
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
    CREW.said[id] = ((out.failed || [])[0] || {}).why || out.detail || 'It was refused.';
    talkPaint(); return;
  }
  delete CREW.drafts[id];
  var title = item ? item.title : '';
  CREW.undo = act === 'close' ? { id: id, text: 'Closed: ' + title } : { text: { keep: 'Kept open: ', answer: 'Answered: ', reopen: 'Open again: ' }[act] + title };
  CREW.countedAt = 0; crewTick();
  if (project === TALK.project) crewWork(project);
}
async function crewStart(seat) {
  var key = 'start:' + seat; if (CREW.busy[key]) return;
  CREW.busy[key] = true; delete CREW.said[key]; talkPaintFrame();
  var out = await homePost('/home/start', { seat: seat });
  delete CREW.busy[key]; CREW.said[key] = { ok: !!out.ok, detail: out.detail || 'It could not be started.', trust: out.trust };
  talkPaintFrame();
  if (out.ok) { try { await homeLoad(); } catch (e) { /* the next poll shows it */ } crewTick(); }
}
function crewClick(e) {
  var b = e.target.closest && e.target.closest('.crew [data-crew]'); if (!b) return;
  var what = b.dataset.crew, id = b.dataset.id;
  if (what === 'project' || what === 'owes') talkOpenProject(id, what === 'owes');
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
  document.addEventListener('change', function(e) { var id = e.target.dataset && e.target.dataset.crewMw; if (id) (CREW.mw = CREW.mw || {})[id] = e.target.value; });
  setInterval(function() { if (!document.hidden && talkOpenNow()) crewTick(); }, CREW_TICK_MS);
  netWake(function() { if (talkOpenNow()) crewTick(); }); // focus or back online: read at once
  document.addEventListener('submit', function(e) {
    if (!e.target.matches('.crew-form')) return;
    e.preventDefault(); var id = e.target.dataset.id, text = (CREW.drafts[id] || '').trim();
    if (text) crewAct(id, 'answer', text);
  });
  document.addEventListener('input', function(e) { var id = e.target.dataset && e.target.dataset.crewDraft; if (id) CREW.drafts[id] = e.target.value; });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { crewModel, crewActsHtml, crewLine, crewStatusHtml, crewTreeHtml, crewWorkHtml, crewShellHtml, LIST };
