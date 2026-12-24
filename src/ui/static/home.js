/* Home, as a page, is gone: Agents and Details hold what it showed (see homeitems.js). What stays here
 * is what other things use: the poll that keeps HOME_DATA fresh (homeLoad, homeTick, homeStart), the
 * last-look mark (homeLook), the small helpers (homeText, homeAgo, homePost, homeCan, homeOnMap, ...).
 * DEAD since the two tabs, kept for now and removed in the last commit of this change: homeHtml and
 * everything only it draws (homeNeedHtml, homeSessionHtml, homeResumeAll, homeStartableHtml,
 * homeHappenedHtml, homeByProject, homeGone, homeOpen, homeButtons, homeExtras, homeCompose,
 * homeSaid, homeButton, homePaint, homeDo, homeClick, homeSubmit, homeKeys, homeTyped, homeShowRow).
 * The buttons (resume, send work, answer) show only where the server's `can` list names them; the
 * server side is src/orchestrator/home.py and POST /home/resume, /home/send, /home/answer. */
const HOME_STATE = {
  working: 'Working', waiting: 'Waiting on you', idle: 'Idle', finished: 'Finished', stopped: 'Stopped',
};
const HOME_LOOK_KEY = 'osiris.home.look';
const HOME_POLL_MS = 8000, HOME_POLL_AWAY_MS = 32000; // on Agents, and on any other page
let HOME_TIMER = null, HOME_READ = 0, HOME_DATA = null, HOME_SINCE = null;
// What the page itself holds between redraws: typed text, requests in flight, what the server said back.
const HOME_UI = { drafts: {}, busy: {}, said: {}, confirmAll: false };

function homeText(t) {
  return String(t == null ? '' : t).replace(/[&<>"']/g, function(c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
  });
}
function homeAgo(iso, now) {
  if (!iso) return '';
  var m = Math.max(0, Math.round((now - Date.parse(iso)) / 60000));
  var n = function(k, w) { return k + ' ' + w + (k === 1 ? '' : 's') + ' ago'; };
  return m < 1 ? 'just now' : m < 60 ? n(m, 'minute') : m < 1440 ? n(Math.floor(m / 60), 'hour') : n(Math.floor(m / 1440), 'day');
}
// "Since 14:05", "Since yesterday 14:05", "Since Sunday 14:05"
function homeSince(iso, now) {
  var at = new Date(iso), days = Math.round((new Date(now).setHours(0, 0, 0, 0) - new Date(iso).setHours(0, 0, 0, 0)) / 864e5);
  var day = days === 0 ? '' : days === 1 ? 'yesterday ' : at.toLocaleDateString([], { weekday: 'long' }) + ' ';
  return day + at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}
function homeCount(n, one, many) { return n + ' ' + (n === 1 ? one : many || one + 's'); }

