// ── The file in the middle as an editor ──────────────────────────────────────────────────────────────────────────────
// files.js calls fileEditor(host, v, job) after it has drawn a text file in File mode (host is #fileview .fv-body, v the open
// tab). This file takes the body over (v.editing = true, so files.js leaves it alone) with a CodeMirror 5 that is read-only
// until the person presses Edit, and puts its buttons into the empty <span class="fv-tools"> of the head. What is typed and
// not yet saved stays on the tab (v.draft, null when nothing is unsaved), is kept in this browser tab's session storage, and
// is offered again after a reload. CodeMirror is loaded the first time a file is opened, never at the start of the page, and
// is reached only through editorMake(): set(text), get(), onChange(fn), goto(line), plus wrap, focus, readOnly, destroy.
//
//   GET  /sessions/{job}/files/edit?path=&tree=   { ok, text, hash, eol, folder } the whole file
//   POST /sessions/{job}/files/save               { path, text, base, tree } -> { ok, hash } or 409 { conflict, text, hash }
// A file that changed since it was read is never overwritten: the newer text is shown beside, and the person says what to do.
const EDITOR = { wrapKey: 'osiris.editor.wrap', draftKey: 'osiris.editor.draft:', loading: null, version: 0 };
const EDITOR_BASE = '/ui/vendor/codemirror/';
// the modes the console ships, and what each needs first
const EDITOR_MODES = { htmlmixed: ['xml', 'javascript', 'css'], markdown: ['xml'], yaml: [], clike: [], shell: [], xml: [], go: [], toml: [], diff: [],
  python: [], dockerfile: [], sql: [], javascript: [], css: [], properties: [], rust: [] };

function editorScript(src) {
  if (typeof cxScript === 'function') return cxScript(src);   // colour.js keeps each file once
  return new Promise(function(done, fail) {
    var s = document.createElement('script'); s.src = EDITOR_BASE + src; s.onload = done; s.onerror = function() { fail(new Error('The editor could not be loaded.')); };
    document.head.appendChild(s);
  });
}
function editorStyle(href) {
  var l = document.createElement('link'); l.rel = 'stylesheet'; l.href = EDITOR_BASE + href; document.head.appendChild(l);
}
function editorLoad() {
  if (EDITOR.loading) return EDITOR.loading;
  ['lib/codemirror.css', 'addon/fold/foldgutter.css', 'addon/dialog/dialog.css'].forEach(editorStyle);
  var seq = ['lib/codemirror.js', 'addon/edit/matchbrackets.js', 'addon/edit/closebrackets.js', 'addon/selection/active-line.js', 'addon/comment/comment.js',
    'addon/fold/foldcode.js', 'addon/fold/foldgutter.js', 'addon/fold/brace-fold.js', 'addon/fold/indent-fold.js', 'addon/fold/comment-fold.js', 'addon/dialog/dialog.js',
    'addon/search/searchcursor.js', 'addon/search/search.js', 'addon/search/jump-to-line.js', 'mode/meta.js'];
  EDITOR.loading = seq.reduce(function(p, src) { return p.then(function() { return editorScript(src); }); }, Promise.resolve()).catch(function(e) { EDITOR.loading = null; throw e; });
  return EDITOR.loading;
}
EDITOR.modes = {};
function editorMode(name) {   // the mode of a file name, loaded when first needed; plain text where there is none
  var info = window.CodeMirror && CodeMirror.findModeByFileName ? CodeMirror.findModeByFileName(name || '') : null, dir = info && info.mode;
  if (!dir || !(dir in EDITOR_MODES)) return Promise.resolve(null);
  var need = (EDITOR_MODES[dir] || []).concat([dir]);
  return need.reduce(function(p, m) {
    return p.then(function() { return EDITOR.modes[m] || (EDITOR.modes[m] = editorScript('mode/' + m + '/' + m + '.js')); });
  }, Promise.resolve()).then(function() { return info.mime || dir; }, function() { return null; });
}

