/* Helpers and commands without dead ends.
 *
 * A command is never a page of its own. It opens where it is listed: as a line above the message box of the agent that
 * ran it, and as a line in the Running tab. Both open it in place, show what it printed (read again every few seconds
 * while it runs) and, while it runs, a Stop that asks its agent to stop it. Both read the same state here, so a command
 * opened in one place is open in the other.
 *
 * A helper opens in the middle like any conversation. This file holds what is new in its message box (one plain line on
 * whether it can be written to, and the one way on when it has ended) and the steps of its path.
 *
 * Needs, from the page: CREW (the live tree), TALK, homeText, homePost, netJson, sideLong, sideClearedHas, talkOpen.
 */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homePost } = require('./home.js');
}
const INPLACE = { open: {}, out: {}, said: {}, busy: {}, task: {}, timer: 0 };
const INPLACE_POLL_MS = 3000, INPLACE_KEEP_S = 3600;

function inplaceKids(job) { return (typeof CREW !== 'undefined' && CREW.live && CREW.live.sessions && CREW.live.sessions[job] && CREW.live.sessions[job].children) || []; }
function inplaceNow() { return typeof netNow === 'function' ? netNow() : Date.now(); }
// The commands of one agent worth showing: the running ones, then the finished ones for an hour (a press clears them in the Running tab).
function inplaceShells(job) {
  var now = inplaceNow() / 1000;
  return inplaceKids(job).filter(function(c) {
    if (c.kind !== 'shell') return false;
    return c.running || ((!c.ended || now - c.ended < INPLACE_KEEP_S) && !(typeof sideClearedHas === 'function' && sideClearedHas(job, c.id)));
  });
}
// A command that runs in the foreground is already a running step of the chat, once: the strip above the box shows only what has no
// running step in sight (a command sent to the background). The two are told apart by the tool call under way, not by words: a call
// with no answer yet that began a moment before the harness listed the command (or has its command line as its own start).
const INPLACE_BEGAN_MS = 30000;
function inplaceStepInSight(job, kid) {
  if (typeof TALK === 'undefined' || TALK.job !== job || !Array.isArray(TALK.items) || !kid.running) return false;
  var line = function(t) { return String(t || '').replace(/\u2026$/, '').trim().slice(0, 160); }, mine = line(kid.command);
  return TALK.items.some(function(i) {
    var t = i.tool; if (!t || t.raw !== 'Bash' || t.ok != null) return false;
    var began = Date.parse(i.at || ''), by = kid.started * 1000 - began;   // the command is listed shortly after its call began
    if (isFinite(by) && by >= -2000 && by <= INPLACE_BEGAN_MS) return true;
    var theirs = line(t.command); return !!mine && !!theirs && (theirs.indexOf(mine) === 0 || mine.indexOf(theirs) === 0);
  });
}
// What is said last in a helper's conversation is its report: an automatic message that came after it stands among the steps above
function inplaceReportLast(items) {
  if (typeof TALK === 'undefined' || !TALK.sub || TALK.sub.kind !== 'helper') return items;
  var n = items.length - 1; while (n >= 0 && items[n].kind === 'automatic') n--;
  if (n < 0 || n === items.length - 1 || !items[n].report) return items;
  return items.slice(0, n).concat(items.slice(n + 1), [items[n]]);
}
// A call nothing was heard from for an hour, in a conversation that is not going on (the agent waits, rests or stopped), is not "going on":
// no green dot, no counting clock, but when it began and that nothing came back since.
const INPLACE_STILL = 60 * 60000;
function inplaceStale(kid, job) {
  if (!kid || !kid.running || !kid.started || inplaceNow() - kid.started * 1000 <= INPLACE_STILL) return false;
  var s = typeof talkSessions === 'function' ? talkSessions().find(function(x) { return x.id === (job || kid.job); }) : null;
  return !!s && s.state !== 'working' && s.state !== 'running';
}
function inplaceLong(kid) {
  if (inplaceStale(kid)) { var at = new Date(kid.started * 1000); return 'no answer since ' + at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }); }
  var now = inplaceNow(), from = kid.started, to = kid.running ? now / 1000 : kid.ended;
  if (!(from && to && to >= from) || typeof sideLong !== 'function') return '';
  var l = sideLong(new Date(from * 1000).toISOString(), new Date(to * 1000).toISOString());
  return l ? (kid.running ? l : 'ran ' + l) : '';
}
// One command, closed or open. `o.tag` is li (in a list) or div; `o.where` names the agent when the list holds several agents' commands.
function inplaceCmdHtml(kid, job, o) {
  o = o || {}; var tag = o.tag || 'div', open = !!INPLACE.open[kid.id], out = INPLACE.out[kid.id] || {}, said = INPLACE.said[kid.id], running = !!kid.running;
  var line = String(out.command || kid.command || kid.label || '').trim().split('\n')[0];
  var head = '<button type="button" class="rm-head" data-inplace-cmd="' + homeText(kid.id) + '" data-of="' + homeText(job) + '" aria-expanded="' + open + '" title="' + (open ? 'Close' : 'Open') + ' what this command printed">' +
    '<i class="home-dot ' + (running && !inplaceStale(kid, job) ? 'working' : 'finished') + '" aria-label="' + (running && !inplaceStale(kid, job) ? 'running' : inplaceStale(kid, job) ? 'no answer' : 'finished') + '"></i><span class="rm-name">' + homeText(kid.name || 'Command') + '</span>' +
    (o.where ? '<small class="rm-where">' + homeText(o.where) + '</small>' : '') + '<span class="rm-time">' + homeText(inplaceLong(kid)) + '</span></button>';
  var body = '';
  if (open) {
    body = '<div class="rm-body">' + (line ? '<code class="rm-line">' + homeText(line.length > 200 ? line.slice(0, 197) + '\u2026' : line) + '</code>' : '') +
      '<pre class="rm-out" data-cmd-out="' + homeText(kid.id) + '" tabindex="0" aria-label="What it printed"></pre>' +
      '<div class="rm-acts">' + (running ? '<button type="button" class="rm-act" data-inplace-stop="' + homeText(kid.id) + '" data-of="' + homeText(job) + '"' + (INPLACE.busy[kid.id] ? ' disabled' : '') + ' title="Asks the agent that ran it to stop it">Stop</button>' : '') +
      (o.go ? '<button type="button" class="rm-act" data-inplace-go="' + homeText(job) + '">Go to ' + homeText(o.go) + '</button>' : '') + '</div>' +
      (said ? '<p class="rm-said" role="status">' + homeText(said) + '</p>' : '') + '</div>';
  }
  return '<' + tag + ' class="rm-cmd' + (open ? ' open' : '') + '" data-cmd="' + homeText(kid.id) + '">' + head + body + '</' + tag + '>';
}
// The output of every open command is written into its place from what was read last: the markup never holds it, so a read that
// brings more text moves nothing else and the reader's place in the output stays.
function inplaceFill(root) {
  (root || document).querySelectorAll('[data-cmd-out]').forEach(function(pre) {
    var o = INPLACE.out[pre.dataset.cmdOut] || {}, text = o.error ? o.error : o.text == null ? 'No output yet.' : o.text.trim() ? o.text : o.readable === false ? 'It runs in the foreground: what it prints can be read when it ends.' : (o.running ? 'No output yet.' : 'It printed nothing.');
    if (pre.textContent === text) return;
    var stuck = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 8;
    pre.textContent = text; if (stuck) pre.scrollTop = pre.scrollHeight;
  });
}
// The line of commands above the message box of an agent's chat
function inplaceStripHtml(job) {
  var list = job ? inplaceShells(job).filter(function(k) { return !inplaceStepInSight(job, k); }) : []; if (!list.length) return '';
  // one command stands with its name and can be opened here; several are one line that opens the list at the right, where they all stand
  if (list.length > 1) {
    var live = list.filter(function(k) { return k.running; }).length;
    return '<section class="rm-strip" aria-label="Commands"><button type="button" class="rm-head rm-many" data-head="helpers" title="Open the list of commands"><i class="home-dot ' + (live ? 'working' : 'finished') + '" aria-hidden="true"></i><span class="rm-name">' + (live === list.length ? list.length + ' commands running' : list.length + ' commands, ' + live + ' running') + '</span></button></section>';
  }
  return '<section class="rm-strip" aria-label="Commands">' + list.map(function(k) { return inplaceCmdHtml(k, job); }).join('') + '</section>';
}
function inplaceStripPaint() {
  var host = document.getElementById('inplace-cmds'); if (!host) return;
  // the strip stands once the chat's lines are in: which command already has its running step in the chat is not known before (a
  // strip drawn too early lost a row a moment later and moved the foot of the page, 75 px to 41)
  var show = typeof TALK !== 'undefined' && TALK.job && !TALK.project && !TALK.sub && TALK.items && TALK.items.length > 0, html = show ? inplaceStripHtml(TALK.job) : '';
  if (host.dataset.html !== html) { host.dataset.html = html; host.innerHTML = html; }
  host.hidden = !html; inplaceFill(host); inplaceWatch();
}
async function inplaceFetch(job, id) {
  try {
    var got = await netJson('/sessions/' + encodeURIComponent(job) + '/shells/' + encodeURIComponent(id));
    INPLACE.out[id] = { text: String(got.text || ''), running: !!got.running, command: got.command || '', cut: !!got.cut, readable: got.readable !== false };
  } catch (e) { INPLACE.out[id] = { error: 'That output is no longer there.', running: false }; }
  inplaceFill(document);
}
async function inplacePoll() {
  var ids = Object.keys(INPLACE.open).filter(function(id) { return INPLACE.open[id]; });
  if (!ids.length) { clearInterval(INPLACE.timer); INPLACE.timer = 0; return; }
  if (document.hidden) return;
  var again = false;
  for (var id of ids) {
    var was = INPLACE.out[id], job = INPLACE.open[id];
    if (was && was.running === false && !was.error) continue;   // a finished command's output does not change
    await inplaceFetch(job, id); again = true;
    var now = INPLACE.out[id]; if (was && was.running && now && !now.running) inplaceRepaint();   // it ended while open: its Stop goes
  }
  return again;
}
function inplaceWatch() {
  var any = Object.keys(INPLACE.open).some(function(id) { return INPLACE.open[id]; });
  if (any && !INPLACE.timer) INPLACE.timer = setInterval(inplacePoll, INPLACE_POLL_MS);
}
// Draw again every place a command stands
function inplaceRepaint() {
  inplaceStripPaint();
  if (typeof detPaint === 'function' && typeof sideTab === 'function' && typeof DET !== 'undefined' && sideTab(DET) === 'running') detPaint(true);
}
function inplaceCmdToggle(job, id) {
  if (INPLACE.open[id]) delete INPLACE.open[id]; else { INPLACE.open[id] = job; delete INPLACE.said[id]; inplaceFetch(job, id); inplaceWatch(); }
  inplaceRepaint();
}
// Open one command where it is listed (an old address of a command lands here, through its agent's chat)
function inplaceCmdShow(job, id) { if (!INPLACE.open[id]) { INPLACE.open[id] = job; inplaceFetch(job, id); inplaceWatch(); } inplaceRepaint(); }
async function inplaceCmdStop(job, id) {
  if (INPLACE.busy[id]) return;
  var kid = inplaceKids(job).find(function(c) { return c.id === id; }) || {}, who = (typeof talkSessions === 'function' && (talkSessions().find(function(s) { return s.id === job; }) || {}).name) || 'its agent';
  INPLACE.busy[id] = true; delete INPLACE.said[id]; inplaceRepaint();
  var out = await homePost('/sessions/' + encodeURIComponent(job) + '/shells/' + encodeURIComponent(id) + '/stop', {});
  delete INPLACE.busy[id];
  INPLACE.said[id] = out && out.ok ? 'Asked ' + who + ' to stop ' + (kid.name || 'it') + '.' : 'Not sent. ' + ((out && out.detail) || 'The console did not say why.');
  inplaceRepaint();
}

