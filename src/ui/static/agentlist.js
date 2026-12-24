// ── The agent list's own state: find, filter, sort, pins and the operator's order ───────────
// Pure functions (they run under node) plus the saved view: filter, sort, pins and order are one
// JSON value the server keeps (GET/POST /console/list), so every browser on this computer shares
// it. crew.js draws the list with these.

if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homePost } = require('./home.js');
}
var LIST_STATES = [['working', 'Working'], ['waiting', 'Waiting for you'], ['idle', 'Idle'], ['stopped', 'Stopped']];
var LIST_ROLES = [['leader', 'Leaders'], ['worker', 'Workers'], ['alone', 'On their own']];
var LIST_SORTS = [['activity', 'Activity'], ['name', 'Name'], ['context', 'Context used'], ['mine', 'My order']];
var LIST = { hold: false, memo: {}, view: { states: [], roles: [], sort: 'activity', pins: { projects: [], agents: [] } }, q: '', loaded: false, menu: null };

function listRoleOf(roles, id) { var r = roles && roles[id]; return r && r.role ? r.role : 'alone'; }
function listStateOf(s) { return s.state === 'finished' ? 'stopped' : s.state; }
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
    var gone = s.state === 'finished' || s.state === 'stopped';
    if (gone && view.states.indexOf('stopped') < 0) return false;
    return listMatches(s, view, q, roles);
  });
}
var LIST_RANK = { waiting: 0, working: 1, idle: 2, stopped: 3 };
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
    return view.sort === 'name' ? a.localeCompare(b) : (String(activity[b] || '') > String(activity[a] || '') ? 1 : -1);
  });
  return pins.concat(rest);
}
// Moves `key` one place up or down among the pins (a pin is added first when it is not one yet).
function listMove(pins, key, dir) {
  var out = pins.slice(), i = out.indexOf(key); if (i < 0) return out;
  var j = i + dir; if (j < 0 || j >= out.length) return out;
  out[i] = out[j]; out[j] = key; return out;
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
function listBarHtml(view, q) {
  var chips = listChips(view).map(function(c) {
    return '<button type="button" class="crew-chip" data-list="chip" data-kind="' + c[0] + '" data-key="' + c[1] + '" title="Clear this filter" aria-label="Clear the filter ' + homeText(c[2]) + '">' + homeText(c[2]) + ' \u00D7</button>';
  }).join('');
  var menu = function(name, label, icon, body) {
    return '<details class="crew-pop" data-key="pop:' + name + '"><summary title="' + label + '" aria-label="' + label + '"><span aria-hidden="true">' + icon + '</span></summary><div class="crew-popbody" role="menu">' + body + '</div></details>';
  };
  var filt = '<div class="crew-poph">State</div>' + LIST_STATES.map(function(p) { return listCheck('states', p, view.states); }).join('') +
    '<div class="crew-poph">Role</div>' + LIST_ROLES.map(function(p) { return listCheck('roles', p, view.roles); }).join('');
  var sort = LIST_SORTS.map(function(p) {
    return '<button type="button" role="menuitemradio" aria-checked="' + (view.sort === p[0]) + '" class="crew-opt" data-list="sort" data-key="' + p[0] + '">' + (view.sort === p[0] ? '\u2713 ' : '') + p[1] + '</button>';
  }).join('');
  var plus = '<button type="button" role="menuitem" class="crew-opt" data-newform-open="agent">New agent</button><button type="button" role="menuitem" class="crew-opt" data-newform-open="project">New project</button>';
  return '<div class="crew-bar"><input type="search" class="crew-find" data-list="find" placeholder="Find an agent" aria-label="Find an agent" value="' + homeText(q) + '">' +
    menu('filter', 'Filter', '\u25BD', filt) + menu('sort', 'Sort', '\u2195', sort) + menu('plus', 'Add', '+', plus) + '</div>' +
    (chips ? '<div class="crew-chips">' + chips + '</div>' : '');
}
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
    var res = await fetch('/console/list'), got = res.ok ? await res.json() : null, v = got && got.list || {};
    LIST.view = { states: v.states || [], roles: v.roles || [], sort: v.sort || 'activity', pins: { projects: (v.pins && v.pins.projects) || [], agents: (v.pins && v.pins.agents) || [] } };
  } catch (e) { /* the defaults stay */ }
  LIST.loaded = true;
  if (typeof talkPaintFrame === 'function') { if (typeof TALK !== 'undefined') TALK.listed = null; talkPaintFrame(); }
}
function listClick(e) {
  var b = e.target.closest && e.target.closest('[data-list]'); if (!b) return;
  var v = LIST.view, what = b.dataset.list, key = b.dataset.key;
  if (what === 'chip') v[b.dataset.kind] = v[b.dataset.kind].filter(function(k) { return k !== key; });
  else if (what === 'sort') v.sort = key;
  else if (what === 'pin') v.pins[b.dataset.kind] = listTogglePin(v.pins[b.dataset.kind], key);
  else if (what === 'menu') { LIST.menu = LIST.menu === key ? null : key; LIST.hold = false; talkPaintFrame(); return; }
  else if (what === 'map') { LIST.menu = null; var s = (typeof talkSessions === 'function' ? talkSessions() : []).find(function(x) { return x.id === key; }); switchSurface('browse').then(function() { var sp = window.OsirisSpace; if (sp && s && s.object) sp.selectObject(s.object); }); return; }
  else if (what === 'move') v.pins[b.dataset.kind] = listMove(v.pins[b.dataset.kind], key, Number(b.dataset.dir));
  else return;
  LIST.menu = what === 'pin' || what === 'move' ? LIST.menu : null; listSave(); LIST.hold = false; talkPaintFrame();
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
  document.addEventListener('input', listInput);
  // the list holds still while the pointer or focus is in it, and settles when they leave
  var settle = function() { setTimeout(function() { var l = document.getElementById('talk-list'); if (l && LIST.hold && !l.matches(':hover') && !l.contains(document.activeElement)) { LIST.hold = false; if (typeof TALK !== 'undefined') TALK.listed = null; talkPaintFrame(); } }, 250); };
  document.addEventListener('mouseout', function(e) { if (e.target.closest && e.target.closest('#talk-list')) settle(); });
  document.addEventListener('focusout', function(e) { if (e.target.closest && e.target.closest('#talk-list')) settle(); });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { listStable, listFilter, listAgentOrder, listProjectOrder, listMove, listTogglePin, listBarHtml, listMatches, LIST };