// The one small interface the rest of the page uses. Our own CodeMirror first; another editor can stand behind the same five words.
function editorMake(host, opt) {
  var cm = CodeMirror(host, { value: opt.text || '', mode: opt.mode || null, lineNumbers: true, lineWrapping: !!opt.wrap, readOnly: opt.readOnly !== false, theme: 'osiris', indentUnit: 2,
    tabSize: 4, indentWithTabs: false, styleActiveLine: true, matchBrackets: true, autoCloseBrackets: true, foldGutter: true, viewportMargin: 30,
    gutters: ['CodeMirror-linenumbers', 'CodeMirror-foldgutter'], inputStyle: 'contenteditable',
    // keys the console owns are left to it: Ctrl+K opens the search, Escape closes what is open, Alt+Z is the wrap
    extraKeys: { 'Ctrl-K': false, 'Cmd-K': false, 'Esc': false, 'Alt-Z': false, 'Ctrl-S': function() { if (opt.onSave) opt.onSave(); }, 'Cmd-S': function() { if (opt.onSave) opt.onSave(); },
      'Tab': function(c) { if (c.somethingSelected()) c.indentSelected('add'); else c.replaceSelection('    ', 'end'); }, 'Shift-Tab': function(c) { c.indentSelected('subtract'); },
      'Ctrl-/': 'toggleComment', 'Cmd-/': 'toggleComment', 'Ctrl-F': function() { if (opt.onFind) opt.onFind(); }, 'Cmd-F': function() { if (opt.onFind) opt.onFind(); }, 'Ctrl-H': function() { if (opt.onFind) opt.onFind(true); }, 'Ctrl-G': 'jumpToLine', 'Alt-G': 'jumpToLine' } });
  var quiet = false, listeners = [];
  cm.on('change', function() { if (!quiet) listeners.forEach(function(fn) { fn(); }); });
  return {
    cm: cm,
    set: function(text) { quiet = true; cm.setValue(text); cm.clearHistory(); quiet = false; },
    get: function() { return cm.getValue(); },
    onChange: function(fn) { listeners.push(fn); },
    goto: function(line) { var n = Math.max(0, Math.min(cm.lastLine(), (line || 1) - 1)); cm.setCursor(n, 0); cm.scrollIntoView({ line: n, ch: 0 }, 120); },
    wrap: function(on) { cm.setOption('lineWrapping', !!on); },
    readOnly: function(on) { cm.setOption('readOnly', on ? true : false); },
    focus: function() { cm.focus(); }, refresh: function() { cm.refresh(); },
    destroy: function() { var w = cm.getWrapperElement(); if (w.parentNode) w.parentNode.removeChild(w); }
  };
}

