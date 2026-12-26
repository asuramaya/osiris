/* The first day: an install with no seats. The Agents page has no running session to open, yet programs
 * worked here. The list names each program that wrote something (with the project and how long ago); the
 * middle shows what it wrote: the open handoff first, then open promises, then decisions, each with which
 * program and model wrote it. A row opens in place to its full words, its reason and what it replaced.
 * On a phone the programs are a filter above the records. Empty, it says in two sentences what to do and
 * gives the line that connects each program. Reads GET /first-day; on a large installation that answers
 * {small: false} and nothing here draws anything. Either answer says in no_map why an install cannot draw the map. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText } = require('./home.js');
}
const FIRSTDAY = { data: null, stamp: null, quiet: false, pick: null, open: null, items: {}, tab: 0, loaded: 0, busy: false };

const FIRSTDAY_NO_COPY = 'Could not copy. Select the line and copy it by hand.';
// true when the text reached the clipboard, by the clipboard or else by selecting it; false says so honestly
function firstdayCopy(text, clipboard, bySelection) {
  if (clipboard && clipboard.writeText) return clipboard.writeText(text).then(function() { return true; }, function() { return !!bySelection(); });
  return Promise.resolve(!!bySelection());
}
function firstdayAgo(iso) {
  var t = Date.parse(iso); if (isNaN(t)) return '';
  var s = Math.max(0, Math.round(((typeof netNow === 'function' ? netNow() : Date.now()) - t) / 1000));
  if (s < 60) return 'now';
  if (s < 3600) return Math.floor(s / 60) + ' min ago';
  if (s < 86400) return Math.floor(s / 3600) + ' h ago';
  return Math.floor(s / 86400) + ' d ago';
}
function firstdayNoMap() { return (FIRSTDAY.data && FIRSTDAY.data.no_map) || ''; }
function firstdayOn() { return !!(FIRSTDAY.data && FIRSTDAY.data.small); }
function firstdayWho(e) { return e.program + (e.model ? ', ' + e.model : ''); }
// nothing picked and nothing open: the column on the right would be empty, so it is not there
function firstdayHidesDetails() {
  return firstdayOn() && !FIRSTDAY.open && typeof TALK !== 'undefined' && !TALK.job && !TALK.project && !TALK.sub;
}

// the left list (a wide page) and the filter above the records (a phone): one row per program, newest first
function firstdayProgramsHtml(cls) {
  var d = FIRSTDAY.data; if (!firstdayOn() || !d.programs.length) return '';
  return d.programs.map(function(p) {
    var on = FIRSTDAY.pick === String(p.agent);
    return '<button type="button" class="' + cls + '" data-first="' + homeText(String(p.agent)) + '" aria-pressed="' + on + '"' + (on ? ' aria-current="true"' : '') + '><span>' + homeText(p.program) + ', ' + homeText(firstdayAgo(p.at)) + (p.project ? ' \u00B7 ' + homeText(p.project) : '') + '</span></button>';
  }).join('');
}
function firstdayListHtml() {
  var rows = firstdayProgramsHtml('crew-name firstday-prog');
  return rows ? '<p class="crew-say">Worked here</p>' + rows : '';
}
function firstdayRowHtml(e, mark) {
  var on = FIRSTDAY.open === e.uuid;
  var line = firstdayWho(e) + ' \u00B7 ' + firstdayAgo(e.at) + (e.picked_up ? ' \u00B7 picked up by ' + e.picked_up : '');
  if (e.replaced_by) line += ' \u00B7 replaced by \u201C' + e.replaced_by + '\u201D';
  return '<li class="dr' + (on ? ' on' : '') + (e.replaced_by ? ' firstday-old' : '') + '"><button type="button" class="dr-open" data-first-open="' + homeText(e.uuid) + '" aria-expanded="' + on + '"><span class="dr-mark" aria-hidden="true">' + mark + '</span>' +
    '<span class="dr-title" style="white-space:normal">' + homeText(e.summary) + '<small class="dr-cmd" style="display:block">' + homeText(line) + '</small></span></button></li>';
}
// the history of one record, in words, in the panel the Map and a search hit already use (osiris.js showObject calls this)
function firstdayDate(iso) {
  var d = new Date(iso); if (isNaN(d.getTime())) return '';
  return d.toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}
function firstdayHistoryHtml(it) {
  if (!it || it.error) return '';
  var line = function(label, body) { return body ? '<p class="firstday-hist"><b>' + label + '</b> ' + body + '</p>' : ''; };
  var go = function(list) { return (list || []).map(function(x) { return '<button type="button" class="firstday-go" data-first-go="' + homeText(x.uuid) + '">' + homeText(x.summary) + '</button>'; }).join(' '); };
  var who = homeText((it.program || '') + (it.model ? ', ' + it.model : '')) + (it.at ? ', ' + homeText(firstdayDate(it.at)) : '');
  // the panel already shows the reason and what it rests on: this adds who, when, and what came before and after
  // a record read in from a file was not written by a program here: the file only CLAIMS a writer
  var written = it.from_file
    ? line('Came from a file', 'read in' + (it.from_file.at ? ' ' + homeText(firstdayDate(it.from_file.at)) : '') + '; the file names ' + homeText(it.from_file.claimed_by || 'no one') + ' as the writer')
    : line('Written by', who);
  var out = written + line('Replaces', go(it.replaced)) + line('Replaced by', go(it.replaced_by));
  if (it.kept) {
    out += line('Kept', homeText(it.kept.how || 'closed') + (it.kept.at ? ', ' + homeText(firstdayDate(it.kept.at)) : ''));
    out += line('Evidence', [it.kept.evidence_text ? homeText(it.kept.evidence_text) : '', go(it.kept.evidence)].filter(Boolean).join(' '));
  }
  if (it.picked_up) out += line('Picked up by', homeText(it.picked_up.by || '') + (it.picked_up.at ? ', ' + homeText(firstdayDate(it.picked_up.at)) : ''));
  return out ? '<section class="dp-body dp-history">' + out + '</section>' : '';
}
function firstdayHistory(container, o, pick, stale) {
  if (!firstdayOn() || !(o.type === 'Decision' || o.type === 'Thread') || typeof fetch !== 'function') return;
  fetch('/first-day/item?ref=' + encodeURIComponent(o.id)).then(function(r) { return r.json(); }).then(function(it) {
    if (stale()) return;
    var html = firstdayHistoryHtml(it), head = container.querySelector('.dp-head');
    if (!html || !head) return;
    head.insertAdjacentHTML('afterend', html);
    container.querySelectorAll('[data-first-go]').forEach(function(b) { b.onclick = function() { pick(b.dataset.firstGo); }; });
  }).catch(function() { /* the panel stays as it was */ });
}
// opening a row shows the record in the right column
function firstdayOpenPanel() {
  var host = typeof document !== 'undefined' ? document.getElementById('det-host') : null;
  if (!host || !FIRSTDAY.open || typeof Osiris === 'undefined' || !Osiris.showObject) return;
  Osiris.showObject(host, FIRSTDAY.open, { onPick: function(id) { FIRSTDAY.open = id; firstdayPaint(); } });
  // on a phone the record is the Details view of the page: go there, the Chat tab comes back
  var tab = document.querySelector('[data-det-tab="details"]');
  if (tab && window.matchMedia && matchMedia('(max-width: 720px)').matches && tab.getAttribute('aria-selected') !== 'true') tab.click();
}
function firstdayGroupHtml(name, rows, mark, more, note) {
  if (!rows.length && !note) return '';
  return '<section class="dg"><h3 class="dg-h"><span class="dg-name">' + name + '</span><span class="dg-n">' + (rows.length + (more || 0)) + '</span></h3><ul class="dr-list">' +
    rows.map(function(e) { return firstdayRowHtml(e, mark); }).join('') + '</ul>' +
    (note ? '<p class="home-quiet dg-sub">' + note + '.</p>' : '') + (more ? '<p class="home-quiet dg-sub">' + more + ' more, older than these. Pick a program to see only what it wrote.</p>' : '') + '</section>';
}
// said once, in one line, until a backup exists
function firstdayBackupHtml() {
  var b = FIRSTDAY.data && FIRSTDAY.data.backup;
  if (!b || !b.show) return '';
  return '<p class="home-quiet">Nothing is backed up yet. To back it up, run <code class="firstday-line">' + homeText(b.command) + '</code></p>';
}
// the line that connects each program, from the place setup takes them, one tab each
function firstdayConnectHtml() {
  var lines = FIRSTDAY.data.connect || [], at = Math.min(FIRSTDAY.tab, Math.max(lines.length - 1, 0)), c = lines[at]; if (!c) return '';
  return '<div class="firstday-tabs" role="tablist" aria-label="Which program">' + lines.map(function(l, i) {
    return '<button type="button" role="tab" class="home-act" data-first-tab="' + i + '" aria-selected="' + (i === at) + '"' + (i === at ? ' aria-current="true"' : '') + '>' + homeText(l.program) + '</button>';
  }).join(' ') + '</div><p class="home-quiet">' + homeText(c.where) + '</p><pre class="firstday-line">' + homeText(c.text) + '</pre><p><button type="button" class="home-act" data-first-copy>Copy</button></p>';
}
function firstdayPanelHtml() {
  if (!firstdayOn()) return '';
  var low = FIRSTDAY.data && FIRSTDAY.data.disk;   // the disk is nearly full: said before anything else
  return '<div class="firstday-panel">' + (low ? '<p class="home-result bad" role="alert">' + homeText(low) + '</p>' : '') + firstdayInnerHtml() + '</div>';
}
function firstdayInnerHtml() {
  var d = FIRSTDAY.data;
  var any = d.handoffs.length || d.promises.length || d.decisions.length;
  if (!any && !FIRSTDAY.pick) {
    return '<div class="firstday-empty"><p class="home-quiet">Nothing has been written here yet. Connect a program, then start it in a project folder and say:</p><p class="firstday-say">' + homeText(d.first_sentence || '') + '</p>' + firstdayConnectHtml() + '</div>';
  }
  var chips = d.programs.length ? '<div class="firstday-chips" role="group" aria-label="Which program">' + firstdayProgramsHtml('home-act firstday-chip') + '</div>' : '';
  return chips + firstdayBackupHtml() + firstdayGroupHtml('Handoff', d.handoffs, '\u2192', (d.more || {}).handoffs) + firstdayGroupHtml('Open promises', d.promises, '\u2026', (d.more || {}).promises, d.kept ? d.kept + ' more kept, so ' + (d.promises.length + ((d.more || {}).promises || 0) + d.kept) + ' in all' : '') + firstdayGroupHtml('Decisions', d.decisions, '\u25CF', (d.more || {}).decisions);
}
// true once the answer is in (the first read may still be on its way when a page is opened)
function firstdayReady() { return FIRSTDAY.data ? Promise.resolve(true) : firstdayLoad().then(function() { return !!FIRSTDAY.data; }); }
// Backups on an install with no seats: where the records are, the last copy, the one command, and the key that is not in a copy
function firstdayBackupsHtml() {
  var b = (FIRSTDAY.data && FIRSTDAY.data.backup) || {};
  var last = b.exists ? 'The last copy was made ' + firstdayAgo(b.at) + '.' : 'No copy has been made yet.';
  var cmd = b.command || './osiris setup --backup';
  return '<div class="bk-page"><h2 class="bk-title">Backups</h2><p>Your records are kept in this install\u2019s database. ' + last + '</p>' +
    '<p>To make a copy, run <code class="firstday-line">' + homeText(cmd) + '</code> in a terminal.</p>' +
    '<p class="home-quiet">A copy does not hold the encryption key (~/.config/osiris/soul.key). Keep that somewhere else too.</p></div>';
}
function firstdayLoad() {
  if (typeof fetch !== 'function') return Promise.resolve();
  if (FIRSTDAY.busy) return FIRSTDAY.wait;                      // the answer that is on its way
  FIRSTDAY.busy = true;
  var q = [FIRSTDAY.pick ? 'agent=' + encodeURIComponent(FIRSTDAY.pick) : '', FIRSTDAY.stamp && FIRSTDAY.data ? 'stamp=' + encodeURIComponent(FIRSTDAY.stamp) : ''].filter(Boolean).join('&');
  return FIRSTDAY.wait = fetch('/first-day' + (q ? '?' + q : '')).then(function(r) { return r.ok ? r.json() : null; }).then(function(d) {
    FIRSTDAY.busy = false; if (!d) return;
    if (d.unchanged) return;                                    // nothing was written since: keep the page as it is
    if (d.small === false) { FIRSTDAY.quiet = true; FIRSTDAY.data = d; return; }   // a large installation: never ask again
    FIRSTDAY.stamp = d.stamp || null;
    var was = JSON.stringify(FIRSTDAY.data); FIRSTDAY.data = d; FIRSTDAY.loaded = Date.now();
    if (JSON.stringify(d) !== was) {
      if (d.small && typeof syncSpaceTypeFilter === 'function') syncSpaceTypeFilter();   // the map leaves the type definitions out
      firstdayPaint();
      if (typeof chinRead === 'function') chinRead();   // the strip counts the programs from the same records: read it again when they change
    }
  }).catch(function() { FIRSTDAY.busy = false; });
}
function firstdayPaint() {
  if (typeof talkPaintFrame === 'function' && typeof TALK !== 'undefined') { TALK.listed = null; talkPaintFrame(); }
  var body = typeof talkEl === 'function' ? talkEl('talk-body') : null;
  if (firstdayOn() && typeof talkPicking === 'function' && !TALK.job && !TALK.project && !TALK.sub) talkPicking(false);   // a phone opens on the records, the programs are the filter above them
  if (body && (body.querySelector('.firstday-panel') || /Pick a session/.test(body.textContent)) && !TALK.job && !TALK.project) {
    var top = body.scrollTop; body.innerHTML = firstdayPanelHtml(); body.scrollTop = top;
  }
  if (FIRSTDAY.open) firstdayOpenPanel();
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', function(ev) {
    var t = ev.target; if (!t.closest) return;
    var b = t.closest('[data-first]'), c = t.closest('[data-first-copy]'), tab = t.closest('[data-first-tab]'), row = t.closest('[data-first-open]');
    if (c && FIRSTDAY.data) {
      var line = (FIRSTDAY.data.connect || [])[FIRSTDAY.tab], text = line ? line.text : '';
      var said = function(ok) { c.textContent = ok ? 'Copied' : FIRSTDAY_NO_COPY; };
      var bySelection = function() {   // a page that may not use the clipboard: select the line itself
        var pre = document.querySelector('pre.firstday-line');
        if (!(pre && window.getSelection && document.createRange)) return false;
        var r = document.createRange(); r.selectNodeContents(pre); var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r);
        try { return !!document.execCommand('copy'); } catch (e) { return false; }
      };
      firstdayCopy(text, navigator.clipboard, bySelection).then(said);
      return;
    }
    if (tab) { FIRSTDAY.tab = Number(tab.dataset.firstTab) || 0; firstdayPaint(); return; }
    if (row) {
      var id = row.dataset.firstOpen; FIRSTDAY.open = FIRSTDAY.open === id ? null : id; firstdayPaint();
      return;
    }
    if (!b) return;
    FIRSTDAY.pick = FIRSTDAY.pick === b.dataset.first ? null : b.dataset.first;
    FIRSTDAY.open = null; FIRSTDAY.data = null; FIRSTDAY.stamp = null; firstdayLoad();
  });
  // a first record shows itself: while nothing is written the page asks every few seconds
  // (once records exist the page is not waiting for a first one: every 8 s is then soon enough, and half the asks)
  (function firstdayTick() {
    if (!document.hidden && !FIRSTDAY.quiet) { firstdayLoad(); firstdayRelabel(); }
    var d = FIRSTDAY.data, some = d && ['handoffs', 'promises', 'decisions'].some(function(k) { return (d[k] || []).length; });
    setTimeout(firstdayTick, some ? 8000 : 4000);
  })();
  setTimeout(firstdayLoad, 1000);
}
// the map's agent nodes carry a short id; on this page an agent is its program and project, a thread is a promise
function firstdayLabelFor(type, label) {
  if (!firstdayOn() || typeof label !== 'string') return label;
  if (type === 'Thread' && /^Thread /.test(label)) return label.replace(/^Thread /, 'Promise ');
  if (type === 'Agent') {
    var p = (FIRSTDAY.data.programs || []).find(function(x) { return String(x.agent).replace('agent:', '').indexOf(label) === 0; });
    if (p) return p.program + (p.project ? ', ' + p.project : '');
  }
  return label;
}
function firstdayRelabel() {
  var sp = typeof window !== 'undefined' ? window.OsirisSpace : null;
  if (!firstdayOn() || !sp || !sp.idToNode || !sp.relabel) return;
  var changed = false;
  sp.idToNode.forEach(function(nd) {
    var want = firstdayLabelFor(nd.type, nd.label);
    if (want !== nd.label) { nd.label = want; changed = true; }
  });
  if (changed) sp.relabel();
}
if (typeof module !== 'undefined') module.exports = { firstdayHistoryHtml, firstdayCopy, FIRSTDAY_NO_COPY, firstdayBackupsHtml, firstdayPanelHtml, firstdayListHtml, FIRSTDAY };
