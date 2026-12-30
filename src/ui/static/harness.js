/* What the program an agent runs in can tell about it, beside its conversation: the permission mode and its menu at the
 * message box, its own task list and its summary as the status under its name. One address answers for every program
 * (GET /sessions/{id}/harness, src/orchestrator/harness_panel.py); a part that is not there is not drawn.
 * The mode changes on a click here and nowhere else. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homePost, homeCan } = require('./home.js');
}
var DIAL = { view: {}, busy: null, say: {} };
var WAKE = { periods: [], plan: null, at: 0, open: null, busy: false, say: null, mins: '60', brief: '', start: false };
var FORK = { at: null, plan: null, busy: false, say: null };
var HARN = { by: {}, runs: {}, open: null, busy: null, say: {}, turn: 0, focus: null, chatSay: {}, chatOpen: null, chatBusy: null, chatSure: null, keep: '', eff: {}, effBusy: null, newMode: {} };
// What a NEW chat may start in, chosen on the click (never the mode that skips every question); a chat that is continued keeps its own
const NEW_MODES = [['manual', 'Ask first'], ['edits', 'Edit freely'], ['plan', 'Plan only'], ['auto', 'Automatic']];
const EFFORT_WORDS = { low: 'Low', medium: 'Medium', high: 'High', xhigh: 'Extra high', max: 'Maximum' };
const HARN_EVERY = 20000;

function harnessOf(job) { return HARN.by[job] || {}; }
function harnessModeHtml(a) {
  var m = harnessOf(a.id).mode; if (!m) return '';
  var id = homeText(a.id), open = HARN.open === a.id;
  return '<span class="model-pick mode-pick"><button type="button" class="model-btn mode-btn" data-mode="toggle" data-job="' + id + '" aria-haspopup="true" aria-expanded="' + open + '" title="What ' + homeText(a.name) + ' may do without asking you">' +
    '<span class="mode-what">Permissions: </span><span class="mode-now">' + homeText(m.name) + '</span>' + (m.waiting ? '<span class="mode-next"> (then ' + homeText(m.waiting.name) + ')</span>' : '') + '</button>' + (open ? harnessMenuHtml(a, m) : '') +
    '<span class="model-say" role="status" aria-live="polite">' + homeText(HARN.say[a.id] ? HARN.say[a.id].detail : '') + '</span></span>';
}
function harnessMenuHtml(a, m) {
  var id = homeText(a.id), busy = HARN.busy === a.id, said = HARN.say[a.id] || (m.last && !m.last.ok ? m.last : null), stuck = !m.can_change && !m.can_wait;
  return '<div class="model-menu mode-menu" role="menu" aria-label="What ' + homeText(a.name) + ' may do without asking">' +
    m.choices.map(function(c) {
      var now = c.id === m.now, next = m.waiting && m.waiting.mode === c.id;
      return '<button type="button" role="menuitemradio" class="model-row" data-mode="pick" data-job="' + id + '" data-id="' + homeText(c.id) + '" aria-checked="' + now + '"' + (busy || stuck || now ? ' disabled' : '') + '><span>' + homeText(c.name) + (now ? ' <span class="model-tag">now</span>' : next ? ' <span class="model-tag">when this turn ends</span>' : '') + '</span><span class="model-hint">' + homeText(c.says) + '</span></button>';
    }).join('') +
    (m.choices.some(function(c) { return c.id === m.now; }) ? '' : '<p class="mode-note">Now: ' + homeText(m.name) + '. This mode can only be chosen in a terminal.</p>') +
    (busy ? '<p class="mode-note" role="status">Changing…</p>' :
      m.waiting ? '<p class="mode-note">Changes to “' + homeText(m.waiting.name) + '” when this turn ends.</p><button type="button" class="model-row" data-mode="back" data-job="' + id + '">Take it back</button>' :
      stuck ? '<p class="mode-note">' + homeText(m.why) + '</p>' :
      m.can_wait ? '<p class="mode-note">It is in the middle of something, so a choice counts when this turn ends.</p>' : '') +
    (said && !said.ok ? '<p class="model-refused" role="alert">' + homeText(said.detail) + '</p>' : '') + '</div>';
}
// What the person may do with this agent's chat, each only on their click: condense it now (what to keep is optional), or start a
// new chat in the same place (the running one is stopped and stays readable). Both are refused in words in the middle of a turn.
function harnessChatHtml(a, runs) {
  if (!a || !homeCan(a, 'send')) return '';
  var id = homeText(a.id), open = HARN.chatOpen === a.id, busy = HARN.chatBusy === a.id, said = HARN.chatSay[a.id];
  var menu = '';
  if (open) {
    menu = '<div class="model-menu chat-menu" role="menu" aria-label="This chat of ' + homeText(a.name) + '">' +
      '<label class="mode-note" for="chat-keep">Condense this chat now. What should it keep? (optional)</label>' +
      '<input type="text" id="chat-keep" class="chat-keep" maxlength="500" value="' + homeText(HARN.keep || '') + '" data-chat="keep">' +
      '<button type="button" role="menuitem" class="model-row" data-chat="compact" data-job="' + id + '"' + (busy ? ' disabled' : '') + '>Condense now</button>' + cutNoteHtml(a) + cutUndoHtml(a, runs) + effortRowHtml(a) + dialRowHtml(a) + wakeStartRowHtml(a) +
      (HARN.chatSure === a.id
        ? '<p class="mode-note">' + homeText(a.name) + '\u2019s chat is stopped and stays readable. A new one starts in the same folder.' + harnessRunsWords(runs) + '</p>' +
          '<label class="mode-note" for="newmode-' + id + '">It starts</label><select id="newmode-' + id + '" data-chat="mode" data-job="' + id + '"><option value="">As the program starts it</option>' + NEW_MODES.map(function(m) { return '<option value="' + m[0] + '"' + (HARN.newMode[a.id] === m[0] ? ' selected' : '') + '>' + m[1] + '</option>'; }).join('') + '</select>' +
'<button type="button" role="menuitem" class="model-row" data-chat="new-yes" data-job="' + id + '"' + (busy ? ' disabled' : '') + '>Start the new chat</button>' +
          '<button type="button" role="menuitem" class="model-row" data-chat="new-no" data-job="' + id + '">Not now</button>'
        : '<button type="button" role="menuitem" class="model-row" data-chat="new" data-job="' + id + '"' + (busy ? ' disabled' : '') + '>New chat in the same place</button>') +
      (busy ? '<p class="mode-note" role="status">Working\u2026</p>' : '') +
      (said && !said.ok ? '<p class="model-refused" role="alert">' + homeText(said.detail) + '</p>' : '') + '</div>';
  }
  return '<span class="model-pick chat-pick"><button type="button" class="model-btn chat-btn" data-chat="toggle" data-job="' + id + '" aria-haspopup="true" aria-expanded="' + open +
    '" title="Condense this chat, or start a new one in the same place">This chat</button>' + menu +
    '<span class="model-say" role="status" aria-live="polite">' + (!open && said ? homeText(said.detail) : '') + '</span></span>';
}
// Condense now in the middle of a turn: said before the click. The turn is stopped only where nothing runs for the agent; it writes its
// hand-over, is condensed, and goes on. The way back (Continue from the place just before the cut) is offered once a cut was made.
function cutNoteHtml(a) {
  if (!a || a.state !== 'working') return '';
  var m = HARN.by[a.id] || {}, mins = m.cut && m.cut.wait_minutes ? m.cut.wait_minutes : 10, watches = (m.cut && m.cut.watches) || [];
  return '<p class="mode-note" data-cut="note">' + homeText(a.name) + ' is in a turn. It is stopped once nothing is running, writes its hand-over, is condensed and goes on. If nothing gets free in ' + mins + ' minutes, it is left alone.' +
    (watches.length ? ' It then starts its watch' + (watches.length === 1 ? '' : 'es') + ' again.' : '') + '</p>';
}
function cutUndoHtml(a, runs) {
  var m = a && HARN.by[a.id], mark = m && m.cut && m.cut.mark; if (!mark || !mark.at) return '';
  var id = homeText(a.id), at = homeText(mark.at), open = FORK.at === mark.at;
  return '<button type="button" role="menuitem" class="model-row" data-fork="open" data-at="' + at + '" data-job="' + id + '">Go back to before the last cut</button>' +
    (open ? harnessForkBoxHtml(a, { id: mark.at }, runs) : '');
}
// ── How hard this agent thinks (its effort): shown only where the program says which levels it has ──
function effortRowHtml(a) {
  var m = HARN.by[a.id]; if (!a || !m || !m.effort_levels || !m.effort_levels.length) return '';
  var now = m.effort || '', id = homeText(a.id), say = HARN.eff[a.id];
  var opts = (now && m.effort_levels.indexOf(now) < 0 ? '<option value="" selected>' + homeText(now) + '</option>' : now ? '' : '<option value="" selected>Not known</option>') +
    m.effort_levels.map(function(l) { return '<option value="' + homeText(l) + '"' + (l === now ? ' selected' : '') + '>' + homeText(EFFORT_WORDS[l] || l) + '</option>'; }).join('');
  return '<label class="mode-note" for="effort-' + id + '">How hard ' + homeText(a.name) + ' thinks</label>' +
    '<select id="effort-' + id + '" data-effort="set" data-job="' + id + '"' + (HARN.effBusy === a.id ? ' disabled' : '') + '>' + opts + '</select>' +
    (say ? '<p class="' + (say.ok ? 'mode-note' : 'model-refused') + '" role="status">' + homeText(say.detail) + '</p>' : '');
}
async function effortSet(job, level) {
  if (!level || HARN.effBusy) return;
  HARN.effBusy = job; delete HARN.eff[job]; harnessRepaint();
  var out = await homePost('/agents/effort', { session: job, level: level });
  HARN.effBusy = null; HARN.eff[job] = { ok: !!out.ok, detail: out.detail || 'It could not be done.' };
  harnessRepaint();
}
// ── The point where this chat is asked to hand over and condense: Osiris's own, for this agent ──
function dialWords(t) { return !t ? 'Automatic' : (t % 1000000 === 0 ? (t / 1000000) + 'M' : Math.round(t / 1000) + 'k'); }
function dialRowHtml(a) {
  var v = DIAL.view[a.id]; if (!v || !v.known) return '';
  var say = DIAL.say[a.id];
  var opts = '<option value="auto"' + (v.tokens ? '' : ' selected') + '>Automatic (' + dialWords(v.osiris) + ')</option>' +
    (v.tokens && v.choices.indexOf(v.tokens) < 0 ? v.choices.concat([v.tokens]).sort(function(x, y) { return x - y; }) : v.choices).map(function(t) { return '<option value="' + t + '"' + (v.tokens === t ? ' selected' : '') + '>' + dialWords(t) + '</option>'; }).join('');
  return '<label class="mode-note" for="dial-' + homeText(a.id) + '">Condense at, for this chat</label>' +
    '<select id="dial-' + homeText(a.id) + '" data-dial="set" data-job="' + homeText(a.id) + '"' + (DIAL.busy === a.id ? ' disabled' : '') + '>' + opts + '</select>' +
    ' <label class="mode-note dial-own">or thousands <input type="text" inputmode="numeric" size="5" data-dial="own" data-job="' + homeText(a.id) + '" aria-label="Own number, in thousands of tokens"></label>' +
    '<p class="mode-note">' + homeText(v.line) + (v.env_wins ? ' The environment of the service sets the program\u2019s point and wins over its file.' : '') + ' ' + homeText(v.per_model_note) + '</p>' +
    (say ? '<p class="' + (say.ok ? 'mode-note' : 'model-refused') + '" role="status">' + homeText(say.detail) + '</p>' : '');
}
async function dialRead(job) {
  try { var got = await netJson('/condense/chat?session=' + encodeURIComponent(job)); DIAL.view[job] = got || {}; } catch (e) { /* kept as it was */ }
}
async function dialSet(job, value) {
  DIAL.busy = job; harnessRepaint();
  var out = await homePost('/condense/points', { scope: 'chat', key: job, tokens: value === 'auto' ? 'auto' : Number(value) });
  DIAL.busy = null; DIAL.say[job] = { ok: !!out.ok, detail: out.detail || (out.ok ? 'Done.' : 'It could not be done.') };
  await dialRead(job); harnessRepaint();
}
// ── Wake periods: the agent is woken by mail every so often; the word stands only where one is set ──
const WAKE_CHOICES = [[15, '15 minutes'], [30, '30 minutes'], [60, '1 hour'], [120, '2 hours'], [240, '4 hours'], [480, '8 hours']];
function wakeOf(a) { return a ? WAKE.periods.find(function(p) { return p.name === a.name; }) || null : null; }
function wakeEveryWords(secs) {
  var m = Math.round(secs / 60);
  if (m === 60) return 'Every hour';
  if (m % 60 === 0) return 'Every ' + (m / 60) + ' hours';
  return 'Every ' + m + ' minutes';
}
function wakeWords(p) {
  if (!p) return '';
  if (p.paused_at) return wakeEveryWords(p.period_secs) + ', paused';
  var at = new Date(p.next_at);
  return wakeEveryWords(p.period_secs) + ', next ' + at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
}
// In the head the word is a button that opens the box; in a list it is only the word.
function wakeWordHtml(a, plain) {
  var p = wakeOf(a); if (!p) return '';
  if (plain) return '<span class="wake-word">' + homeText(wakeWords(p)) + '</span>';
  return '<button type="button" class="hd-seg wake-word" data-wake="open" data-job="' + homeText(a.id) + '" aria-expanded="' + (WAKE.open === a.id) + '" title="Wake periods of ' + homeText(a.name) + '">' + homeText(wakeWords(p)) + '</button>';
}
// Where there is none, a row in the chat menu starts one.
function wakeStartRowHtml(a) {
  if (!a || wakeOf(a)) return '';
  return '<button type="button" role="menuitem" class="model-row" data-wake="open" data-job="' + homeText(a.id) + '">Wake ' + homeText(a.name) + ' every so often</button>';
}
function wakeBoxHtml(a, model) {
  if (!a || WAKE.open !== a.id) return '';
  var p = wakeOf(a), id = homeText(a.id), name = homeText(a.name), mins = p ? String(Math.round(p.period_secs / 60)) : WAKE.mins;
  var preset = WAKE_CHOICES.some(function(c) { return String(c[0]) === mins; });
  var choices = WAKE_CHOICES.map(function(c) { return '<option value="' + c[0] + '"' + (String(c[0]) === mins ? ' selected' : '') + '>' + c[1] + '</option>'; }).join('') +
    '<option value="own"' + (preset ? '' : ' selected') + '>Own</option>';
  var perDay = Math.round(1440 / Math.max(15, Number(mins) || 60));
  var plan = WAKE.plan ? ' The plan now: 5 h ' + Math.round(WAKE.plan.five_hour) + '%, 7 d ' + Math.round(WAKE.plan.seven_day) + '%.' : '';
  var who = p ? '<p class="mode-note">Set by ' + (p.set_by === 'operator' ? 'you' : homeText(a.name)) + (p.set_at ? ', ' + homeText(new Date(p.set_at).toLocaleString([], { hour: '2-digit', minute: '2-digit', hour12: false, month: 'short', day: 'numeric' })) : '') + '.</p>' : '';
  var said = WAKE.say ? '<p class="' + (WAKE.say.ok ? 'mode-note' : 'model-refused') + '" role="status">' + homeText(WAKE.say.detail) + '</p>' : '';
  return '<div class="model-menu wake-menu" role="dialog" aria-label="Wake periods of ' + name + '">' +
    '<label class="mode-note" for="wake-every">Wake ' + name + '</label>' +
    '<select id="wake-every" data-wake="every">' + choices + '</select>' +
    (preset ? '' : '<input type="text" id="wake-own" data-wake="own" value="' + homeText(mins) + '" aria-label="Minutes" inputmode="numeric"> <span class="mode-note">minutes</span>') +
    '<label class="mode-note" for="wake-brief">What to do</label>' +
    '<input type="text" id="wake-brief" data-wake="brief" maxlength="2000" placeholder="Look at your mail and your open threads and go on with what is yours." value="' + homeText(p ? p.brief : WAKE.brief) + '">' +
    '<label class="mode-note"><input type="checkbox" data-wake="start"' + ((p ? p.start_if_stopped : WAKE.start) ? ' checked' : '') + '> Also start it when it is not running</label>' +
    '<button type="button" class="model-row" data-wake="save" data-job="' + id + '"' + (WAKE.busy ? ' disabled' : '') + '>' + (p ? 'Change it' : 'Wake it every so often') + '</button>' +
    (p ? (p.paused_at ? '<button type="button" class="model-row" data-wake="resume" data-job="' + id + '">Go on</button>' : '<button type="button" class="model-row" data-wake="pause" data-job="' + id + '">Pause</button>') +
      '<button type="button" class="model-row" data-wake="now" data-job="' + id + '"' + (WAKE.busy ? ' disabled' : '') + '>Wake now</button>' +
      '<button type="button" class="model-row" data-wake="stop" data-job="' + id + '">Stop</button>' : '') + who +
    '<p class="mode-note">About ' + perDay + ' wakes a day, each one turn' + (model ? ' of ' + homeText(model) : '') + '.' + plan + '</p>' + said + '</div>';
}
async function wakeRead() {
  try { var got = await netJson('/wakes/periods'); WAKE.periods = (got && got.periods) || []; WAKE.plan = (got && got.plan) || null; WAKE.at = Date.now(); } catch (e) { /* kept as it was */ }
}
async function wakeAct(path, body) {
  if (WAKE.busy) return; WAKE.busy = true; WAKE.say = null; harnessRepaint();
  var out = await homePost(path, body || {});
  WAKE.busy = false; WAKE.say = { ok: !!out.ok, detail: out.ok ? 'Done.' : (out.detail || 'It could not be done.') };
  await wakeRead(); harnessRepaint();
}
function wakeFormSecs() {
  var sel = document.getElementById('wake-every'), own = document.getElementById('wake-own');
  var m = sel && sel.value !== 'own' ? Number(sel.value) : Number(own ? own.value : WAKE.mins);
  return Math.round(m * 60);
}
if (typeof document !== 'undefined') {
  document.addEventListener('keydown', function(e) {
    var d = e.target.dataset || {};
    if (e.key === 'Enter' && !e.isComposing && d.dial === 'own') {
      e.preventDefault(); var k = Number(String(e.target.value).replace(/[^0-9]/g, ''));
      if (k > 0) dialSet(d.job, k * 1000);
    }
  });
  document.addEventListener('change', function(e) {
    if (e.target.dataset && e.target.dataset.dial === 'set') { dialSet(e.target.dataset.job, e.target.value); return; }
    if (e.target.dataset && e.target.dataset.chat === 'mode') { HARN.newMode[e.target.dataset.job] = e.target.value; return; }
    if (e.target.dataset && e.target.dataset.effort === 'set') { effortSet(e.target.dataset.job, e.target.value); return; }
    var w = e.target.dataset && e.target.dataset.wake; if (!w) return;
    if (w === 'every') { WAKE.mins = e.target.value === 'own' ? '45' : e.target.value; harnessRepaint(); }
    if (w === 'start') WAKE.start = e.target.checked;
  });
  document.addEventListener('input', function(e) { var w = e.target.dataset && e.target.dataset.wake; if (w === 'brief') WAKE.brief = e.target.value; });
  document.addEventListener('click', function(e) {
    var b = e.target.closest && e.target.closest('[data-wake]'); if (!b || b.tagName === 'SELECT' || b.tagName === 'INPUT') return;
    var w = b.dataset.wake, job = b.dataset.job, p = wakeOf(TALK.about);
    if (w === 'open') { WAKE.open = WAKE.open === job ? null : job; WAKE.say = null; HARN.chatOpen = null; harnessRepaint(); wakeRead().then(function() { harnessRepaint(); }); }
    else if (w === 'save') wakeAct('/wakes/periods', { agent: TALK.about.name, every_secs: wakeFormSecs(), brief: (document.getElementById('wake-brief') || {}).value || null, start_if_stopped: !!(document.querySelector('[data-wake="start"]') || {}).checked });
    else if (p && ['pause', 'resume', 'stop', 'now'].indexOf(w) >= 0) wakeAct('/wakes/periods/' + p.id + '/' + w, {});
  });
  setInterval(function() { if (!document.hidden && Date.now() - WAKE.at > 30000) wakeRead().then(function() { if (typeof TALK !== 'undefined' && TALK.about) harnessRepaint(); }); }, 5000);
}
// What a new chat takes with it: the commands the agent has running (its tests, a build) end when its chat does.
function harnessRunsWords(runs) {
  var live = (runs || []).filter(function(c) { return c && c.running; }); if (!live.length) return '';
  var now = (typeof netNow === 'function' ? netNow() : Date.now()) / 1000;
  var mins = live.map(function(c) { return typeof c.started === 'number' ? Math.max(0, Math.round((now - c.started) / 60)) : null; }).filter(function(m) { return m !== null; });
  var longest = mins.length ? Math.max.apply(null, mins) : null;
  var since = longest === null ? '' : longest < 1 ? ', just started' : ', ' + longest + (longest === 1 ? ' minute' : ' minutes') + ' in';
  return live.length === 1 ? ' Its running command' + since + ', is stopped too.' : ' Its ' + live.length + ' running commands' + (longest === null ? '' : ', the longest ' + (longest < 1 ? 'just started' : longest + (longest === 1 ? ' minute' : ' minutes') + ' in')) + ', are stopped too.';
}
// Continue from a message: a copy of the chat up to the end of that message's turn goes on as a new chat. The question stands under the
// message, short, and says where the copy ends; nothing happens before the second click.
function harnessForkLinkHtml(a, it) {
  if (!a || !it || !it.id || !homeCan(a, 'send')) return '';
  return '<button type="button" class="talk-fork-link" data-fork="open" data-at="' + homeText(it.id) + '" data-job="' + homeText(a.id) + '">Continue from here</button>';
}
function harnessForkBoxHtml(a, it, runs) {
  if (!a || !it || FORK.at !== it.id) return '';
  var name = homeText(a.name), job = homeText(a.id), plan = FORK.plan, busy = FORK.busy, said = FORK.say;
  var head = '<p class="fork-title"><strong>' + (/\.r$/.test(String(it.id)) ? 'Go back to before the last cut of ' + name + '\u2019s turn' : 'Continue ' + name + '\u2019s chat from this message') + '</strong></p>';
  var no = '<button type="button" class="home-act" data-fork="no">Not now</button>';
  if (said) return '<div class="talk-fork" role="status">' + head + '<p class="' + (said.ok ? 'mode-note' : 'model-refused') + '">' + homeText(said.detail) + '</p>' + no + '</div>';
  if (!plan) return '<div class="talk-fork" role="status">' + head + '<p class="mode-note">Looking where the copy would end\u2026</p>' + no + '</div>';
  if (!plan.ok) return '<div class="talk-fork" role="alert">' + head + '<p class="model-refused">' + homeText(plan.detail) + '</p>' + no + '</div>';
  var when = typeof talkClock === 'function' && plan.ended_at ? talkClock(plan.ended_at) : (plan.ended_at || 'that time');
  var runs2 = plan.running ? harnessRunsWords(runs).trim() : '';
  return '<div class="talk-fork">' + head +
    '<p class="mode-note">' + name + '\u2019s chat ' + (plan.running ? 'is stopped and ' : '') + 'stays readable. A copy up to ' + homeText(when) + ' goes on as a new chat.</p>' +
    '<p class="mode-note">Files and changes made after that stay as they are.' + (/\.r$/.test(String(it.id)) ? ' This brings back the conversation as it was just before the cut, not the files changed since.' : '') + '</p>' + (runs2 ? '<p class="mode-note">' + homeText(runs2) + '</p>' : '') +
    '<button type="button" class="home-act" data-fork="go" data-job="' + job + '" data-at="' + homeText(it.id) + '"' + (busy ? ' disabled aria-busy="true"' : '') + '>' +
    (busy ? 'Working\u2026' : plan.running ? 'Stop ' + name + ' and continue from here' : 'Continue from here') + '</button> ' + no + '</div>';
}
async function harnessForkOpen(job, at) {
  FORK.at = at; FORK.plan = null; FORK.say = null; FORK.busy = false; harnessRepaint();
  var got;
  try { got = await netJson('/agents/continue/plan?session=' + encodeURIComponent(job) + '&at=' + encodeURIComponent(at)); }
  catch (e) { got = { ok: false, detail: 'It could not be looked at. Try again in a moment.' }; }
  if (FORK.at === at) { FORK.plan = got; harnessRepaint('[data-fork="go"]'); }
}
async function harnessForkGo(job, at) {
  if (FORK.busy) return;
  FORK.busy = true; harnessRepaint();
  var out = await homePost('/agents/continue', { session: job, at: at });
  FORK.busy = false; FORK.say = { ok: !!out.ok, detail: out.detail || 'It could not be done.' };
  harnessRepaint('[data-fork="no"]');
}
async function harnessChatDo(job, path, body) {
  if (HARN.chatBusy) return;
  HARN.chatBusy = job; delete HARN.chatSay[job]; harnessRepaint();
  var out = await homePost(path, body);
  HARN.chatBusy = null; HARN.chatSure = null;
  HARN.chatSay[job] = { ok: !!out.ok, detail: out.detail || 'It could not be done.' };
  if (out.ok) { HARN.chatOpen = null; HARN.keep = ''; }
  harnessRepaint(out.ok ? '.chat-btn' : '.chat-menu button:not([disabled])');
}
// The agent's own list of what it means to do: one line with what it does now; opened, what is left and the last few that are done.
function harnessTasksHtml(job) {
  var tasks = harnessOf(job).tasks || [], left = tasks.filter(function(t) { return t.state !== 'done'; }); if (!left.length) return '';
  var now = tasks.find(function(t) { return t.state === 'doing'; }) || left[0], done = tasks.length - left.length, word = { done: 'done', doing: 'now', waiting: '' };
  return '<details class="talk-tasks" data-key="tasks"><summary><span class="talk-step-name">Tasks</span> ' + done + ' of ' + tasks.length + ' done · ' + (now.state === 'doing' ? 'now: ' : 'next: ') + homeText(now.name) + '</summary><ol>' +
    left.concat(tasks.filter(function(t) { return t.state === 'done'; }).slice(-8)).map(function(t) { return '<li class="' + t.state + '"><span>' + homeText(t.name) + '</span>' + (word[t.state] ? ' <em>' + word[t.state] + '</em>' : '') + '</li>'; }).join('') + '</ol>' + (done > 8 ? '<p class="home-quiet">' + (done - 8) + ' more are done.</p>' : '') + '</details>';
}
// The status: a summary in the agent's own words, set in italics so it is not read as something it just said.
// What the Status says of a session (row: as the list of sessions has it): what it does now, or what it waits for and from whom.
// Its own summary is written when it stops, so it counts only while the session rests and nothing was done since: at work, or while
// it waits for you, the summary is of before. Without a row only the summary is known.
// A line that is only the beginning of the words shown a moment ago (an agent's words reach the console while they are still being
// written: "Osiri" for "Osiris mail ...") is not shown; the last whole words stay until the whole new ones are there.
const HARN_HELD = {};
function harnessWhole(job, said) {
  var held = HARN_HELD[job], now = String(said.words || ''), of = function(words) { return { text: words && said.before ? said.before + ' ' + words : words, at: words ? said.at : null, kind: said.kind }; };
  if (held && now && now.length < held.length && held.toLowerCase().indexOf(now.toLowerCase()) === 0) return of(held);
  if (!held && now.length <= 2) return of('');
  HARN_HELD[job] = now; return of(now);
}
function harnessSays(job, line, row) { return harnessWhole(job, harnessSaysRaw(job, line, row)); }
function harnessSaysRaw(job, line, row) {
  var r = harnessOf(job).recap, says = (row && row.says) || { before: '', words: line || '', at: null, kind: '' }, since = r && row && row.at ? Date.parse(r.at) >= Date.parse(row.at) : true;
  // while it rests, its own summary is the fuller word for what it did last
  if (r && r.text && (!row || ((says.kind === 'last' || says.kind === 'none') && (since || !says.words || says.kind === 'none')))) return { before: row ? 'Last:' : '', words: r.text, at: r.at, kind: row ? 'last' : '' };
  return says;
}
function harnessStatusHtml(job, line, row) {
  // always in the same place, at the top of the right side, with the age of a summary
  var r = harnessSays(job, line, row), text = r.text, busy = typeof condensingNow === 'function' && condensingNow(row); if (busy) text += ' ' + condensingWhy(busy);
  if (!text) return '';
  var open = !!HARN.statusOpen, age = r.at && typeof homeAgo === 'function' ? homeAgo(r.at, typeof netNow === 'function' ? netNow() : Date.now()) : '';
  return '<button type="button" class="hd-status" data-hd-status aria-expanded="' + open + '" title="' + (open ? 'Show less' : 'Show all of it') + '"><b>Status</b>' + (row && row.state && typeof markKey === 'function' && markKey(row) !== 'working' ? '<span class="hd-mark">' + markSvg(markKey(row)) + '</span>' + (r.kind === 'last' || r.kind === 'none' || r.kind === 'paused' || !r.kind ? '<span class="hd-state">' + homeText(r.at ? MARK_WORDS[markKey(row)] || '' : markWords(row)) + '</span>' : '') : '') + '<em>' + homeText(text.charAt(0).toUpperCase() + text.slice(1)) + '</em>' + (age ? '<span class="hd-age">' + homeText(age) + '</span>' : '') + '</button>';
}
function harnessTailHtml(talk) { return talk.job && !talk.sub && !talk.project ? harnessTasksHtml(talk.job) : ''; }

