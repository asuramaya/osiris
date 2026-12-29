// ── The agent list's own state: find, filter, sort, pins and the operator's order ───────────
// Pure functions (they run under node) plus the saved view: filter, sort, pins and order are one
// JSON value the server keeps (GET/POST /console/list), so every browser on this computer shares
// it. crew.js draws the list with these.

if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homePost } = require('./home.js');
}
var LIST_STATES = [['working', 'Working'], ['condensing', 'Condensing its memory'], ['awaiting', 'Waiting for its command'], ['waiting', 'Needs you'], ['idle', 'Idle'], ['stopped', 'Not running']];
var LIST_ROLES = [['leader', 'Leaders'], ['worker', 'Workers'], ['alone', 'On their own']];
var LIST_SORTS = [['activity', 'Activity'], ['name', 'Name'], ['context', 'Context used'], ['mine', 'My order']];
var LIST = { hold: false, memo: {}, view: { states: [], roles: [], sort: 'activity', pins: { projects: [], agents: [] }, folded: [], width: 0 }, q: '', loaded: false, menu: null, wide: false, drag: null, say: '' };

function listRoleOf(roles, id) { var r = roles && roles[id]; return r && r.role ? r.role : 'alone'; }
// A finished agent whose session still runs stands in the list as idle (dimmed); a closed one is stopped.
function listStateOf(s) { return s.state === 'finished' ? (s.open ? 'idle' : 'stopped') : s.state; }
function listGone(s) { return (s.state === 'finished' || s.state === 'stopped') && !s.open; }
function listMatches(s, view, q, roles) {
  var st = listStateOf(s);
  if (view.states.length && view.states.indexOf(st) < 0) return false;
  if (view.roles.length && view.roles.indexOf(listRoleOf(roles, s.id)) < 0) return false;
  q = String(q || '').trim().toLowerCase();
  return !q || (s.name + ' ' + s.project + ' ' + (s.line || '')).toLowerCase().indexOf(q) >= 0;
}
// Which sessions the list shows: finished ones only when the Stopped filter asks for them.
function listFilter(sessions, view, q, roles) {
  return sessions.filter(function(s) {
    var gone = listGone(s);
    if (gone && view.states.indexOf('stopped') < 0) return false;
    return listMatches(s, view, q, roles);
  });
}
// An agent that is not running, by the same filters: it shows with none on, or when "Not running" is ticked. Its role
// is known only while it runs, so a role filter leaves it out.
function listOff(a, view, q) {
  if (view.states.length && view.states.indexOf('stopped') < 0 || view.roles.length) return false;
  q = String(q || '').trim().toLowerCase();
  return !q || (a.name + ' ' + (a.project || '')).toLowerCase().indexOf(q) >= 0;
}
var LIST_RANK = { waiting: 0, working: 1, condensing: 1, awaiting: 2, idle: 3, stopped: 4 };
function listAgentOrder(sessions, view, live) {
  var pins = view.pins.agents, at = function(s) { return String(s.at || ''); };
  var ctx = function(s) { var m = live && live.sessions && live.sessions[s.id]; return m && m.status && m.status.context != null ? m.status.context : -1; };
  var base = sessions.slice().sort(function(a, b) {
    if (view.sort === 'name') return a.name.localeCompare(b.name);
    if (view.sort === 'context') return ctx(b) - ctx(a) || a.name.localeCompare(b.name);
    return (LIST_RANK[listStateOf(a)] - LIST_RANK[listStateOf(b)]) || (at(b) < at(a) ? -1 : at(b) > at(a) ? 1 : 0) || a.name.localeCompare(b.name);
  });
  var pinned = pins.map(function(n) { return base.find(function(s) { return s.name.toLowerCase() === n; }); }).filter(Boolean);
  return pinned.concat(base.filter(function(s) { return pinned.indexOf(s) < 0; }));
}
function listProjectOrder(names, activity, view) {
  var pins = view.pins.projects.filter(function(p) { return names.indexOf(p) >= 0; });
  var rest = names.filter(function(p) { return pins.indexOf(p) < 0; }).sort(function(a, b) {
    return view.sort === 'name' ? a.localeCompare(b) : (String(activity[b] || '') > String(activity[a] || '') ? 1 : String(activity[b] || '') < String(activity[a] || '') ? -1 : a.localeCompare(b));
  });
  return pins.concat(rest);
}
// Moves `key` one place up or down among the pins (a pin is added first when it is not one yet).
function listMove(pins, key, dir) {
  var out = pins.slice(), i = out.indexOf(key); if (i < 0) return out;
  var j = i + dir; if (j < 0 || j >= out.length) return out;
  out[i] = out[j]; out[j] = key; return out;
}
// Puts `key` just above `target` among the pins (at the end when the target is not pinned).
function listPlace(pins, key, target) {
  var out = pins.filter(function(k) { return k !== key; }), at = out.indexOf(target);
  out.splice(at < 0 ? out.length : at, 0, key); return out;
}
// The letters a row shows in the narrow strip: the first letter alone, and when two names would
// read the same, the first letter plus the earliest later letter that tells them apart
// (two names starting Se get Ss and Sk). Pure; the same names always give the same letters.
function listInitials(names) {
  var uniq = names.filter(function(n, i) { return n && names.indexOf(n) === i; });
  var pairs = function(n) { var o = []; for (var i = 1; i < n.length; i++) if (/\S/.test(n[i])) o.push(n[0].toUpperCase() + n[i].toLowerCase()); return o; };
  var out = {};
  uniq.forEach(function(n) {
    var first = n[0].toUpperCase();
    if (uniq.every(function(m) { return m === n || m[0].toUpperCase() !== first; })) { out[n] = first; return; }
    var others = {}; uniq.forEach(function(m) { if (m !== n) pairs(m).forEach(function(p) { others[p] = true; }); });
    var mine = pairs(n).filter(function(p) { return !others[p]; });
    out[n] = mine[0] || pairs(n)[0] || first;
  });
  return out;
}
function listTogglePin(pins, key) {
  return pins.indexOf(key) >= 0 ? pins.filter(function(k) { return k !== key; }) : pins.concat([key]);
}
function listChips(view) {
  var words = {}; LIST_STATES.concat(LIST_ROLES).forEach(function(p) { words[p[0]] = p[1]; });
  return view.states.map(function(k) { return ['states', k, words[k]]; }).concat(view.roles.map(function(k) { return ['roles', k, words[k]]; }));
}