// ── A helper ────────────────────────────────────────────────────────────────
function inplaceHelperKid(talk) { return inplaceKids(talk.job).find(function(c) { return c.id === (talk.sub && talk.sub.id); }) || null; }
// A helper has ended when its agent's tree is read and no longer shows it running or waiting
function inplaceHelperEnded(talk) {
  var kid = inplaceHelperKid(talk);
  if (kid) return !kid.running && !(kid.waiting || kid.state === 'waiting');
  return !!(typeof CREW !== 'undefined' && CREW.live && CREW.live.sessions && CREW.live.sessions[talk.job]);
}
// What the box of a helper says in its first line: plain whether it can be written to, and once, small, what happens to the words
function inplaceHelperLine(a, talk, can, wake) {
  var parent = a.of || a.name || 'its agent', way = (talk.helperInfo && talk.helperInfo.way) || [];
  if (!can && !wake) return { plain: 'This helper can only be read here.', small: parent + ' cannot be written to from here at the moment.', go: true };
  var small = wake ? parent + ' is not running. Sending starts it again.' : parent + ' passes your words on' + (way.length ? ', through ' + way.map(function(w) { return w.name; }).join(', then ') : '') + (a.state === 'working' ? ', after its current step' : '') + '.';
  return { plain: 'You can write to this helper.', small: small, go: false };
}
function inplaceEndedHtml(talk, parent) {
  return '<p class="rm-end">This helper has finished. <button type="button" class="crew-link" data-job="' + homeText(talk.job) + '">Go on in ' + homeText(parent) + '\'s conversation</button></p>';
}
// The steps between the project and the helper on the path of the head: its agent, and the helpers that started it, each a way back
function inplacePathSteps(a, talk, slash) {
  var out = slash + '<button type="button" class="hd-step" data-job="' + homeText(talk.job) + '" title="Back to ' + homeText(a.of || 'its agent') + '">' + homeText(a.of || 'Agent') + '</button>';
  ((talk.helperInfo && talk.helperInfo.way) || []).slice().reverse().forEach(function(w) {
    out += slash + '<button type="button" class="hd-step" data-crew="helper" data-of="' + homeText(talk.job) + '" data-id="' + homeText(w.id) + '" title="Back to this helper">' + homeText(w.name) + '</button>';
  });
  return out;
}
// A helper opened by an address, before the agents were read, knows neither its agent's project and name nor its own name: they are
// taken from the lists as soon as those are read, so the path in the head is whole.
function inplaceAboutSync() {
  if (typeof TALK === 'undefined' || !TALK.sub || TALK.sub.kind !== 'helper' || !TALK.about || typeof talkSessions !== 'function') return;
  var row = talkSessions().find(function(r) { return r.id === TALK.job; }), kid = inplaceHelperKid(TALK), a = TALK.about, next = {};
  if (row) { if (row.project && a.project !== row.project) next.project = row.project; if (row.name && a.of !== row.name) next.of = row.name; }
  if (kid && kid.name && a.name !== kid.name) next.name = kid.name;
  if (Object.keys(next).length) TALK.about = Object.assign({}, a, next);
}
// What a helper was asked is its first message and can be long: it stands as a few lines with a button that opens the whole of it
// (nothing is folded away without its button in sight). The report at the foot stands whole.
function inplaceFold() {
  var box = document.getElementById('talk-body');
  if (!box || typeof TALK === 'undefined' || !TALK.sub || TALK.sub.kind !== 'helper') return;
  var first = box.querySelector('.talk-turn, .said-line'); if (!first) return;
  // only the first message is ever folded: a repaint may hand its marks to another
  box.querySelectorAll('.ip-task').forEach(function(e) { if (e !== first) { e.classList.remove('ip-task', 'ip-open'); var m = e.nextElementSibling; if (m && m.classList.contains('ip-more')) m.remove(); } });
  var key = TALK.sub.id, open = !!INPLACE.task[key], next = first.nextElementSibling, has = next && next.classList.contains('ip-more');
  first.classList.add('ip-task'); first.classList.toggle('ip-open', open);
  if (!open && first.scrollHeight <= first.clientHeight + 4) { first.classList.remove('ip-task'); if (has) next.remove(); return; }
  if (!has) { var b = document.createElement('button'); b.type = 'button'; b.className = 'ip-more crew-link'; b.dataset.inplaceTask = key; first.after(b); next = b; }
  next.textContent = open ? 'Show less of what it was asked' : 'Show all of what it was asked';
}
// A helper's box is repainted when it ends or starts again while it is open
function inplaceBoxWatch() {
  if (typeof TALK === 'undefined' || !TALK.sub || TALK.sub.kind !== 'helper') { INPLACE.boxKey = ''; return; }
  var key = TALK.job + '/' + TALK.sub.id + '/' + inplaceHelperEnded(TALK);
  if (INPLACE.boxKey && INPLACE.boxKey !== key && typeof talkPaintBox === 'function') talkPaintBox(false);
  INPLACE.boxKey = key;
}