// ── On the page ─────────────────────────────────────────────────────────────
function harnessRepaint(focus) {
  if (focus) HARN.focus = focus;
  if (typeof TALK === 'undefined' || typeof talkPaintFrame !== 'function') return;
  TALK.headed = null; talkPaintFrame(); if (typeof detPaint === 'function') detPaint();   // the Status stands on the right side
  if (HARN.focus) { var el = Array.from(document.querySelectorAll(HARN.focus)).find(function(e) { return e.offsetParent; }); HARN.focus = null; if (el) el.focus(); }
}
// One asking at a time. Who asks while one is on its way gets a fresh one right after it: the answer on its way may be older than a change just made.
async function harnessRead(job) {
  if (!job) return;
  var on = HARN.runs[job];   // each agent has its own: looking at another one never drops this one's second reading
  if (on) { on.again = true; return on.done; }
  on = HARN.runs[job] = { again: false, done: null };
  on.done = (async function() {
    do { on.again = false; await harnessReadOnce(job); } while (on.again);
    delete HARN.runs[job];
  })();
  return on.done;
}
async function harnessReadOnce(job) {
  try {
    var got = await netJson('/sessions/' + encodeURIComponent(job) + '/harness'), was = HARN.by[job] || {};
    HARN.by[job] = got || {}; HARN.at = Date.now();
    if (TALK.job === job && JSON.stringify(got) !== JSON.stringify(was)) { harnessRepaint(); if (JSON.stringify(got.tasks) !== JSON.stringify(was.tasks) && TALK.drawn) talkPaint(); }
  } catch (e) { /* the conversation is read without it; the next look tries again */ }
}
// Looks when a conversation is opened, when the agent starts or stops working, and every now and then.
function harnessTick() {
  if (document.hidden || typeof TALK === 'undefined' || !talkOpenNow() || !TALK.job || TALK.sub || TALK.project || !TALK.about) return;
  var key = TALK.job + ' ' + TALK.about.state;
  if (HARN.shown !== TALK.job) HARN.shown = TALK.job;
  if (key !== HARN.key || Date.now() - (HARN.tried || 0) > ((harnessOf(TALK.job).mode || {}).waiting ? 2000 : HARN_EVERY)) {   // a change that waits is watched closely
    HARN.key = key; HARN.tried = Date.now(); harnessRead(TALK.job); }
}
async function harnessChange(job, id) {
  var m = harnessOf(job).mode; if (!m || HARN.busy) return;
  HARN.busy = job; delete HARN.say[job]; harnessRepaint();
  var out = await homePost('/agents/mode', { session: job, mode: id, later: !m.can_change });
  HARN.busy = null; HARN.say[job] = { ok: !!out.ok, detail: out.detail || 'The mode could not be changed.' };
  if (out.ok) HARN.open = null;
  await harnessRead(job); harnessRepaint(out.ok ? '.mode-btn' : '.mode-menu button:not([disabled])');
}
async function harnessBack(job) {
  var out = await homePost('/agents/mode/take-back', { session: job }); HARN.say[job] = { ok: !!out.ok, detail: out.detail || 'It could not be taken back.' };
  await harnessRead(job); harnessRepaint('.mode-menu button:not([disabled])');
}
if (typeof document !== 'undefined') {
  // after the hand-over did not come: condense anyway, or leave it
  document.addEventListener('click', async function(e) {
    var b = e.target.closest && e.target.closest('[data-condense]'); if (!b) return;
    var path = b.dataset.condense === 'anyway' ? '/agents/compact/anyway' : '/agents/compact/leave';
    b.disabled = true;
    var out = await homePost(path, { session: b.dataset.job });
    HARN.chatSay[b.dataset.job] = { ok: !!out.ok, detail: out.detail || 'It could not be done.' };
    if (typeof homeLoad === 'function') { try { await homeLoad(); } catch (err) { /* the next look shows it */ } }
    harnessRepaint();
  });
  document.addEventListener('click', function(e) {
    var f = e.target.closest && e.target.closest('[data-fork]'); if (!f) return;
    var what = f.dataset.fork;
    if (what === 'open') harnessForkOpen(f.dataset.job, f.dataset.at);
    else if (what === 'go') harnessForkGo(f.dataset.job, f.dataset.at);
    else if (what === 'no') { FORK.at = null; FORK.plan = null; FORK.say = null; harnessRepaint(); }
  });
  document.addEventListener('input', function(e) { if (e.target.dataset && e.target.dataset.chat === 'keep') HARN.keep = e.target.value; });
  document.addEventListener('click', function(e) {
    var c = e.target.closest && e.target.closest('[data-chat]');
    if (c && c.dataset.job) {
      var cj = c.dataset.job, ck = c.dataset.chat;
      if (ck === 'toggle') { var was = HARN.chatOpen === cj; HARN.chatOpen = was ? null : cj; HARN.chatSure = null; delete HARN.chatSay[cj]; delete HARN.eff[cj]; delete HARN.newMode[cj]; delete DIAL.say[cj]; if (!was) dialRead(cj).then(function() { harnessRepaint(); }); harnessRepaint(was ? '.chat-btn' : '.chat-menu button:not([disabled])'); }
      else if (ck === 'compact') harnessChatDo(cj, '/agents/compact', { session: cj, keep: HARN.keep || '', in_turn: true });
      else if (ck === 'new') { HARN.chatSure = cj; harnessRepaint('.chat-menu [data-chat="new-yes"]'); }
      else if (ck === 'new-no') { HARN.chatSure = null; harnessRepaint('.chat-menu button:not([disabled])'); }
      else if (ck === 'new-yes') harnessChatDo(cj, '/agents/new-chat', { session: cj, mode: HARN.newMode[cj] || null });
      return;
    }
    if (HARN.chatOpen && !(e.target.closest && e.target.closest('.chat-pick'))) { HARN.chatOpen = null; HARN.chatSure = null; harnessRepaint(); }
    var b = e.target.closest && e.target.closest('[data-mode]');
    if (!b) { if (HARN.open && !(e.target.closest && e.target.closest('.mode-pick'))) { HARN.open = null; harnessRepaint(); } return; }
    var job = b.dataset.job, what = b.dataset.mode;
    if (what === 'toggle') { var was = HARN.open === job; HARN.open = was ? null : job; if (!was) { delete HARN.say[job]; harnessRead(job); } harnessRepaint(was ? '.mode-btn' : '.mode-menu button:not([disabled])'); }
    else if (what === 'pick') harnessChange(job, b.dataset.id);
    else if (what === 'back') harnessBack(job);
  });
  document.addEventListener('keydown', function(e) {
    if (!HARN.open) return;
    if (e.key === 'Escape') { HARN.open = null; harnessRepaint('.mode-btn'); return; }
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    var rows = Array.from(document.querySelectorAll('.mode-menu button:not([disabled])')).filter(function(r) { return r.offsetParent; }); if (!rows.length) return;
    e.preventDefault(); var at = rows.indexOf(document.activeElement); rows[(at + (e.key === 'ArrowDown' ? 1 : rows.length - 1 + (at < 0 ? 1 : 0))) % rows.length].focus();
  });
  setInterval(harnessTick, 1000);
}
if (typeof document !== 'undefined') document.addEventListener('click', function(e) {
  if (!e.target.closest || !e.target.closest('[data-hd-status]') || String(getSelection() || '')) return;
  HARN.statusOpen = !HARN.statusOpen; if (typeof talkPaintFrame === 'function') talkPaintFrame(); if (typeof detPaint === 'function') detPaint(true);
});
if (typeof module !== 'undefined' && module.exports) module.exports = { cutNoteHtml, cutUndoHtml, HARN_HELD, HARN, WAKE, DIAL, dialRowHtml, effortRowHtml, wakeWordHtml, wakeBoxHtml, wakeWords, wakeStartRowHtml, FORK, harnessForkLinkHtml, harnessForkBoxHtml, harnessChatHtml, harnessRunsWords, harnessModeHtml, harnessTasksHtml, harnessStatusHtml, harnessSays, harnessTailHtml };
