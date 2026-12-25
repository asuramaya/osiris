/* What the old Home page showed that has no row of its own in Details or in the agent list:
 * - a digest of what happened since you last looked (commits, decisions, threads closed),
 * - "Resume all N stopped sessions", with what it costs, when some stopped by themselves,
 * - the agents that are not running, each with an optional first message and when it last worked,
 * - one quiet line when the states of the sessions could not be read just now.
 * Details (global scope) draws the first three through homeitemsHtml; the agent list draws the last
 * through homeitemsUnsureHtml. The data is what home.js already reads every few seconds (HOME_DATA),
 * and the acts are POST /home/resume and POST /home/start. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homeAgo, homeCan, homeCount, homeSince, homePost } = require('./home.js');
}
// confirm: the "Resume all" question is open. busy / said: by key. drafts: first messages, kept until sent.
const HI = { confirm: false, busy: {}, said: {}, drafts: {}, open: {} };

function hiSaid(key) {
  var m = HI.said[key]; if (!m) return '';
  return '<div class="home-result ' + (m.ok ? 'ok' : 'bad') + '" role="' + (m.ok ? 'status' : 'alert') + '">' +
    (m.lines.length === 1 ? homeText(m.lines[0]) : '<ul>' + m.lines.map(function(l) { return '<li>' + homeText(l) + '</li>'; }).join('') + '</ul>') + '</div>';
}

// The one place this file reads (GET). Same rule as mail.js: netget.js; where it is not loaded, a read
// with no answer at all gives the last good answer for that path.
const HI_GOOD = {};
async function hiGet(path) {
  if (typeof netJson === 'function') return netJson(path);   // netget.js: retries quietly, keeps the last good answer
  var res;
  try { res = await fetch(path); } catch (e) { if (path in HI_GOOD) return HI_GOOD[path]; throw e; }
  var got = null;
  try { got = await res.json(); } catch (e) { /* not JSON */ }
  if (!res.ok || !got) throw new Error((got && typeof got.detail === 'string' && got.detail) || 'The console answered with error ' + res.status + '.');
  HI_GOOD[path] = got;
  return got;
}

// ── The digest ──────────────────────────────────────────────────────────────
// "Since 14:05: 3 commits, 2 decisions, 1 thread closed". The time is the last look this browser
// kept (home.js, homeLook), the same one the graph's own "since you last looked" uses.
function homeitemsDigestHtml(d, now) {
  if (!d || !d.since || !Array.isArray(d.happened)) return '';
  var sum = { commits: 0, decisions: 0, closed: 0 };
  d.happened.forEach(function(r) { sum.commits += r.commits || 0; sum.decisions += r.decisions || 0; sum.closed += r.closed || 0; });
  var parts = [sum.commits && homeCount(sum.commits, 'commit'), sum.decisions && homeCount(sum.decisions, 'decision'),
    sum.closed && homeCount(sum.closed, 'thread closed', 'threads closed')].filter(Boolean);
  var first = 'Since ' + homeSince(d.since, now) + ': ' + (parts.length ? parts.join(', ') : 'nothing was committed, decided or closed') + '.';
  var each = d.happened.map(function(r) {
    var bits = [r.commits && homeCount(r.commits, 'commit'), r.decisions && homeCount(r.decisions, 'decision'), r.closed && homeCount(r.closed, 'thread closed', 'threads closed')].filter(Boolean);
    return bits.length ? '<li><span class="home-name">' + homeText(r.project) + '</span> ' + bits.join(', ') + '</li>' : '';
  }).join('');
  return '<div class="hi-digest"><p class="hi-first">' + homeText(first) + '</p>' +
    (parts.length && each ? '<details class="hi-more" data-hi-key="digest"' + (HI.open.digest ? ' open' : '') + '><summary>By project</summary><ul class="home-list">' + each + '</ul></details>' : '') + '</div>';
}