function homeCan(item, what) { return Array.isArray(item.can) && item.can.indexOf(what) >= 0; }
function homeKey(kind, id) { return kind + ':' + id; }
// What the server said, as returned, and only that: a failure must stay readable.
function homeSaid(key, ui) {
  var m = ui && ui.said[key];
  if (!m) return '';
  var lines = m.lines.map(function(l) { return homeText(l); });
  return '<div class="home-result ' + (m.ok ? 'ok' : 'bad') + '" role="' + (m.ok ? 'status' : 'alert') + '">' +
    (lines.length === 1 ? lines[0] : '<ul>' + lines.map(function(l, i) { return '<li' + (m.each && m.each[i] ? ' class="ok"' : '') + '>' + l + '</li>'; }).join('') + '</ul>') + '</div>';
}
function homeButton(kind, id, words, ui, extra) {
  var key = homeKey(kind, id), busy = ui && ui.busy[key];
  return '<button type="button" class="home-act" data-do="' + kind + '" data-id="' + homeText(id) + '"' + (extra || '') +
    (busy ? ' disabled aria-busy="true"' : '') + '>' + (busy ? 'Working…' : words) + '</button>';
}
// A text box for work to send to a session, or an answer to a request. The typed text is kept
// across redraws and across a failed send; it is cleared only when the server says it worked.
function homeCompose(kind, id, summary, label, button, ui, scope, opts) {
  opts = opts || {};
  var key = homeKey(kind, id), busy = ui && ui.busy[key], draft = (ui && ui.drafts[key]) || '';
  var field = 'home-t-' + scope + '-' + key.replace(/[^\w-]/g, '_');
  return '<details class="home-compose" data-key="' + scope + homeText(key) + '"' + (ui && ui.said[key] && !ui.said[key].ok ? ' open' : '') + '>' +
    '<summary>' + summary + '</summary>' +
    '<form class="home-form" data-do="' + kind + '" data-id="' + homeText(id) + '">' +
    '<label for="' + field + '">' + homeText(label) + '</label>' +
    '<textarea id="' + field + '" class="home-text" name="text" rows="3"' + (opts.optional ? '' : ' required') + (busy ? ' readonly' : '') + '>' + homeText(draft) + '</textarea>' +
    '<div class="home-formrow"><button type="submit" class="home-act"' + (busy ? ' disabled aria-busy="true"' : '') + '>' +
    (busy ? (opts.busy || 'Sending…') : button) + '</button><span class="home-hint">' + homeText(opts.hint || 'Ctrl+Enter sends') + '</span></div></form></details>' + homeSaid(key, ui);
}
function homeButtons(item, ui) {
  var out = '';
  if (homeCan(item, 'resume')) out += homeButton('resume', item.id, 'Resume', ui);
  return out;
}
function homeExtras(item, ui, scope) {
  var out = '';
  if (homeCan(item, 'send')) out += homeCompose('send', item.id, 'Send work', 'Work to send to ' + (item.name || 'this session'), 'Send', ui, scope);
  if (homeCan(item, 'answer')) out += homeCompose('answer', item.id, 'Answer', 'Your answer', 'Send answer', ui, scope);
  var said = homeSaid(homeKey('resume', item.id), ui);
  return (said || out) ? '<div class="home-extra">' + said + out + '</div>' : '';
}
function homeStoppedAll(d) {
  return d.sessions.filter(function(s) { return s.state === 'stopped' && homeCan(s, 'resume'); });
}
function homeResumeAll(d, ui) {
  var stopped = homeStoppedAll(d);
  var busy = ui && ui.busy['resume:all'];
  var said = homeSaid('resume:all', ui);
  if (stopped.length < 2) return said; // what became of them outlives the button
  if (!(ui && ui.confirmAll) && !busy) return '<p class="home-quiet"><button type="button" class="home-act" data-do="confirm-all">Resume all ' +
    stopped.length + ' stopped sessions…</button></p>' + said;
  return '<div class="home-confirm" role="group" aria-label="Resume all stopped sessions"><p>Resume ' + homeCount(stopped.length, 'stopped session') + ': ' +
    stopped.map(function(s) { return homeText(s.name); }).join(', ') + '. Any that were cut off carry on working, which costs money; the rest wait for you.</p>' +
    '<button type="button" class="home-act" data-do="resume-all"' + (busy ? ' disabled aria-busy="true"' : '') + '>' + (busy ? 'Working…' : 'Resume ' + stopped.length) + '</button> ' +
    '<button type="button" class="home-act" data-do="cancel-all"' + (busy ? ' disabled' : '') + '>Cancel</button></div>' + said;
}

// What was said about a row that has since left the page (an answered request does, at once).
function homeGone(d, ui) {
  var rows = d.sessions.concat(d.needs_you), here = {};
  rows.forEach(function(r) {
    here[homeKey('resume', r.id)] = true;
    ['send', 'answer'].forEach(function(k) { if (homeCan(r, k)) here[homeKey(k, r.id)] = true; });
  });
  return Object.keys((ui && ui.said) || {}).filter(function(k) { return k !== 'resume:all' && !here[k]; })
    .map(function(k) { return homeSaid(k, ui); }).join('');
}

