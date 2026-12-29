/* What the program an agent runs in can tell about it, beside its conversation: the permission mode and its menu at the
 * message box, its own task list and its summary as the status under its name. One address answers for every program
 * (GET /sessions/{id}/harness, src/orchestrator/harness_panel.py); a part that is not there is not drawn.
 * The mode changes on a click here and nowhere else. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homePost } = require('./home.js');
}
var HARN = { by: {}, runs: {}, open: null, busy: null, say: {}, turn: 0, focus: null };
const HARN_EVERY = 20000;

function harnessOf(job) { return HARN.by[job] || {}; }
function harnessModeHtml(a) {
  var m = harnessOf(a.id).mode; if (!m) return '';
  var id = homeText(a.id), open = HARN.open === a.id;
  return '<span class="model-pick mode-pick"><button type="button" class="model-btn mode-btn" data-mode="toggle" data-job="' + id + '" aria-haspopup="true" aria-expanded="' + open + '" title="What ' + homeText(a.name) + ' may do without asking you">' +
    '<span class="mode-now">' + homeText(m.name) + '</span>' + (m.waiting ? '<span class="mode-next"> → ' + homeText(m.waiting.name) + '</span>' : '') + '</button>' + (open ? harnessMenuHtml(a, m) : '') +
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
  var held = HARN_HELD[job], now = String(said.text || '');
  if (held && now && now.length < held.length && held.toLowerCase().indexOf(now.toLowerCase()) === 0) return { text: held, at: said.at };
  if (!held && now.length <= 2) return { text: '', at: null };
  HARN_HELD[job] = now; return said;
}
function harnessSays(job, line, row) { return harnessWhole(job, harnessSaysRaw(job, line, row)); }
function harnessSaysRaw(job, line, row) {
  var r = harnessOf(job).recap, text = (row && (row.whole || row.line)) || line || '', since = r && row && row.at ? Date.parse(r.at) >= Date.parse(row.at) : true;
  if (row && row.needs && !row.quiet && (row.state === 'waiting' || row.state === 'stopped') && text) return { text: 'Waits for you: ' + text, at: null };
  if (r && r.text && !(row && (row.quiet || row.state === 'working' || (!since && text)))) return { text: r.text, at: r.at };
  return { text: text, at: null };
}
function harnessStatusHtml(job, line, row) {
  // always in the same place, at the top of the right side, with the age of a summary
  var r = harnessSays(job, line, row), text = r.text; if (!text) return '';
  var open = !!HARN.statusOpen, age = r.at && typeof homeAgo === 'function' ? homeAgo(r.at, typeof netNow === 'function' ? netNow() : Date.now()) : '';
  return '<button type="button" class="hd-status" data-hd-status aria-expanded="' + open + '" title="' + (open ? 'Show less' : 'Show all of it') + '"><b>Status</b>' + (row && row.state && typeof markKey === 'function' && markKey(row) !== 'working' ? '<span class="hd-mark">' + markSvg(markKey(row)) + '</span><span class="hd-state">' + homeText(markWords(row)) + '</span>' : '') + '<em>' + homeText(text.charAt(0).toUpperCase() + text.slice(1)) + '</em>' + (age ? '<span>' + homeText(age) + '</span>' : '') + '</button>';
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
  document.addEventListener('click', function(e) {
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
if (typeof module !== 'undefined' && module.exports) module.exports = { HARN_HELD, HARN, harnessModeHtml, harnessTasksHtml, harnessStatusHtml, harnessSays, harnessTailHtml };