// An activity change never moves a row while the pointer or the keyboard focus is in the list:
// while `LIST.hold` is on, rows keep the order they last had (new ones go last); when the pointer
// and focus leave, the list settles into its real order.
function listStable(items, key, id) {
  var ids = items.map(id), memo = LIST.memo[key];
  if (!LIST.hold || !memo) { LIST.memo[key] = ids; return items; }
  var at = function(x) { var i = memo.indexOf(id(x)); return i < 0 ? 1e9 : i; };
  var out = items.map(function(x, n) { return [x, n]; }).sort(function(a, b) { return (at(a[0]) - at(b[0])) || (a[1] - b[1]); }).map(function(p) { return p[0]; });
  LIST.memo[key] = out.map(id);
  return out;
}
// The two buttons (View: what is shown and in which order; +: something new) and the chips of what is on, separately:
// the buttons stand on Global's own line (crew.js), the chips under it. `listBarHtml` is both in one bar.
function listBarParts(view) {
  var chips = listChips(view).map(function(c) {
    return '<button type="button" class="crew-chip" data-list="chip" data-kind="' + c[0] + '" data-key="' + c[1] + '" title="Clear this filter" aria-label="Clear the filter ' + homeText(c[2]) + '">' + homeText(c[2]) + ' \u00D7</button>';
  }).join('');
  var menu = function(name, label, face, body, on) {
    return '<details class="crew-pop' + (on ? ' on' : '') + '" data-key="pop:' + name + '"><summary title="' + label + '" aria-label="' + label + '"><span aria-hidden="true">' + face + '</span></summary><div class="crew-popbody" role="menu">' + body + '</div></details>';
  };
  var filt = '<div class="crew-poph">State</div>' + LIST_STATES.map(function(p) { return listCheck('states', p, view.states); }).join('') +
    '<div class="crew-poph">Role</div>' + LIST_ROLES.map(function(p) { return listCheck('roles', p, view.roles); }).join('');
  var sort = LIST_SORTS.map(function(p) {
    return '<button type="button" role="menuitemradio" aria-checked="' + (view.sort === p[0]) + '" class="crew-opt" data-list="sort" data-key="' + p[0] + '">' + (view.sort === p[0] ? '\u2713 ' : '') + p[1] + '</button>';
  }).join('');
  // a new agent is a seat with its own folders and a program to start: an install with no seats has neither, so only the project is offered
  var small = typeof firstdayOn === 'function' && firstdayOn();
  var plus = (small ? '' : '<button type="button" role="menuitem" class="crew-opt" data-newform-open="agent">New agent</button>') + '<button type="button" role="menuitem" class="crew-opt" data-newform-open="project">New project</button>';
  var all = '<button type="button" role="menuitem" class="crew-opt" data-list="foldall" data-key="open">Show every project</button><button type="button" role="menuitem" class="crew-opt" data-list="foldall" data-key="fold">Hide every project</button>';
  return { tools: menu('view', 'What the list shows, and in which order', 'View', filt + '<div class="crew-poph">Order</div>' + sort + '<div class="crew-poph">Projects</div>' + all, !!chips) + (small ? '<button type="button" class="crew-pop-plain" data-newform-open="project" title="Add a project">New project</button>' : menu('plus', 'New agent or project', '+', plus)),
    chips: chips ? '<div class="crew-chips">' + chips + '</div>' : '' };
}
function listBarHtml(view) { var p = listBarParts(view); return '<div class="crew-bar">' + p.tools + '</div>' + p.chips; }
function listCheck(kind, p, on) {
  return '<label class="crew-opt"><input type="checkbox" data-list="check" data-kind="' + kind + '" data-key="' + p[0] + '"' + (on.indexOf(p[0]) >= 0 ? ' checked' : '') + '> ' + p[1] + '</label>';
}