function homeOpen(item, words) {
  if (item.session) return '<button type="button" class="home-act" onclick="openConversation(\'' + homeText(item.session) + '\')">' + words + '</button>';
  if (item.url) return '<a class="home-act" href="' + homeText(item.url) + '" target="_blank" rel="noopener">' + words + '</a>';
  if (item.command) return '<button class="home-act" data-copy="' + homeText(item.command) + '" onclick="homeCopy(this)" title="' + homeText(item.command) + '">Copy command</button>';
  return '';
}
function homeNeedHtml(item, now, ui) {
  var where = [item.project, homeAgo(item.at, now)].filter(Boolean).join(' · ');
  var act = item.kind === 'request' && !item.url
    && !item.session
    ? (item.from === 'cron:at_home'
        ? '<button class="home-act" onclick="openBackupsAt(\'bk-sec-waiting\')">Open Backups</button>'
        : '<button class="home-act" onclick="openMessage(' + Number(item.id) + ')">Open message</button>')
    : homeOpen(item, 'Open conversation');
  var title = '<span class="home-title">' + homeText(item.title) + '</span>';
  var body = item.kind === 'request' && item.text.length > item.title.length
    ? '<details data-key="' + homeText(item.id) + '"><summary>' + title + '</summary><div class="home-body">' + homeText(item.text) + '</div></details>'
    : title + (item.text ? '<div class="home-line">' + homeText(item.text) + '</div>' : '');
  return '<li class="home-need ' + item.kind + '"><span class="home-tag">' + homeText(item.label) + '</span>' +
    '<div class="home-main">' + body + '<div class="home-where">' + homeText(where) + '</div></div>' + act + homeButtons(item, ui) + homeExtras(item, ui, 'n') + '</li>';
}
function homeSessionHtml(s, now, ui) {
  return '<li class="home-session" id="home-job-' + homeText(s.id) + '"><span class="home-dot ' + s.state + '"></span><span class="home-name">' + homeText(s.name) + '</span>' +
    '<span class="home-state ' + s.state + '">' + HOME_STATE[s.state] + '</span>' +
    '<span class="home-line" title="' + homeText(s.line) + '">' + homeText(s.line) + '</span>' +
    '<span class="home-ago">' + homeAgo(s.at, now) + '</span>' + homeOpen(s, 'Open') +
    (s.object && homeLive(s) ? '<button class="home-act" onclick="homeOnMap(\'' + homeText(s.object) + '\')">On the map</button>' : '') +
    homeButtons(s, ui) + homeExtras(s, ui, 's') + '</li>';
}
function homeLive(s) { return s.state !== 'finished' && s.state !== 'stopped'; }
function homeByProject(rows) {
  var groups = new Map();
  rows.forEach(function(s) { if (!groups.has(s.project)) groups.set(s.project, []); groups.get(s.project).push(s); });
  return Array.from(groups).sort(function(a, b) { return b[1].length - a[1].length || (a[0] < b[0] ? -1 : 1); });
}
function homeHappenedHtml(rows) {
  if (!rows.length) return '<p class="home-quiet">Nothing was committed, decided or closed.</p>';
  return '<ul class="home-list">' + rows.map(function(r) {
    var parts = [r.commits && homeCount(r.commits, 'commit'), r.decisions && homeCount(r.decisions, 'decision'),
                 r.closed && homeCount(r.closed, 'thread closed', 'threads closed')].filter(Boolean);
    return '<li class="home-did"><span class="home-name">' + homeText(r.project) + '</span><span class="home-line">' + parts.join(', ') + '</span></li>';
  }).join('') + '</ul>';
}
// Agents with nobody running them, folded under the running ones. Starting costs usage, said once by the button.
function homeStartableHtml(d, now, ui) {
  if (d.startable === undefined) return '';
  if (d.startable === null) return '<p class="home-quiet warn">The agents that are not running could not be listed.</p>';
  if (!d.startable.length) return '';
  return '<details data-key="startable"><summary>' + homeCount(d.startable.length, 'agent') + ' not running</summary><ul class="home-list">' +
    d.startable.map(function(a) {
      var worked = a.last_worked ? 'Last worked <span title="' + homeText(new Date(a.last_worked).toLocaleString()) + '">' + homeText(homeAgo(a.last_worked, now)) + '</span>' : 'Has not worked yet';
      var key = homeKey('start', a.id), started = ui && ui.said[key] && ui.said[key].ok; // good news is dropped after a minute, by then it shows as running
      return '<li class="home-session"><span class="home-name">' + homeText(a.name) + '</span>' +
        '<span class="home-line">' + [a.project && homeText(a.project), worked].filter(Boolean).join(' · ') + '</span>' +
        (started ? '' : homeCompose('start', a.id, 'Start', 'First message (optional)', 'Start ' + a.name, ui, 'g',
          { optional: true, hint: 'Starting uses your usage.', busy: 'Starting…' })) +
        (started ? homeSaid(key, ui) : '') + '</li>';
    }).join('') + '</ul></details>';
}
function homeHtml(d, now, ui) {
  var live = d.sessions.filter(homeLive), ended = d.sessions.filter(function(s) { return !homeLive(s); });
  var n = d.needs_you.length, groups = homeByProject(live);
  var list = function(rows) { return '<ul class="home-list">' + rows.map(function(s) { return homeSessionHtml(s, now, ui); }).join('') + '</ul>'; };
  return '<div class="home">' +
    '<section><h2>' + (n ? homeCount(n, 'item needs you', 'items need you') : 'Nothing needs you') + '</h2>' + homeGone(d, ui) +
      (n ? '<ul class="home-list">' + d.needs_you.map(function(i) { return homeNeedHtml(i, now, ui); }).join('') + '</ul>' : '') +
      (d.older_requests ? '<p class="home-quiet">' + homeCount(d.older_requests, 'request') + ' older than three days in <a href="#" onclick="switchSurface(\'messages\');return false">Messages</a>.</p>' : '') +
    '</section>' +
    '<section><h2>' + homeCount(live.length, 'session') + ' running' + (groups.length > 1 ? ' in ' + groups.length + ' projects' : '') + '</h2>' +
      (d.unsure ? '<p class="home-quiet warn">Claude Code did not list its sessions, so these states are from their last saved status and may be out of date.</p>' : '') +
      homeResumeAll(d, ui) +
      groups.map(function(g) { return '<h3>' + homeText(g[0]) + '</h3>' + list(g[1]); }).join('') +
      homeStartableHtml(d, now, ui) +
      (ended.length ? '<details data-key="ended"><summary>' + homeCount(ended.length, 'session') + ' ended in the last day</summary>' + list(ended) + '</details>' : '') +
    '</section>' +
    '<section><h2>Since ' + homeSince(d.since, now) + '</h2>' + homeHappenedHtml(d.happened) +
      '<p class="home-quiet"><a href="#" onclick="switchSurface(\'browse\');return false">See what is new on the graph</a></p></section></div>';
}