function editorWrapOn() { try { return localStorage.getItem(EDITOR.wrapKey) === '1'; } catch (e) { return false; } }
function editorWrapSet(on) { try { localStorage.setItem(EDITOR.wrapKey, on ? '1' : '0'); } catch (e) { /* private window */ } }
function editorDraftKey(job, v) { return EDITOR.draftKey + [job, v.tree || '', v.path].join('|'); }
function editorDraftSave(job, v, base) { v.editorBase = base; try { if (v.draft == null) sessionStorage.removeItem(editorDraftKey(job, v)); else sessionStorage.setItem(editorDraftKey(job, v), JSON.stringify({ text: v.draft, base: base })); return true; } catch (e) { return false; } }
function editorDraftRead(job, v) { try { return JSON.parse(sessionStorage.getItem(editorDraftKey(job, v))); } catch (e) { return null; } }
function editorPost(job, body) {
  return fetch('/sessions/' + encodeURIComponent(job) + '/files/save', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    .then(function(r) { return r.json().then(function(d) { d.status = r.status; return d; }); });
}
function editorRead(job, v) {
  return fetch('/sessions/' + encodeURIComponent(job) + '/files/edit?path=' + encodeURIComponent(v.path) + (v.tree ? '&tree=' + encodeURIComponent(v.tree) : ''))
    .then(function(r) { return r.json(); });
}
function editorWho() { var a = typeof TALK !== 'undefined' && TALK.about; return a && a.state === 'working' ? a.name : ''; }

// Takes the body over for a text file of the folder the agent works in. Nothing is changed where the file cannot be edited.
function fileEditor(host, v, job) {
  if (!host || !v || !v.own || v.commit || !job) return;
  if (v.editor && v.editor.stop) v.editor.stop();   // a tab that comes back draws itself again: the old clock and key are put away
  if (v.editor && v.editor.stop) v.editor.stop();
  var token = ++EDITOR.version; v.editor = { token: token };
  return Promise.all([editorLoad(), editorRead(job, v)]).then(function(got) {
    var data = got[0] && got[1];
    if (token !== v.editor.token || !host.isConnected) return;
    if (!data || !data.ok) return;   // not a file that may be edited here: the drawing stays as it was
    return editorMode(data.name).then(function(mode) { if (token === v.editor.token && host.isConnected) editorStart(host, v, job, data, mode); });
  }).catch(function() { /* the editor is not there: the file is shown as it was */ });
}
function editorStart(host, v, job, data, mode) {
  var toolsEl = function() { var f = host.closest('#fileview'); return f ? f.querySelector('.fv-tools') : null; }, state = { base: data.hash, disk: data.text, newer: null, saving: false, editing: false };
  v.editing = true; host.innerHTML = '<div class="ed-note" hidden></div><div class="ed-bar" role="search" hidden></div><div class="ed-host"></div>';
  var shell = host.querySelector('.ed-host'), note = host.querySelector('.ed-note');
  var bar = host.querySelector('.ed-bar'), ed = editorMake(shell, { text: data.text, mode: mode, wrap: editorWrapOn(), readOnly: true, onSave: function() { save(); }, onFind: function(rep) { findOpen(rep); } });
  var kept = v.draft != null ? { text: v.draft, base: v.editorBase || data.hash } : editorDraftRead(job, v);   // the words in memory win over those in storage
  if (kept && typeof kept.text === 'string' && kept.text !== data.text) { ed.set(kept.text); state.base = kept.base || data.hash; v.draft = kept.text; state.editing = true; ed.readOnly(false); }
  else v.draft = null;
  var kept_said = false;
  var keep = function() { if (!editorDraftSave(job, v, state.base) && !kept_said && v.draft != null) { kept_said = true; say('Your words could not be kept in this browser tab (its storage is full). They stay here until you save or close the tab.', 'warn'); } };
  ed.onChange(function() { var was = v.draft == null; v.draft = ed.get() === state.disk ? null : ed.get(); keep(); paint(); if (was !== (v.draft == null)) told(); });
  function say(html, kind) { note.hidden = !html; note.className = 'ed-note' + (kind ? ' ' + kind : ''); note.innerHTML = html || ''; }
  // Find and replace in the file, in a bar of our own over CodeMirror's search cursor (Ctrl+F, Ctrl+H; Enter next, Shift+Enter before, Escape closes)
  function matches(q) { var out = [], c = ed.cm.getSearchCursor(q, { line: 0, ch: 0 }, { caseFold: true }); while (c.findNext() && out.length < 5000) out.push({ from: c.from(), to: c.to() }); return out; }
  function counted() {
    var q = bar.querySelector('.ed-find').value, all = q ? matches(q) : [], at = 0, cur = ed.cm.getCursor('from');
    var idx = all.findIndex(function(m) { return m.from.line > cur.line || (m.from.line === cur.line && m.from.ch >= cur.ch); }); at = idx < 0 ? 1 : idx + 1;
    bar.querySelector('.ed-count').textContent = !q ? '' : all.length ? (all.length >= 5000 ? '5000+' : at + ' of ' + all.length) : 'Not found';
    return all;
  }
  function step(back) {
    var q = bar.querySelector('.ed-find').value; if (!q) return false;
    var from = back ? ed.cm.getCursor('from') : ed.cm.getCursor('to'), c = ed.cm.getSearchCursor(q, from, { caseFold: true });
    if (!(back ? c.findPrevious() : c.findNext())) { c = ed.cm.getSearchCursor(q, back ? { line: ed.cm.lastLine() + 1, ch: 0 } : { line: 0, ch: 0 }, { caseFold: true }); if (!(back ? c.findPrevious() : c.findNext())) { counted(); return false; } }
    ed.cm.setSelection(c.from(), c.to()); ed.cm.scrollIntoView({ from: c.from(), to: c.to() }, 80); counted(); return true;
  }
  function replaceOne() {
    if (!state.editing) setEditing(true);
    var q = bar.querySelector('.ed-find').value, w = bar.querySelector('.ed-rep').value, sel = ed.cm.getSelection();
    if (q && sel && sel.toLowerCase() === q.toLowerCase()) ed.cm.replaceSelection(w, 'start');
    step(false);
  }
  function replaceAll() {
    var q = bar.querySelector('.ed-find').value, w = bar.querySelector('.ed-rep').value; if (!q) return;
    if (!state.editing) setEditing(true);
    var all = matches(q); ed.cm.operation(function() { for (var i = all.length - 1; i >= 0; i--) ed.cm.replaceRange(w, all[i].from, all[i].to); });
    bar.querySelector('.ed-count').textContent = all.length ? all.length + ' replaced' : 'Not found';
  }
  function findOpen(withReplace) {
    if (!bar.firstChild) {
      bar.innerHTML = '<input class="ed-find" placeholder="Find" aria-label="Find in this file" spellcheck="false"><input class="ed-rep" placeholder="Replace with" aria-label="Replace with" spellcheck="false">' +
        '<button type="button" class="fv-copy" data-find="prev">Previous</button><button type="button" class="fv-copy" data-find="next">Next</button>' +
        '<button type="button" class="fv-copy" data-find="one">Replace</button><button type="button" class="fv-copy" data-find="all">Replace all</button><span class="ed-count" aria-live="polite"></span>' +
        '<button type="button" class="fv-copy" data-find="close" aria-label="Close find">Close</button>';
      bar.addEventListener('click', function(e) { var b = e.target.closest && e.target.closest('[data-find]'); if (!b) return; var w = b.dataset.find;
        if (w === 'next') step(false); else if (w === 'prev') step(true); else if (w === 'one') replaceOne(); else if (w === 'all') replaceAll(); else findClose(); });
      bar.addEventListener('keydown', function(e) {
        if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); findClose(); }
        else if (e.key === 'Enter') { e.preventDefault(); if (e.target.classList.contains('ed-rep')) replaceOne(); else step(e.shiftKey); }
      });
      bar.addEventListener('input', function(e) { if (e.target.classList.contains('ed-find')) counted(); });
    }
    bar.hidden = false; var q = bar.querySelector('.ed-find'), sel = ed.cm.getSelection();
    if (sel && sel.indexOf('\n') < 0) q.value = sel;
    counted(); q.focus(); q.select(); if (withReplace) bar.querySelector('.ed-rep').focus();
    ed.refresh();
  }
  function findClose() { bar.hidden = true; ed.focus(); ed.refresh(); }
  host.addEventListener('keydown', function(e) { if (e.key === 'Escape' && !bar.hidden) { e.preventDefault(); findClose(); } });   // Escape closes the bar from the text too, while it is open
  function told() { if (typeof fileTold === 'function') fileTold(); }   // the dot on the tab
  function paint() {
    var tools = shell.isConnected ? toolsEl() : null; if (!tools) return;   // found again each time: the head may have been drawn anew, or belong to another tab by now
    var name = editorWho();
    var html = '<button type="button" class="fv-copy ed-edit" aria-pressed="' + state.editing + '">' + (state.editing ? 'Editing' : 'Edit') + '</button>' +
      '<button type="button" class="fv-copy ed-wrap" aria-pressed="' + editorWrapOn() + '" title="Wrap long lines (Alt+Z)">Wrap</button>' +
      '<button type="button" class="fv-copy ed-save"' + (v.draft == null || state.saving ? ' disabled' : '') + ' title="Save (Ctrl+S)">Save</button>' +
      (v.draft != null ? '<span class="ed-dot" title="Not saved yet" aria-label="Not saved yet">●</span>' : '') +
      (name ? '<span class="ed-who">' + homeText(name) + ' is working here</span>' : '');
    if (tools.dataset.html !== html || !tools.firstChild) { tools.innerHTML = html; tools.dataset.html = html; }   // written only when it differs: a rewrite takes the focus off a button
    tools.onclick = toolsClick;
  }
  function setEditing(on) { state.editing = on; ed.readOnly(!on); if (on) ed.focus(); paint(); }
  function setWrap(on) { editorWrapSet(on); ed.wrap(on); paint(); }
  function newer(text, hash) {
    state.newer = { text: text, hash: hash };
    say('<b>The file changed on disk' + (v.draft != null ? ' while you were writing' : '') + '.</b> ' + (v.draft != null ? 'Nothing was saved. ' : '') +
      '<button type="button" class="fv-copy" data-ed="load">Take the newer text' + (v.draft != null ? ' (yours is lost)' : '') + '</button>' +
      (v.draft != null ? ' <button type="button" class="fv-copy" data-ed="mine">Keep mine and save over it</button>' : '') +
      (v.draft != null ? '<details class="ed-side"><summary>The newer text</summary><pre>' + homeText(text) + '</pre></details>' : ''), 'warn');
  }
  function save() {
    if (v.draft == null || state.saving) return;
    var text = ed.get(); state.saving = true; paint();
    editorPost(job, { path: v.path, text: text, base: state.base, tree: v.tree || '' }).then(function(d) {
      state.saving = false;
      if (d.ok) { state.base = d.hash; state.disk = text; state.newer = null; var now = ed.get(); v.draft = now === text ? null : now; keep(); told(); say(v.draft == null ? 'Saved.' : 'Saved up to where you stopped; what you typed since is not saved yet.', 'ok'); setTimeout(function() { if (note.textContent === 'Saved.') say(''); }, 2500); }
      else if (d.conflict && typeof d.text === 'string') newer(d.text, d.hash);
      else say(homeText(d.detail || 'It could not be saved.'), 'bad');
      paint();
    }, function() { state.saving = false; say('It could not be saved: the console did not answer. Your words are still here.', 'bad'); paint(); });
  }
  note.addEventListener('click', function(e) {   // the note, not `host`: the next tab is drawn into the same host and must not press this one's buttons
    var b = e.target.closest && e.target.closest('[data-ed]'); if (!b || !state.newer) return;
    if (b.dataset.ed === 'load') { ed.set(state.newer.text); state.disk = state.newer.text; state.base = state.newer.hash; v.draft = null; editorDraftSave(job, v, state.base); say(''); state.newer = null; paint(); told(); }
    if (b.dataset.ed === 'mine') { state.base = state.newer.hash; state.newer = null; say(''); save(); }
  });
  function toolsClick(e) {
    var b = e.target.closest && e.target.closest('button'); if (!b) return;
    if (b.classList.contains('ed-edit')) setEditing(!state.editing); else if (b.classList.contains('ed-wrap')) setWrap(!editorWrapOn()); else if (b.classList.contains('ed-save')) save();
  }
  // `shell`, not `host`: every tab is drawn into the same host, so an old tab would go on listening beside the new one
  // Alt+Z wraps or unwraps, wherever the focus is in the open file
  var key = function(e) {
    if (!shell.isConnected) { document.removeEventListener('keydown', key, true); clearInterval(timer); return; }
    if (e.altKey && !e.ctrlKey && !e.metaKey && (e.key === 'z' || e.key === 'Z' || e.code === 'KeyZ') && shell.offsetParent !== null && !/^(INPUT|SELECT)$/.test((document.activeElement || {}).tagName || '')) { e.preventDefault(); setWrap(!editorWrapOn()); }
  };
  document.addEventListener('keydown', key, true);
  v.editor.stop = function() { document.removeEventListener('keydown', key, true); clearInterval(timer); };
  // the agent may change the file under the person's hands: it is looked at again now and then, and said, never overwritten
  var timer = setInterval(function() {
    if (!shell.isConnected) { document.removeEventListener('keydown', key, true); clearInterval(timer); return; }
    if (document.hidden || shell.offsetParent === null || state.saving) return;
    paint();
    editorRead(job, v).then(function(d) {
      if (!d || !d.ok || d.hash === state.base || (state.newer && state.newer.hash === d.hash)) return;
      var who = editorWho();
      if (v.draft == null) { newer(d.text, d.hash); say('<b>' + homeText(who || 'The file') + ' changed this file.</b> <button type="button" class="fv-copy" data-ed="load">Show the newer text</button>', 'warn'); }
      else newer(d.text, d.hash);
    }, function() { /* try again at the next look */ });
  }, 5000);
  paint();
  if (v.draft != null) say('Your unsaved words from before were kept. Save them or take the file as it is.', 'warn');
  setTimeout(function() { ed.refresh(); if (v.line) ed.goto(v.line); }, 0);   // a press on a changed line leads here, to that line
  v.editor.api = ed; v.editor.find = findOpen;
}
// A press on a line of the Change view leads to the same line in the editor.
if (typeof document !== 'undefined') document.addEventListener('click', function(e) {
  var row = e.target.closest && e.target.closest('#fileview .df-line[data-n]'); if (!row || !row.dataset.n || row.classList.contains('del') || String(getSelection() || '')) return;
  var job = typeof FILES !== 'undefined' && FILES.open, S = job && typeof filesState === 'function' ? filesState(job) : null, v = S && S.view;
  if (!v || !v.own || v.commit || v.mode !== 'change' || typeof fileOpen !== 'function') return;
  fileOpen(job, v.path, { line: Number(row.dataset.n), own: true, tree: v.tree });
});
if (typeof module !== 'undefined' && module.exports) module.exports = { editorMake, fileEditor, editorDraftKey, editorWrapOn, EDITOR_MODES };
