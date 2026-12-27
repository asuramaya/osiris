// ── New agent and New project ───────────────────────────────────────────────────────
// Two small forms opened from the Conversations list. Each shows, before its button, what will
// be created (the folders, in plain words) and says in one line what will happen. A refusal is
// shown exactly as the server words it. The writes are the ones `osiris new` and
// `osiris create-project` make (POST /home/new/agent and /home/new/project); nothing is created
// by looking. Loaded after home.js, which provides homePost.

function nfText(t) {
  return String(t == null ? '' : t).replace(/[&<>"']/g, function(c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; });
}
var NEWFORM = { kind: null, turn: 0, plan: null, busy: false, timer: null };

function newFormFields(kind) {
  return kind === 'agent'
    ? [{ key: 'name', label: 'Name', hint: 'What the agent is called, for example scout.' },
       { key: 'project', label: 'Project (optional)', hint: 'The project it works under. Leave empty for none.' },
       { key: 'folder', label: 'Work folder (optional)', hint: 'Leave empty to use the folder shown below.' }]
    : [{ key: 'name', label: 'Name', hint: 'A short name with no spaces or slashes.' },
       { key: 'because', label: 'Why add it (optional)', hint: 'One sentence, kept with the project.' }];
}
// the projects already in the list beside the form, offered as suggestions
function newFormProjects() {
  return typeof CREW !== 'undefined' && CREW.counts ? Object.keys(CREW.counts).filter(function(n) { return n !== 'No project'; }).sort() : [];
}
function newFormHtml(kind) {
  var agent = kind === 'agent';
  return '<form class="newform" data-newform="' + kind + '" autocomplete="off">' +
    '<h2>' + (agent ? 'New agent' : 'New project') + '</h2>' +
    newFormFields(kind).map(function(f) {
      return '<label class="newform-field"><span>' + nfText(f.label) + '</span>' +
        '<input name="' + f.key + '" type="text"' + (f.key === 'project' ? ' list="newform-projects"' : '') + ' aria-describedby="nf-' + f.key + '"' + (f.key === 'name' ? ' autofocus' : '') + '>' +
        '<span class="o-faint" id="nf-' + f.key + '">' + nfText(f.hint) + '</span></label>';
    }).join('') +
    (agent ? '<datalist id="newform-projects">' + newFormProjects().map(function(n) { return '<option value="' + nfText(n) + '"></option>'; }).join('') + '</datalist>' : '') +
    '<div class="newform-plan" id="newform-plan" role="status" aria-live="polite"><span class="o-faint">Fill in the name to see what will happen.</span></div>' +
    '<div class="newform-actions"><button type="submit" class="home-act" id="newform-go" disabled>' + (agent ? 'Add agent' : 'Add project') + '</button>' +
    '<button type="button" class="home-act" data-newform-close>Close</button></div>' +
    '<div class="home-result" id="newform-said" role="alert"></div></form>';
}
function newFormPlanHtml(plan) {
  if (!plan) return '<span class="o-faint">Fill in the name to see what will happen.</span>';
  var folders = plan.folder
    ? '<div class="newform-folder"><span class="o-faint">' + (plan.folder_exists ? 'Folder it will use' : 'Folder it will create') + '</span> <code>' + nfText(plan.folder) + '</code></div>' : '';
  // a missing reason is not yet a refusal: it is the next thing to write, said quietly until it is tried
  if (!plan.ok && /^Say why/.test(String(plan.detail || ''))) return '<span class="o-faint">' + nfText(plan.detail) + '</span>';
  return (plan.ok ? folders + '<div>' + nfText(plan.detail) + '</div>'
    : '<div class="home-result bad">' + nfText(plan.detail) + '</div>');
}
function newFormValues(form) {
  var v = {};
  Array.prototype.forEach.call(form.elements, function(e) { if (e.name) v[e.name] = e.value; });
  return v;
}
function newFormBody(kind, v) {
  return kind === 'agent' ? { name: v.name || '', folder: v.folder || null, project: v.project || null }
    : { name: v.name || '', because: (v.because || '').trim() || 'Added from the console' };   // the server's rule asks for a reason; the page writes one when there is none
}
async function newFormPreview() {
  var form = document.querySelector('.newform'); if (!form) return;
  var kind = form.dataset.newform, v = newFormValues(form), turn = ++NEWFORM.turn;
  if (!(v.name || '').trim()) { NEWFORM.plan = null; document.getElementById('newform-plan').innerHTML = newFormPlanHtml(null); document.getElementById('newform-go').disabled = true; return; }
  var out = await homePost('/home/new/' + kind + '/preview', newFormBody(kind, v));
  if (turn !== NEWFORM.turn) return; // only the newest typing may answer
  NEWFORM.plan = out;
  document.getElementById('newform-plan').innerHTML = newFormPlanHtml(out);
  document.getElementById('newform-go').disabled = !out.ok || NEWFORM.busy;
}
function newFormOpen(kind) {
  var dlg = document.getElementById('newform-dialog');
  if (!dlg) { dlg = document.createElement('dialog'); dlg.id = 'newform-dialog'; dlg.className = 'newform-dialog'; document.body.appendChild(dlg); }
  NEWFORM.kind = kind; NEWFORM.plan = null; NEWFORM.busy = false;
  dlg.innerHTML = newFormHtml(kind);
  if (dlg.showModal) dlg.showModal(); else dlg.setAttribute('open', '');
  var first = dlg.querySelector('input'); if (first) first.focus();
}
function newFormClose() {
  var dlg = document.getElementById('newform-dialog');
  if (dlg) { if (dlg.close) dlg.close(); else dlg.removeAttribute('open'); }
  NEWFORM.kind = null;
}
async function newFormSubmit(form) {
  if (NEWFORM.busy || !NEWFORM.plan || !NEWFORM.plan.ok) return;
  var kind = form.dataset.newform, go = document.getElementById('newform-go'), said = document.getElementById('newform-said');
  NEWFORM.busy = true; go.disabled = true; go.textContent = 'Adding…'; said.className = 'home-result'; said.textContent = '';
  var out = await homePost('/home/new/' + kind, newFormBody(kind, newFormValues(form)));
  NEWFORM.busy = false; go.textContent = kind === 'agent' ? 'Add agent' : 'Add project';
  said.className = 'home-result ' + (out.ok ? 'ok' : 'bad'); said.textContent = out.detail || 'It could not be added.';
  go.disabled = !!out.ok; // a second click on the same names would only be refused
  if (out.ok && typeof homeLoad === 'function') { try { await homeLoad(); } catch (e) { /* the next poll shows it */ } }
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', function(e) {
    var open = e.target.closest && e.target.closest('[data-newform-open]');
    if (open) { newFormOpen(open.dataset.newformOpen); return; }
    if (e.target.closest && e.target.closest('[data-newform-close]')) newFormClose();
  });
  document.addEventListener('input', function(e) {
    if (!e.target.closest || !e.target.closest('.newform')) return;
    // what is shown no longer matches what is typed, so the button waits for the new answer
    NEWFORM.turn++; NEWFORM.plan = null; document.getElementById('newform-go').disabled = true;
    clearTimeout(NEWFORM.timer); NEWFORM.timer = setTimeout(newFormPreview, 250);
  });
  document.addEventListener('submit', function(e) {
    if (!e.target.matches('.newform')) return;
    e.preventDefault(); newFormSubmit(e.target);
  });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { newFormHtml, newFormPlanHtml, newFormBody };