// What counts as new is everything since the last visit. A visit lasts until Home has gone
// unopened for half an hour, so glancing away and back does not empty the list.
function homePeriod(saved, now) {
  var gap = 30 * 60000, day = 24 * 3600000;
  if (!saved || !saved.seen) return { since: now - day, seen: now };
  return { since: now - saved.seen > gap ? saved.seen : saved.since, seen: now };
}
function homeLook() {
  var saved = null;
  try { saved = JSON.parse(localStorage.getItem(HOME_LOOK_KEY)); } catch (e) { /* first visit */ }
  var look = homePeriod(saved, Date.now());
  try { localStorage.setItem(HOME_LOOK_KEY, JSON.stringify(look)); } catch (e) { /* private window */ }
  HOME_SINCE = look.since;
}
async function homeLoad() {
  // both reads at once, through the helper that survives a dropped network (netget.js): the second
  // used to wait for the first, and the first screen waited for both
  var get = typeof netFetch === 'function' ? netFetch : fetch, prevStartable = (typeof HOME_DATA !== 'undefined' && HOME_DATA && HOME_DATA.startable) || null;
  var startable = get('/home/startable').then(function(st) { return st.ok ? st.json() : null; }).catch(function() { return null; });
  var res = await get('/home?since=' + encodeURIComponent(new Date(HOME_SINCE || Date.now() - 864e5).toISOString()));
  if (!res.ok) throw new Error('error ' + res.status);
  HOME_DATA = await res.json();
  // agents that are not running: a failure here never takes Home down with it
  // the first screen never waits for it longer than a moment: it fills in, and the next read shows it
  var data = HOME_DATA; data.startable = prevStartable;
  var late = startable.then(function(st) { if (st && st.seats) data.startable = st.seats; else if (!st) data.startable = prevStartable; });
  await Promise.race([late, new Promise(function(done) { setTimeout(done, 400); })]);
  var badge = document.getElementById('home-count'), n = HOME_DATA.needs_you.length;
  HOME_READ = Date.now();
  if (badge) { badge.hidden = !n; badge.textContent = n; badge.title = homeCount(n, 'item needs you', 'items need you'); }
}
// Typed text is kept as it is typed, so a redraw (or a failed send) never loses it.
function homeTyped(e) {
  var t = e.target, f = t.closest && t.closest('.home form.home-form');
  if (f && t.matches('textarea.home-text')) HOME_UI.drafts[homeKey(f.dataset.do, f.dataset.id)] = t.value;
}
function homePaint(force) {
  var box = document.getElementById('result');
  // a click, a selection or typing in progress must not be redrawn from under the reader
  if (String(window.getSelection()) && box.contains(window.getSelection().anchorNode)) return;
  var typing = document.activeElement && document.activeElement.matches && document.activeElement.matches('textarea.home-text') && box.contains(document.activeElement);
  if (typing && !force) return;
  var html = homeHtml(HOME_DATA, Date.now(), HOME_UI);
  if (box.dataset.home === html && box.querySelector('.home')) return;
  var open = new Set(Array.from(box.querySelectorAll('details[open]')).map(function(e) { return e.dataset.key; }));
  var at = typing ? { id: document.activeElement.id, from: document.activeElement.selectionStart, to: document.activeElement.selectionEnd } : null;
  box.innerHTML = html; box.dataset.home = html;
  box.querySelectorAll('details').forEach(function(e) { e.open = open.has(e.dataset.key) || e.hasAttribute('open'); });
  var back = at && document.getElementById(at.id);
  if (back) { back.focus({ preventScroll: true }); try { back.setSelectionRange(at.from, at.to); } catch (e) { /* not a text box */ } }
}

