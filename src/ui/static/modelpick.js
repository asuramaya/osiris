// ── The model in an agent's header: a quiet button with a small menu ─────────────────────────────
// The menu is at most five rows: the model in use (a check and "in use"), the newest of each family
// by its human name, and "Older models", which opens the rest in place. A row is ONE button; its id
// is only the tooltip. The names, families and versions come from the server (GET /agents/models
// answers in_use, newest and older); this page never reads an id. Choosing a row opens, in place of
// the list, "Change <agent> to <model>?" with "Now" (it stops what it is doing; the same conversation
// goes on as the next generation) and "At the next start", and Back. What the server refuses is said
// there, as a line and as the tooltip of the button that was refused. Arrow keys, Enter and Escape.

if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homePost } = require('./home.js');
}
var MODEL = { menu: null, forModel: null, loading: false, open: null, older: false, pick: null, busy: false, said: null, say: '', focus: null };

// The button that replaces the model's plain name. `line` is the agent's status line (model, generation).
function modelPickHtml(a, name, line) {
  var open = MODEL.open === a.id;
  return '<span class="model-pick"><button type="button" class="model-btn" data-model="toggle" data-job="' + homeText(a.id) + '" data-current="' + homeText((line && line.model) || '') +
    '" aria-haspopup="true" aria-expanded="' + open + '" title="Change the model of ' + homeText(a.name) + '">' + homeText(name) + ' <span aria-hidden="true">\u25BE</span></button>' +
    (open ? modelMenuHtml(a, line) : '') + '<span class="model-say" role="status" aria-live="polite">' + homeText(MODEL.say) + '</span></span>';
}
function modelRowHtml(a, m) {
  return '<button type="button" role="menuitem" class="model-row" data-model="pick" data-job="' + homeText(a.id) + '" data-id="' + homeText(m.id) + '" data-name="' + homeText(m.name) +
    '" title="' + homeText(m.id) + '">' + homeText(m.name) + '</button>';
}
function modelMenuHtml(a, line) {
  var m = MODEL.menu;
  if (!m) return '<div class="model-menu" role="menu"><p class="home-quiet">Reading the models\u2026</p></div>';
  if (MODEL.pick && MODEL.pick.job === a.id) return modelConfirmHtml(a, line);
  var inUse = m.in_use, rows = '';
  if (inUse) rows += '<div class="model-row model-using" role="menuitem" aria-current="true" title="' + homeText(inUse.id) + '"><span aria-hidden="true">\u2713</span> ' + homeText(inUse.name) + ' <span class="model-tag">in use</span></div>';
  (m.newest || []).forEach(function(r) { if (!inUse || r.id !== inUse.id) rows += modelRowHtml(a, r); });
  var older = (m.older || []).filter(function(r) { return !inUse || r.id !== inUse.id; });
  if (older.length) {
    rows += '<button type="button" role="menuitem" class="model-row model-more" data-model="older" aria-expanded="' + !!MODEL.older + '">Older models <span aria-hidden="true">' + (MODEL.older ? '\u25B4' : '\u25BE') + '</span></button>';
    if (MODEL.older) rows += older.map(function(r) { return modelRowHtml(a, r); }).join('');
  }
  return '<div class="model-menu" role="menu" aria-label="Models for ' + homeText(a.name) + '">' + rows + '</div>';
}
function modelConfirmHtml(a, line) {
  var p = MODEL.pick, gen = line && line.generation && line.generation.number ? 'generation ' + (line.generation.number + 1) : 'a new generation';
  var said = MODEL.said, why = function(when) { return said && said.when === when ? ' aria-disabled="true" title="' + homeText(said.detail) + '"' : ''; };
  return '<div class="model-menu model-confirm" role="alertdialog" aria-label="Change the model of ' + homeText(a.name) + '"><p class="model-ask">Change ' + homeText(a.name) + ' to ' + homeText(p.name) + '?</p>' +
    '<button type="button" class="model-row" data-model="now"' + (MODEL.busy ? ' disabled aria-busy="true"' : '') + why('now') + '>' + (MODEL.busy ? 'Changing\u2026' : 'Now') + '<span class="model-hint">Stops what it is doing; the same conversation goes on, ' + gen + '</span></button>' +
    '<button type="button" class="model-row" data-model="next"' + (MODEL.busy ? ' disabled' : '') + why('next') + '>At the next start<span class="model-hint">Nothing running is touched</span></button>' +
    (said ? '<p class="model-refused" role="alert">' + homeText(said.detail) + '</p>' : '') +
    '<button type="button" class="model-row model-back" data-model="back"' + (MODEL.busy ? ' disabled' : '') + '>Back</button></div>';
}
function modelRepaint(focus) {
  if (focus) MODEL.focus = focus;
  if (typeof TALK !== 'undefined') TALK.headed = null;
  if (typeof talkPaintFrame === 'function') talkPaintFrame();
  if (MODEL.focus && typeof document !== 'undefined') { var el = document.querySelector(MODEL.focus); MODEL.focus = null; if (el) el.focus(); }
}
async function modelLoad(current) {
  if (MODEL.loading || (MODEL.menu && MODEL.forModel === current)) return;
  MODEL.loading = true;
  try { MODEL.menu = await netJson('/agents/models' + (current ? '?current=' + encodeURIComponent(current) : '')); MODEL.forModel = current; }
  catch (e) { MODEL.menu = { in_use: null, newest: [], older: [] }; }
  MODEL.loading = false; modelRepaint('.model-menu .model-row:not(.model-using)');
}
async function modelChange(job, id, when) {
  MODEL.busy = true; modelRepaint();
  var out = await homePost('/agents/model', { model: id, when: when, session: job, interrupt: false });
  MODEL.busy = false;
  if (out.ok) { MODEL.said = null; MODEL.pick = null; MODEL.say = out.detail || 'Changed.'; MODEL.open = null; MODEL.menu = null; modelRepaint(); }
  else { MODEL.said = { when: when, detail: out.detail || 'It could not be changed.' }; MODEL.say = MODEL.said.detail; modelRepaint('.model-confirm .model-row'); }
}
function modelClose() { MODEL.open = null; MODEL.pick = null; MODEL.said = null; MODEL.older = false; }
function modelClick(e) {
  var b = e.target.closest && e.target.closest('[data-model]');
  if (!b) { if (MODEL.open && !(e.target.closest && e.target.closest('.model-pick'))) { modelClose(); modelRepaint(); } return; }
  var what = b.dataset.model;
  if (what === 'toggle') {
    var was = MODEL.open === b.dataset.job; modelClose(); MODEL.say = '';
    if (!was) { MODEL.open = b.dataset.job; modelLoad(b.dataset.current); }
    modelRepaint(was ? '.model-btn' : '.model-menu .model-row:not(.model-using)');
  } else if (what === 'older') { MODEL.older = !MODEL.older; modelRepaint('.model-more'); }
  else if (what === 'pick') { MODEL.pick = { job: b.dataset.job, id: b.dataset.id, name: b.dataset.name }; MODEL.said = null; MODEL.say = ''; modelRepaint('.model-confirm .model-row'); }
  else if (what === 'back') { MODEL.pick = null; MODEL.said = null; modelRepaint('.model-menu .model-row:not(.model-using)'); }
  else if ((what === 'now' || what === 'next') && MODEL.pick) modelChange(MODEL.pick.job, MODEL.pick.id, what);
}
function modelKey(e) {
  if (!MODEL.open) return;
  if (e.key === 'Escape') { modelClose(); modelRepaint('.model-btn'); return; }
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
  var rows = Array.from(document.querySelectorAll('.model-menu button.model-row:not([disabled])'));
  if (!rows.length) return;
  e.preventDefault();
  var at = rows.indexOf(document.activeElement), next = e.key === 'ArrowDown' ? (at + 1) % rows.length : (at <= 0 ? rows.length - 1 : at - 1);
  rows[next].focus();
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', modelClick);
  document.addEventListener('keydown', modelKey);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { modelPickHtml, modelMenuHtml, MODEL };