if (typeof document !== 'undefined' && document.addEventListener) {
  document.addEventListener('click', function(e) {
    var more = e.target && e.target.closest ? e.target.closest('[data-inplace-task]') : null;
    if (more) { e.preventDefault(); INPLACE.task[more.dataset.inplaceTask] = !INPLACE.task[more.dataset.inplaceTask]; inplaceFold(); return; }
    var t = e.target && e.target.closest ? e.target.closest('[data-inplace-cmd], [data-inplace-stop], [data-inplace-go]') : null; if (!t) return;
    e.preventDefault();
    if (t.dataset.inplaceCmd) inplaceCmdToggle(t.dataset.of, t.dataset.inplaceCmd);
    else if (t.dataset.inplaceStop) inplaceCmdStop(t.dataset.of, t.dataset.inplaceStop);
    else if (t.dataset.inplaceGo && typeof talkOpen === 'function') { if (typeof switchSurface === 'function' && typeof talkOpenNow === 'function' && !talkOpenNow()) switchSurface('conversations').then(function() { talkOpen(t.dataset.inplaceGo, true); }); else talkOpen(t.dataset.inplaceGo, true); }
  });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { inplaceStale, INPLACE, inplaceStepInSight, inplaceReportLast, inplaceFold, inplaceStripPaint, inplaceShells, inplaceCmdHtml, inplaceFill, inplaceStripHtml, inplaceCmdToggle, inplaceCmdShow, inplaceCmdStop, inplaceFetch, inplaceHelperEnded, inplaceHelperLine, inplaceEndedHtml, inplacePathSteps, inplaceBoxWatch, inplaceAboutSync, inplaceLong };