// One POST. Never throws: whatever happens comes back as {ok, detail} so the page can show it.
async function homePost(path, body) {
  try {
    var res = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    var out = null;
    try { out = await res.json(); } catch (e) { /* not JSON */ }
    if (!out || typeof out !== 'object') return { ok: false, detail: 'The console answered with error ' + res.status + '.' };
    return res.ok ? out : { ...out, ok: false, detail: out.detail || 'The console answered with error ' + res.status + '.' };
  } catch (e) {
    return { ok: false, detail: 'Could not reach the console: ' + (e && e.message || e) + '.' };
  }
}
function homeDetail(v) { return typeof v === 'string' ? v : v == null ? '' : JSON.stringify(v); }
// Run one action. A key already in flight is ignored, so a double click or a second Enter sends once.
async function homeDo(key, path, body, names, onWorked) {
  if (HOME_UI.busy[key]) return;
  HOME_UI.busy[key] = true; delete HOME_UI.said[key];
  if (typeof document !== 'undefined' && ACTIVE_SURFACE === 'home' && HOME_DATA) homePaint(true);
  var out = await homePost(path, body), lines, ok, each;
  if (Array.isArray(out.results)) {
    lines = out.results.map(function(r, i) { return (names[r.id] || names[i] ? (names[r.id] || names[i]) + ': ' : '') + (homeDetail(r.detail) || (r.ok ? 'Done.' : 'Failed.')); });
    each = out.results.map(function(r) { return !!r.ok; });
    ok = out.results.length > 0 && out.results.every(function(r) { return r.ok; });
    if (!lines.length) { lines = [homeDetail(out.detail) || 'The console returned nothing.']; ok = false; }
  } else { ok = out.ok === true; lines = [homeDetail(out.detail) || (ok ? 'Done.' : 'Failed.')]; }
  delete HOME_UI.busy[key];
  var said = HOME_UI.said[key] = { ok: ok, lines: lines, each: each };
  // good news is dropped after a minute; a failure stays until the next try
  if (ok && typeof document !== 'undefined') setTimeout(function() { if (HOME_UI.said[key] === said) delete HOME_UI.said[key]; }, 60000);
  if (ok && onWorked) onWorked();
  if (typeof document !== 'undefined' && ACTIVE_SURFACE === 'home') {
    if (HOME_DATA) homePaint(true);
    homeLoad().then(function() { homePaint(true); }, function() { /* the next poll will say */ });
  }
  return said;
}
function homeClick(e) {
  var b = e.target.closest && e.target.closest('.home [data-do]');
  if (!b || b.tagName !== 'BUTTON' || b.type === 'submit') return;
  var what = b.dataset.do, id = b.dataset.id;
  if (what === 'resume') {
    var s = HOME_DATA && HOME_DATA.sessions.concat(HOME_DATA.needs_you).find(function(x) { return x.id === id; });
    homeDo(homeKey('resume', id), '/home/resume', { sessions: [id] }, { 0: s && s.name || '' });
  } else if (what === 'confirm-all') { HOME_UI.confirmAll = true; homePaint(true); }
  else if (what === 'cancel-all') { HOME_UI.confirmAll = false; homePaint(true); }
  else if (what === 'resume-all') {
    var all = homeStoppedAll(HOME_DATA), names = {};
    all.forEach(function(x) { names[x.id] = x.name; });
    homeDo('resume:all', '/home/resume', { sessions: all.map(function(x) { return x.id; }) }, names, function() { HOME_UI.confirmAll = false; });
  }
}
function homeSubmit(e) {
  var f = e.target.closest && e.target.closest('.home form.home-form');
  if (!f) return;
  e.preventDefault();
  var kind = f.dataset.do, id = f.dataset.id, key = homeKey(kind, id), text = f.elements.text.value;
  HOME_UI.drafts[key] = text;
  if (kind !== 'start' && !text.trim()) { HOME_UI.said[key] = { ok: false, lines: ['Write something first.'] }; homePaint(true); return; }
  homeDo(key, '/home/' + kind, kind === 'answer' ? { request: id, text: text } : kind === 'start' ? { seat: id, text: text.trim() || null } : { session: id, text: text }, {},
    function() { delete HOME_UI.drafts[key]; });
}
function homeKeys(e) {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && e.target.matches && e.target.matches('.home textarea.home-text')) {
    e.preventDefault();
    e.target.closest('form').requestSubmit ? e.target.closest('form').requestSubmit() : homeSubmit({ target: e.target, preventDefault: function() {} });
  }
}
async function homeTick() {
  if (document.hidden) return;
  if (ACTIVE_SURFACE !== 'home' && ACTIVE_SURFACE !== 'conversations' && Date.now() - HOME_READ < HOME_POLL_AWAY_MS) return;
  try {
    await homeLoad();
    if (ACTIVE_SURFACE === 'home') homePaint();
    talkFromHome();
  } catch (e) {
    if (ACTIVE_SURFACE === 'home' && !HOME_DATA) document.getElementById('result').innerHTML =
      '<div class="home"><h2>Home could not be loaded</h2><p class="home-quiet">' + homeText(e.message) + '. It will be tried again shortly.</p></div>';
  }
}
function homeStart() {
  if (HOME_TIMER) return;
  if (typeof netWake === 'function') netWake(function() { homeTick(); }); // focus and "online": read at once
  HOME_TIMER = setInterval(homeTick, HOME_POLL_MS);
  document.addEventListener('visibilitychange', homeTick);
  document.addEventListener('click', homeClick);
  document.addEventListener('submit', homeSubmit);
  document.addEventListener('keydown', homeKeys);
  document.addEventListener('input', homeTyped);
  if (ACTIVE_SURFACE !== 'home') homeTick();
}
// A row's link to its agent on the map, and (from space.js) the ring's link back to the row.
async function homeOnMap(object) {
  await switchSurface('browse');
  var space = window.OsirisSpace || (window.osirisMapStart && await window.osirisMapStart());
  if (space) space.showAgent(object);
}
function homeShowRow(job) {
  switchSurface('home').then(function() {
    var row = document.getElementById('home-job-' + job);
    if (row) { row.scrollIntoView({ block: 'center' }); row.classList.add('home-flash'); setTimeout(function() { row.classList.remove('home-flash'); }, 1600); }
  });
}
async function homeCopy(b) {
  try { await navigator.clipboard.writeText(b.dataset.copy); b.textContent = 'Copied'; } catch (e) { b.textContent = b.dataset.copy; }
}

// Agents needs none of the lists the graph loads first, so it does not wait for them.
// Once every script of the page has run (it uses all of them), not before the graph's lists.
if (typeof document !== 'undefined') {
  var homeFirstPage = function() {
    var first = firstSurface(), place = surfaceTarget(first);
    if (place && place.page === 'conversations') switchSurface(first);
    else markSurface(place ? place.page : first); // still loading, but say which page is coming
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', homeFirstPage); else homeFirstPage();
}

if (typeof module !== 'undefined' && module.exports) module.exports = { homeLook, homeText, homeCan, homeCount, homeSince, homeHtml, homePeriod, homeAgo, homeDo, homePost, HOME_UI };
