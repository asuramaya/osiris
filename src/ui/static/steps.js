/* What an agent did, in the order it did it. Its words stand where they were written; the steps between two texts are
 * one block. While a block is the newest thing, its last step is open: the command and what it printed, or the lines
 * that changed. When words follow, the block folds to one line, in place, and nothing else on the page moves.
 * The shapes come from src/orchestrator/step_view.py and name no harness. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText } = require('./home.js');
}
const STEP_ROWS = 5;     // finished steps kept in sight above the newest one, while a block runs
const STEP_TAIL = 12;    // lines of an output shown before "Show all"
const STEP_CMD = 6;      // lines of a command: a long script is mostly read in what it did
const STEP_DIFF = 24;    // lines of a change shown before "Show all"
function stepsClock(iso) {
  var d = new Date(iso); return isNaN(d) ? '' : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}
function stepsSpan(ms) {
  var s = Math.max(0, Math.round(ms / 1000));
  return isNaN(s) ? '' : s < 60 ? s + ' s' : s < 3600 ? Math.floor(s / 60) + ' min' + (s % 60 && s < 600 ? ' ' + (s % 60) + ' s' : '') : Math.floor(s / 3600) + ' h ' + Math.floor((s % 3600) / 60) + ' min';
}
function stepsCount(n, one, many) { return n + ' ' + (n === 1 ? one : many || one + 's'); }
// Only what the transcript proves: steps counted, files only from changes, tests only from their own summary.
function talkFacts(items) {
  var f = { steps: 0, failed: 0, commands: 0, read: 0, searches: 0, other: 0, files: {}, added: 0, removed: 0, ran: 0, passed: 0, testFailed: 0, auto: 0, from: null, to: null, first: null, last: null };
  items.forEach(function(i) {
    if (i.kind === 'thought') return;   // what it reasoned is never part of what the stretch says it did
    if (i.at) { if (!f.from) f.from = i.at; f.to = i.at; }
    if (i.kind === 'automatic') f.auto++;
    if (i.kind !== 'step') return;
    f.steps++;
    var t = i.tool || {}, v = t.view || {};
    if (t.ended) f.to = t.ended;
    if (t.ok === false) f.failed++;
    if (v.kind === 'command' || (!v.kind && t.name === 'Command')) f.commands++; else if (v.kind === 'read') f.read++; else if (v.kind === 'search') f.searches++; else if (v.kind !== 'edit') f.other++;
    (t.files || []).forEach(function(x) { f.files[x] = 1; });
    if (t.ok !== false) (v.diffs || []).forEach(function(d) { f.files[d.path] = 1; f.added += d.added || 0; f.removed += d.removed || 0; if (f.first == null) f.first = i.id; f.last = i.id; });
    if (t.test) { f.ran++; f.passed += t.test.passed; f.testFailed += t.test.failed; }
  });
  f.nfiles = Object.keys(f.files).length;
  return f;
}
function stepsPlusMinus(added, removed) {
  return (added ? '<span class="st-plus">+' + added + '</span>' : '') + (added && removed ? ' ' : '') + (removed ? '<span class="st-minus">−' + removed + '</span>' : '');
}
function talkStretchLine(f) {
  var bits = [];
  if (f.commands) bits.push(stepsCount(f.commands, 'command'));
  var files = f.nfiles && stepsCount(f.nfiles, 'file') + ' changed' + (f.added || f.removed ? ' ' + stepsPlusMinus(f.added, f.removed) : '');
  if (files) bits.push(f.first == null ? files : '<button type="button" class="st-files" data-st-files="' + homeText(f.first) + '" data-to="' + homeText(f.last) + '" title="Open what changed">' + files + '</button>');
  if (f.read) bits.push(stepsCount(f.read, 'file') + ' read');
  if (f.searches) bits.push(stepsCount(f.searches, 'search', 'searches'));
  if (f.other) bits.push(stepsCount(f.other, f.other === f.steps ? 'step' : 'other step'));
  if (f.ran) bits.push(f.testFailed ? '<span class="talk-step-state failed">tests failed (' + f.testFailed + ')</span>' : 'tests passed (' + f.passed + ')');
  if (f.failed) bits.push('<span class="talk-step-state failed">' + f.failed + ' failed</span>');
  if (f.auto) bits.push(stepsCount(f.auto, 'automatic message'));
  if (f.steps && f.from && f.to && f.from !== f.to) bits.push(stepsSpan(Date.parse(f.to) - Date.parse(f.from)));
  return bits.join(' · ');
}
// Blocks in the order things happened. running: the agent is on this turn now, so its newest block is live.
const TALK_SAYS = { operator: 1, peer: 1, sent: 1, files: 1, plain: 1, answer: 1, question: 1, failure: 1 };
function talkStretches(items, running) {
  var out = [], cur = null, begun = false;
  items.forEach(function(it) {
    if (it.kind === 'turn') { cur = null; begun = true; return; }   // a turn begins; the message it began with stands earlier, where it was sent
    if (!(it.midway && it.midway.waiting)) begun = false;
    if (it.kind === 'condensed') { cur = null; out.push({ kind: 'condensed', id: it.id, items: [it] }); return; }
    if (it.kind === 'note') { cur = null; out.push({ kind: 'note', id: it.id, items: [it] }); return; }
    if (TALK_SAYS[it.kind]) { cur = null; out.push({ kind: 'say', id: it.id, items: [it] }); return; }
    if (!cur) { cur = { kind: 'stretch', id: it.id, items: [] }; out.push(cur); }
    cur.items.push(it);
  });
  var n = out.length - 1; while (n >= 0 && out[n].items[0].midway && out[n].items[0].midway.waiting) n--;   // what waits stands under the running step
  if (running && !begun && n >= 0 && out[n].kind === 'stretch') out[n].live = true;
  return out;
}
// ── One step ────────────────────────────────────────────────────────────────
function stepsClip(lines, limit, cls, fromEnd, sizes) {
  var over = lines.length - limit;
  if (sizes) { // a very long line wraps and counts as the lines it takes; one line is always shown
    var space = limit, fits = 0, at = function(n) { return sizes[fromEnd ? sizes.length - 1 - n : n]; };
    while (fits < sizes.length && (fits === 0 || at(fits) <= space)) { space -= at(fits); fits++; }
    if (sizes.reduce(function(a, b) { return a + b; }, 0) > limit + 2 && fits < lines.length) { over = lines.length - fits; limit = fits; } else over = 0;
  }
  if (over <= (sizes ? 0 : 2)) return '<div class="' + cls + '">' + lines.join('') + '</div>';     // two hidden lines are not worth a button
  var head = fromEnd ? lines.slice(0, over) : lines.slice(limit), seen = fromEnd ? lines.slice(over) : lines.slice(0, limit);
  var all = 'Show all ' + lines.length + ' lines', more = '<button type="button" class="st-all" data-st-all aria-expanded="false" data-words="' + all + '">' + all + '</button>';
  var hidden = '<div class="st-rest" hidden>' + head.join('') + '</div>', shown = seen.join('');
  return '<div class="' + cls + '">' + (fromEnd ? more + hidden + shown : shown + hidden + more) + '</div>';
}
// how many lines of the page each line takes, at about 110 letters
function stepsSizes(text) { return String(text).split('\n').map(function(l) { return Math.max(1, Math.ceil(l.length / 110)); }); }
// `how`: 'out' for what a command printed, or a language word or a file name for a command or a file
function stepsLines(text, how) {
  var coloured = typeof codeHtml !== 'function' || !how ? null : how === 'out' ? codeOutputHtml(text) : codeHtml(text, how);
  return String(text).split('\n').map(function(l, i) { return '<div class="st-l">' + ((coloured ? coloured[i] : homeText(l)) || '&nbsp;') + '</div>'; });
}
// The letters of a change coloured as the language of its file: the lines that stand in the new file read as one text,
// the lines taken out (each run of them) as theirs. The ground of a line (added, taken out) is not touched.
function stepsTint(lines, path) {
  if (typeof codeHtml !== 'function' || typeof codeLanguage !== 'function' || !codeLanguage(path)) return null;
  var out = new Array(lines.length), now = [], at = [], gone = [], where = [];
  var flushGone = function() { if (gone.length) { var c = codeHtml(gone.join('\n'), path); where.forEach(function(i, k) { out[i] = c[k]; }); gone = []; where = []; } };
  lines.forEach(function(l, i) {
    if (l[0] === '-') { gone.push(l.slice(1)); where.push(i); return; }
    flushGone(); now.push(l.slice(1)); at.push(i);
  });
  flushGone();
  var c = codeHtml(now.join('\n'), path); at.forEach(function(i, k) { out[i] = c[k]; });
  return out;
}
// What the steps from one to another changed, by file, each file once: { at, when, files: [{path, diffs}], others }
function stepsChanged(items, first, last) {
  var a = items.findIndex(function(i) { return String(i.id) === String(first); }), b = items.findIndex(function(i) { return String(i.id) === String(last); }), files = [], others = {};
  if (a < 0 || b < a) return null;
  items.slice(a, b + 1).forEach(function(i) {
    var t = i.tool || {}; if (i.kind !== 'step' || t.ok === false) return;
    ((t.view || {}).diffs || []).forEach(function(d) { var f = files.find(function(x) { return x.path === d.path; }); if (!f) files.push(f = { path: d.path, diffs: [] }); f.diffs.push(d); });
    (t.files || []).forEach(function(p) { others[p] = 1; });
  });
  return { at: items[a].id, when: items[a].at, files: files, others: Object.keys(others).filter(function(p) { return !files.some(function(f) { return f.path === p; }); }) };
}
// A change in the chat opens in the middle, in the tab of its file (files.js); several files open together in one.
function stepsOpenChange(el) {
  if (typeof fileOpenChange !== 'function' || !TALK.job) return false;
  var id = el.dataset.stFiles || el.dataset.stChange, got = stepsChanged(TALK.items, id, el.dataset.to || id); if (!got) return false;
  if (el.dataset.stChange) { got.files = got.files.filter(function(f) { return f.path === el.dataset.talkPath; }); got.others = []; }
  if (!got.files.length) return false;
  fileOpenChange(TALK.job, Object.assign(got, { sub: TALK.sub ? TALK.sub.kind + ':' + TALK.sub.id : '' })); return true;
}
// the first changed line, not the first line shown around it
function stepsFirstLine(d) { var h = (d.hunks || []).find(function(x) { return x.new; }); return h ? h.new + Math.max(0, h.lines.findIndex(function(l) { return l[0] === '+' || l[0] === '-'; })) : 0; }
function stepsDiffHtml(d, item) {
  var rows = [], at = stepsFirstLine(d);
  (d.hunks || []).forEach(function(h, n) {
    if (n) rows.push('<div class="df-gap" aria-hidden="true">⋯</div>');
    var o = h.old, w = h.new, numbered = typeof w === 'number' && w > 0, tint = stepsTint(h.lines, d.path);
    h.lines.forEach(function(l, at) {
      var k = l[0] === '+' ? 'add' : l[0] === '-' ? 'del' : 'same', no = k === 'del' ? o : w;
      if (numbered) { if (k !== 'add') o++; if (k !== 'del') w++; }
      rows.push('<div class="df-l ' + k + '"><span class="df-n" aria-hidden="true">' + (numbered ? no : '') + '</span><span class="df-t">' + (k === 'same' ? ' ' : k === 'add' ? '+' : '−') + (tint ? tint[at] : homeText(l.slice(1))) + '</span></div>');
    });
  });
  return '<div class="df"><div class="df-h"><a href="#" class="talk-path" data-talk-path="' + homeText(d.path) + '"' + (at ? ' data-line="' + at + '"' : '') + (item != null ? ' data-st-change="' + homeText(item) + '" title="Open this change"' : '') + '>' + homeText(stepsShortPath(d.path)) + '</a> <span class="df-c">' + (d.new_file ? 'new file ' : '') + stepsPlusMinus(d.added, d.removed) + '</span></div>' +
    (d.why ? '<p class="st-quiet">Its lines are not shown here. ' + homeText(d.why) + '</p>' : stepsClip(rows, STEP_DIFF, 'df-b', false)) +
    (d.more ? '<p class="st-quiet">' + stepsCount(d.more, 'more line') + ' of this change ' + (d.more === 1 ? 'is' : 'are') + ' not shown. They are in the file itself.</p>' : '') +
    (d.more_files ? '<p class="st-quiet">' + stepsCount(d.more_files, 'more file') + ' changed.</p>' : '') + '</div>';
}
// A long path by its end, inside the project where that is known.
function stepsShortPath(path) {
  var p = String(path || ''), m = /\/\.claude\/worktrees\/[^/]+\/(.+)$/.exec(p); if (m) return m[1];
  p = p.replace(/^\/home\/[^/]+\//, '~/'); var bits = p.split('/');
  return bits.length > 5 ? '…/' + bits.slice(-4).join('/') : p;
}
function stepsBodyHtml(it) {
  var t = it.tool || {}, v = t.view || {}, html = '', running = t.ok == null;
  if (!v.kind) return t.detail ? '<pre>' + homeText(t.detail) + '</pre>' + stepsImages(t) : stepsImages(t);
  if (v.kind === 'command') html += '<div class="st-term"><div class="st-cmd">' + stepsClip(stepsLines(v.command || '', 'sh'), STEP_CMD, 'st-cmdtext', false, stepsSizes(v.command || '')) + '</div>' +
    (v.output ? stepsClip(stepsLines(v.output, 'out'), STEP_TAIL, 'st-out', true, stepsSizes(v.output)) : '') +
    (v.output || running ? '' : '<p class="st-quiet">' + (v.background ? 'It goes on in the background.' : 'It printed nothing.') + '</p>') +
    (v.interrupted ? '<p class="st-quiet">It was interrupted.</p>' : '') + (v.exit ? '<p class="st-quiet">It ended with code ' + v.exit + '.</p>' : '') + '</div>';
  html += (v.diffs || []).map(function(d) { return stepsDiffHtml(d, it.id); }).join('');
  if (v.kind === 'read' && v.path) html += '<p class="st-quiet"><a href="#" class="talk-path" data-talk-path="' + homeText(v.path) + '"' + (v.from > 1 ? ' data-line="' + v.from + '"' : '') + '>Open ' + homeText(stepsShortPath(v.path)) + '</a>' + (v.lines ? ', ' + stepsCount(v.lines, 'line') + (v.from > 1 ? ' from line ' + v.from : '') : '') + '</p>';
  if (v.kind !== 'command' && v.output && !(v.kind === 'read' && t.images)) html += '<div class="st-term">' + stepsClip(stepsLines(v.output, v.kind === 'read' && typeof codeLanguage === 'function' && codeLanguage(v.path) ? v.path : 'out'), STEP_TAIL, 'st-out', v.kind === 'other', stepsSizes(v.output)) + '</div>';
  // a tool nobody drew a shape for: what it was asked with, as it always was
  if (v.kind === 'other' && t.detail && !v.output) html += '<pre>' + homeText(t.detail) + '</pre>';
  return html + stepsImages(t);
}
function stepsImages(t) { return typeof talkImagesHtml === 'function' ? talkImagesHtml(t.images) : ''; }
function stepsHeadHtml(it) {
  var t = it.tool || {}, v = t.view || {}, d = v.diffs || [], running = t.ok == null, took = !running && t.ended && it.at ? Date.parse(t.ended) - Date.parse(it.at) : 0;
  var verb = v.kind === 'edit' ? (d[0] && d[0].new_file ? 'New file' : 'Edit') : t.name || 'Step', path = v.path || (v.kind === 'edit' && d[0] ? d[0].path : '');
  var add = 0, del = 0; d.forEach(function(x) { add += x.added || 0; del += x.removed || 0; });
  var side = [];
  if (add || del) side.push(stepsPlusMinus(add, del));
  if (t.test) side.push(t.test.failed ? '<span class="talk-step-state failed">' + t.test.failed + ' failed</span>' : t.test.passed + ' passed');
  if (t.ok === false && !(t.test && t.test.failed)) side.push('<span class="talk-step-state failed">failed</span>');
  if (running) side.push('<span class="talk-step-state running">running… <span class="st-tick" data-since="' + homeText(it.at || '') + '"></span></span>');
  else if (v.background) side.push('in the background');
  else if (took >= 1000) side.push(stepsSpan(took));
  return '<span class="talk-step-name">' + homeText(verb) + '</span> <span class="st-what">' + homeText(path ? stepsShortPath(path) : t.summary) + '</span><span class="st-side">' + side.join(' · ') + '</span>';
}
// A closed step holds no body: it is drawn when it is opened (stepsFill), so a long conversation stays light.
function talkStepHtml(it) {
  var id = homeText(it.id), t = it.tool || {};
  return '<details class="st" data-key="s' + id + '" data-item="' + id + '" data-v="' + homeText(t.ended || (t.ok == null ? 'run' : 'done')) + '"><summary>' + stepsHeadHtml(it) + '</summary><div class="st-body"></div></details>';
}
function stepsOpenHtml(it) {
  var t = it.tool || {}; if ((t.view || {}).kind === 'read' && !t.images) return talkStepHtml(it);   // its line says it all
  return '<div class="st now" data-item="' + homeText(it.id) + '"><div class="st-head">' + stepsHeadHtml(it) + '</div><div class="st-body">' + stepsBodyHtml(it) + '</div></div>';
}
// What the agent reasoned, where the transcript holds its words: one quiet folded line for a run of thoughts, closed until pressed
function talkThoughtLabel(secs) { return !secs ? 'Thought' : secs < 90 ? 'Thought for ' + secs + ' s' : 'Thought for ' + Math.round(secs / 60) + ' min'; }
function talkThoughtHtml(list) {
  var secs = list.reduce(function(a, i) { return a + (i.seconds || 0); }, 0);
  return '<details class="talk-thought" data-key="k' + homeText(list[0].id) + '" data-item="' + homeText(list[0].id) + '"><summary>' + talkThoughtLabel(secs) + '</summary>' + list.map(function(i) { return '<p>' + homeText(i.text) + '</p>'; }).join('') + '</details>';
}
function talkPartsHtml(items, open) {
  var out = [], run = [], flush = function() { if (run.length) out.push(talkThoughtHtml(run)); run = []; };
  items.forEach(function(i) { if (i.kind === 'thought') run.push(i); else { flush(); out.push(open && open[i.id] ? stepsOpenHtml(i) : talkPartHtml(i)); } });
  flush(); return out.join('');
}
function talkPartHtml(it) {
  if (it.kind === 'thought') return talkThoughtHtml([it]);
  if (it.kind === 'step') return talkStepHtml(it);
  return '<details class="st" data-key="a' + homeText(it.id) + '" data-item="' + homeText(it.id) + '"><summary><span class="talk-step-name">Automatic message</span> <span class="st-what">' + (typeof saidNoteTitle === 'function' ? homeText(saidNoteTitle(it.text)) : '') + '</span></summary><pre class="talk-auto">' + homeText(it.text) + '</pre></details>';
}
function talkStretchHtml(g) {
  var id = homeText(g.id);
  if (!g.live) {
    if (g.items.length === 1) return '<div class="talk-stretch one">' + talkPartHtml(g.items[0]) + '</div>';
    return '<details class="talk-stretch" data-key="t' + id + '"><summary><span class="talk-clock">' + homeText(stepsClock(g.items[0].at)) + '</span> <span>' + talkStretchLine(talkFacts(g.items)) + '</span></summary>' + talkPartsHtml(g.items) + '</details>';
  }
  // the newest step is open, and so is every other that still runs (three at most); the few before it are rows
  var steps = g.items.filter(function(i) { return i.kind === 'step'; }), newest = steps[steps.length - 1], open = {};
  steps.filter(function(i) { return (i.tool || {}).ok == null; }).slice(-3).forEach(function(i) { open[i.id] = 1; });
  if (newest) open[newest.id] = 1;
  var firstOpen = g.items.findIndex(function(i) { return open[i.id]; }), cut = Math.max(0, (firstOpen < 0 ? g.items.length : firstOpen) - STEP_ROWS); if (cut < 3) cut = 0;
  var early = g.items.slice(0, cut);
  return '<div class="talk-stretch live">' + (cut ? '<details class="st-early" data-key="t' + id + '"><summary><span>Before this: ' + talkStretchLine(talkFacts(early)) + '</span></summary>' + talkPartsHtml(early) + '</details>' : '') +
    talkPartsHtml(g.items.slice(cut), open) + '</div>';
}
// Words written on the way: they stay where they were written.
function talkNoteHtml(it) {
  return '<div class="talk-working" data-item="' + homeText(it.id) + '" title="' + homeText(stepsClock(it.at)) + '">' + (typeof talkMarkdown === 'function' ? talkMarkdown(it.text) : homeText(it.text)) + (typeof saidForkHtml === 'function' ? saidForkHtml(it) : '') + '</div>' + (typeof saidForkBoxHtml === 'function' ? saidForkBoxHtml(it) : '');
}
// The one place that says it is working: always the last line, where the next thing will appear.
const STEPS_STILL = 60 * 60000;   // as the server's WORKING_STALE: a record that says working with nothing done for this long shows no running time
function talkWorkingLine(talk, name) {
  var a = talk.about, last = talk.items[talk.items.length - 1];
  if (!a || a.state !== 'working' || (talk.sub && talk.sub.kind === 'shell') || !last || last.kind === 'question' || last.kind === 'failure') return '';
  var asked = null;
  for (var n = talk.items.length - 1; n >= 0 && !asked; n--) if (!talk.items[n].midway && (talk.items[n].kind === 'operator' || talk.items[n].kind === 'peer' || talk.items[n].kind === 'turn')) asked = talk.items[n].at;
  // Its record may still say "working" long after it did anything (its process gone, its last line hours old): then the page
  // says when it last did something, never a running time.
  var now = typeof netNow === 'function' ? netNow() : Date.now(), seen = Math.max(Date.parse(last.at) || 0, Date.parse(a.at) || 0);
  if (seen && now - seen > STEPS_STILL) return '<p class="home-quiet talk-writing" role="presentation">' + homeText(name) + ' last did something ' + (typeof homeAgo === 'function' ? homeText(homeAgo(new Date(seen).toISOString(), now)) : 'a while ago') + '</p>';
  return '<p class="home-quiet talk-writing" role="presentation"><span class="talk-live-dot" aria-hidden="true"></span>' + (asked ? 'This turn has run <span class="st-tick" data-since="' + homeText(asked) + '"></span>' : 'This turn is running') + '</p>';   // the state itself stands once, by the name in the head
}
// ── On the page ─────────────────────────────────────────────────────────────
function stepsFind(id) { return typeof TALK === 'undefined' ? null : TALK.items.find(function(i) { return String(i.id) === String(id); }); }
function stepsFill(el) {
  var body = el.querySelector(':scope > .st-body'); if (!body || body.firstChild) return;
  var it = stepsFind(el.dataset.item); if (it) body.innerHTML = stepsBodyHtml(it);
}
function stepsTick() {
  if (document.hidden) return;
  var now = typeof netNow === 'function' ? netNow() : Date.now();
  document.querySelectorAll('.talk-body .st-tick').forEach(function(e) {
    var words = stepsSpan(now - Date.parse(e.dataset.since)); if (e.textContent !== words) e.textContent = words;
  });
}
if (typeof document !== 'undefined') {
  // the colour of code has come (CodeMirror is fetched when code is first shown): the steps drawn plain are drawn again, coloured
  document.addEventListener('osiris-colour', function() {
    document.querySelectorAll('.talk-body .st[data-item]').forEach(function(el) {
      var body = el.querySelector(':scope > .st-body'), it = body && body.firstChild ? stepsFind(el.dataset.item) : null;
      if (it) body.innerHTML = stepsBodyHtml(it);
    });
  });
  // toggle does not bubble: caught on the way down
  document.addEventListener('toggle', function(e) { if (e.target.open && e.target.matches && e.target.matches('details.st[data-item]')) stepsFill(e.target); }, true);
  document.addEventListener('click', function(e) {
    var b = e.target.closest && e.target.closest('[data-st-all]'); if (!b) return;
    var rest = b.parentNode.querySelector(':scope > .st-rest'), show = rest.hidden;
    rest.hidden = !show; b.setAttribute('aria-expanded', String(show)); b.textContent = show ? 'Show less' : b.dataset.words;
  });
  setInterval(stepsTick, 1000);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { talkThoughtLabel, talkThoughtHtml, talkPartsHtml, talkFacts, talkStretches, talkStretchHtml, talkStepHtml, talkPartHtml, talkNoteHtml, talkWorkingLine, stepsBodyHtml, stepsChanged, stepsDiffHtml, stepsShortPath, stepsSpan };