// ── Resume all ──────────────────────────────────────────────────────────────
function homeitemsStopped(d) {
  return ((d && d.sessions) || []).filter(function(s) { return s.state === 'stopped' && homeCan(s, 'resume'); });
}
function homeitemsResumeHtml(d) {
  var stopped = homeitemsStopped(d), busy = HI.busy.all, said = hiSaid('all');
  if (!stopped.length) return said; // what became of them outlives the button
  if (!HI.confirm && !busy) {
    return '<p class="hi-resume"><button type="button" class="home-act" data-hi="confirm-all">' +
      (stopped.length === 1 ? 'Resume the stopped session…' : 'Resume all ' + stopped.length + ' stopped sessions…') + '</button></p>' + said;
  }
  return '<div class="home-confirm" role="group" aria-label="Resume the stopped sessions"><p>Resume ' + homeCount(stopped.length, 'stopped session') + ': ' +
    stopped.map(function(s) { return homeText(s.name); }).join(', ') + '. Any that were cut off carry on working, which costs money; the rest wait for you.</p>' +
    '<button type="button" class="home-act" data-hi="resume-all"' + (busy ? ' disabled aria-busy="true"' : '') + '>' + (busy ? 'Working…' : 'Resume ' + stopped.length) + '</button> ' +
    '<button type="button" class="home-act" data-hi="cancel-all"' + (busy ? ' disabled' : '') + '>Cancel</button></div>' + said;
}

// ── Agents that are not running ─────────────────────────────────────────────
function homeitemsStartHtml(d, now) {
  if (!d || d.startable === undefined) return '';
  if (d.startable === null) return '<p class="home-quiet warn">The agents that are not running could not be listed.</p>';
  if (!d.startable.length) return '';
  return '<details class="hi-more" data-hi-key="startable"' + (HI.open.startable ? ' open' : '') + '><summary>' + homeCount(d.startable.length, 'agent') + ' not running</summary><ul class="home-list hi-start">' +
    d.startable.map(function(a) {
      var worked = a.last_worked ? 'Last worked <span title="' + homeText(new Date(a.last_worked).toLocaleString()) + '">' + homeText(homeAgo(a.last_worked, now)) + '</span>' : 'Has not worked yet';
      var key = 'start:' + a.id, busy = HI.busy[key], field = 'hi-t-' + String(a.id).replace(/[^\w-]/g, '_');
      return '<li class="hi-agent"><span class="home-name">' + homeText(a.name) + '</span>' +
        '<span class="home-line">' + [a.project && homeText(a.project), worked].filter(Boolean).join(' · ') + '</span>' +
        '<form class="home-form hi-form" data-hi-start="' + homeText(a.id) + '"><label for="' + field + '">First message (optional)</label>' +
        '<textarea id="' + field + '" class="home-text" rows="2" data-hi-draft="' + homeText(a.id) + '"' + (busy ? ' readonly' : '') + '>' + homeText(HI.drafts[a.id] || (hiFirstGet()[a.id] || {}).text || '') + '</textarea>' +
        '<div class="home-formrow"><button type="submit" class="home-act"' + (busy ? ' disabled aria-busy="true"' : '') + '>' + (busy ? 'Starting…' : 'Start ' + homeText(a.name)) + '</button>' +
        '<span class="home-hint">Starting uses your usage.</span></div></form>' + hiSaid(key) + '</li>';
    }).join('') + '</ul></details>';
}

// ── A first message that waited for the trust answer ─────────────────────────
// Starting an agent in a folder that is not trusted yet is answered in the agent list, which can
// start it itself without the message. So the message is remembered here, by agent, and offered again:
// in the start box while the agent is still not running, and once it runs as a line with Send it.
const HI_FIRST_KEY = 'osiris.start.first';
function hiFirstGet() { try { return JSON.parse(sessionStorage.getItem(HI_FIRST_KEY)) || {}; } catch (e) { return {}; } }
function hiFirstPut(all) { try { sessionStorage.setItem(HI_FIRST_KEY, JSON.stringify(all)); } catch (e) { /* private window */ } }
function hiFirstKeep(seat, name, text) { var all = hiFirstGet(); all[seat] = { name: name, text: text }; hiFirstPut(all); }
function hiFirstDrop(seat) { var all = hiFirstGet(); delete all[seat]; hiFirstPut(all); }
// The agent now running under that name, if it can be written to.
function homeitemsRunning(d, name) {
  var low = String(name || '').toLowerCase();
  return ((d && d.sessions) || []).find(function(s) { return String(s.name).toLowerCase() === low && homeCan(s, 'send'); }) || null;
}
function homeitemsFirstHtml(d) {
  var all = hiFirstGet(), startable = (d && Array.isArray(d.startable)) ? d.startable : [];
  return Object.keys(all).map(function(seat) {
    if (startable.some(function(a) { return a.id === seat; })) return '';   // still not running: the start box holds it
    var run = homeitemsRunning(d, all[seat].name); if (!run) return '';
    var key = 'first:' + seat;
    return '<div class="hi-first-msg"><p>' + homeText(all[seat].name) + ' is running. The first message you wrote for it was not sent yet:</p>' +
      '<blockquote class="hi-quote">' + homeText(all[seat].text) + '</blockquote>' +
      '<button type="button" class="home-act" data-hi="send-first" data-seat="' + homeText(seat) + '"' + (HI.busy[key] ? ' disabled aria-busy="true"' : '') + '>' + (HI.busy[key] ? 'Sending…' : 'Send it') + '</button> ' +
      '<button type="button" class="home-act" data-hi="drop-first" data-seat="' + homeText(seat) + '">Drop it</button>' + hiSaid(key) + '</div>';
  }).join('');
}

