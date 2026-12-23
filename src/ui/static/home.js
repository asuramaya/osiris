/* Home: who is running, what is stopped until you act, and what happened since you last looked.
 * Read-only. The server side is src/orchestrator/home.py. */
const HOME_STATE = {
  working: 'Working', waiting: 'Waiting on you', idle: 'Idle', finished: 'Finished', stopped: 'Stopped',
};
const HOME_LOOK_KEY = 'osiris.home.look';
const HOME_POLL_MS = 8000, HOME_POLL_AWAY_MS = 32000; // on Home, and on any other page
let HOME_TIMER = null, HOME_READ = 0, HOME_DATA = null, HOME_SINCE = null;

function homeText(t) {
  return String(t == null ? '' : t).replace(/[&<>"']/g, function(c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
  });
}
function homeAgo(iso, now) {
  if (!iso) return '';
  var m = Math.max(0, Math.round((now - Date.parse(iso)) / 60000));
  return m < 1 ? 'now' : m < 60 ? m + ' min' : m < 1440 ? Math.floor(m / 60) + ' h' : Math.floor(m / 1440) + ' d';
}
// "Since 14:05", "Since yesterday 14:05", "Since Sunday 14:05"
function homeSince(iso, now) {
  var at = new Date(iso), days = Math.round((new Date(now).setHours(0, 0, 0, 0) - new Date(iso).setHours(0, 0, 0, 0)) / 864e5);
  var day = days === 0 ? '' : days === 1 ? 'yesterday ' : at.toLocaleDateString([], { weekday: 'long' }) + ' ';
  return day + at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}
function homeCount(n, one, many) { return n + ' ' + (n === 1 ? one : many || one + 's'); }

