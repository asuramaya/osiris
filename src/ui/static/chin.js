/* The chin: a thin bar along the bottom of every page. What is working, what needs you, what is
 * unread, how much of the plan is used, whether the last backup is fresh, and a way to Settings.
 * It fits its own width: words shrink first, then the least important items move into the "more"
 * sheet, which says everything in full words and is where the bar is customised. A problem (a
 * service not running, a late backup, a plan nearly used up) is never moved or hidden.
 * Data: GET /global, or a stand-in built from /home, /agents/status and /messages until it exists.
 * Short messages (setStatus in console.js) show above the bar for a few seconds. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, pctWords, pctLevel } = require('./home.js');
}
const CHIN_SETTING = 'console.chin';
const CHIN_POLL_MS = 15000, CHIN_SAY_MS = 9000, CHIN_PLAN_WARN = 90;
// rank: 1 is kept longest when the bar is too narrow. go: the page it opens, or 'sheet'.
const CHIN_ITEMS = [
  { key: 'agents', label: 'Agents working and idle', glyph: '\u25B6', rank: 2, go: 'conversations', open: 'Agents' },
  { key: 'needs', label: 'What is for you', glyph: '\u2691', rank: 1, go: 'needs', open: 'what is for you' },
  { key: 'unread', label: 'Unread messages', glyph: '\u2709', sign: 'messages', rank: 3, go: 'mail', open: 'Mail' },
  { key: 'plan', label: 'Claude plan used', glyph: '\u25D0', rank: 4, go: 'sheet', open: 'the details' },
  { key: 'backup', label: 'Last backup', glyph: '\u26C1', sign: 'backups', rank: 5, go: 'backups', open: 'Backups' },
  { key: 'settings', label: 'Settings', glyph: '\u2699', sign: 'settings', rank: 6, go: 'settings', open: 'Settings' },
];
const CHIN_ORDER = CHIN_ITEMS.map(function(i) { return i.key; });
const CHIN_SIZES = [['auto', 'Automatic'], ['icons', 'Icons'], ['words', 'Words']];
const CHIN = { data: null, standIn: false, prefs: null, sheet: false, plan: null, width: 0, sayTimer: 0, reading: false, saved: false };

// ── Words ───────────────────────────────────────────────────────────────────
function chinCount(n, one, many) { return n + ' ' + (n === 1 ? one : many); }
function chinItem(key) { return CHIN_ITEMS.filter(function(i) { return i.key === key; })[0]; }

// What was kept on this computer, made safe to use: unknown items dropped, missing ones added at
// the end in their usual order, a size that is not one of the three read as automatic.
function chinPrefs(raw) {
  var r = raw && typeof raw === 'object' ? raw : {}, order = [], seen = {};
  (Array.isArray(r.order) ? r.order : []).forEach(function(k) { if (chinItem(k) && !seen[k]) { seen[k] = 1; order.push(k); } });
  CHIN_ORDER.forEach(function(k) { if (!seen[k]) order.push(k); });
  var off = (Array.isArray(r.off) ? r.off : []).filter(function(k, i, a) { return chinItem(k) && a.indexOf(k) === i; });
  return { order: order, off: off, size: ['icons', 'words'].indexOf(r.size) >= 0 ? r.size : 'auto' };
}

// "2 hours ago", from an ISO time.
function chinAge(iso, now) {
  var t = Date.parse(iso || ''); if (isNaN(t)) return '';
  var s = Math.max(0, Math.round(((now || Date.now()) - t) / 1000));
  if (s < 90) return 'just now';
  var m = Math.round(s / 60); if (m < 90) return m + ' min ago';
  var h = Math.round(m / 60); if (h < 48) return h + (h === 1 ? ' hour ago' : ' hours ago');
  var d = Math.round(h / 24); return d + ' days ago';
}
function chinIn(iso, now) {
  var t = Date.parse(iso || ''); if (isNaN(t)) return '';
  var m = Math.round((t - (now || Date.now())) / 60000);
  if (m <= 0) return 'now';
  if (m < 90) return 'in ' + m + ' min';
  var h = Math.round(m / 60); if (h < 48) return 'in ' + h + (h === 1 ? ' hour' : ' hours');
  return 'in ' + Math.round(h / 24) + ' days';
}
function chinClock(iso) {
  var t = new Date(iso); if (isNaN(t.getTime())) return '';
  return t.toLocaleString(undefined, { weekday: 'short', hour: 'numeric', minute: '2-digit' });
}

// What is known, by item, from one answer. A part that could not be read is `null` and said so
// (never a zero). `data.unreadable` names what the server could not read just now.
function chinFacts(data, now) {
  var d = data || {}, bad = Array.isArray(d.unreadable) ? d.unreadable : [];
  var num = function(k) { return typeof d[k] === 'number' && bad.indexOf(k) < 0 ? d[k] : null; };
  var plan = d.plan && typeof d.plan === 'object' && bad.indexOf('plan') < 0 ? d.plan : null;
  var backup = d.backup && typeof d.backup === 'object' && bad.indexOf('backup') < 0 ? d.backup : null;
  var working = num('working'), idle = num('idle');
  return {
    // an install with no seats counts the programs that wrote lately, from the graph; Claude Code's own list knows only Claude Code
    agents: typeof d.programs_recent === 'number' ? { programs: d.programs_recent } : working == null && idle == null ? null : { working: working || 0, idle: idle || 0, partial: working == null || idle == null },
    needs: num('needs_you') == null ? null : { n: d.needs_you },
    unread: num('unread') == null ? null : { n: d.unread },
    plan: plan && (typeof plan.five_hour === 'number' || typeof plan.seven_day === 'number') ? plan : null,
    offload: d.offload && typeof d.offload === 'object' && bad.indexOf('offload') < 0 ? { at: d.offload.last_ok || null, age: chinAge(d.offload.last_ok, now), detail: String(d.offload.detail || '') } : null,
    backup: backup ? { at: backup.last_ok || null, late: !!backup.late, detail: String(backup.detail || ''), age: chinAge(backup.last_ok, now) } : null,
    settings: {},
  };
}

// The three sizes of each item's text, and its full sentence for people who hear it read.
function chinForms(key, f) {
  var gone = function(what) { return { words: what + ': could not be read', short: what + ': ?', icons: '?', say: what + ' could not be read just now.' }; };
  if (key === 'settings') return { words: 'Settings', short: 'Settings', icons: '', say: 'Settings.' };
  if (key === 'agents') {
    if (!f.agents) return gone('Agents');
    if (f.agents.programs != null) {
      var n = f.agents.programs, words = n === 1 ? '1 agent, last 10 min' : n + ' agents, last 10 min';
      return { words: words, short: n + (n === 1 ? ' agent' : ' agents'), icons: String(n), say: chinCount(n, 'agent has', 'agents have') + ' written in the last 10 minutes.' };
    }
    var w = f.agents.working, i = f.agents.idle;
    return { words: w + ' working, ' + i + ' idle', short: w + ' working', icons: String(w),
      say: chinCount(w, 'agent is', 'agents are') + ' working and ' + i + (i === 1 ? ' is' : ' are') + ' idle.' };
  }
  if (key === 'needs') {
    if (!f.needs) return gone('For you');
    var n = f.needs.n;
    var words = n === 0 ? 'Nothing for you' : n + ' for you';
    return { words: words, short: words, icons: String(n), say: (n === 0 ? 'Nothing is for you.' : n === 1 ? '1 thing is for you.' : n + ' things are for you.') };
  }
  if (key === 'unread') {
    if (!f.unread) return gone('Unread');
    var u = f.unread.n;
    return { words: u + ' unread', short: u + ' unread', icons: String(u), say: chinCount(u, 'message is', 'messages are') + ' unread.' };
  }
  if (key === 'plan') {
    if (!f.plan) return gone('Plan');
    var a = f.plan.five_hour, b = f.plan.seven_day, hi = Math.max(a == null ? 0 : a, b == null ? 0 : b);
    var parts = [a != null ? '5h ' + a + '%' : '', b != null ? '7d ' + b + '%' : ''].filter(Boolean).join(', ');
    return { words: 'Plan ' + parts, short: 'Plan ' + hi + '%', icons: hi + '%',
      say: 'Plan used: ' + [a != null ? a + ' percent of the 5 hour allowance' : '', b != null ? b + ' percent of the 7 day allowance' : ''].filter(Boolean).join(' and ') + '.' };
  }
  if (key === 'backup') {
    if (!f.backup) return gone('Backup');
    var age = f.backup.at ? f.backup.age : '';
    return { words: age ? 'Backup ' + age : 'No backup yet', short: age ? 'Backup ' + age.replace(' ago', '') : 'No backup', icons: age ? age.replace(' ago', '').replace(' hours', 'h').replace(' hour', 'h').replace(' min', 'm').replace(' days', 'd') : '\u2013',
      say: age ? 'The last good backup was ' + age + '.' : 'There is no good backup yet.' };
  }
  return { words: '', short: '', icons: '', say: '' };
}

// Things that must be seen at any width. The server names some (a service not running, a late
// backup); a nearly used-up plan is read from the numbers here.
function chinProblems(data, now) {
  var d = data || {}, out = [], seen = {};
  var add = function(key, words) { if (words && !seen[key]) { seen[key] = 1; out.push({ key: key, words: String(words) }); } };
  (Array.isArray(d.problems) ? d.problems : []).forEach(function(p) { if (p && p.words) add(p.key || p.words, p.words); });
  var bad = Array.isArray(d.unreadable) ? d.unreadable : [];
  if (d.backup && bad.indexOf('backup') < 0 && d.backup.late) add('backup:late', d.backup.detail || 'The last backup is late.');
  // the last copy off this computer, same fields as `backup`
  if (d.offload && bad.indexOf('offload') < 0 && d.offload.late) add('offload:late', d.offload.detail || 'The last copy off this computer is late.');
  if (d.plan && bad.indexOf('plan') < 0) {
    var a = d.plan.five_hour, b = d.plan.seven_day;
    if (typeof a === 'number' && a >= CHIN_PLAN_WARN) add('plan:five', 'The Claude plan is ' + a + '% used for the last 5 hours.' + (d.plan.five_hour_resets ? ' It resets ' + chinIn(d.plan.five_hour_resets, now) + '.' : ''));
    if (typeof b === 'number' && b >= CHIN_PLAN_WARN) add('plan:seven', 'The Claude plan is ' + b + '% used for the last 7 days.' + (d.plan.seven_day_resets ? ' It resets ' + chinIn(d.plan.seven_day_resets, now) + '.' : ''));
  }
  return out;
}

// ── Fitting the bar ─────────────────────────────────────────────────────────
// Decides what is shown at this width. Words shrink first (words, then short, then icons); only
// then do the least important items move into the sheet. Problems are outside this: they always
// keep their words, first. `measure(text)` gives a text's width in px; `avail` is the room for
// items once the "more" button and the problems have taken theirs.
function chinFit(keys, forms, size, avail, measure, minTarget) {
  var modes = size === 'icons' ? ['icons'] : size === 'words' ? ['words'] : ['words', 'short', 'icons'];
  var width = function(k, m) { var t = forms[k][m]; return Math.max((t ? measure(t) + 26 : 0) + (m === 'icons' ? 22 : 18), minTarget || 0); };
  var total = function(list, m) { return list.reduce(function(s, k) { return s + width(k, m) + 4; }, 0); };
  for (var i = 0; i < modes.length; i++) if (total(keys, modes[i]) <= avail) return { mode: modes[i], shown: keys.slice(), more: [] };
  var mode = modes[modes.length - 1], shown = keys.slice(), more = [];
  var rank = function(k) { return chinItem(k).rank; };
  while (shown.length && total(shown, mode) > avail) {
    var drop = shown.reduce(function(w, k) { return rank(k) > rank(w) ? k : w; }, shown[0]);
    shown.splice(shown.indexOf(drop), 1); more.unshift(drop);
  }
  return { mode: mode, shown: shown, more: more };
}

// The whole picture for one answer at one width.
// `hide`: items the bar leaves out at this size whatever was chosen (they stay in the "more" sheet).
function chinModel(data, prefs, avail, measure, now, minTarget, hide) {
  var p = chinPrefs(prefs), f = chinFacts(data, now), forms = {}, keys = [];
  hide = hide || [];
  CHIN_ITEMS.forEach(function(i) { forms[i.key] = chinForms(i.key, f); });
  var problems = chinProblems(data, now);
  var absent = data && Array.isArray(data.absent) ? data.absent : [];   // never set up here: not an error, not shown
  p.order.forEach(function(k) { if (p.off.indexOf(k) < 0 && hide.indexOf(k) < 0 && absent.indexOf(k) < 0) keys.push(k); });
  // Problems keep every word. Side by side when they fit with room to spare; otherwise each gets
  // its own line above the items, so the words never shrink and the items keep their room.
  var need = problems.reduce(function(s, x) { return s + measure(x.words) + 44; }, 0);
  var stack = problems.length > 0 && (avail < 760 || need > avail * 0.45);
  var fit = chinFit(keys, forms, p.size, Math.max(stack ? avail : avail - need, 0), measure, minTarget);
  return { prefs: p, facts: f, forms: forms, absent: absent, problems: problems, stack: stack, mode: fit.mode, shown: fit.shown, more: fit.more, off: p.off };
}

// ── Html ────────────────────────────────────────────────────────────────────
// `old`: what the bar shows is the last answer, more than a minute old, because new reads fail.
function chinBarHtml(m, old) {
  var out = (typeof staleItemHtml === 'function' ? staleItemHtml() : '') + '<div class="chin-problems' + (m.stack ? ' chin-stack' : '') + '">' + m.problems.map(function(x) {
    return '<button type="button" class="chin-problem" data-chin="problem" title="' + homeText(x.words) + '" aria-label="Problem: ' + homeText(x.words) + ' Open the details.">' +
      '<span class="chin-glyph" aria-hidden="true">\u26A0</span><span class="chin-text">' + homeText(x.words) + '</span></button>';
  }).join('') + '</div>';
  out += '<div class="chin-items">' + (old ? '<span class="chin-old" role="status" title="The numbers are the last ones read, more than a minute ago">old</span>' : '') + m.shown.map(function(k) {
    var it = chinItem(k), f = m.forms[k], text = f[m.mode], words = homeText(text);
    // colour only where it says something: the plan's percentages by the console's one scale, and a count that is not nothing
    var pl = k === 'plan' && m.facts.plan, some = pl ? 'pct-' + pctLevel(Math.max(pl.five_hour || 0, pl.seven_day || 0)) : m.facts[k] && m.facts[k].n ? 'chin-some' : '';
    if (pl) words = pctWords(words);
    return '<button type="button" class="chin-item chin-' + k + (some ? ' ' + some : '') + (f.words.indexOf('could not be read') >= 0 ? ' chin-unknown' : '') + '" data-chin="' + k + '" aria-label="' + homeText(f.say + ' Open ' + it.open + '.') + '" title="' + homeText(it.label) + '">' +
      '<span class="chin-glyph" aria-hidden="true">' + (k === 'agents' ? '\u25CF' : typeof surfaceSign === 'function' && SURFACE_SIGNS[it.sign] ? surfaceSign(it.sign, 14) : it.glyph) + '</span>' + (text ? '<span class="chin-text">' + words + '</span>' : '') + '</button>';
  }).join('') + '</div>';
  out += '<button type="button" class="chin-more" data-chin="more" aria-haspopup="dialog" aria-label="More: everything in full words, and choose what this bar shows"' +
    (m.more.length ? ' title="' + m.more.length + ' more"' : '') + '><span class="chin-glyph" aria-hidden="true">\u22EF</span><span class="chin-text">' + (m.more.length ? 'More' : '') + '</span></button>';
  return out;
}

function chinSheetHtml(m, now, standIn, saveWords) {
  var p = m.prefs, rows = '';
  var list = [];
  m.problems.forEach(function(x) { list.push('<li class="chin-row chin-row-problem"><span class="chin-glyph" aria-hidden="true">\u26A0</span><span>Problem: ' + homeText(x.words) + '</span></li>'); });
  CHIN_ITEMS.forEach(function(i) {
    var never = (m.absent || []).indexOf(i.key) >= 0;
    if (never && i.key !== 'backup') return;       // the way to Backups stays: on a phone this is the only one, and there a first backup is set up
    var f = m.forms[i.key], say = never ? 'Nothing is backed up yet.' : f.say, extra = '';
    if (i.key === 'plan' && m.facts.plan) {
      var pl = m.facts.plan, bits = [];
      if (pl.five_hour != null) bits.push('5 hours: ' + pl.five_hour + '% used' + (pl.five_hour_resets ? ', resets ' + chinClock(pl.five_hour_resets) + ' (' + chinIn(pl.five_hour_resets, now) + ')' : ', reset time not known'));
      if (pl.seven_day != null) bits.push('7 days: ' + pl.seven_day + '% used' + (pl.seven_day_resets ? ', resets ' + chinClock(pl.seven_day_resets) + ' (' + chinIn(pl.seven_day_resets, now) + ')' : ', reset time not known'));
      say = 'Your Claude plan, all agents together.'; extra = '<ul class="chin-sub">' + bits.map(function(b) { return '<li>' + pctWords(homeText(b)) + '</li>'; }).join('') + '</ul>';
    }
    if (i.key === 'backup' && !never) {
      var o = m.facts.offload, bits2 = [];
      if (m.facts.backup && m.facts.backup.detail) bits2.push(m.facts.backup.detail);
      if (o) bits2.push(o.at ? 'The last copy off this computer was ' + o.age + '.' : 'There is no copy off this computer yet.');
      if (bits2.length) extra = '<p class="chin-sub">' + homeText(bits2.join(' ')) + '</p>';
    }
    var go = i.go === 'sheet' ? '' : ' <button type="button" class="home-act" data-chin-go="' + i.go + '">Open ' + i.open + '</button>';
    list.push('<li class="chin-row"><span class="chin-glyph" aria-hidden="true">' + (i.key === 'agents' ? '\u25CF' : i.glyph) + '</span><span class="chin-row-main">' + homeText(say) + extra + '</span>' + go + '</li>');
  });
  var order = p.order;
  rows = order.map(function(k, n) {
    var it = chinItem(k), on = p.off.indexOf(k) < 0;
    return '<li class="chin-pref"><label><input type="checkbox" data-chin-on="' + k + '"' + (on ? ' checked' : '') + '> Show ' + homeText(it.label.toLowerCase()) + '</label>' +
      '<span class="chin-move"><button type="button" class="home-act" data-chin-move="' + k + ':up" aria-label="Move ' + homeText(it.label) + ' up"' + (n === 0 ? ' disabled' : '') + '>Up</button> ' +
      '<button type="button" class="home-act" data-chin-move="' + k + ':down" aria-label="Move ' + homeText(it.label) + ' down"' + (n === order.length - 1 ? ' disabled' : '') + '>Down</button></span></li>';
  }).join('');
  var sizes = CHIN_SIZES.map(function(s) {
    return '<label><input type="radio" name="chin-size" data-chin-size="' + s[0] + '"' + (p.size === s[0] ? ' checked' : '') + '> ' + s[1] + '</label>';
  }).join(' ');
  return '<div class="chin-sheet-head"><h2 id="chin-sheet-title">Status</h2><button type="button" class="home-act" data-chin="close">Close</button></div>' +
    (standIn ? '<p class="home-quiet">Services and backups are not checked yet, so they say so here.</p>' : '') +
    '<ul class="chin-list">' + list.join('') + '</ul>' +
    '<h3>Choose what the bar shows</h3><p class="home-quiet">A problem always shows, whatever is chosen. Saved on this computer, for every browser here.</p>' +
    '<ul class="chin-prefs">' + rows + '</ul><fieldset class="chin-size"><legend>Size</legend>' + sizes + '</fieldset>' +
    (saveWords ? '<p class="home-result bad" role="alert">' + homeText(saveWords) + '</p>' : '');
}

// ── In the page ─────────────────────────────────────────────────────────────
function chinEl(id) { return document.getElementById(id); }
// Every read goes through netget.js: a read that is dropped is tried again quietly, and the last good
// answer is given back when they all fail (the bar then calls it old, see chinRead).
async function chinGet(path) {
  if (typeof netJson === 'function') return netJson(path);
  var res = await fetch(path); if (!res.ok) { var e = new Error('status ' + res.status); e.status = res.status; throw e; }
  return res.json();
}
// What GET /global will say, made from what exists. It cannot see services or backups.
async function chinStandIn() {
  var out = { unreadable: ['backup'] };
  try {
    var home = typeof HOME_DATA !== 'undefined' && HOME_DATA ? HOME_DATA : await chinGet('/home');
    var s = home.sessions || [];
    out.working = s.filter(function(x) { return x.state === 'working' || x.state === 'condensing'; }).length;
    out.idle = s.filter(function(x) { return x.state === 'idle' || x.state === 'waiting'; }).length;
    // NOT the number of live prompts: Home knows only those (5 where the truth was 14), and a smaller number
    // that looks true is worse than none. "Needs you" says it could not be read yet, and the next /global gives it.
    out.unreadable.push('needs_you');
  } catch (e) { out.unreadable.push('working', 'idle', 'needs_you'); }
  try { out.unread = (await chinGet('/messages')).waiting; if (typeof out.unread !== 'number') throw new Error('no'); } catch (e) { delete out.unread; out.unreadable.push('unread'); }
  try {
    var u = (await chinGet('/agents/status')).usage;
    if (u) out.plan = { five_hour: u.five_hour, seven_day: u.seven_day, five_hour_resets: null, seven_day_resets: null };
    else out.unreadable.push('plan');
  } catch (e) { out.unreadable.push('plan'); }
  return out;
}
async function chinRead() {
  if (CHIN.reading) return; CHIN.reading = true;
  try {
    try { CHIN.data = await chinGet('/global'); CHIN.standIn = false; if (typeof CREW !== 'undefined' && CREW.needs && typeof CHIN.data.needs_you === 'number') CREW.needs.count = CHIN.data.needs_you; CHIN.old = typeof netOld === 'function' && netOld('/global'); if (typeof staleSeen === 'function') staleSeen(CHIN.data.build); }
    catch (e) {
      // a good answer already on the bar stays, marked old; the stand-in is only for a bar that has none
      if (CHIN.data && !CHIN.standIn) CHIN.old = true; else { CHIN.data = await chinStandIn(); CHIN.standIn = true; }
    }
  } catch (e) { /* keep the last answer on the bar */ }
  CHIN.reading = false; chinPaint();
}
async function chinLoadPrefs() {
  try {
    var list = (await chinGet('/settings')).settings || [], mine = list.filter(function(s) { return s.key === CHIN_SETTING; })[0];
    CHIN.prefs = chinPrefs(mine && mine.value);
  } catch (e) { CHIN.prefs = chinPrefs(null); }
  chinPaint();
}
function chinMeasure() {
  var c = chinMeasure.ctx || (chinMeasure.ctx = document.createElement('canvas').getContext('2d')), bar = chinEl('chin-bar');
  var cs = bar ? getComputedStyle(bar) : null; c.font = cs ? cs.fontSize + ' ' + cs.fontFamily : '12px sans-serif';
  return function(t) { return c.measureText(t).width; };
}
function chinPaint() {
  var bar = chinEl('chin-bar'); if (!bar) return;
  var width = chinEl('chin').clientWidth;
  if (!width) return;                     // hidden (a phone's keyboard is up): nothing to fit
  if (!CHIN.data) { bar.innerHTML = '<span class="chin-wait" role="status">Status is loading\u2026</span>'; return; }
  var prefs = CHIN.prefs || chinPrefs(null), measure = chinMeasure();
  var avail = width - 16 - 70;           // the padding and the More button
  var touch = !!window.matchMedia && window.matchMedia('(pointer: coarse)').matches;
  // the reload and the mark for old numbers stand in the same row and take their part of it
  var phone = !!window.matchMedia && window.matchMedia('(max-width: 720px)').matches, reload = typeof staleItemHtml === 'function' && staleItemHtml();
  if (reload) avail -= phone ? 48 : measure('New version, reload') + 48;
  if (CHIN.old) avail -= measure('OLD') + 28;
  // Settings is in the menu rail on a wide screen; on a phone Backups and Settings sit behind "More" and the two pages take the bar
  CHIN.plan = chinModel(CHIN.data, prefs, avail, measure, (typeof netNow === 'function' ? netNow() : Date.now()), touch ? 60 : 0, phone ? ['backup', 'settings'] : ['settings']);
  var html = chinBarHtml(CHIN.plan, !!CHIN.old);
  if (bar.dataset.html !== html) { var had = document.activeElement && document.activeElement.dataset && document.activeElement.dataset.chin; bar.innerHTML = html; bar.dataset.html = html;
    if (had) { var again = bar.querySelector('[data-chin="' + had + '"]'); if (again && bar.contains(document.activeElement) === false) again.focus({ preventScroll: true }); } }
  if (CHIN.sheet) chinPaintSheet();
}
function chinPaintSheet() {
  var sheet = chinEl('chin-sheet'); if (!sheet || !CHIN.plan) return;
  var focus = document.activeElement && sheet.contains(document.activeElement) ? document.activeElement : null;
  var key = focus && (focus.dataset.chinMove || focus.dataset.chinOn || focus.dataset.chinSize || focus.dataset.chin || focus.dataset.chinGo);
  sheet.innerHTML = chinSheetHtml(CHIN.plan, (typeof netNow === 'function' ? netNow() : Date.now()), CHIN.standIn, CHIN.saveWords || '');
  if (key) { var sel = ['chinMove', 'chinOn', 'chinSize', 'chin', 'chinGo'].map(function(a) { return '[data-' + a.replace(/[A-Z]/g, function(c) { return '-' + c.toLowerCase(); }) + '="' + key + '"]'; }).join(',');
    var back = sheet.querySelector(sel); if (back && !back.disabled) back.focus({ preventScroll: true }); }
}
function chinOpenSheet() {
  CHIN.sheet = true; CHIN.opener = document.activeElement;
  chinEl('chin-sheet').hidden = false; chinEl('chin-scrim').hidden = false; chinPaintSheet();
  var first = chinEl('chin-sheet').querySelector('button, input'); if (first) first.focus({ preventScroll: true });
}
function chinCloseSheet() {
  CHIN.sheet = false; chinEl('chin-sheet').hidden = true; chinEl('chin-scrim').hidden = true;
  if (CHIN.opener && CHIN.opener.focus) CHIN.opener.focus({ preventScroll: true });
}
// A short message from the page, said above the bar for a few seconds and read out politely.
// `ms` is how long it stays (9 s for a thing the person did; a quiet count passes 3000).
function chinSay(text, ms) {
  var el = chinEl('chin-say'); if (!el) return;
  clearTimeout(CHIN.sayTimer); el.textContent = text || ''; el.classList.toggle('on', !!text);
  if (text) CHIN.sayTimer = setTimeout(function() { el.textContent = ''; el.classList.remove('on'); }, ms || CHIN_SAY_MS);
}
async function chinSave(prefs) {
  CHIN.prefs = chinPrefs(prefs); CHIN.saveWords = ''; chinPaint();
  try {
    var res = await fetch('/settings', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ key: CHIN_SETTING, value: CHIN.prefs, because: '' }) });
    var out = await res.json();
    if (!res.ok || out.ok === false) throw new Error((out && out.detail) || 'refused');
    chinSay('Saved. The bar looks like this on every browser here.');
  } catch (e) { CHIN.saveWords = 'The choice could not be saved, so it will be forgotten when the page is closed.'; chinPaintSheet(); }
}
// Where an item leads: what needs you and the mail open Global's Details; the rest are pages.
function chinGo(go) {
  if (go === 'needs' && typeof openNeeds === 'function') return openNeeds();
  if (go === 'mail' && typeof openMail === 'function') return openMail();
  if (typeof switchSurface === 'function') return switchSurface(go === 'needs' ? 'home' : go === 'mail' ? 'messages' : go);
}
function chinClick(e) {
  var b = e.target.closest && e.target.closest('[data-chin], [data-chin-go], [data-chin-move]'); if (!b || b.disabled) return;
  if (b.dataset.chinGo) { chinCloseSheet(); chinGo(b.dataset.chinGo); return; }
  if (b.dataset.chinMove) {
    var bits = b.dataset.chinMove.split(':'), p = chinPrefs(CHIN.prefs), at = p.order.indexOf(bits[0]), to = at + (bits[1] === 'up' ? -1 : 1);
    if (at < 0 || to < 0 || to >= p.order.length) return;
    p.order.splice(to, 0, p.order.splice(at, 1)[0]); chinSave(p); return;
  }
  var what = b.dataset.chin;
  if (what === 'more' || what === 'problem' || what === 'plan') chinOpenSheet();
  else if (what === 'close') chinCloseSheet();
  else { var it = chinItem(what); if (it && it.go !== 'sheet') chinGo(it.go); }
}
function chinChange(e) {
  var t = e.target;
  if (t.dataset && t.dataset.chinOn) {
    var p = chinPrefs(CHIN.prefs), k = t.dataset.chinOn;
    p.off = t.checked ? p.off.filter(function(x) { return x !== k; }) : p.off.concat([k]); chinSave(p);
  } else if (t.dataset && t.dataset.chinSize) { var q = chinPrefs(CHIN.prefs); q.size = t.dataset.chinSize; chinSave(q); }
}
function chinKey(e) {
  if (!CHIN.sheet) return;
  if (e.key === 'Escape') { e.preventDefault(); chinCloseSheet(); return; }
  if (e.key !== 'Tab') return;
  var f = [].slice.call(chinEl('chin-sheet').querySelectorAll('button:not([disabled]), input')); if (!f.length) return;
  var first = f[0], last = f[f.length - 1];
  if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
}
// On a phone the bar steps aside while a text field has the keyboard.
function chinKeyboard() {
  var a = document.activeElement, typing = !!a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) && !(a.type === 'checkbox' || a.type === 'radio' || a.type === 'button' || a.type === 'range');
  chinEl('chin').classList.toggle('chin-typing', typing && !!window.matchMedia && window.matchMedia('(pointer: coarse)').matches && !CHIN.sheet);
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', chinClick);
  document.addEventListener('change', chinChange);
  document.addEventListener('keydown', chinKey);
  document.addEventListener('focusin', chinKeyboard);
  document.addEventListener('focusout', function() { setTimeout(chinKeyboard, 0); });
  document.addEventListener('visibilitychange', function() { if (!document.hidden) chinRead(); });
  var chinStart = function() {
    var bar = chinEl('chin'); if (!bar) return;
    if (typeof ResizeObserver !== 'undefined') new ResizeObserver(function() { var w = bar.clientWidth; if (w !== CHIN.width) { CHIN.width = w; chinPaint(); } }).observe(bar);
    if (typeof netWake === 'function') netWake(chinRead); // focus and "online": read at once
    chinLoadPrefs(); chinRead(); setInterval(function() { if (!document.hidden) chinRead(); }, CHIN_POLL_MS);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', chinStart); else chinStart();
}
if (typeof module !== 'undefined' && module.exports) module.exports = { chinSay, CHIN, CHIN_ITEMS, chinPrefs, chinAge, chinIn, chinFacts, chinForms, chinProblems, chinFit, chinModel, chinBarHtml, chinSheetHtml };