// ── A closed thread found by search ─────────────────────────────────────────
// Details lists open work only, so a closed thread is read from its own text and says it is closed.
async function homeitemsOpenClosed(t) {
  var show = function(body) { if (typeof openPeek === 'function') openPeek(t.title || 'Thread', body); };
  show('<p class="home-quiet">Loading…</p>');
  var meta = '<p class="det-meta"><strong class="hi-closed">Closed</strong>' + (t.project ? ' · ' + homeText(t.project) : '') + '</p>';
  try {
    var got = await hiGet('/needs/item?source=thread&id=' + encodeURIComponent(t.id));
    if (got.ok === false) throw new Error(got.detail || 'It could not be read.');
    show(meta + '<div class="det-text">' + homeText(got.text) + '</div>');
  } catch (e) { show(meta + '<p class="home-result bad" role="alert">' + homeText((e && e.message) || 'It could not be read.') + '</p>'); }
}

// ── The quiet line ──────────────────────────────────────────────────────────
function homeitemsUnsureHtml(d) {
  return d && d.unsure ? '<p class="home-quiet warn hi-unsure">These states are from the last saved report and may be out of date.</p>' : '';
}

// ── Details, global scope ───────────────────────────────────────────────────
function homeitemsHtml(st, d, now) {
  if (!st || !st.scope || st.scope.kind !== 'global') return '';
  if (d === undefined) d = typeof HOME_DATA !== 'undefined' ? HOME_DATA : null;
  if (!d) return '';
  var html = homeitemsDigestHtml(d, now == null ? (typeof netNow === 'function' ? netNow() : Date.now()) : now) + homeitemsResumeHtml(d) + homeitemsFirstHtml(d) + homeitemsStartHtml(d, now == null ? (typeof netNow === 'function' ? netNow() : Date.now()) : now);
  return html ? '<div class="hi">' + html + '</div>' : '';
}

// What each group of Details' column holds from here, in global scope only: Needs you carries "Resume
// all" (and a first message still waiting), Happened starts with the digest, Running holds the agents
// that are not running, where one is started.
function homeitemsGroupExtra(key, st, now) {
  if (!st || !st.scope || st.scope.kind !== 'global' || typeof HOME_DATA === 'undefined' || !HOME_DATA) return '';
  var d = HOME_DATA, at = now == null ? (typeof netNow === 'function' ? netNow() : Date.now()) : now;
  var html = key === 'needs' ? homeitemsResumeHtml(d) + homeitemsFirstHtml(d) : key === 'happened' ? homeitemsDigestHtml(d, at) : key === 'running' ? homeitemsStartHtml(d, at) : '';
  return html ? '<div class="hi">' + html + '</div>' : '';
}