// ── Saving ───────────────────────────────────────────────────────────────────
var LIST_SAVE = null;
function listSave() {
  clearTimeout(LIST_SAVE);
  LIST_SAVE = setTimeout(function() { homePost('/console/list', { list: LIST.view }); }, 400);
}
async function listLoad() {
  try {
    var got = await netJson('/console/list'), v = got && got.list || {};
    LIST.view = { states: v.states || [], roles: v.roles || [], sort: v.sort || 'activity', pins: { projects: (v.pins && v.pins.projects) || [], agents: (v.pins && v.pins.agents) || [] }, folded: v.folded || [], width: Number(v.width) || 0 };
  } catch (e) { /* the defaults stay */ }
  LIST.loaded = true;
  if (typeof talkPaintFrame === 'function') { if (typeof TALK !== 'undefined') TALK.listed = null; talkPaintFrame(); }
}
// ── The list's width: one handle. Dragged (or Left/Right keys) it is remembered; narrow enough, the
// list is the strip by itself. With nothing saved it is 290 px, or the strip on a narrow window.
var LIST_STRIP_BELOW = 150, LIST_MIN = 64, LIST_MAX = 480;
function listWidth() { return LIST.view.width || (typeof innerWidth !== 'undefined' && innerWidth <= 1000 ? 68 : 290); }
function listApplyWidth() {
  var page = typeof document !== 'undefined' && document.querySelector('.talk.crew'); if (!page) return;
  var w = Math.max(LIST_MIN, Math.min(LIST_MAX, listWidth()));
  page.style.setProperty('--list-w', w + 'px'); page.classList.toggle('strip', w < LIST_STRIP_BELOW && innerWidth > 820); // the phone page has no strip
  var h = page.querySelector('.talk-resize'); if (h) { h.setAttribute('aria-valuenow', Math.round(w)); }
}
function listSetWidth(px, save) {
  LIST.view.width = Math.round(Math.max(LIST_MIN, Math.min(LIST_MAX, px))); listApplyWidth();
  if (save) listSave();
}
function listResize(e) {
  var h = e.target.closest && e.target.closest('.talk-resize');
  if (e.type === 'pointerdown' && h) { LIST.sizing = true; e.preventDefault(); h.setPointerCapture && h.setPointerCapture(e.pointerId); return; }
  if (e.type === 'pointermove' && LIST.sizing) { var page = document.querySelector('.talk.crew'); if (page) listSetWidth(e.clientX - page.getBoundingClientRect().left, false); return; }
  if ((e.type === 'pointerup' || e.type === 'pointercancel') && LIST.sizing) { LIST.sizing = false; listSave(); return; }
  if (e.type === 'keydown' && h && (e.key === 'ArrowLeft' || e.key === 'ArrowRight' || e.key === 'Home' || e.key === 'End')) {
    e.preventDefault(); var w = listWidth();
    listSetWidth(e.key === 'Home' ? LIST_MIN : e.key === 'End' ? 290 : w + (e.key === 'ArrowRight' ? 16 : -16), true);
  }
}
function listWideShut() {
  if (!LIST.wide) return;
  LIST.wide = false; var t = document.querySelector('.talk.crew'); if (t) t.classList.remove('wide');
}
function listClick(e) {
  if (e.target.closest && e.target.closest('.talk-pick, .crew-name') && !e.target.closest('[data-list]')) listWideShut();
  var b = e.target.closest && e.target.closest('[data-list]'); if (!b) return;
  var v = LIST.view, what = b.dataset.list, key = b.dataset.key;
  if (what === 'chip') v[b.dataset.kind] = v[b.dataset.kind].filter(function(k) { return k !== key; });
  else if (what === 'sort') v.sort = key;
  else if (what === 'pin') v.pins[b.dataset.kind] = listTogglePin(v.pins[b.dataset.kind], key);
  else if (what === 'fold') { v.folded = listTogglePin(v.folded, key); }
  else if (what === 'foldall') v.folded = key === 'open' ? [] : Array.from(document.querySelectorAll('.crew-caret')).map(function(c) { return c.dataset.key; });
  else if (what === 'wide') { LIST.wide = !LIST.wide; LIST.hold = false; talkPaintFrame(); return; }
  else if (what === 'menu') { LIST.menu = LIST.menu === key ? null : key; LIST.hold = false; talkPaintFrame(); return; }
  else if (what === 'map') { LIST.menu = null; var s = (typeof talkSessions === 'function' ? talkSessions() : []).find(function(x) { return x.id === key; }); if (s) homeOnMap(s.object, s); return; }
  else if (what === 'move') v.pins[b.dataset.kind] = listMove(v.pins[b.dataset.kind], key, Number(b.dataset.dir));
  else return;
  LIST.menu = what === 'pin' || what === 'move' ? LIST.menu : null; listSave(); LIST.hold = false; talkPaintFrame();
}
// Drag a row onto another to put it there (it is pinned), or press Alt+Up / Alt+Down on a focused
// row to move it one place: the same move by keyboard. Both say what happened in plain words.
function listDrag(e) {
  var row = e.target.closest && e.target.closest('.crew-agent[data-key]'); if (!row) return;
  var key = row.dataset.key, v = LIST.view;
  if (e.type === 'dragstart') { LIST.drag = key; if (e.dataTransfer) { e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', key); } return; }
  if (e.type === 'dragover') { if (LIST.drag && LIST.drag !== key) { e.preventDefault(); row.classList.add('crew-drop'); } return; }
  if (e.type === 'dragleave') { row.classList.remove('crew-drop'); return; }
  if (e.type === 'drop' && LIST.drag && LIST.drag !== key) {
    e.preventDefault(); v.pins.agents = listPlace(v.pins.agents, LIST.drag, key);
    LIST.say = 'Moved ' + LIST.drag + ' above ' + key + ' and pinned it.'; LIST.drag = null; listSave(); LIST.hold = false; talkPaintFrame();
  }
  if (e.type === 'dragend') LIST.drag = null;
}
function listKey(e) {
  if (!e.altKey || (e.key !== 'ArrowUp' && e.key !== 'ArrowDown')) return;
  var row = e.target.closest && e.target.closest('.crew-agent[data-key]'); if (!row) return;
  e.preventDefault();
  var key = row.dataset.key, v = LIST.view, dir = e.key === 'ArrowUp' ? -1 : 1;
  if (v.pins.agents.indexOf(key) < 0) v.pins.agents = v.pins.agents.concat([key]);
  v.pins.agents = listMove(v.pins.agents, key, dir);
  LIST.say = key + ' is pinned, now number ' + (v.pins.agents.indexOf(key) + 1) + ' of ' + v.pins.agents.length + '.';
  listSave(); LIST.hold = false; talkPaintFrame();
  var again = document.querySelector('.crew-agent[data-key="' + key + '"] .crew-row'); if (again) again.focus();
}
function listChange(e) {
  var t = e.target; if (t.dataset && t.dataset.list === 'check') {
    var arr = LIST.view[t.dataset.kind], k = t.dataset.key;
    LIST.view[t.dataset.kind] = t.checked ? arr.concat([k]) : arr.filter(function(x) { return x !== k; });
    listSave(); LIST.hold = false; talkPaintFrame();
  }
}
function listInput(e) {
  if (e.target.dataset && e.target.dataset.list === 'find') { LIST.q = e.target.value; LIST.hold = false; talkPaintFrame(); var f = document.querySelector('.crew-find'); if (f) { f.focus(); f.setSelectionRange(f.value.length, f.value.length); } }
}
if (typeof document !== 'undefined') {
  listLoad();
  document.addEventListener('click', listClick);
  document.addEventListener('change', listChange);
  ['dragstart', 'dragover', 'dragleave', 'drop', 'dragend'].forEach(function(t) { document.addEventListener(t, listDrag); });
  document.addEventListener('keydown', listKey);
  ['pointerdown', 'pointermove', 'pointerup', 'pointercancel', 'keydown'].forEach(function(t) { document.addEventListener(t, listResize); });
  window.addEventListener('resize', listApplyWidth);
  document.addEventListener('keydown', function(e) { if (e.key === 'Escape' && LIST.wide) { listWideShut(); talkPaintFrame(); } });
  document.addEventListener('input', listInput);
  // the list holds still while the pointer or focus is in it, and settles when they leave
  var settle = function() { setTimeout(function() { var l = document.getElementById('talk-list'); if (l && LIST.hold && !l.matches(':hover') && !l.contains(document.activeElement)) { LIST.hold = false; if (typeof TALK !== 'undefined') TALK.listed = null; talkPaintFrame(); } }, 250); };
  document.addEventListener('mouseout', function(e) { if (e.target.closest && e.target.closest('#talk-list')) settle(); });
  document.addEventListener('focusout', function(e) { if (e.target.closest && e.target.closest('#talk-list')) settle(); });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { listOff, listBarParts, listGone, listWidth, listInitials, listPlace, listStable, listFilter, listAgentOrder, listProjectOrder, listMove, listTogglePin, listBarHtml, listMatches, LIST };