function homeOpen(item, words) {
  if (item.url) return '<a class="home-act" href="' + homeText(item.url) + '" target="_blank" rel="noopener">' + words + '</a>';
  if (item.command) return '<button class="home-act" data-copy="' + homeText(item.command) + '" onclick="homeCopy(this)" title="' + homeText(item.command) + '">Copy command</button>';
  return '';
}
function homeNeedHtml(item, now) {
  var where = [item.project, homeAgo(item.at, now)].filter(Boolean).join(' · ');
  var act = item.kind === 'request' && !item.url
    ? '<button class="home-act" onclick="switchSurface(\'mailbox\')">Open mailbox</button>' : homeOpen(item, 'Open session');
  var title = '<span class="home-title">' + homeText(item.title) + '</span>';
  var body = item.kind === 'request' && item.text.length > item.title.length
    ? '<details data-key="' + homeText(item.id) + '"><summary>' + title + '</summary><div class="home-body">' + homeText(item.text) + '</div></details>'
    : title + (item.text ? '<div class="home-line">' + homeText(item.text) + '</div>' : '');
  return '<li class="home-need ' + item.kind + '"><span class="home-tag">' + homeText(item.label) + '</span>' +
    '<div class="home-main">' + body + '<div class="home-where">' + homeText(where) + '</div></div>' + act + '</li>';
}
function homeSessionHtml(s, now) {
  return '<li class="home-session" id="home-job-' + homeText(s.id) + '"><span class="home-dot ' + s.state + '"></span><span class="home-name">' + homeText(s.name) + '</span>' +
    '<span class="home-state ' + s.state + '">' + HOME_STATE[s.state] + '</span>' +
    '<span class="home-line" title="' + homeText(s.line) + '">' + homeText(s.line) + '</span>' +
    '<span class="home-ago">' + homeAgo(s.at, now) + '</span>' + homeOpen(s, 'Open') +
    (s.object && homeLive(s) ? '<button class="home-act" onclick="homeOnMap(\'' + homeText(s.object) + '\')">On the map</button>' : '') + '</li>';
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
function homeHtml(d, now) {
  var live = d.sessions.filter(homeLive), ended = d.sessions.filter(function(s) { return !homeLive(s); });
  var n = d.needs_you.length, groups = homeByProject(live);
  var list = function(rows) { return '<ul class="home-list">' + rows.map(function(s) { return homeSessionHtml(s, now); }).join('') + '</ul>'; };
  return '<div class="home">' +
    '<section><h2>' + (n ? homeCount(n, 'thing needs you', 'things need you') : 'Nothing needs you') + '</h2>' +
      (n ? '<ul class="home-list">' + d.needs_you.map(function(i) { return homeNeedHtml(i, now); }).join('') + '</ul>' : '') +
      (d.older_requests ? '<p class="home-quiet">' + homeCount(d.older_requests, 'request') + ' older than three days in the <a href="#" onclick="switchSurface(\'mailbox\');return false">mailbox</a>.</p>' : '') +
    '</section>' +
    '<section><h2>' + homeCount(live.length, 'session') + ' running' + (groups.length > 1 ? ' in ' + groups.length + ' projects' : '') + '</h2>' +
      (d.unsure ? '<p class="home-quiet warn">Claude Code did not list its sessions, so these states are from their last saved status and may be out of date.</p>' : '') +
      groups.map(function(g) { return '<h3>' + homeText(g[0]) + '</h3>' + list(g[1]); }).join('') +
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
  var res = await fetch('/home?since=' + encodeURIComponent(new Date(HOME_SINCE || Date.now() - 864e5).toISOString()));
  if (!res.ok) throw new Error('error ' + res.status);
  HOME_DATA = await res.json();
  var badge = document.getElementById('home-count'), n = HOME_DATA.needs_you.length;
  HOME_READ = Date.now();
  // the footer says the same thing Home does, from the same answer, so the two cannot disagree
  var foot = document.getElementById('fleet-pulse'), live = HOME_DATA.sessions.filter(homeLive).length;
  if (foot) foot.textContent = homeCount(live, 'session') + ' running' + (n ? ' · ' + homeCount(n, 'thing needs you', 'things need you') : '');
  if (badge) { badge.hidden = !n; badge.textContent = n; badge.title = homeCount(n, 'thing needs you', 'things need you'); }
}
function homePaint() {
  var box = document.getElementById('result');
  // a click or a selection in progress must not be redrawn from under the reader
  if (String(window.getSelection()) && box.contains(window.getSelection().anchorNode)) return;
  var html = homeHtml(HOME_DATA, Date.now());
  if (box.dataset.home === html && box.querySelector('.home')) return;
  var open = new Set(Array.from(box.querySelectorAll('details[open]')).map(function(e) { return e.dataset.key; }));
  box.innerHTML = html; box.dataset.home = html;
  box.querySelectorAll('details').forEach(function(e) { e.open = open.has(e.dataset.key); });
}
async function homeTick() {
  if (document.hidden) return;
  if (ACTIVE_SURFACE !== 'home' && Date.now() - HOME_READ < HOME_POLL_AWAY_MS) return;
  try {
    await homeLoad();
    if (ACTIVE_SURFACE === 'home') homePaint();
  } catch (e) {
    if (ACTIVE_SURFACE === 'home' && !HOME_DATA) document.getElementById('result').innerHTML =
      '<div class="home"><h2>Home could not be loaded</h2><p class="home-quiet">' + homeText(e.message) + '. It will be tried again shortly.</p></div>';
  }
}
function homeStart() {
  if (HOME_TIMER) return;
  HOME_TIMER = setInterval(homeTick, HOME_POLL_MS);
  document.addEventListener('visibilitychange', homeTick);
  if (ACTIVE_SURFACE !== 'home') homeTick();
}
async function renderHome() {
  showPanel(); homeLook();
  document.getElementById('result').innerHTML = HOME_DATA ? '' : '<div class="home"><p class="home-quiet">Loading…</p></div>';
  if (HOME_DATA) homePaint();
  await homeTick();
}
// A row's link to its agent on the map, and (from space.js) the ring's link back to the row.
async function homeOnMap(object) {
  await switchSurface('browse');
  var space = window.OsirisSpace || (window.__spaceReady && await window.__spaceReady);
  if (space) space.focusObject(object);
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

// Home needs none of the lists the graph loads first, so it does not wait for them.
if (typeof document !== 'undefined') {
  if (firstSurface() === 'home') switchSurface('home');
  else markSurface(firstSurface()); // still loading, but say which page is coming
}

if (typeof module !== 'undefined' && module.exports) module.exports = { homeHtml, homePeriod, homeAgo };