// ── Acting ──────────────────────────────────────────────────────────────────
function hiRepaint() { if (typeof detPaint === 'function') detPaint(true); }
async function hiRun(key, path, body, names) {
  if (HI.busy[key]) return null;
  HI.busy[key] = true; delete HI.said[key]; hiRepaint();
  var out = await homePost(path, body), lines, ok;
  if (Array.isArray(out.results)) {
    lines = out.results.map(function(r) { return (names[r.id] ? names[r.id] + ': ' : '') + (typeof r.detail === 'string' && r.detail ? r.detail : (r.ok ? 'Done.' : 'Failed.')); });
    ok = out.results.length > 0 && out.results.every(function(r) { return r.ok; });
    if (!lines.length) { lines = [out.detail || 'The console returned nothing.']; ok = false; }
  } else { ok = out.ok === true; lines = [typeof out.detail === 'string' && out.detail ? out.detail : (ok ? 'Done.' : 'Failed.')]; }
  delete HI.busy[key];
  var said = HI.said[key] = { ok: ok, lines: lines, trust: out.trust };
  // good news is dropped after a minute; a failure stays until the next try
  if (ok) setTimeout(function() { if (HI.said[key] === said) { delete HI.said[key]; hiRepaint(); } }, 60000);
  if (typeof homeLoad === 'function') { try { await homeLoad(); } catch (e) { /* the next poll says */ } }
  hiRepaint();
  return { out: out, ok: ok };
}
function hiClick(e) {
  if (e.target.closest && e.target.closest('[data-hi-backups]')) { if (typeof openBackupsAt === 'function') openBackupsAt('bk-sec-waiting'); return; }
  var t = e.target.closest && e.target.closest('#det-host [data-hi]'); if (!t) return;
  var what = t.dataset && t.dataset.hi;
  if (what === 'confirm-all') { HI.confirm = true; hiRepaint(); }
  else if (what === 'cancel-all') { HI.confirm = false; hiRepaint(); }
  else if (what === 'send-first' || what === 'drop-first') {
    var seat = t.dataset.seat, all = hiFirstGet(), mine = all[seat], run = mine && homeitemsRunning(typeof HOME_DATA !== 'undefined' ? HOME_DATA : null, mine.name);
    if (what === 'drop-first' || !mine) { hiFirstDrop(seat); hiRepaint(); }
    else if (run) hiRun('first:' + seat, '/home/send', { session: run.id, text: mine.text }, {}).then(function(r) { if (r && r.ok) { hiFirstDrop(seat); hiRepaint(); } });
  }
  else if (what === 'resume-all') {
    var all = homeitemsStopped(typeof HOME_DATA !== 'undefined' ? HOME_DATA : null), names = {};
    all.forEach(function(s) { names[s.id] = s.name; });
    hiRun('all', '/home/resume', { sessions: all.map(function(s) { return s.id; }) }, names).then(function(r) { if (r && r.ok) { HI.confirm = false; hiRepaint(); } });
  }
}
function hiStart(seat, text) {
  return hiRun('start:' + seat, '/home/start', { seat: seat, text: text.trim() || null }, {}).then(function(r) {
    if (!r) return;
    if (r.ok) { delete HI.drafts[seat]; hiFirstDrop(seat); hiRepaint(); return; }
    // a folder not trusted yet is answered in the agent list, which asks and says what trusting means;
    // what was typed is kept in the box and remembered, so it is not lost whichever way it goes on
    if (r.out && r.out.trust && typeof CREW !== 'undefined') {
      var seatRow = ((typeof HOME_DATA !== 'undefined' && HOME_DATA && HOME_DATA.startable) || []).find(function(a) { return a.id === seat; });
      if (text.trim()) hiFirstKeep(seat, seatRow ? seatRow.name : seat, text.trim());
      CREW.said['start:' + seat] = { ok: false, detail: r.out.detail || '', trust: r.out.trust };
      HI.said['start:' + seat] = { ok: false, lines: ['Its folder is not trusted yet. Trust it in the agent list, then start it again.'] };
      if (typeof talkPaintFrame === 'function') talkPaintFrame();
      hiRepaint();
    }
  });
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', hiClick);
  document.addEventListener('submit', function(e) {
    var f = e.target.closest && e.target.closest('form[data-hi-start]'); if (!f) return;
    e.preventDefault(); hiStart(f.dataset.hiStart, f.elements[0].value);
  });
  document.addEventListener('input', function(e) { var id = e.target.dataset && e.target.dataset.hiDraft; if (id) HI.drafts[id] = e.target.value; });
  document.addEventListener('toggle', function(e) { var k = e.target.dataset && e.target.dataset.hiKey; if (k) HI.open[k] = e.target.open; }, true);
  document.addEventListener('keydown', function(e) {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && e.target.matches && e.target.matches('textarea[data-hi-draft]')) {
      e.preventDefault(); hiStart(e.target.dataset.hiDraft, e.target.value);
    }
  });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { homeitemsGroupExtra, homeitemsFirstHtml, homeitemsOpenClosed, hiFirstGet, homeitemsHtml, homeitemsDigestHtml, homeitemsResumeHtml, homeitemsStartHtml, homeitemsUnsureHtml, homeitemsStopped, HI };
