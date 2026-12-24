// ── The model in an agent's header: a quiet button with a menu of the models this computer knows ──
// GET /agents/models lists them; POST /agents/model changes one, "now" (the agent stops, the same
// conversation goes on under the new model, as a new generation) or "at the next start". "Now" asks
// first, in the page, and says what happens. What the server refuses is said as a tooltip on the
// model that was refused (and in a polite status line). The header (conversation.js) only calls
// modelPickHtml; everything else lives here.

if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homePost } = require('./home.js');
}
var MODEL = { models: null, loading: false, open: null, confirm: null, busy: false, said: {}, say: '' };

// The button that replaces the model's plain name. `name` is the words for the current model.
function modelPickHtml(a, name, tail) {
  var open = MODEL.open === a.id;
  return '<span class="model-pick"><button type="button" class="model-btn" data-model="toggle" data-job="' + homeText(a.id) + '" aria-haspopup="true" aria-expanded="' + open +
    '" title="Change the model of ' + homeText(a.name) + '">' + homeText(name) + ' <span aria-hidden="true">\u25BE</span></button>' + (tail || '') +
    (open ? modelMenuHtml(a) : '') + '<span class="model-say" role="status" aria-live="polite">' + homeText(MODEL.say) + '</span></span>';
}
function modelOptHtml(a, m, why, when, words) {
  return '<button type="button" role="menuitem" class="crew-opt" data-model="' + when + '" data-job="' + homeText(a.id) + '" data-id="' + homeText(m.id) + '"' +
    (why && why.when === when ? ' aria-disabled="true" title="' + homeText(why.detail) + '"' : '') + '>' + words + '</button>';
}
function modelMenuHtml(a) {
  if (!MODEL.models) return '<div class="model-menu" role="menu"><p class="home-quiet">Reading the models\u2026</p></div>';
  if (MODEL.confirm && MODEL.confirm.job === a.id) {
    var c = MODEL.confirm;
    return '<div class="model-menu model-confirm" role="alertdialog" aria-label="Change the model now?"><p>Change ' + homeText(a.name) + ' to <b>' + homeText(c.model) + '</b> now?</p>' +
      '<p class="home-quiet">It stops what it is doing now. The same conversation goes on under the new model, as a new generation.</p>' +
      '<button type="button" class="home-act" data-model="yes"' + (MODEL.busy ? ' disabled aria-busy="true"' : '') + '>' + (MODEL.busy ? 'Changing\u2026' : 'Change now') + '</button> ' +
      '<button type="button" class="home-act" data-model="no"' + (MODEL.busy ? ' disabled' : '') + '>Cancel</button></div>';
  }
  var rows = MODEL.models.map(function(m) {
    var why = MODEL.said[a.id + '/' + m.id];
    return '<div class="model-row" role="none"><span class="model-id" title="' + homeText(m.why) + '">' + homeText(m.id) + '</span>' +
      modelOptHtml(a, m, why, 'now', 'Now') + modelOptHtml(a, m, why, 'next', 'At the next start') + '</div>';
  }).join('');
  return '<div class="model-menu" role="menu" aria-label="Models for ' + homeText(a.name) + '">' + rows + '</div>';
}
function modelRepaint() { if (typeof TALK !== 'undefined') TALK.headed = null; if (typeof talkPaintFrame === 'function') talkPaintFrame(); }
async function modelLoad() {
  if (MODEL.models || MODEL.loading) return;
  MODEL.loading = true;
  try { var res = await fetch('/agents/models'); MODEL.models = res.ok ? ((await res.json()).models || []) : []; }
  catch (e) { MODEL.models = []; }
  MODEL.loading = false; modelRepaint();
}
async function modelChange(job, id, when) {
  MODEL.busy = true; modelRepaint();
  var out = await homePost('/agents/model', { model: id, when: when, session: job, interrupt: false });
  MODEL.busy = false; MODEL.confirm = null;
  if (out.ok) { MODEL.said = {}; MODEL.say = out.detail || 'Changed.'; MODEL.open = null; }
  else { MODEL.said[job + '/' + id] = { when: when, detail: out.detail || 'It could not be changed.' }; MODEL.say = out.detail || 'It could not be changed.'; }
  modelRepaint();
}
function modelClick(e) {
  var b = e.target.closest && e.target.closest('[data-model]');
  if (!b) { if (MODEL.open && !(e.target.closest && e.target.closest('.model-pick'))) { MODEL.open = null; MODEL.confirm = null; modelRepaint(); } return; }
  var what = b.dataset.model;
  if (what === 'toggle') { MODEL.open = MODEL.open === b.dataset.job ? null : b.dataset.job; MODEL.confirm = null; MODEL.say = ''; modelLoad(); modelRepaint(); }
  else if (what === 'now') { MODEL.confirm = { job: b.dataset.job, model: b.dataset.id }; MODEL.say = ''; modelRepaint(); }
  else if (what === 'next') modelChange(b.dataset.job, b.dataset.id, 'next');
  else if (what === 'yes' && MODEL.confirm) modelChange(MODEL.confirm.job, MODEL.confirm.model, 'now');
  else if (what === 'no') { MODEL.confirm = null; modelRepaint(); }
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', modelClick);
  document.addEventListener('keydown', function(e) { if (e.key === 'Escape' && MODEL.open) { MODEL.open = null; MODEL.confirm = null; modelRepaint(); } });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { modelPickHtml, modelMenuHtml, MODEL };
